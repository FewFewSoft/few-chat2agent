"""Read-only views of committed execution evidence and scoped task controls."""

import base64
import json
import os
import stat
import time
from dataclasses import asdict
from pathlib import Path

from few_chat2agent.server.orchestration import history, intake, scheduler
from few_chat2agent.server.orchestration.quota_view import quota_view
from few_chat2agent.shared import resources, runtime_storage
from few_chat2agent.shared.config.backends import NULL
from few_chat2agent.shared.contracts.monitor import (
    TTL,
    BatchView,
    Snapshot,
    TaskView,
)
from few_chat2agent.shared.contracts.task_result import FunctionalResult
from few_chat2agent.shared.contracts.wire import LIMIT
from few_chat2agent.shared.notifications.labels import clean, task_label
from few_chat2agent.worker.engines.results import confirmed_identity

TERMINAL = history.TERMINAL


def attempt_view(
    db, batch, backend, attempt, status, pid, ticks, boot, provisional, retry
):
    execution, raw, code, failed, session, outcome, summary = db.execute(
        """SELECT x.execution_id,e.receipt,e.exit_code,e.capture_failed,e.session_id,d.outcome,d.summary
        FROM executions x LEFT JOIN evidence e USING(batch_id,execution_id)
        LEFT JOIN declarations d USING(batch_id,execution_id)
        WHERE x.attempt_id=? ORDER BY x.execution_id DESC LIMIT 1""",
        (attempt,),
    ).fetchone()
    row = dict(
        attempt_id=attempt,
        execution_id=execution,
        status=status,
        functional_outcome=None,
    )
    if backend == NULL and (provisional is not None or retry or session is not None):
        raise ValueError("Unexpected native execution evidence")
    if provisional:
        row["provisional_session_id"] = provisional
    if status in scheduler.ACTIVE:
        row["status"] = (
            "running"
            if status == "running" and scheduler.verified(pid, ticks, boot)
            else "unknown"
        )
        if status == "intent":
            row["status"] = "pending"
        if retry == "waiting":
            row["waiting"] = True
        return row
    if status == "aborted" and history.boot_interrupted(db, attempt):
        row["functional_outcome"] = "ABORTED"
        return row
    if status not in TERMINAL or not raw or not pid or not ticks or not boot:
        raise ValueError("Missing execution evidence")
    receipt = json.loads(raw)
    result = scheduler.checked_result(receipt, backend)
    if (
        receipt.keys() != {"result", "batch_id", "execution_id", "session", "quiescent"}
        or receipt["batch_id"] != batch
        or type(receipt["execution_id"]) is not int
        or receipt["execution_id"] != execution
        or receipt["quiescent"] is not True
        or result.exit_code != code
        or result.capture_failed != failed
        or receipt["session"] != session
        or session
        and session != provisional
        or result.kind == "unknown"
    ):
        raise ValueError("Inconsistent execution evidence")
    row["result"] = receipt["result"]
    if session:
        row["session_id"] = session
    if status == "aborted":
        row["functional_outcome"] = "ABORTED"
    elif (
        result.kind == backend
        and not code
        and confirmed_identity(backend, provisional, session)
        and not failed
    ):
        if outcome:
            declaration = FunctionalResult(
                type="few-chat2agent.functional-result",
                version=2,
                outcome=outcome,
                summary=summary,
            )
            if outcome.lower() != status:
                raise ValueError("Inconsistent declaration")
            row.update(functional_outcome=outcome, functional_source="self_reported")
            row["result"]["functional"] = declaration.model_dump()
        elif (
            status != "failed"
            and not db.execute(
                "SELECT 1 FROM recoveries WHERE previous_id=? AND outcome=?",
                (attempt, status),
            ).fetchone()
        ):
            raise ValueError("Missing functional result")
    elif status != "failed":
        raise ValueError("Invalid execution outcome")
    return row


