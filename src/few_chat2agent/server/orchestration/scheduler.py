"""One service-owned dispatcher. Only committed intents can start supervisors."""

import hashlib
import json
import logging
import os
import re
import signal
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import fields
from pathlib import Path
from time import monotonic
from typing import NamedTuple

from few_chat2agent.server.coordination.admission import admission
from few_chat2agent.server.orchestration import history, intake, notices
from few_chat2agent.server.persistence.control_plane import (
    allocate_execution,
    record_event,
)
from few_chat2agent.shared import (
    pidfd,
    process_identity,
    resources,
    runtime_storage,
)
from few_chat2agent.shared import runtime as runtime_context
from few_chat2agent.shared.config.backends import NULL
from few_chat2agent.shared.contracts import intent
from few_chat2agent.shared.contracts.manifest import (
    normalize_manifest,
    resolved_backends,
    union_resources,
    validate_resources,
)
from few_chat2agent.shared.contracts.task_result import (
    FunctionalResult,
    RunResult,
)
from few_chat2agent.shared.execution_gate import gate
from few_chat2agent.shared.session_reservation import session_id
from few_chat2agent.worker.engines import handoff_config
from few_chat2agent.worker.engines.backends import Capability, get_backend
from few_chat2agent.worker.engines.recovery_policy import valid_recovery
from few_chat2agent.worker.engines.results import (
    confirmed_identity,
    valid_execution_result,
)

LOG = logging.getLogger(__name__)
ACTIVE = ("intent", "running", "unknown")
ACCEPTED = ("succeeded", "warning")


def incompatible(left, right):
    for path, first in left.items():
        for other, second in right.items():
            if "rw" in (first["mode"], second["mode"]) and resources.overlaps(
                Path(path), first["identity"], Path(other), second["identity"]
            ):
                return True
    return False


def aggregate(states):
    for status in (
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
    ):
        if status in states:
            return status
    raise ValueError("Invalid batch state")


def settle(db, batch):
    states = dict(
        db.execute("SELECT id,state FROM tasks WHERE submission_id=?", (batch,))
    )
    deps = list(
        db.execute(
            "SELECT task_id,prerequisite FROM dependencies WHERE batch_id=?", (batch,)
        )
    )
    changed = True
    while changed:
        changed = False
        for task, parent in deps:
            if states[task] == "pending" and states[parent] not in (
                *ACCEPTED,
                "pending",
                *ACTIVE,
            ):
                db.execute(
                    "UPDATE tasks SET state='blocked' WHERE submission_id=? AND id=?",
                    (batch, task),
                )
                record_event(db, batch, "blocked", task)
                states[task] = "blocked"
                changed = True
    status = aggregate(states.values())
    if status in history.TERMINAL:
        if db.execute(
            "SELECT 1 FROM barriers JOIN attempts ON attempt_id=id WHERE submission_id=?",
            (batch,),
        ).fetchone():
            raise ValueError("Unreleased execution barrier")
        db.execute("DELETE FROM claims WHERE submission_id=?", (batch,))
        if db.execute(
            "UPDATE submissions SET completed_at=? WHERE id=? AND completed_at IS NULL",
            (time.time(), batch),
        ).rowcount:
            record_event(db, batch, "completed", status)
    db.execute("UPDATE submissions SET state=? WHERE id=?", (status, batch))


def change(db, attempt, state):
    db.execute("UPDATE attempts SET state=? WHERE id=?", (state, attempt))
    db.execute(
        """UPDATE tasks SET state=? WHERE (submission_id,id) =
        (SELECT submission_id,task_id FROM attempts WHERE id=?)""",
        (state, attempt),
    )


def verified(pid, ticks, boot):
    if type(pid) is not int or pid <= 0 or type(ticks) is not int or ticks <= 0:
        return False
    try:
        return process_identity.worker_identity(pid) == dict(
            pid=pid, start_ticks=ticks, boot_id=boot
        )
    except (OSError, ValueError):
        return False


def interrupt(pid, ticks, boot):
    try:
        fd = pidfd.pidfd_open(pid)
    except ProcessLookupError:
        return
    try:
        if verified(pid, ticks, boot):
            pidfd.pidfd_signal(fd, signal.SIGUSR1)
    except ProcessLookupError:
        pass
    finally:
        os.close(fd)


