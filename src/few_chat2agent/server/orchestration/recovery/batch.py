"""Explicit recovery of confirmed failures under the original resource policy."""

import json
from dataclasses import replace

from few_chat2agent.server.orchestration import intake, projection, scheduler
from few_chat2agent.server.persistence.control_plane import (
    associate_batch,
    record_event,
)
from few_chat2agent.shared import resources
from few_chat2agent.shared.contracts.manifest import (
    union_resources,
)
from few_chat2agent.worker.engines import handoff_config
from few_chat2agent.worker.engines.backends import Capability, get_backend
from few_chat2agent.worker.engines.recovery_policy import recovery_snapshot


def resume(store, batch, request, load_settings):
    with store.transaction() as db:
        row = db.execute(
            """SELECT snapshot,settings,resources,recovery,max_parallel,
        conversation,cancelled,completed_at,direct,request_digest,requested_session
        FROM submissions JOIN batches USING(id) WHERE id=?""",
            (batch,),
        ).fetchone()
        if not row or row[8] or not row[5] or row[5] != request.conversation:
            raise intake.Conflict("Expected original batch and conversation")
        if (
            row[6]
            or db.execute("SELECT 1 FROM attempts WHERE state='unknown'").fetchone()
        ):
            raise intake.Uncertain("Cancelled batch or uncertain execution")
        if not row[7]:
            raise intake.Busy("Batch already admitted")
        if not request.retry_failed:
            raise intake.Conflict(
                "No pending tasks. Use --retry-failed for confirmed failures."
            )
        manifest, settings, groups, recovery = map(json.loads, row[:4])
        if (
            row[9] != intake.submission_digest(manifest, row[5], False, row[10])
            or row[10]
        ):
            raise intake.Uncertain("Invalid submission binding")
        if db.execute(
            """SELECT 1 FROM attempts a WHERE submission_id=? AND
        (state IN ('intent','running','unknown') OR EXISTS(SELECT 1 FROM barriers WHERE attempt_id=a.id)
        OR EXISTS(SELECT 1 FROM session_leases WHERE attempt_id=a.id))""",
            (batch,),
        ).fetchone():
            raise intake.Uncertain("Unresolved worker protection")
        current = load_settings()
        # Retention is service policy and does not change the frozen job.
        current_settings = handoff_config.serialize_execution(current)
        current_settings["history"] = settings["history"]
        snapshot = scheduler.BatchSnapshot(
            batch, manifest, settings, groups, recovery, row[4]
        )
        backends = scheduler.check_batch(db, snapshot, reserved=False)
        if (
            current_settings != settings
            or recovery_snapshot(
                current, current.orchestration.host_max_parallel, backends
            )
            != recovery
        ):
            raise intake.Conflict("Recovery settings changed")
        for (raw,) in db.execute(
            "SELECT recovery FROM submissions WHERE completed_at IS NULL"
        ):
            if json.loads(raw)["host_cap"] != recovery["host_cap"]:
                raise intake.Busy("Active host capacity differs")
        roots = set()
        for task in manifest["tasks"]:
            group = groups[task["id"]]
            roots.update(group["roots"])
            repos = resources.repository_selection(
                task["repositories_ro"], task["repositories_rw"]
            )
            actual = resources.task_snapshot(
                task["project"], repos, write_scopes=task.get("write_scopes")
            )
            if not resources.verify_snapshot(group, actual):
                raise intake.Conflict("Original resources changed")
        if roots != set(request.projects) or len(roots) != len(request.projects):
            raise intake.Conflict(
                "Specify every original project and repository exactly once"
            )
        try:
            view = projection.report(db, batch)
            verify_history(db, store, snapshot, backends)
        except (ValueError, TypeError, KeyError, IndexError) as error:
            raise intake.Uncertain("Inconsistent historical evidence") from error
        rows = view["tasks"]
        states = {item["id"]: item["status"] for item in rows}
        if any(
            item["status"] not in projection.TERMINAL
            or item["status"] == "aborted"
            or (
                "attempt_id" in item
                and any(
                    states[key] not in scheduler.ACCEPTED for key in item["depends_on"]
                )
            )
            for item in rows
        ):
            raise intake.Uncertain("Invalid dependency or cancellation history")
        for status, confirmed in (
            ("partial", request.accept_partial),
            ("blocked", request.resolved_blocked),
        ):
            expected = {
                item["id"]
                for item in rows
                if item["status"] == status and "attempt_id" in item
            }
            if set(confirmed) != expected or len(confirmed) != len(expected):
                raise intake.Conflict(f"Confirm exactly the functional {status} tasks")
        pending = [
            key for key, value in states.items() if value not in scheduler.ACCEPTED
        ]
        if not pending:
            raise intake.Conflict("No confirmed failures to retry")
        intake.reserve(db, batch, union_resources(groups))
        db.executemany(
            "UPDATE tasks SET state='pending' WHERE submission_id=? AND id=?",
            [(batch, key) for key in pending],
        )
        db.execute(
            "UPDATE submissions SET completed_at=NULL,reviewed_at=NULL,state='pending' WHERE id=?",
            (batch,),
        )
        associate_batch(db, batch)
        record_event(db, batch, "reopened")
        return dict(
            type="few-chat2agent.recovery",
            version=1,
            batch_id=batch,
            pending=pending,
            preserved=[key for key in states if key not in pending],
        )


