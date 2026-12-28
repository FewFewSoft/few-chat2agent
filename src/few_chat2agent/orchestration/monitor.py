"""Read-only, global presentation of the authoritative task and batch state."""

import os
import re
import stat
import time
from dataclasses import dataclass
from pathlib import Path

from few_chat2agent.coordination import task_registry
from few_chat2agent.integrations.codex import quota_display
from few_chat2agent.notifications.labels import clean
from few_chat2agent.orchestration.batch import batch, batch_scheduler
from few_chat2agent.orchestration.batch.manifest import IncompatibleBatchVersion
from few_chat2agent.orchestration.tasks.task_manager import task_status
from few_chat2agent.persistence import batch_execution


@dataclass(frozen=True)
class TaskView:
    project: str
    label: str
    mode: str
    started: float
    finished: float | None
    status: str


@dataclass(frozen=True)
class BatchView:
    id: str
    projects: str
    current: int
    done: int
    maximum: int
    status: str | None
    updated: float
    finished: float | None = None


@dataclass(frozen=True)
class QuotaView:
    rows: tuple[str, ...] = ()
    five_hour: str | None = None
    weekly: str | None = None


@dataclass(frozen=True)
class Snapshot:
    tasks: tuple[TaskView, ...]
    batches: tuple[BatchView, ...]
    errors: tuple[str, ...]
    quota: QuotaView = QuotaView()
    active_count: int | None = 0


def quota_view(now):
    """Read the atomically published cache only; never collect or take a lock."""
    try:
        home = (
            Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
            .expanduser()
            .absolute()
        )
        with task_registry.registry_directory(write=False) as directory:
            cached = quota_display.read_quota_cache(
                Path(f"/proc/self/fd/{directory}/quota.json"), home, now
            )
        if cached is not None and cached[2]:
            windows = cached[2]
            return QuotaView(
                quota_display.format_quota_snapshot(
                    cached[:3], now, include_historical=True, include_freshness=False
                ),
                quota_display.remaining_percent(windows[300][0])
                if 300 in windows
                else None,
                quota_display.remaining_percent(windows[10080][0])
                if 10080 in windows
                else None,
            )
    except (OSError, ValueError, RuntimeError):
        pass
    return QuotaView()


def task_views(now):
    try:
        with task_registry.locked_registry(write=False) as (_, tasks):
            active_count = sum(
                "finished" not in task and task_registry.retained(task)
                for task in tasks.values()
            )
            return project_tasks(tasks.values(), now), active_count
    except FileNotFoundError:
        return (), 0


def project_tasks(tasks, now):
    views = []
    for task in tasks:
        if not task_registry.retained(task):
            continue
        finished = task.get("finished")
        if finished is not None and now - finished >= task_registry.TTL:
            continue
        if task.get("batch_id"):
            # Batch state supplies the individual tasks and aggregate outcome.
            continue
        status = task_status(task)["status"]
        if finished is not None:
            status = task.get("outcome") or (
                "cancelled"
                if task.get("cancelled")
                else "failed"
                if task["exit_code"]
                else "succeeded"
            )
        elif status == "waiting":
            status = "quota wait"
        views.append(
            TaskView(
                task["project"],
                task["label"],
                "ChatGPT" if task["mode"] == "Manual" else task["mode"],
                task["started"],
                finished,
                status,
            )
        )
    return tuple(
        sorted(
            views,
            key=lambda row: (row.finished is not None, -(row.finished or row.started)),
        )
    )


def lock_identities():
    """Observe kernel flock records without taking any locks or creating files."""
    identities = set()
    for line in Path("/proc/locks").read_text().splitlines():
        fields = line.replace("-> ", "").split()
        if fields[1] != "FLOCK":
            continue
        major, minor, inode = fields[5].split(":")
        identities.add((int(major, 16), int(minor, 16), int(inode)))
    return identities