def checked_result(payload, backend):
    result = payload["result"]
    if result.keys() != {field.name for field in fields(RunResult)}:
        raise ValueError("Incomplete technical receipt")
    value = RunResult(**result)
    if value.functional is not None or not valid_execution_result(value, backend):
        raise ValueError("Invalid technical receipt")
    return value


def check_parents(db, batch, states):
    for task, state in states.items():
        if state not in ACCEPTED:
            continue
        row = db.execute(
            """SELECT a.state, a.provisional, e.session_id, e.exit_code,
                    e.capture_failed,e.receipt,d.outcome,d.summary,t.backend,x.execution_id
            FROM attempts a JOIN tasks t ON t.submission_id=a.submission_id AND t.id=a.task_id
            JOIN executions x ON x.attempt_id=a.id
            JOIN evidence e USING(batch_id, execution_id)
            JOIN declarations d USING(batch_id, execution_id)
            WHERE a.submission_id=? AND a.task_id=? AND a.number=(SELECT max(number) FROM attempts WHERE submission_id=a.submission_id AND task_id=a.task_id)
            AND x.execution_id=(SELECT max(execution_id) FROM executions WHERE attempt_id=a.id)""",
            (batch, task),
        ).fetchone()
        if not row:
            raise ValueError("Missing accepted evidence")
        (
            status,
            provisional,
            session,
            code,
            failed,
            raw,
            outcome,
            summary,
            backend,
            execution_id,
        ) = row
        receipt = json.loads(raw)
        result = checked_result(receipt, backend)
        FunctionalResult(
            type="few-chat2agent.functional-result",
            version=2,
            outcome=outcome,
            summary=summary,
        )
        if (
            status != state
            or outcome.lower() != state
            or not confirmed_identity(backend, provisional, session)
            or receipt["batch_id"] != batch
            or type(receipt["execution_id"]) is not int
            or receipt["execution_id"] != execution_id
            or receipt["session"] != session
            or receipt["quiescent"] is not True
            or code != 0
            or failed != 0
            or result.kind != backend
            or result.exit_code != 0
            or result.capture_failed
        ):
            raise ValueError("Inconsistent accepted evidence")


class BatchSnapshot(NamedTuple):
    batch: str
    manifest: dict
    settings: dict
    groups: dict
    recovery: dict
    parallel: int


def check_batch(db, snapshot: BatchSnapshot, *, reserved=True):
    batch = snapshot.batch
    groups = snapshot.groups
    if not re.fullmatch("[0-9a-f]{32}", batch):
        raise ValueError("Invalid batch ID")
    frozen = handoff_config.validate(snapshot.settings)
    graph = normalize_manifest(snapshot.manifest, None, snapshot=True)
    backends = resolved_backends(frozen, graph)
    if (
        graph != snapshot.manifest
        or handoff_config.serialize_execution(frozen) != snapshot.settings
        or not valid_recovery(frozen, snapshot.recovery, backends)
        or snapshot.parallel
        != min(graph["max_parallel"], snapshot.recovery["host_cap"])
    ):
        raise ValueError("Incompatible frozen configuration")
    tasks = graph["tasks"]
    validate_resources(tasks, groups)
    expected = [
        (item["id"], item["project"], backends[item["id"]], rank)
        for rank, item in enumerate(tasks, 1)
    ]
    if (
        expected
        != db.execute(
            "SELECT id,project,backend,rank FROM tasks WHERE submission_id=? ORDER BY rank",
            (batch,),
        ).fetchall()
    ):
        raise ValueError("Invalid task binding")
    if (
        set(
            db.execute(
                "SELECT task_id,prerequisite FROM dependencies WHERE batch_id=?",
                (batch,),
            )
        )
        != {(item["id"], parent) for item in tasks for parent in item["depends_on"]}
        or groups.keys() != backends.keys()
    ):
        raise ValueError("Invalid graph")
    claims = {
        path: (mode, json.loads(identity))
        for path, mode, identity in db.execute(
            "SELECT scope,mode,identity FROM claims WHERE submission_id=?", (batch,)
        )
    }
    if claims != (
        {
            path: (row["mode"], row["identity"])
            for path, row in union_resources(groups).items()
        }
        if reserved
        else {}
    ):
        raise ValueError("Missing or incompatible reservations")
    return backends