def verify_history(db, store, snapshot: scheduler.BatchSnapshot, backends):
    batch = snapshot.batch
    for task in snapshot.manifest["tasks"]:
        key = task["id"]
        backend = get_backend(backends[key])
        frozen = replace(
            handoff_config.validate(snapshot.settings),
            backend=backends[key],
            explicit=tuple(snapshot.recovery["model_explicit"]),
        )
        previous = None
        for number, (
            attempt,
            n,
            state,
            binding,
            provisional,
            retry,
            pid,
            ticks,
            boot,
        ) in enumerate(
            db.execute(
                """SELECT id,number,state,binding,provisional,retry_state,pid,start_ticks,boot_id FROM attempts
            WHERE submission_id=? AND task_id=? ORDER BY number""",
                (batch, key),
            ),
            1,
        ):
            attestation = db.execute(
                "SELECT previous_id,outcome FROM recoveries WHERE attempt_id=?",
                (attempt,),
            ).fetchone()
            if (
                number != n
                or attestation != previous
                or previous
                and previous[1] not in ("failed", "blocked", "partial", "skipped")
            ):
                raise ValueError("Broken recovery chain")
            if scheduler.verified(pid, ticks, boot):
                raise ValueError("Worker still live")
            previous = (attempt, state)
            executions = db.execute(
                "SELECT execution_id,initial_receipt FROM executions WHERE attempt_id=? ORDER BY execution_id",
                (attempt,),
            ).fetchall()
            if len(executions) != (2 if retry == "claimed" else 1) or retry not in (
                None,
                "claimed",
            ):
                raise ValueError("Invalid execution history")
            first, initial = executions[0]
            job = scheduler.make_job(
                snapshot,
                attempt,
                first,
                task,
                backends[key],
                store.path.parent,
            )
            if job["binding"] != binding:
                raise ValueError("Invalid intent")
            (raw,) = db.execute(
                "SELECT receipt FROM evidence WHERE batch_id=? AND execution_id=?",
                (batch, executions[-1][0]),
            ).fetchone()
            result = scheduler.checked_result(json.loads(raw), backends[key])
            if Capability.MODEL_CATALOG in backend.capabilities:
                if (
                    backend.model_catalog.compatible_models(
                        result.model_settings, frozen
                    )
                    is not True
                ):
                    raise ValueError("Incompatible model evidence")
            elif result.model_settings is not None:
                raise ValueError("Unexpected model evidence")
            if retry:
                receipt = json.loads(initial)
                result = scheduler.checked_result(receipt, backends[key])
                if (
                    receipt["batch_id"] != batch
                    or receipt["execution_id"] != first
                    or receipt["session"] != provisional
                    or result.kind != backends[key]
                    or not result.process_exit
                    or result.process_exit < 0
                    or result.capture_failed
                ):
                    raise ValueError("Invalid quota receipt")
