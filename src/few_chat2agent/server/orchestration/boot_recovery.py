"""Reconcile only the last verified boot, under the service namespace lock."""

import json
import math
import re
import time
from pathlib import Path

from few_chat2agent.server.orchestration import intake, projection, scheduler
from few_chat2agent.server.persistence import control_plane, worker_identity
from few_chat2agent.shared.contracts.manifest import union_resources
from few_chat2agent.shared.session_reservation import session_id


def validate_batch(db, data, batch, boot):
    (
        raw,
        settings,
        groups,
        recovery,
        parallel,
        digest,
        conversation,
        direct,
        requested,
    ) = db.execute(
        """SELECT snapshot,settings,resources,recovery,max_parallel,request_digest,
        conversation,direct,requested_session FROM submissions JOIN batches USING(id)
        WHERE id=?""",
        (batch,),
    ).fetchone()
    manifest = json.loads(raw)
    snapshot = scheduler.BatchSnapshot(
        batch,
        manifest,
        json.loads(settings),
        json.loads(groups),
        json.loads(recovery),
        parallel,
    )
    if direct not in (0, 1) or digest != intake.submission_digest(
        manifest, conversation, bool(direct), requested
    ):
        raise ValueError("Invalid submission binding")
    scheduler.check_batch(db, snapshot)
    resources = union_resources(snapshot.groups)
    for scope, root, device, inode, barrier in db.execute(
        "SELECT scope,root,device,inode,barrier_boot FROM claims WHERE submission_id=?",
        (batch,),
    ):
        resource = resources[scope]
        expected = resource.get("project", scope)
        index = len(Path(scope).parts) - len(Path(expected).parts)
        if (
            root != expected
            or [device, inode] != resource["identity"][index]
            or barrier not in (None, boot)
        ):
            raise ValueError("Unverified claim")
    if (
        len(resources)
        != db.execute(
            "SELECT count(*) FROM claims WHERE submission_id=?", (batch,)
        ).fetchone()[0]
    ):
        raise ValueError("Ambiguous reservations")
    view = projection.report(db, batch)
    if view["status"] not in ("pending", "running", "unknown"):
        raise ValueError("Inconsistent unfinished batch")
    for (
        attempt,
        key,
        state,
        pid,
        ticks,
        binding,
        provisional,
        retry,
        deadline,
        backend,
        number,
        path,
    ) in db.execute(
        """SELECT a.id,a.task_id,a.state,pid,start_ticks,binding,provisional,retry_state,
        retry_deadline,t.backend,number,log_path FROM attempts a JOIN tasks t
        ON t.submission_id=a.submission_id AND t.id=a.task_id
        WHERE a.submission_id=? AND a.state IN ('intent','running','unknown')""",
        (batch,),
    ):
        if (
            path != str(data / "execution" / batch / attempt / "log")
            or not re.fullmatch(r"[0-9a-f]{32}(-r[0-9]+)?", attempt)
            or not scheduler.protected(db, attempt, batch, boot, binding, data)
            or db.execute(
                "SELECT max(number) FROM attempts WHERE submission_id=? AND task_id=?",
                (batch, key),
            ).fetchone()
            != (number,)
            or db.execute(
                "SELECT state FROM tasks WHERE submission_id=? AND id=?", (batch, key)
            ).fetchone()
            != ("running" if state == "intent" else state,)
        ):
            raise ValueError("Unverified execution protection")
        if pid is None and ticks is None:
            if state == "running" or provisional or retry:
                raise ValueError("Missing supervisor identity")
        elif state == "intent" or not all(
            type(value) is int and value > 0 for value in (pid, ticks)
        ):
            raise ValueError("Invalid supervisor identity")
        leases = db.execute(
            "SELECT backend,session_id FROM session_leases WHERE attempt_id=?",
            (attempt,),
        ).fetchall()
        if leases != ([(backend, provisional)] if provisional else []) or (
            provisional is not None and not session_id(provisional)
        ):
            raise ValueError("Unverified session lease")
        if (
            retry not in (None, "waiting", "cancelled", "claimed")
            or (
                retry
                and (
                    not provisional
                    or not isinstance(deadline, (int, float))
                    or not math.isfinite(deadline)
                )
            )
            or (not retry and deadline is not None)
        ):
            raise ValueError("Invalid quota protection")
        initial = db.execute(
            "SELECT initial_receipt FROM executions WHERE attempt_id=? ORDER BY execution_id",
            (attempt,),
        ).fetchall()
        if (initial[0][0] is not None) != bool(retry) or any(
            row[0] is not None for row in initial[1:]
        ):
            raise ValueError("Inconsistent quota receipts")
        if retry:
            receipt = json.loads(initial[0][0])
            result = scheduler.checked_result(receipt, backend)
            if (
                receipt.keys()
                != {"batch_id", "execution_id", "session", "deadline", "result"}
                or receipt["deadline"] != deadline
                or receipt["session"] != provisional
                or result.kind != backend
                or not result.process_exit
                or result.process_exit < 0
                or result.capture_failed
            ):
                raise ValueError("Invalid quota receipt")
        evidence = db.execute(
            """SELECT x.execution_id,e.receipt,e.exit_code,e.capture_failed,e.session_id
            FROM executions x JOIN evidence e USING(batch_id,execution_id) WHERE x.attempt_id=?""",
            (attempt,),
        ).fetchall()
        for execution, raw, code, failed, session in evidence:
            receipt = json.loads(raw)
            result = scheduler.checked_result(receipt, backend)
            if (
                state != "unknown"
                or receipt.keys()
                != {"batch_id", "execution_id", "session", "quiescent", "result"}
                or receipt["batch_id"] != batch
                or receipt["execution_id"] != execution
                or session is not None
                or result.exit_code != code
                or result.capture_failed != failed
            ):
                raise ValueError("Inconsistent interrupted evidence")