def make_job(
    snapshot: BatchSnapshot,
    attempt: str,
    execution_id: int,
    task: dict,
    backend: str,
    data: Path,
    requested_session: str | None = None,
):
    job = dict(
        attempt=attempt,
        batch=snapshot.batch,
        execution_id=execution_id,
        task=task,
        backend=backend,
        settings=snapshot.settings,
        recovery=snapshot.recovery,
        resources=snapshot.groups[task["id"]],
        data=str(data),
    )
    if requested_session:
        job["requested_session"] = requested_session
    job["binding"] = hashlib.sha256(intent.encode(job)).hexdigest()
    return job


def protected(db, attempt, batch, boot, binding, data):
    """Reconstruct the committed job and require every original scope fence."""
    raw, settings, groups, recovery, parallel, key, requested = db.execute(
        """SELECT snapshot,settings,resources,recovery,max_parallel,task_id,requested_session
        FROM submissions JOIN batches USING(id)
        JOIN attempts a ON a.submission_id=submissions.id WHERE a.id=?""",
        (attempt,),
    ).fetchone()
    manifest, settings, groups, recovery = map(
        json.loads, (raw, settings, groups, recovery)
    )
    snapshot = BatchSnapshot(batch, manifest, settings, groups, recovery, parallel)
    backends = check_batch(db, snapshot)
    task = next(item for item in manifest["tasks"] if item["id"] == key)
    executions = db.execute(
        "SELECT execution_id,initial_receipt FROM executions WHERE attempt_id=? ORDER BY execution_id",
        (attempt,),
    ).fetchall()
    retry = db.execute(
        "SELECT retry_state FROM attempts WHERE id=?", (attempt,)
    ).fetchone()[0]
    if len(executions) != (2 if retry == "claimed" else 1):
        return False
    initial, raw_receipt = executions[0]
    if retry:
        receipt = json.loads(raw_receipt)
        if receipt["batch_id"] != batch or receipt["execution_id"] != initial:
            return False
    job = make_job(
        snapshot,
        attempt,
        initial,
        task,
        backends[key],
        data,
        requested,
    )
    scopes = resources.execution_resources(groups[key]["roots"])
    barriers = set(
        db.execute("SELECT scope,boot_id FROM barriers WHERE attempt_id=?", (attempt,))
    )
    return (
        job["binding"] == binding
        and bool(scopes)
        and barriers == {(path, boot) for path in scopes}
    )


