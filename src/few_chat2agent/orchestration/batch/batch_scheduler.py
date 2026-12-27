"""Dependency scheduling and process supervision for batches."""

import heapq
import json
import os
import re
import subprocess
import sys
import time
from contextlib import ExitStack
from dataclasses import asdict, replace
from graphlib import TopologicalSorter
from pathlib import Path

from few_chat2agent.config import handoff_config
from few_chat2agent.coordination import emergency_abort, project_lock
from few_chat2agent.orchestration.batch.manifest import (
    BATCH_FORMAT_VERSION,
    union_resources,
)
from few_chat2agent.orchestration.tasks import run_codex
from few_chat2agent.persistence.batch_state import Attempt
from few_chat2agent.persistence.json_records import (
    read_json,
    read_text,
    sync_directory,
    write_state,
)
from few_chat2agent.persistence.task_result import FUNCTIONAL_PROMPT
from few_chat2agent.system import runtime_context

INTERVAL = 0.05


def snapshot_resources(manifest, check_project):
    resources = {}
    for task in manifest["tasks"]:
        repositories = project_lock.repository_selection(
            task["repositories_ro"], task["repositories_rw"]
        )
        snapshot = project_lock.task_snapshot(
            task["project"], repositories, write_scopes=task.get("write_scopes")
        )
        for path in snapshot["roots"]:
            check_project(Path(path))
        resources[task["id"]] = snapshot
    union_resources(resources)
    return resources


RETRY_PROMPT = (
    b"\n\nThis is an explicitly authorized new batch attempt. First inspect the current "
    b"project and existing partial changes against the original task and acceptance checks. "
    b"Preserve completed work, identify effects already applied, and continue only outstanding "
    b"work. Do not roll back changes or blindly repeat non-idempotent operations. "
    b"If safe continuation cannot be established, report the remaining blockage.\n"
)


def attempt_history(directory, state, rank):
    task = state["manifest"]["tasks"][rank]
    base = f"{state['batch_id']}-{rank + 1}"
    generations = {1}
    for path in directory.glob(f"{base}-r*"):
        match = re.fullmatch(
            re.escape(base) + r"-r([1-9][0-9]{0,8})\.json"
            r"(?:\.(?:started|worker|session|provisional|recovery))?",
            path.name,
        )
        if not match or int(match[1]) < 2:
            raise ValueError(f"Invalid retry history for {task['id']}")
        generations.add(int(match[1]))
    if max(generations) != len(generations):
        raise ValueError(f"Incomplete retry history for {task['id']}")
    attempts = []
    for generation in sorted(generations):
        name = base if generation == 1 else f"{base}-r{generation}"
        attempts.append(
            Attempt(name, Path(task["project"]), directory / f"{name}.json", task["id"])
        )
    return attempts


def attempt_for(directory, state, rank):
    return attempt_history(directory, state, rank)[-1]


def next_attempt(directory, state, rank):
    history = attempt_history(directory, state, rank)
    name = f"{state['batch_id']}-{rank + 1}-r{len(history) + 1}"
    return Attempt(
        name, history[0].project, directory / f"{name}.json", history[0].task_id
    )


def recovery_path(attempt):
    return attempt.receipt.with_suffix(".json.recovery")


def recovery_record(attempt, previous, status):
    return dict(
        type="few-chat2agent.attempt-recovery",
        version=1,
        attempt_id=attempt.attempt_id,
        previous_attempt_id=previous.attempt_id,
        prior_status=status,
    )


def verify_recovery_record(directory, state, rank, attempt, previous):
    row = task_row(directory, state, rank, attempt=previous)
    record = read_json(read_text(recovery_path(attempt), limit=1024, private=True))
    if (
        row["status"] not in ("failed", "partial", "blocked")
        or not isinstance(record, dict)
        or type(record.get("version")) is not int
        or record != recovery_record(attempt, previous, row["status"])
    ):
        raise ValueError(f"Invalid recovery authorization for {attempt.attempt_id}")


