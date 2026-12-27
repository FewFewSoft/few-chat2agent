"""Dependency-based execution for cooperating direct runners on one Linux host."""

import json
import os
import re
import stat
import sys
import uuid
from contextlib import contextmanager
from pathlib import Path

from few_chat2agent.config import handoff_config
from few_chat2agent.coordination import emergency_abort, project_lock, task_registry
from few_chat2agent.integrations.codex.codex_adapter import require_scope_settings
from few_chat2agent.notifications.terminal import ring_completion
from few_chat2agent.orchestration.batch import batch_scheduler
from few_chat2agent.orchestration.batch.manifest import (
    BATCH_FORMAT_VERSION,
    MAX_STATE,
    parse_manifest,
    union_resources,
    validate_state,
)
from few_chat2agent.orchestration.tasks import run_codex
from few_chat2agent.persistence import batch_execution
from few_chat2agent.persistence.json_records import (
    read_json,
    read_text,
    sync_directory,
    write_state,
)
from few_chat2agent.system import runtime_context

ID_PATTERN = r"[a-f0-9]{32}"


def state_root():
    return runtime_context.coordination_path("batches")


def private_directory(path):
    info = path.lstat()
    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.getuid()
        or stat.S_IMODE(info.st_mode) != 0o700
    ):
        raise ValueError("Unsafe batch state directory")


def batch_directory(batch_id):
    if not re.fullmatch(ID_PATTERN, batch_id):
        raise ValueError("Invalid batch ID")
    private_directory(state_root())
    directory = state_root() / batch_id
    private_directory(directory)
    return directory


def check_project(project):
    root = state_root().parent
    if project == root or project in root.parents or root in project.parents:
        raise ValueError("Project overlaps the private runtime data directory")


def recovery_snapshot(settings, cap):
    return dict(
        type="few-chat2agent.batch-recovery-settings",
        version=1,
        host_cap=cap,
        capture_metadata=settings.notifications.capture_metadata,
        model_explicit=list(settings.explicit),
    )


def create_batch(manifest, resources, settings=None, cap=None):
    if settings is None:
        settings = handoff_config.load()
    if cap is None:
        cap = settings.orchestration.host_max_parallel
    if cap != settings.orchestration.host_max_parallel:
        raise ValueError("Host capacity differs from frozen configuration")
    batch_id = uuid.uuid4().hex
    runtime_context.coordination_path("batches", write=True)
    private_directory(state_root())
    sync_directory(state_root().parent)
    directory = state_root() / batch_id
    directory.mkdir(mode=0o700)
    state = dict(
        type="few-chat2agent.batch-state",
        version=BATCH_FORMAT_VERSION,
        batch_id=batch_id,
        manifest=manifest,
        resources=resources,
        settings=handoff_config.serialize(settings),
        recovery=recovery_snapshot(settings, cap),
    )
    write_state(directory / "state.json", state)
    scope = emergency_abort.conversation()
    if scope:
        write_state(
            directory / "conversation.json",
            {"type": "few-chat2agent.batch-conversation", "version": 1, "scope": scope},
        )
    sync_directory(state_root())
    return directory, state


def batch_conversation(directory):
    try:
        scope = read_json(
            read_text(directory / "conversation.json", limit=256, private=True)
        )
    except FileNotFoundError:
        return None
    if (
        not isinstance(scope, dict)
        or scope.keys() != {"type", "version", "scope"}
        or scope["type"] != "few-chat2agent.batch-conversation"
        or type(scope["version"]) is not int
        or scope["version"] != 1
        or not isinstance(scope["scope"], str)
        or not re.fullmatch(ID_PATTERN, scope["scope"])
    ):
        raise ValueError("Invalid batch conversation")
    return scope["scope"]


def load_batch(directory):
    raw = read_text(directory / "state.json", limit=MAX_STATE, private=True)
    state = validate_state(directory, read_json(raw))
    batch_conversation(directory)
    return state


@contextmanager
def batch_supervisor(directory):
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        with project_lock.exclusive(
            fd, "supervisor", resource=f"batch supervisor {directory.name}"
        ) as batch_fd:
            yield batch_fd
    finally:
        os.close(fd)


def covered_resources(snapshots, union):
    for snapshot in snapshots.values():
        for path, info in project_lock.execution_resources(snapshot["roots"]).items():
            if union.get(path) != info:
                yield path, info


def check_recovery_scope(directory, state, args, cap):
    if not batch_conversation(directory):
        raise ValueError("Recovery requires the original conversation ID")
    authorized = {str(project_lock.canonical_project(path)) for path in args.project}
    expected = {
        path for snapshot in state["resources"].values() for path in snapshot["roots"]
    }
    if authorized != expected:
        raise ValueError(
            "Recovery requires all original authorized canonical project and repository roots"
        )
    settings = handoff_config.load()
    if state.get("settings") != handoff_config.serialize(settings) or state.get(
        "recovery"
    ) != recovery_snapshot(settings, cap):
        raise ValueError("Frozen batch configuration is missing or has changed")