class Scheduler:
    def __init__(self, store):
        self.load_settings = handoff_config.load
        self.next_purge = 0
        self.store = store
        self.root = store.path.parent / "execution"
        runtime_storage.create_directory(self.root)
        self.children = {}
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.run, name="batch-dispatch")

    def run(self):
        while not self.stop.is_set():
            try:
                with admission(self.root):
                    self.tick()
            except BlockingIOError:
                pass
            except Exception:
                LOG.error("Scheduler cycle failed. Retaining unresolved protections.")
            self.stop.wait(0.15)

    def purge_due(self):
        now = monotonic()
        if now < self.next_purge:
            return
        self.next_purge = now + 3600
        try:
            policy = self.load_settings().history
            self.next_purge = now + min(
                policy.purge_interval_minutes * 60, sys.float_info.max
            )
            history.purge(self.store, policy, time.time(), self.children)
        except Exception:
            LOG.exception("Batch history maintenance failed")

    def reconcile(self):
        with self.store.transaction() as db:
            rows = db.execute("""SELECT id,submission_id,pid,start_ticks,boot_id,state
                FROM attempts WHERE state IN ('intent','running')""").fetchall()
            for attempt, batch, pid, ticks, boot, state in rows:
                if (
                    state == "intent"
                    and attempt in self.children
                    and self.children[attempt].poll() is None
                ):
                    continue
                if state == "running" and verified(pid, ticks, boot):
                    continue
                change(db, attempt, "unknown")
                record_event(db, batch, "unknown", attempt)
                db.execute(
                    "UPDATE submissions SET state='unknown' WHERE id=?", (batch,)
                )
            cancelled = db.execute("""SELECT pid,start_ticks,boot_id FROM attempts a
                JOIN submissions s ON s.id=a.submission_id WHERE s.cancelled=1 AND a.state='running'""").fetchall()
            for attempt, child in list(self.children.items()):
                if child.poll() is not None:
                    del self.children[attempt]

        for worker in cancelled:
            interrupt(*worker)

    def tick(self):
        self.reconcile()
        self.purge_due()
        while not self.stop.is_set():
            job = self.select()
            if job is None:
                return
            try:
                self.launch(job)
            except Exception:
                LOG.error("Supervisor dispatch failed for %s", job["attempt"])
                return

    def select(self):
        with self.store.transaction() as db:
            if db.execute(
                "SELECT 1 FROM attempts WHERE state='unknown' LIMIT 1"
            ).fetchone():
                return None
            occupied = db.execute(
                "SELECT count(*) FROM attempts WHERE state IN ('intent','running','unknown')"
            ).fetchone()[0]
            batches = db.execute("""SELECT id,snapshot,settings,resources,recovery,max_parallel,requested_session
                FROM submissions JOIN batches USING(id)
                WHERE cancelled=0 AND completed_at IS NULL AND state IN ('pending','running')
                ORDER BY submissions.rowid""").fetchall()
            for batch, raw, settings, groups, recovery, parallel, requested in batches:
                manifest, settings, groups, recovery = map(
                    json.loads, (raw, settings, groups, recovery)
                )
                if occupied >= recovery["host_cap"]:
                    continue
                states = dict(
                    db.execute(
                        "SELECT id,state FROM tasks WHERE submission_id=?", (batch,)
                    )
                )
                active = [
                    resources.execution_resources(groups[key]["roots"])
                    for key, state in states.items()
                    if state in ACTIVE
                ]
                if len(active) >= parallel:
                    continue
                snapshot = BatchSnapshot(
                    batch, manifest, settings, groups, recovery, parallel
                )
                backends = check_batch(db, snapshot)
                check_parents(db, batch, states)
                for task in manifest["tasks"]:
                    key = task["id"]
                    if states[key] != "pending" or any(
                        states[parent] not in ACCEPTED for parent in task["depends_on"]
                    ):
                        continue
                    scopes = resources.execution_resources(groups[key]["roots"])
                    if any(incompatible(scopes, other) for other in active):
                        continue
                    previous = db.execute(
                        "SELECT id,number,state FROM attempts WHERE submission_id=? AND task_id=? ORDER BY number DESC LIMIT 1",
                        (batch, key),
                    ).fetchone()
                    number = previous[1] + 1 if previous else 1
                    attempt = uuid.uuid4().hex
                    if previous:
                        if previous[2] not in (
                            "failed",
                            "partial",
                            "blocked",
                            "skipped",
                        ):
                            raise ValueError("Invalid recovery target")
                        attempt += f"-r{number}"
                    boot = process_identity.boot_id().decode().strip()
                    db.execute(
                        """INSERT INTO attempts(id,submission_id,task_id,number,state,boot_id,log_path)
                        VALUES (?,?,?,?,'intent',?,?)""",
                        (
                            attempt,
                            batch,
                            key,
                            number,
                            boot,
                            str(self.root / batch / attempt / "log"),
                        ),
                    )
                    if previous:
                        db.execute(
                            "INSERT INTO recoveries VALUES (?,?,?)",
                            (attempt, previous[0], previous[2]),
                        )
                    execution_id = allocate_execution(db, batch, attempt)
                    job = make_job(
                        snapshot,
                        attempt,
                        execution_id,
                        task,
                        backends[key],
                        self.store.path.parent,
                        requested,
                    )
                    db.execute(
                        "UPDATE attempts SET binding=? WHERE id=?",
                        (job["binding"], attempt),
                    )
                    db.executemany(
                        "INSERT INTO barriers VALUES (?,?,?)",
                        [(attempt, path, boot) for path in scopes],
                    )
                    db.execute(
                        "UPDATE tasks SET state='running' WHERE submission_id=? AND id=?",
                        (batch, key),
                    )
                    db.execute(
                        "UPDATE submissions SET started_at=coalesce(started_at,?), state='running' WHERE id=?",
                        (time.time(), batch),
                    )
                    return job
        return None

    def worker_command(self):
        return [
            sys.executable,
            "-I",
            "-B",
            "-m",
            "few_chat2agent.worker.supervisor",
        ]

    def launch(self, job):
        batch = self.root / job["batch"]
        runtime_storage.create_directory(batch)
        directory = batch / job["attempt"]
        directory.mkdir(mode=0o700)
        with gate(batch), (directory / "log").open("xb") as log:
            with self.store.transaction() as db:
                history.remember(
                    db, job["batch"], job["attempt"], "log", os.fstat(log.fileno())
                )
            child = subprocess.Popen(
                self.worker_command(),
                env=runtime_context.worker_environment(self.store.path.parent),
                stdin=subprocess.PIPE,
                stdout=log,
                stderr=subprocess.STDOUT,
                cwd=directory,
                start_new_session=True,
            )
            self.children[job["attempt"]] = child
            assert child.stdin is not None
            with child.stdin as pipe:
                pipe.write(intent.encode(job))

    def cancel_all(self):
        with self.store.transaction() as db:
            cancelled = db.execute(
                """UPDATE attempts SET retry_state='cancelled' WHERE state='running'
                AND retry_state='waiting' RETURNING submission_id,id"""
            ).fetchall()
            for batch, attempt in cancelled:
                record_event(db, batch, "quota_cancelled", attempt)
            return len(cancelled)

    def abort(self, batch, request, direct=False):
        with self.store.snapshot() as db:
            if not db.execute(
                "SELECT 1 FROM submissions WHERE id=? AND conversation=? AND direct=?",
                (batch, request.conversation, direct),
            ).fetchone():
                raise intake.Conflict("Conversation or target mismatch")
        directory = self.root / batch
        runtime_storage.create_directory(directory)
        with gate(directory), self.store.transaction() as db:
            row = db.execute(
                "SELECT conversation,resources,state,completed_at,cancelled FROM submissions WHERE id=? AND direct=?",
                (batch, direct),
            ).fetchone()
            if row is None or row[0] != request.conversation:
                raise intake.Conflict("Conversation mismatch")
            groups = json.loads(row[1])
            projects = set()
            for task, project in db.execute(
                "SELECT id,project FROM tasks WHERE submission_id=?", (batch,)
            ):
                projects.add(project)
                if (
                    resources.checked_root(project) != Path(project)
                    or resources.root_identity(Path(project))
                    != groups[task]["roots"][project]["identity"]
                ):
                    raise intake.Conflict("Project identity changed")
            if projects != set(request.projects) or len(projects) != len(
                request.projects
            ):
                raise intake.Conflict("Expected exact primary project set")
            if row[3] is not None:
                if row[2] not in ACCEPTED:
                    db.execute(
                        "UPDATE submissions SET cancelled=1 WHERE id=?", (batch,)
                    )
                return row[2]
            if not row[4]:
                record_event(db, batch, "cancellation_requested")
            db.execute("UPDATE submissions SET cancelled=1 WHERE id=?", (batch,))
            db.execute(
                "UPDATE tasks SET state='aborted' WHERE submission_id=? AND state='pending'",
                (batch,),
            )
            workers = db.execute(
                "SELECT pid,start_ticks,boot_id FROM attempts WHERE submission_id=? AND state='running'",
                (batch,),
            ).fetchall()
            settle(db, batch)
        for worker in workers:
            interrupt(*worker)
        return "cancelled"

    def cancel_wait(self, attempt):
        with self.store.transaction() as db:
            row = db.execute(
                """UPDATE attempts SET retry_state='cancelled' WHERE id=? AND state='running'
                AND retry_state='waiting' RETURNING submission_id""",
                (attempt,),
            ).fetchone()
            if row is None:
                return "late"
            record_event(db, row[0], "quota_cancelled", attempt)
        return "cancelled"

    def report(self, attempt, event, payload):
        state = self.transition(attempt, event, payload)
        if event in ("start", "finish"):
            try:
                notices.managed(self.store, attempt, event.upper())
            except Exception:
                LOG.warning("Notification unavailable for %s", attempt)
        return state

    def transition(self, attempt, event, payload):
        with self.store.transaction() as db:
            row = db.execute(
                """SELECT a.submission_id,a.state,a.binding,a.pid,a.start_ticks,a.boot_id,
                s.cancelled,t.backend,a.provisional,a.retry_state,a.retry_deadline
                FROM attempts a JOIN submissions s ON s.id=a.submission_id
                JOIN tasks t ON t.submission_id=a.submission_id AND t.id=a.task_id WHERE a.id=?""",
                (attempt,),
            ).fetchone()
            if not row:
                raise intake.Conflict("Unknown attempt")
            (
                batch,
                state,
                binding,
                pid,
                ticks,
                boot,
                cancelled,
                backend,
                session,
                retry,
                deadline,
            ) = row
            execution_id = payload.pop("execution_id")
            if (
                payload.pop("batch_id") != batch
                or type(execution_id) is not int
                or db.execute(
                    "SELECT max(execution_id) FROM executions WHERE attempt_id=?",
                    (attempt,),
                ).fetchone()[0]
                != execution_id
            ):
                raise intake.Conflict("Unknown or stale execution")
            identity = payload.pop("identity")
            if (
                binding != payload.pop("binding")
                or not binding
                or identity["boot_id"] != boot
                or not verified(identity["pid"], identity["start_ticks"], boot)
            ):
                raise intake.Conflict("Worker identity mismatch")
            if event == "start" and state == "intent":
                if identity.keys() != {"pid", "start_ticks", "boot_id"} or payload:
                    raise intake.Conflict("Unexpected worker fields")
                child = self.children.get(attempt)
                if child is None or child.pid != identity["pid"]:
                    raise intake.Conflict("Unexpected supervisor")
                db.execute(
                    "UPDATE attempts SET state='running',pid=?,start_ticks=? WHERE id=?",
                    (identity["pid"], identity["start_ticks"], attempt),
                )
                record_event(db, batch, "started", str(execution_id))
                return "cancelled" if cancelled else "running"
            if state != "running" or identity != dict(
                pid=pid, start_ticks=ticks, boot_id=boot
            ):
                raise intake.Conflict("Inactive supervisor")
            if event == "finish":
                return self.finish(
                    db,
                    attempt,
                    batch,
                    execution_id,
                    backend,
                    session,
                    retry,
                    cancelled,
                    payload,
                    protected(
                        db, attempt, batch, boot, binding, self.store.path.parent
                    ),
                )

            if (
                event == "session"
                and not session
                and session_id(payload["session"])
                and Capability.SESSION in get_backend(backend).capabilities
            ):
                if db.execute(
                    "SELECT 1 FROM submissions WHERE id!=? AND requested_session=? AND completed_at IS NULL",
                    (batch, payload["session"]),
                ).fetchone():
                    raise intake.Conflict("Session already reserved")
                db.execute(
                    "INSERT INTO session_leases VALUES (?,?,?)",
                    (backend, payload["session"], attempt),
                )
                db.execute(
                    "UPDATE attempts SET provisional=? WHERE id=?",
                    (payload["session"], attempt),
                )
                return "running"
            if cancelled or retry == "cancelled":
                return "cancelled"
            if event == "artifacts" and not payload:
                suffix = "-retry" if retry == "claimed" else ""
                with runtime_storage.directory(self.root / batch / attempt) as fd:
                    names = ("prompt",) if backend == NULL else ("prompt", "metadata")
                    for stem in names:
                        name = stem + suffix
                        info = os.stat(name, dir_fd=fd, follow_symlinks=False)
                        history.remember(db, batch, attempt, name, info)
                return "running"
            if event == "gate":
                if payload:
                    raise intake.Conflict("Unexpected launch fields")
                if db.execute(
                    "SELECT 1 FROM attempts WHERE state='unknown' LIMIT 1"
                ).fetchone() or not protected(
                    db, attempt, batch, boot, binding, self.store.path.parent
                ):
                    raise intake.Conflict("Uncertain execution")
                return "running"
            if (
                event == "wait"
                and not retry
                and session
                and payload["session"] == session
            ):
                result = checked_result(payload, backend)
                if (
                    result.kind != backend
                    or result.process_exit is None
                    or result.process_exit <= 0
                    or result.capture_failed
                    or type(payload["deadline"]) not in (float, int)
                    or not time.time() < payload["deadline"] <= time.time() + 604860
                ):
                    raise intake.Conflict("Invalid quota evidence")
                db.execute(
                    "UPDATE attempts SET retry_state='waiting',retry_deadline=? WHERE id=?",
                    (payload["deadline"], attempt),
                )
                payload.update(batch_id=batch, execution_id=execution_id)
                db.execute(
                    "UPDATE executions SET initial_receipt=? WHERE batch_id=? AND execution_id=?",
                    (json.dumps(payload), batch, execution_id),
                )
                # The failed native turn cannot attest to the continuation.
                db.execute(
                    "DELETE FROM declarations WHERE batch_id=? AND execution_id=?",
                    (batch, execution_id),
                )
                record_event(db, batch, "quota_wait", str(execution_id))
                return "waiting"
            if (
                event == "claim"
                and not payload
                and retry == "waiting"
                and time.time() >= deadline
            ):
                db.execute(
                    "UPDATE attempts SET retry_state='claimed' WHERE id=?", (attempt,)
                )
                return allocate_execution(db, batch, attempt)
            raise intake.Conflict("Invalid execution transition")

    def finish(
        self,
        db,
        attempt,
        batch,
        execution_id,
        backend,
        session,
        retry,
        cancelled,
        payload,
        guarded,
    ):
        result = checked_result(payload, backend)
        confirmed = payload["session"]
        if payload.keys() != {"result", "session", "quiescent"}:
            raise ValueError("Unexpected receipt fields")
        payload.update(batch_id=batch, execution_id=execution_id)
        lease = db.execute(
            "SELECT backend,session_id FROM session_leases WHERE attempt_id=?",
            (attempt,),
        ).fetchone()
        if (
            not guarded
            or backend == NULL
            and (retry or not confirmed_identity(backend, session, confirmed))
            or lease != ((backend, session) if session else None)
            or confirmed is not None
            and (not session or session != confirmed or result.capture_failed)
            or payload["quiescent"] is not True
            or result.kind == "unknown"
            or retry in ("waiting", "cancelled")
            and result.kind != "cancelled"
        ):
            db.execute(
                "INSERT INTO evidence VALUES (?,?,?,?,?,?)",
                (
                    batch,
                    execution_id,
                    result.exit_code,
                    result.capture_failed,
                    None,
                    json.dumps(payload),
                ),
            )
            change(db, attempt, "unknown")
            record_event(db, batch, "unknown", attempt)
            settle(db, batch)
            return "unknown"
        declaration = db.execute(
            "SELECT outcome,summary FROM declarations WHERE batch_id=? AND execution_id=?",
            (batch, execution_id),
        ).fetchone()
        status = "failed"
        if cancelled or result.kind == "cancelled":
            status = "aborted"
        elif (
            result.kind == backend
            and result.exit_code == 0
            and confirmed_identity(backend, session, confirmed)
            and not result.capture_failed
            and declaration
        ):
            status = FunctionalResult(
                type="few-chat2agent.functional-result",
                version=2,
                outcome=declaration[0],
                summary=declaration[1],
            ).outcome.lower()
        db.execute(
            "INSERT INTO evidence VALUES (?,?,?,?,?,?)",
            (
                batch,
                execution_id,
                result.exit_code,
                result.capture_failed,
                confirmed,
                json.dumps(payload),
            ),
        )
        change(db, attempt, status)
        record_event(db, batch, "finished", f"{execution_id}:{status}")
        db.execute("DELETE FROM session_leases WHERE attempt_id=?", (attempt,))
        db.execute("DELETE FROM barriers WHERE attempt_id=?", (attempt,))
        settle(db, batch)
        return status