def task_row(directory, state, rank, *, live=False, attempt=None):
    task = state["manifest"]["tasks"][rank]
    attempt = attempt or attempt_for(directory, state, rank)
    row = {key: task[key] for key in ("id", "project", "depends_on")}
    try:
        outcome, result = attempt.status()
        if live and outcome == "unknown" and result is None:
            running = attempt.worker_is_live()
            # The worker may have published its receipt during the procfs probe.
            outcome, result = attempt.status()
            if running and outcome == "unknown" and result is None:
                outcome = "running"
    except (OSError, ValueError):
        outcome, result = "unknown", None
    if outcome == "not_started":
        row["status"] = (
            "unknown"
            if os.path.lexists(attempt.session_path)
            or os.path.lexists(attempt.provisional_path)
            or os.path.lexists(attempt.worker_path)
            or os.path.lexists(recovery_path(attempt))
            else "pending"
        )
    else:
        row["status"] = outcome
    if outcome == "finished":
        if result is None:
            raise ValueError("Finished attempt lacks a verified result")
        if result.kind == "cancelled":
            row["status"] = "aborted"
        elif result.kind != "codex" or result.exit_code != 0:
            row["status"] = "failed"
        else:
            row["status"] = (
                result.functional["outcome"].lower()
                if result.functional and not result.capture_failed
                else "failed"
            )
    if row["status"] != "pending":
        row["attempt_id"] = attempt.attempt_id
        if result is not None:
            row["result"] = asdict(result)
        try:
            session = attempt.session()
            if not session and outcome in ("running", "unknown"):
                provisional = attempt.session(provisional=True)
                if provisional:
                    row["provisional_session_id"] = provisional
        except (OSError, ValueError):
            session = None
            row["status"] = "unknown"
        if session:
            row["session_id"] = session
        if result is not None and result.functional is not None:
            if session:
                row["functional_source"] = "self_reported"
            elif row["status"] != "unknown":
                row["status"] = "failed"
    row["functional_outcome"] = (
        row["status"].upper()
        if row["status"] not in ("pending", "running", "unknown")
        else None
    )
    return row


def check_dependencies(row, by_id):
    dependencies = [by_id[dep] for dep in row["depends_on"]]
    insufficient = [
        dep["id"]
        for dep in dependencies
        if dep["status"] not in ("succeeded", "warning", "pending", "running")
    ]
    if row["status"] == "pending" and insufficient:
        row.update(
            status="blocked", functional_outcome="BLOCKED", blocked_by=insufficient
        )
    elif (
        "result" in row
        and row["status"] != "running"
        and any(dep["status"] not in ("succeeded", "warning") for dep in dependencies)
    ):
        row.update(status="unknown", functional_outcome=None)
        row.pop("result", None)


def dependency_rows(rows):
    by_id = {row["id"]: row for row in rows}
    graph = TopologicalSorter({row["id"]: row["depends_on"] for row in rows})
    for name in graph.static_order():
        check_dependencies(by_id[name], by_id)
    return rows


def rows_for(directory, state, *, verify_dependencies=False, live=False):
    rows = []
    for rank in range(len(state["manifest"]["tasks"])):
        history = attempt_history(directory, state, rank)
        row = task_row(directory, state, rank, live=live, attempt=history[-1])
        if len(history) > 1:
            row["attempt_history"] = [
                task_row(directory, state, rank, attempt=attempt)
                for attempt in history[:-1]
            ]
            try:
                for previous, attempt in zip(history, history[1:]):
                    verify_recovery_record(directory, state, rank, attempt, previous)
            except (OSError, ValueError):
                row.update(status="unknown", functional_outcome=None)
                row.pop("result", None)
        rows.append(row)
    return dependency_rows(rows) if verify_dependencies else rows


def collect_ready(graph, rows, ranks, by_id, ready):
    while names := graph.get_ready():
        for name in names:
            rank = ranks[name]
            check_dependencies(rows[rank], by_id)
            if rows[rank]["status"] == "pending":
                heapq.heappush(ready, rank)
            else:
                graph.done(name)


def status_report(directory, state):
    rows = rows_for(directory, state, verify_dependencies=True, live=True)
    aborted = emergency_abort.batch_abort_requested(directory)
    if aborted:
        for row in rows:
            if row["status"] in ("pending", "blocked") and "attempt_id" not in row:
                row.update(status="aborted", functional_outcome="ABORTED")
    statuses = {row["status"] for row in rows}
    status = next(
        value
        for value in (
            "running",
            "unknown",
            "pending",
            "aborted",
            "failed",
            "blocked",
            "partial",
            "skipped",
            "warning",
            "succeeded",
        )
        if value in statuses
    )
    if aborted and status not in ("running", "unknown", "pending"):
        status = "aborted"
    report = dict(
        type="few-chat2agent.batch-status",
        version=BATCH_FORMAT_VERSION,
        batch_id=state["batch_id"],
        status=status,
        tasks=rows,
    )
    if aborted:
        report["cancellation_requested"] = True
    return report


def show_status(directory, state):
    print(json.dumps(status_report(directory, state)))
    return 0


def uncertain(row):
    return row["status"] == "unknown"


def admission_stopped(row):
    return uncertain(row) or row.get("result", {}).get("kind") == "cancelled"