def close_batch(db, batch, now):
    for (attempt,) in db.execute(
        "SELECT id FROM attempts WHERE submission_id=? AND state IN ('intent','running','unknown')",
        (batch,),
    ):
        db.execute(
            "INSERT INTO boot_interruptions(attempt_id,reason) VALUES (?,'worker_reboot')",
            (attempt,),
        )
        db.execute("DELETE FROM session_leases WHERE attempt_id=?", (attempt,))
        db.execute("DELETE FROM barriers WHERE attempt_id=?", (attempt,))
        db.execute(
            """UPDATE attempts SET state='aborted',
            retry_state=CASE WHEN retry_state='waiting' THEN 'cancelled' ELSE retry_state END WHERE id=?""",
            (attempt,),
        )
        control_plane.record_event(db, batch, "boot_interrupted", attempt)
    db.execute(
        "UPDATE tasks SET state='aborted' WHERE submission_id=? AND state IN ('pending','running','unknown')",
        (batch,),
    )
    db.execute("DELETE FROM claims WHERE submission_id=?", (batch,))
    db.execute(
        "UPDATE submissions SET state='aborted',completed_at=?,cancelled=1 WHERE id=?",
        (now, batch),
    )
    control_plane.record_event(db, batch, "completed", "aborted:worker_reboot")
    projection.report(db, batch)


def plan(db, data, identity, current):
    """Validate all interrupted work before changing any row."""
    if not worker_identity.valid_boot(current) or not re.fullmatch(
        r"[a-f0-9]{64}", identity
    ):
        raise ValueError("Invalid local worker identity")

    previous = worker_identity.previous_boot(db, identity)
    if previous is None:
        if (
            not control_plane.quiescent(db)
            or db.execute(
                "SELECT 1 FROM batch_boot UNION ALL SELECT 1 FROM boot_interruptions"
            ).fetchone()
        ):
            raise ValueError("Unassociated work or missing worker identity")
    else:
        control_plane.verify_boot_ownership(db, previous)
        if current == previous:
            return None
        batches = db.execute(
            "SELECT id FROM submissions WHERE completed_at IS NULL"
        ).fetchall()
        for (batch,) in batches:
            validate_batch(db, data, batch, previous)
        for manual, pid, ticks, session, started, code, outcome in db.execute(
            "SELECT manual,pid,start_ticks,session_id,started,exit_code,outcome FROM notices WHERE finished IS NULL"
        ):
            if (
                manual not in (0, 1)
                or not math.isfinite(started)
                or code is not None
                or outcome is not None
                or (pid is None) != (ticks is None)
                or pid is not None
                and (
                    manual
                    or not all(
                        type(value) is int and value > 0 for value in (pid, ticks)
                    )
                )
                or session is not None
                and (not pid or not session_id(session))
            ):
                raise ValueError("Inconsistent notice identity")
        return batches
    return []


def reconcile(db, data, identity, current):
    if not db.in_transaction:
        raise ValueError("Boot reconciliation requires a transaction")
    batches = plan(db, data, identity, current)
    if batches is None:
        return
    now = time.time()
    for (batch,) in batches:
        close_batch(db, batch, now)
    db.execute(
        "INSERT INTO boot_interruptions(notice_id,reason) SELECT id,'worker_reboot' FROM notices WHERE finished IS NULL"
    )
    db.execute(
        "UPDATE notices SET finished=?,outcome='aborted' WHERE finished IS NULL", (now,)
    )
    if not control_plane.quiescent(db):
        raise ValueError("Unresolved protection after boot reconciliation")
    db.execute(
        """INSERT INTO local_worker VALUES (1,?,?,?) ON CONFLICT(singleton) DO UPDATE
        SET boot=excluded.boot,binding=excluded.binding""",
        (identity, current, worker_identity.binding(identity, current)),
    )