def recovery_attempts(directory, state, args):
    with task_registry.locked_registry(write=False) as (_, registry):
        if any(
            task.get("batch_id") == directory.name
            and (
                "finished" not in task or task.get("uncertain") or task.get("cancelled")
            )
            for task in registry.values()
        ):
            raise ValueError(
                "Previous batch registry execution is unresolved or cancelled"
            )
    rows = batch_scheduler.rows_for(directory, state, verify_dependencies=True)
    partial = set(args.accept_partial)
    blocked = set(args.resolved_blocked)
    if partial - {
        row["id"] for row in rows if row["status"] == "partial"
    } or blocked - {
        row["id"] for row in rows if row["status"] == "blocked" and "result" in row
    }:
        raise ValueError(
            "Confirmation must identify a currently partial or functionally blocked task"
        )
    retries = {}
    for rank, row in enumerate(rows):
        history = batch_scheduler.attempt_history(directory, state, rank)
        for index, attempt in enumerate(history):
            if index:
                batch_scheduler.verify_recovery_record(
                    directory, state, rank, attempt, history[index - 1]
                )
            status, result = attempt.status()
            if (
                status == "not_started"
                and len(history) == 1
                and "attempt_id" not in row
            ):
                continue
            previous = batch_scheduler.task_row(directory, state, rank, attempt=attempt)
            receipt = attempt.read_record(attempt.receipt)
            worker = attempt.worker_record()
            if any(
                os.path.lexists(path) and not attempt.session(provisional=provisional)
                for path, provisional in (
                    (attempt.session_path, False),
                    (attempt.provisional_path, True),
                )
            ):
                raise ValueError(
                    f"Invalid historical session evidence: {attempt.attempt_id}"
                )
            if (
                status != "finished"
                or previous["status"] in ("unknown", "aborted", "running")
                or receipt["version"] != 1
                or not worker
                or attempt.worker_is_live()
                or result.model_settings is None
                or any(
                    entry["configured"] != state["settings"]["agents"]["codex"].get(key)
                    or entry["configured"] is not None
                    and entry["observed"] not in (None, entry["configured"])
                    for key, entry in result.model_settings.items()
                )
                or (
                    index < len(history) - 1
                    and previous["status"] not in ("failed", "partial", "blocked")
                )
            ):
                raise ValueError(
                    f"Unverifiable or incompatible previous attempt: {attempt.attempt_id}"
                )
        if row["status"] == "unknown":
            raise ValueError(f"Unverifiable outcome or dependency: {row['id']}")
        if row["status"] == "failed" or row["id"] in partial | blocked:
            retries[rank] = batch_scheduler.next_attempt(directory, state, rank)
    pending = any(row["status"] == "pending" for row in rows)
    failed = any(
        row["status"] in ("failed", "partial", "blocked") and "attempt_id" in row
        for row in rows
    )
    if not retries and not (pending and failed):
        raise ValueError(
            "No confirmed failure or explicitly accepted partial/blocked task to retry"
        )
    for rank, row in enumerate(rows):
        action = (
            "retry"
            if rank in retries
            else "preserve"
            if "attempt_id" in row
            else "pending (dependency checks apply)"
        )
        print(f"Recovery task {row['id']}: {action} ({row['status']})", file=sys.stderr)
    return retries


def check_registry_state():
    # Missing notification state is allowed; incompatible coordination is not.
    try:
        with task_registry.locked_registry(write=False):
            pass
    except FileNotFoundError:
        pass


def schedule_with_completion_bell(directory, state, *args, **kwargs):
    started = batch_execution.begin(directory)
    code = batch_scheduler.schedule(directory, state, *args, **kwargs)
    try:
        batch_execution.finish(directory, started)
    except (OSError, ValueError) as error:
        print(f"Batch completion timestamp unavailable: {error}", file=sys.stderr)
    if state["settings"]["notifications"]["bell"] == "final":
        ring_completion()
    return code