def refusal(rows):
    for row in rows:
        if row["status"] == "unknown":
            print(
                f"UNKNOWN: attempt {row.get('attempt_id', row['id'])} has unconfirmed technical evidence",
                file=sys.stderr,
            )
            return project_lock.UNKNOWN_EXIT
    for row in rows:
        if row["status"] not in ("succeeded", "warning", "pending", "running"):
            code = row.get("result", {}).get("exit_code") or 1
            print(f"Batch task {row['id']}: {row['status']} ({code})", file=sys.stderr)
            return code
    return 0


def conflict(resources, other):
    for requested, info in resources.items():
        for reserved, held in other.items():
            if (info["mode"] == "rw" or held["mode"] == "rw") and project_lock.overlaps(
                Path(requested), info["identity"], Path(reserved), held["identity"]
            ):
                return project_lock.describe_conflict(
                    Path(requested), info["mode"], Path(reserved), held["mode"]
                )
    return None


def schedule(
    directory,
    state,
    batch_fd,
    resource_fds,
    union,
    cap,
    policy_fd,
    lock_dir,
    cancelled,
    *,
    retries=None,
):
    if runtime_context.bind() is not None:
        raise ValueError("Private batch subprocesses are disabled")
    stopped = (
        emergency_abort.Cancellation(
            cancelled,
            batch=directory,
            settings=handoff_config.validate(state["settings"]),
        )
        if (directory / "conversation.json").exists()
        else cancelled
    )
    if stopped():
        return 128 + stopped()
    tasks = state["manifest"]["tasks"]
    ranks = {task["id"]: rank for rank, task in enumerate(tasks)}
    graph = TopologicalSorter({task["id"]: task["depends_on"] for task in tasks})
    graph.prepare()
    retries = retries or {}
    rows = [
        task_row(directory, state, rank, attempt=retries.get(rank))
        for rank in range(len(tasks))
    ]
    dependency_rows(rows)
    failure = refusal([row for row in rows if admission_stopped(row)])
    if failure:
        return failure
    by_id = {row["id"]: row for row in rows}
    ready, active = [], {}
    reported_waits = set()
    requested = state["manifest"]["max_parallel"]
    limit = min(cap, requested, len(tasks))
    if requested > cap:
        print(
            f"WARNING: manifest max_parallel={requested} exceeds {project_lock.HOST_CAP}={cap}. "
            f"Effective batch limit={limit}. See {project_lock.host_cap_doc()}",
            file=sys.stderr,
        )

    def observe():
        nonlocal failure
        completed = False
        for rank, (child, lease, _, _) in list(active.items()):
            if child.poll() is None:
                continue
            completed = True
            del active[rank]
            lease.close()
            try:
                # A killed worker may have linked a receipt before syncing the directory.
                sync_directory(directory)
                row = task_row(directory, state, rank)
            except OSError as error:
                print(
                    f"UNKNOWN: could not sync receipt for {tasks[rank]['id']}: {error}",
                    file=sys.stderr,
                )
                if not failure:
                    failure = project_lock.UNKNOWN_EXIT
                continue
            rows[rank] = by_id[row["id"]] = row
            if row["status"] == "pending":
                row.update(
                    status="unknown",
                    functional_outcome=None,
                    attempt_id=attempt_for(directory, state, rank).attempt_id,
                )
            graph.done(row["id"])
            if admission_stopped(row):
                failure = failure or refusal([row])
        return completed

    signal_sent = False

    def forward_signal():
        nonlocal signal_sent
        if cancelled() and not signal_sent:
            for child, _, _, _ in active.values():
                child.send_signal(cancelled())
            signal_sent = True

    try:
        while True:
            observe()
            forward_signal()
            if not failure and not stopped():
                collect_ready(graph, rows, ranks, by_id, ready)
                blocked = []
                while ready and len(active) < limit and not failure and not stopped():
                    rank = heapq.heappop(ready)
                    task = tasks[rank]
                    resources = project_lock.execution_resources(
                        state["resources"][task["id"]]["roots"]
                    )
                    blockers = [
                        (owner, conflict(resources, entry[2]))
                        for owner, entry in active.items()
                    ]
                    blockers = [(owner, detail) for owner, detail in blockers if detail]
                    if blockers:
                        for owner, detail in blockers:
                            if (rank, owner) not in reported_waits:
                                print(
                                    f"WAITING: batch {directory.name} task {task['id']} on "
                                    f"task {tasks[owner]['id']}: {detail}",
                                    file=sys.stderr,
                                )
                                reported_waits.add((rank, owner))
                        blocked.append(rank)
                        continue
                    attempt = retries.get(rank) or attempt_for(directory, state, rank)
                    lease = ExitStack()
                    busy = {entry[3] for entry in active.values()}
                    acquired = project_lock.try_host_slot(
                        lock_dir, cap, lease, skip=busy
                    )
                    if acquired is None:
                        heapq.heappush(ready, rank)
                        break
                    index, slot_fd = acquired
                    started = False
                    try:
                        # A completed child must be observed before another admission.
                        if observe():
                            heapq.heappush(ready, rank)
                            break
                        with emergency_abort.launch_gate(stopped) as admitted:
                            if not admitted:
                                break
                            if rank in retries:
                                previous = attempt_for(directory, state, rank)
                                prior = task_row(
                                    directory, state, rank, attempt=previous
                                )
                                write_state(
                                    recovery_path(attempt),
                                    recovery_record(attempt, previous, prior["status"]),
                                )
                            attempt.claim()
                            args = [
                                sys.executable,
                                "-B",
                                "-m",
                                "few_chat2agent.orchestration.batch.batch",
                                "--v2-worker",
                                str(directory),
                                str(rank),
                                str(cap),
                                str(index),
                                str(batch_fd),
                                str(policy_fd),
                                str(slot_fd),
                                *(str(resource_fds[name]) for name in sorted(union)),
                            ]
                            child = subprocess.Popen(
                                args,
                                stdin=subprocess.DEVNULL,
                                start_new_session=True,
                                pass_fds=(
                                    batch_fd,
                                    policy_fd,
                                    slot_fd,
                                    *resource_fds.values(),
                                ),
                            )
                        active[rank] = child, lease, resources, index
                        started = True
                    except (OSError, ValueError) as error:
                        print(
                            f"UNKNOWN: could not launch attempt {attempt.attempt_id}: {error}",
                            file=sys.stderr,
                        )
                        failure = project_lock.UNKNOWN_EXIT
                    finally:
                        if not started:
                            lease.close()
                for rank in blocked:
                    heapq.heappush(ready, rank)
            if not active and (failure or stopped() or not graph.is_active()):
                return failure or (128 + stopped() if stopped() else refusal(rows))
            if active or ready:
                time.sleep(INTERVAL)
            else:
                raise RuntimeError("No schedulable tasks in validated graph")
    finally:
        # An infrastructure exception still leaves admitted workers responsible
        # for their descendants. Keep their reservations while draining.
        while active:
            forward_signal()
            for rank, (child, lease, _, _) in list(active.items()):
                if child.poll() is not None:
                    lease.close()
                    del active[rank]
            if active:
                time.sleep(INTERVAL)