def report(db, batch):
    record = db.execute(
        "SELECT state,completed_at,cancelled,reviewed_at FROM submissions WHERE id=?",
        (batch,),
    ).fetchone()
    if not record:
        raise intake.Conflict("Unknown batch")
    state, finished, cancelled, reviewed = record
    rows = []
    states = {}
    for key, project, backend, status in db.execute(
        "SELECT id,project,backend,state FROM tasks WHERE submission_id=? ORDER BY rank",
        (batch,),
    ):
        parents = [
            item[0]
            for item in db.execute(
                "SELECT prerequisite FROM dependencies WHERE batch_id=? AND task_id=? ORDER BY rowid",
                (batch, key),
            )
        ]
        row: dict = dict(
            id=key,
            project=project,
            depends_on=parents,
            status=status,
            functional_outcome=None,
        )
        history = [
            attempt_view(db, batch, backend, *record)
            for record in db.execute(
                """SELECT id,state,pid,start_ticks,boot_id,provisional,retry_state FROM attempts
            WHERE submission_id=? AND task_id=? ORDER BY number""",
                (batch, key),
            )
        ]
        if history and status == "aborted" and history[-1]["status"] != "aborted":
            row.update(attempt_history=history, functional_outcome="ABORTED")
        elif history and status == "pending":
            row["attempt_history"] = history
        elif history:
            latest = history.pop()
            if status != latest["status"] and not (
                status == "running" and latest["status"] in ("unknown", "pending")
            ):
                raise ValueError("Inconsistent task state")
            row.update(latest)
            if history:
                row["attempt_history"] = history
        elif status == "aborted":
            row["functional_outcome"] = "ABORTED"
        elif status not in ("pending", "blocked", "aborted"):
            raise ValueError("Missing attempt")
        if (
            row["status"] in ("failed", "partial", "skipped")
            and not row["functional_outcome"]
        ):
            row["functional_outcome"] = row["status"].upper()
        states[key] = row["status"]
        rows.append(row)
    scheduler.check_parents(db, batch, states)
    for row in rows:
        if row["status"] == "blocked" and "attempt_id" not in row:
            row["blocked_by"] = [
                parent
                for parent in row["depends_on"]
                if states[parent] not in scheduler.ACCEPTED
            ]
            row["functional_outcome"] = "BLOCKED"
            if not row["blocked_by"]:
                raise ValueError("Missing blocking prerequisite")
    actual = scheduler.aggregate(states.values())
    if (
        finished is not None
        and (state != actual or actual not in TERMINAL)
        or finished is None
        and actual in TERMINAL
    ):
        raise ValueError("Invalid batch state")
    if actual == "unknown" or state == "unknown":
        actual = "unknown"
    view = dict(
        type="few-chat2agent.batch-status",
        version=2,
        batch_id=batch,
        status=actual,
        completed_at=finished,
        reviewed_at=reviewed,
        tasks=rows,
    )
    if cancelled:
        view["cancellation_requested"] = True
    return view


def output(store, batch, attempt, offset):
    """Read one bounded chunk of the log bound to an admitted attempt."""
    directory = store.path.parent / "execution" / batch / attempt
    with store.snapshot() as db:
        row = db.execute(
            "SELECT log_path FROM attempts WHERE id=? AND submission_id=?",
            (attempt, batch),
        ).fetchone()
        if not row or row[0] != str(directory / "log"):
            raise intake.Conflict("Unknown attempt log")
    with runtime_storage.directory(directory) as fd:
        stream = os.open("log", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        try:
            info = os.fstat(stream)
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.getuid()
                or stat.S_IMODE(info.st_mode) != 0o600
                or info.st_nlink != 1
            ):
                raise ValueError("Unsafe attempt log")
            data = os.pread(stream, 65536, offset)
        finally:
            os.close(stream)
    return dict(
        type="few-chat2agent.output",
        version=1,
        offset=offset,
        data=base64.b64encode(data).decode(),
    )


def batch_status(store, batch):
    with store.snapshot() as db:
        try:
            return report(db, batch)
        except intake.Conflict:
            raise
        except (ValueError, TypeError, KeyError, IndexError) as error:
            raise intake.Uncertain("Unverified batch evidence") from error


def scoped(store, conversation, project, target=None, direct=True, additional=()):
    with store.snapshot() as db:
        rows = []
        for batch, raw, finished in db.execute(
            """SELECT id,resources,completed_at FROM submissions WHERE conversation=? AND direct=?
            AND (? IS NULL OR id=?) ORDER BY rowid""",
            (conversation, direct, target, target),
        ):
            if direct and finished and time.time() - finished >= TTL:
                continue
            groups = json.loads(raw)
            projects = {
                key
                for (key,) in db.execute(
                    "SELECT project FROM tasks WHERE submission_id=?", (batch,)
                )
            }
            if projects != {project, *additional} or len(projects) != 1 + len(
                additional
            ):
                continue
            for key, root in db.execute(
                "SELECT id,project FROM tasks WHERE submission_id=?", (batch,)
            ):
                if (
                    resources.checked_root(root) != Path(root)
                    or resources.root_identity(Path(root))
                    != groups[key]["roots"][root]["identity"]
                ):
                    raise intake.Conflict("Project identity changed")
            view = report(db, batch)
            if not direct:
                return view
            row = view["tasks"][0]
            status = row["status"]
            if (
                view.get("cancellation_requested")
                and finished is None
                and status != "unknown"
            ):
                status = "cancellation_requested"
            if status == "running" and row.get("waiting"):
                status = "waiting"
            item = dict(id=batch, status=status)
            if status in TERMINAL:
                item.update(
                    status="cancelled" if status == "aborted" else "finished",
                    exit_code=row.get("result", {}).get("exit_code", 143),
                )
            if target:
                return dict(type="few-chat2agent.task-status", version=1, **item)
            if finished is None:
                prompt = json.loads(
                    db.execute(
                        "SELECT snapshot FROM submissions WHERE id=?", (batch,)
                    ).fetchone()[0]
                )["tasks"][0]["prompt"]
                rows.append(dict(label=task_label(prompt), **item))
        if target:
            raise intake.Conflict(
                "No matching task or batch in this conversation and scope"
            )
        return dict(type="few-chat2agent.task-list", version=1, tasks=rows)