def supervisor_identity(directory):
    try:
        info = (directory / "supervisor").lstat()
    except FileNotFoundError:
        # May be between state publication and supervisor lock acquisition.
        return None
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid != os.getuid()
        or info.st_mode & 0o077
    ):
        raise ValueError("Invalid batch supervisor evidence")
    return os.major(info.st_dev), os.minor(info.st_dev), info.st_ino


TERMINAL = frozenset(
    {"succeeded", "warning", "partial", "failed", "blocked", "aborted", "skipped"}
)


def project_batch(report, *, projects, updated, supervisor_active, finished=None):
    rows = report["tasks"]
    current = sum(row["status"] == "running" for row in rows)
    done = sum(row["status"] in TERMINAL for row in rows)
    status = report["status"]
    # Only a verified inactive supervisor AND no running worker allows a
    # final status. An idle/pending batch can still be resumed.
    stable = (
        supervisor_active is False
        and not current
        and status not in ("pending", "running")
    )
    return BatchView(
        report["batch_id"],
        projects,
        current,
        done,
        len(rows),
        status if stable else None,
        updated,
        finished if stable else None,
    )


def batch_views(now):
    root = batch.state_root()
    if not os.path.lexists(root):
        return (), ()
    batch.private_directory(root)
    errors = []
    candidates = []
    try:
        before = lock_identities()
    except (OSError, ValueError, IndexError):
        before = None
    for entry in root.iterdir():
        if not re.fullmatch(batch.ID_PATTERN, entry.name):
            errors.append("Unrecognized batch state entry")
            continue
        try:
            directory = batch.batch_directory(entry.name)
            identity = supervisor_identity(directory)
            state = batch.load_batch(directory)
            report = batch_scheduler.status_report(directory, state)
            projects = ", ".join(
                sorted(
                    {
                        clean(Path(task["project"]).name or "/", 80)
                        for task in state["manifest"]["tasks"]
                    }
                )
            )
            updated = directory.stat().st_mtime
            try:
                execution = batch_execution.read_execution(directory)
                finished = execution["finished_at"] if execution else None
            except (OSError, ValueError):
                finished = None
                errors.append(f"Batch {entry.name[:12]}: execution date unavailable")
            candidates.append(
                (directory, identity, report, projects, updated, finished)
            )
        except IncompatibleBatchVersion:
            continue
        except (OSError, ValueError, KeyError, TypeError):
            errors.append(f"Batch {entry.name[:12]}: state unavailable")
    try:
        after = lock_identities()
    except (OSError, ValueError, IndexError):
        after = None
    if before is None or after is None:
        errors.append("Batch supervisor state unavailable")
    views = []
    for directory, identity, report, projects, updated, finished in candidates:
        try:
            same = identity is not None and supervisor_identity(directory) == identity
        except (OSError, ValueError):
            same = False
        active = (
            identity in before or identity in after
            if same and before is not None and after is not None
            else None
        )
        view = project_batch(
            report,
            projects=projects,
            updated=updated,
            supervisor_active=active,
            finished=finished,
        )
        if (
            view.status is None
            or view.status == "unknown"
            or now - (view.finished if view.finished is not None else updated)
            < task_registry.TTL
        ):
            views.append(view)
    return tuple(
        sorted(views, key=lambda row: (row.status is not None, -row.updated))
    ), tuple(dict.fromkeys(errors))


def snapshot():
    now = time.time()
    errors = []
    try:
        tasks, active_count = task_views(now)
    except (OSError, ValueError, KeyError, TypeError):
        tasks = ()
        active_count = None
        errors.append("Task registry unavailable")
    try:
        batches, batch_errors = batch_views(now)
        errors.extend(batch_errors)
    except (OSError, ValueError, KeyError, TypeError):
        batches = ()
        errors.append("Batch state unavailable")
    return Snapshot(tasks, batches, tuple(errors), quota_view(now), active_count)