def worker(
    directory, state, rank, cap, index, batch_fd, policy_fd, slot_fd, fds, cancelled
):
    union = union_resources(state["resources"])
    if (
        cap != state["recovery"]["host_cap"]
        or len(fds) != len(union)
        or not 0 <= index < cap
    ):
        raise ValueError("Invalid batch worker reservation")
    with project_lock.lock_directory() as lock_dir:
        project_lock.check_reservation(
            policy_fd, lock_dir, f"v2-cap-{cap}", writable=False
        )
        project_lock.check_reservation(slot_fd, lock_dir, f"v2-slot-{index}")
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        project_lock.check_reservation(batch_fd, fd, "supervisor")
    finally:
        os.close(fd)
    task = state["manifest"]["tasks"][rank]
    attempt = attempt_for(directory, state, rank)
    if attempt.status()[0] != "unknown" or os.path.lexists(attempt.receipt):
        raise ValueError("Worker requires an unfinished claimed attempt")
    try:
        attempt.publish_worker()
    except (OSError, ValueError) as error:
        print(f"Batch worker identity unavailable: {error}", file=sys.stderr)
    prompt = task["prompt"].encode("utf-8")
    if "-r" in attempt.attempt_id:
        history = attempt_history(directory, state, rank)
        verify_recovery_record(directory, state, rank, attempt, history[-2])
        prompt += RETRY_PROMPT
    prompt += FUNCTIONAL_PROMPT
    settings = replace(
        handoff_config.validate(state["settings"]),
        explicit=tuple(state["recovery"]["model_explicit"]),
    )
    inputs = run_codex.task_from_prompt(attempt.project, None, prompt, prompt, settings)
    stopped = (
        emergency_abort.Cancellation(cancelled, batch=directory, settings=settings)
        if (directory / "conversation.json").exists()
        else cancelled
    )
    result = run_codex.run_task(
        inputs,
        None,
        False,
        stopped,
        batch_host_fds=(policy_fd, slot_fd),
        repositories=project_lock.repository_selection(
            task["repositories_ro"], task["repositories_rw"]
        ),
        snapshot=state["resources"][task["id"]],
        resource_fds=dict(zip(sorted(union), fds)),
        reserved_modes=union,
        session_record=attempt.claim_path,
        batch=directory,
        settings=settings,
    )
    if result.model_settings is None:
        result = replace(result, model_settings=handoff_config.model_record(settings))
    attempt.finish(result)
    return result.exit_code