def monitor_payload(snapshot):
    """Reserve the complete status document before adding whole UTF-8 prompts."""
    data: dict = dict(type="few-chat2agent.monitor", version=2, **asdict(snapshot))
    rows = (*data["tasks"], *data["batches"])
    prompts = []
    for row in rows:
        if row["prompt"] is not None:
            prompts.append((row, row["prompt"]))
            row.update(prompt=None, prompt_unavailable=True)
    if not prompts:
        return data

    def size(value):
        return len(
            json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()
        )

    remaining = LIMIT - size(data)
    for row, prompt in prompts:
        # Replacing null and true with a JSON string and false.
        extra = size(prompt) - len("null") + 1
        if extra <= remaining:
            row.update(prompt=prompt, prompt_unavailable=False)
            remaining -= extra
    return data


def monitor(store):
    now = time.time()
    tasks = []
    batches = []
    errors = []
    count = 0
    with store.snapshot() as db:
        for batch, direct, started, finished, raw in db.execute(
            """SELECT id,direct,started_at,completed_at,snapshot FROM submissions
            WHERE completed_at IS NULL OR completed_at>? ORDER BY rowid""",
            (now - TTL,),
        ):
            try:
                view = report(db, batch)
                rows = view["tasks"]
                current = sum(row["status"] == "running" for row in rows)
                count += current
                if view["status"] == "unknown":
                    errors.append(f"Unconfirmed execution for {batch}")
                manifest = json.loads(raw)["tasks"]
                if direct:
                    row = rows[0]
                    prompt = manifest[0]["prompt"]
                    label = task_label(prompt)
                    (backend,) = db.execute(
                        "SELECT backend FROM tasks WHERE submission_id=?", (batch,)
                    ).fetchone()
                    tasks.append(
                        TaskView(
                            clean(row["project"], len(row["project"])),
                            label,
                            backend.capitalize(),
                            started,
                            finished,
                            "quota wait" if row.get("waiting") else row["status"],
                            prompt=prompt,
                        )
                    )
                else:
                    projects = ", ".join(
                        clean(project, len(project))
                        for project in dict.fromkeys(row["project"] for row in rows)
                    )
                    event = db.execute(
                        """SELECT timestamp FROM batch_events
                        WHERE batch_id=? AND kind='submitted' ORDER BY id LIMIT 1""",
                        (batch,),
                    ).fetchone()
                    submitted = event[0] if event else None
                    running = {row["id"] for row in rows if row["status"] == "running"}
                    prompt = next(
                        (
                            task["prompt"]
                            for task in manifest
                            if finished is not None or task["id"] in running
                        ),
                        None,
                    )
                    done = sum(row["status"] in TERMINAL for row in rows)
                    accepted = None
                    if finished is not None and done == len(rows) == len(manifest):
                        accepted = sum(
                            row["status"] in scheduler.ACCEPTED for row in rows
                        )
                    batches.append(
                        BatchView(
                            batch,
                            projects,
                            current,
                            done,
                            len(manifest),
                            view["status"] if finished is not None else None,
                            started if started is not None else submitted,
                            finished,
                            prompt=prompt,
                            submitted=submitted,
                            pending=sum(row["status"] == "pending" for row in rows),
                            unknown=sum(row["status"] == "unknown" for row in rows),
                            accepted=accepted,
                        )
                    )
            except (ValueError, TypeError, KeyError, IndexError):
                errors.append(f"Unavailable evidence for {batch}")
        for (
            manual,
            project,
            label,
            started,
            finished,
            outcome,
            pid,
            ticks,
            boot,
        ) in db.execute(
            """SELECT manual,project,label,started,finished,outcome,pid,start_ticks,boot_id FROM notices
            WHERE (finished IS NULL AND (manual=0 OR started>?)) OR finished>?""",
            (now - TTL, now - TTL),
        ):
            if finished is None:
                outcome = (
                    "running"
                    if manual or scheduler.verified(pid, ticks, boot)
                    else "unknown"
                )
                count += outcome == "running"
            tasks.append(
                TaskView(
                    project,
                    label,
                    "ChatGPT" if manual else "Codex",
                    started,
                    finished,
                    outcome,
                )
            )
    return monitor_payload(
        Snapshot(
            tuple(tasks),
            tuple(batches),
            tuple(errors),
            quota_view(now, store.path.parent),
            active_count=None
            if any(error.startswith("Unavailable") for error in errors)
            else count,
        )
    )