def execute_batch(directory, manifest, cancelled, recovery=None):
    settings = handoff_config.load()
    if directory is None:
        require_scope_settings(
            settings,
            any(task.get("write_scopes", ["/"]) != ["/"] for task in manifest["tasks"]),
        )
    scope = emergency_abort.conversation()
    if scope:
        run_codex.abort_graces(settings)
        # New batches need the admission lock before becoming visible. A resume
        # first acquires its supervisor lock, including while a worker is admitted.
        if directory is None:
            with task_registry.locked_registry(write=True):
                pass
    if not scope and directory is None:
        check_registry_state()
    cap = settings.orchestration.host_max_parallel
    if directory is None:
        resources = batch_scheduler.snapshot_resources(manifest, check_project)
        initial = dict(
            type="few-chat2agent.batch-state",
            version=BATCH_FORMAT_VERSION,
            settings=handoff_config.serialize(settings),
            batch_id="0" * 32,
            manifest=manifest,
            resources=resources,
            recovery=recovery_snapshot(settings, cap),
        )
        if len((json.dumps(initial) + "\n").encode("utf-8")) > MAX_STATE:
            raise ValueError("Batch snapshot exceeds size limit")
        union = union_resources(resources)
        with (
            project_lock.lock_directory() as lock_dir,
            project_lock.host_policy(lock_dir, cap) as policy,
        ):
            with project_lock.reserve_resources(
                union, covered=covered_resources(resources, union)
            ) as reservations:
                if cancelled():
                    return 128 + cancelled()
                directory, state = create_batch(manifest, resources, settings, cap)
                with batch_supervisor(directory) as batch_fd:
                    print(f"BATCH_ID={directory.name}", flush=True)
                    return schedule_with_completion_bell(
                        directory,
                        state,
                        batch_fd,
                        reservations,
                        union,
                        cap,
                        policy,
                        lock_dir,
                        cancelled,
                    )
    scope = batch_conversation(directory)
    if scope != emergency_abort.conversation():
        raise ValueError("Batch belongs to a different conversation")
    if emergency_abort.batch_abort_requested(directory):
        return 130
    with batch_supervisor(directory) as batch_fd:
        check_registry_state()
        sync_directory(directory)
        state = load_batch(directory)
        rows = batch_scheduler.rows_for(directory, state, verify_dependencies=True)
        if emergency_abort.batch_abort_requested(directory):
            return 130
        failure = batch_scheduler.refusal(
            [
                row
                for row in rows
                if batch_scheduler.admission_stopped(row)
                or recovery is not None
                and row["status"] in ("unknown", "aborted")
            ]
        )
        if failure:
            return failure
        if recovery is None and not any(row["status"] == "pending" for row in rows):
            return 128 + cancelled() if cancelled() else batch_scheduler.refusal(rows)
        if recovery is not None:
            check_recovery_scope(directory, state, recovery, cap)
        elif state["settings"] != handoff_config.serialize(settings) or state[
            "recovery"
        ] != recovery_snapshot(settings, cap):
            raise ValueError("Frozen batch configuration has changed")
        manifest = state["manifest"]
        resources = batch_scheduler.snapshot_resources(manifest, check_project)
        if not all(
            project_lock.verify_snapshot(state["resources"][name], snapshot)
            for name, snapshot in resources.items()
        ):
            raise ValueError("Repository resources changed since the batch snapshot")
        union = union_resources(state["resources"])
        with (
            project_lock.lock_directory() as lock_dir,
            project_lock.host_policy(lock_dir, cap) as policy,
        ):
            with project_lock.reserve_resources(
                union, covered=covered_resources(state["resources"], union)
            ) as reservations:
                if recovery is not None:
                    # Resource admission may have waited; recheck the configuration
                    # and authorization with the reservation held.
                    check_recovery_scope(directory, state, recovery, cap)
                    retries = recovery_attempts(directory, state, recovery)
                    return schedule_with_completion_bell(
                        directory,
                        state,
                        batch_fd,
                        reservations,
                        union,
                        cap,
                        policy,
                        lock_dir,
                        cancelled,
                        retries=retries,
                    )
                return schedule_with_completion_bell(
                    directory,
                    state,
                    batch_fd,
                    reservations,
                    union,
                    cap,
                    policy,
                    lock_dir,
                    cancelled,
                )


def run_manifest(path):
    raw = read_text(path, limit=MAX_STATE)
    manifest = parse_manifest(raw, path.absolute().parent)
    with run_codex.handled_signals() as cancelled:
        return execute_batch(None, manifest, cancelled)


def status(batch_id):
    directory = batch_directory(batch_id)
    return batch_scheduler.show_status(directory, load_batch(directory))


def resume_batch(batch_id, recovery=None):
    directory = batch_directory(batch_id)
    load_batch(directory)
    with run_codex.handled_signals() as cancelled:
        return execute_batch(directory, None, cancelled, recovery)


def worker_main(argv):
    try:
        directory = batch_directory(Path(argv[0]).name)
        if str(directory) != argv[0]:
            raise ValueError("Invalid worker batch directory")
        rank, cap, index, batch_fd, policy_fd, slot_fd, *fds = map(int, argv[1:])
        with run_codex.handled_signals() as cancelled:
            state = load_batch(directory)
            if not 0 <= rank < len(state["manifest"]["tasks"]):
                raise ValueError("Invalid worker task rank")
            return batch_scheduler.worker(
                directory,
                state,
                rank,
                cap,
                index,
                batch_fd,
                policy_fd,
                slot_fd,
                fds,
                cancelled,
            )
    except (OSError, ValueError, RuntimeError, IndexError, KeyError) as error:
        print(f"Batch worker: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    if sys.argv[1:2] == ["--v2-worker"]:
        sys.exit(worker_main(sys.argv[2:]))
    print("Private batch worker invocation required", file=sys.stderr)
    sys.exit(2)
