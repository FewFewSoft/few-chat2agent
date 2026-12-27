"""Hold worker-wide cooperative admission gates during bootstrap removal."""

import os
import re
import stat
from contextlib import ExitStack, contextmanager

from few_chat2agent.coordination import emergency_abort, project_lock, task_registry
from few_chat2agent.orchestration.batch import batch, batch_scheduler
from few_chat2agent.persistence import batch_execution


@contextmanager
def quiescence():
    # Hold the same gates used by resource admission and manual registration.
    # Never prune stale evidence or signal a task to obtain these locks.
    try:
        with ExitStack() as held:
            directory = held.enter_context(project_lock.lock_directory())
            existing = project_lock.names_in(directory)
            if existing and "resource-admission" not in existing:
                raise ValueError("Missing resource admission lock")
            held.enter_context(project_lock.resource_admission(directory))
            names = set(project_lock.names_in(directory))
            roots = dict(project_lock.registered_roots(directory, names))
            project_lock.check_unmapped_protection(roots, names)
            for project in roots:
                key = project_lock.key(project)
                if not {key + ".lock", key + ".active"} & names:
                    raise ValueError("Resource root without a corresponding lease")
            for name in sorted(names):
                if name == "resource-admission" or name.endswith(".root"):
                    continue
                if re.fullmatch(
                    r"v2-(?:cap-[1-9][0-9]*|slot-(?:0|[1-9][0-9]*))|[0-9a-f]{64}\.(?:lock|active)",
                    name,
                ):
                    held.enter_context(project_lock.exclusive(directory, name))
                else:
                    raise ValueError(f"Unresolved coordination protection: {name}")
            root = batch.state_root()
            if os.path.lexists(root):
                batch.private_directory(root)
                for path in sorted(root.iterdir()):
                    batch.batch_directory(path.name)
                    if not os.path.lexists(path / "supervisor"):
                        raise ValueError("Missing batch supervisor lock")
                    held.enter_context(batch.batch_supervisor(path))
                    emergency_abort.batch_abort_requested(path)
                    snapshot = batch.load_batch(path)
                    allowed = {
                        "state.json",
                        "supervisor",
                        "conversation.json",
                        "aborted.json",
                        batch_execution.FILENAME,
                    }
                    batch_execution.read_execution(path)
                    for rank in range(len(snapshot["manifest"]["tasks"])):
                        for attempt in batch_scheduler.attempt_history(
                            path, snapshot, rank
                        ):
                            allowed.update(
                                record.name
                                for record in (
                                    attempt.receipt,
                                    attempt.claim_path,
                                    attempt.worker_path,
                                    attempt.session_path,
                                    attempt.provisional_path,
                                    batch_scheduler.recovery_path(attempt),
                                )
                            )
                    if {entry.name for entry in path.iterdir()} - allowed:
                        raise ValueError("Unknown batch coordination evidence")
                    rows = batch_scheduler.rows_for(
                        path, snapshot, verify_dependencies=True
                    )
                    if any(
                        attempt["status"] in ("running", "unknown")
                        for row in rows
                        for attempt in (row, *row.get("attempt_history", ()))
                    ):
                        raise ValueError(
                            "Batch activity or protection remains unresolved"
                        )
            # Do not recreate a missing registry lock over existing evidence.
            root = task_registry.registry_root()
            if os.path.lexists(root / "tasks.json") and not os.path.lexists(
                root / "lock"
            ):
                raise ValueError("Missing task registry lock")
            registry, state = held.enter_context(
                task_registry.locked_registry(write=True, nonblocking=True)
            )
            registry_names = set(project_lock.names_in(registry))
            if registry_names - {"lock", "tasks.json", "delivery"}:
                raise ValueError("Unknown task registry protection")
            for name in registry_names:
                info = os.stat(name, dir_fd=registry, follow_symlinks=False)
                if (
                    not stat.S_ISREG(info.st_mode)
                    or info.st_uid != os.getuid()
                    or info.st_nlink != 1
                    or info.st_mode & 0o077
                ):
                    raise ValueError("Unsafe task registry protection")
            if any(
                "finished" not in task
                or task.get("uncertain")
                or task.get("quota_wait")
                for task in state.values()
            ):
                raise ValueError("Worker has active or unresolved task records")
            yield
    except (project_lock.ProjectBusy, project_lock.ProjectUnknown) as error:
        raise ValueError(f"Cannot establish worker quiescence: {error}") from error
