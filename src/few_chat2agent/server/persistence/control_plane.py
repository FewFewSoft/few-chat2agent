"""Synchronous service storage. Run each complete operation off the event loop."""

import json
import sqlite3
import time
from collections.abc import Generator
from contextlib import closing, contextmanager
from pathlib import Path

from few_chat2agent.server.persistence import worker_identity
from few_chat2agent.server.persistence.migrations import (
    UnsupportedSchema,
    initialize,
    verify_current,
)
from few_chat2agent.shared.config.common import batch_backend
from few_chat2agent.shared.contracts.manifest import (
    normalize_manifest,
    resolved_backends,
)
from few_chat2agent.shared.contracts.task_result import FunctionalResult
from few_chat2agent.worker.engines import handoff_config

__all__ = ["UnsupportedSchema"]

BUSY_SECONDS = 15


def quiescent(db):
    """Check durable work and fences in a single consistent snapshot."""
    return (
        db.execute("""
        SELECT 1 FROM submissions WHERE completed_at IS NULL OR state NOT IN
            ('aborted','failed','blocked','partial','skipped','warning','succeeded')
        UNION ALL SELECT 1 FROM attempts WHERE state NOT IN
            ('aborted','failed','blocked','partial','skipped','warning','succeeded')
        UNION ALL SELECT 1 FROM tasks WHERE state NOT IN
            ('aborted','failed','blocked','partial','skipped','warning','succeeded')
        UNION ALL SELECT 1 FROM notices WHERE finished IS NULL
        UNION ALL SELECT 1 FROM attempts WHERE retry_state='waiting'
        UNION ALL SELECT 1 FROM barriers
        UNION ALL SELECT 1 FROM session_leases
        UNION ALL SELECT 1 FROM claims
        LIMIT 1
    """).fetchone()
        is None
    )


def verify_null_history(db):
    if db.execute("SELECT 1 FROM tasks WHERE backend IS NOT 'null' LIMIT 1").fetchone():
        raise ValueError("Non-null task history in null-only runtime")


def verify_boot_ownership(db, previous):
    """Refuse mixed epochs and protections detached from active work."""
    if db.execute(
        """SELECT 1 FROM submissions s LEFT JOIN batch_boot b ON b.batch_id=s.id
        WHERE s.completed_at IS NULL AND (b.boot IS NOT ? OR s.reviewed_at IS NOT NULL OR s.state NOT IN ('pending','running','unknown'))
        UNION ALL SELECT 1 FROM attempts a JOIN submissions s ON s.id=a.submission_id
        WHERE a.state IN ('running','unknown','intent') AND (a.boot_id IS NOT ? OR s.completed_at IS NOT NULL)
        UNION ALL SELECT 1 FROM attempts WHERE retry_state='waiting' AND state NOT IN ('running','unknown')
        UNION ALL SELECT 1 FROM tasks t JOIN submissions s ON s.id=t.submission_id
        WHERE s.completed_at IS NOT NULL AND t.state IN ('pending','running','unknown')
        UNION ALL SELECT 1 FROM notices WHERE finished IS NULL AND boot_id IS NOT ?
        UNION ALL SELECT 1 FROM claims c JOIN submissions s ON s.id=c.submission_id WHERE s.completed_at IS NOT NULL
        UNION ALL SELECT 1 FROM barriers b JOIN attempts a ON a.id=b.attempt_id WHERE a.state NOT IN ('running','unknown','intent')
        UNION ALL SELECT 1 FROM session_leases l JOIN attempts a ON a.id=l.attempt_id WHERE a.state NOT IN ('running','unknown','intent')
        LIMIT 1""",
        (previous, previous, previous),
    ).fetchone():
        raise ValueError("Inconsistent boot ownership or protection")


def offline_boot_change(db, path):
    """Read-only setup preview. Only startup may verify and release individual fences."""
    if not db.execute("SELECT 1 FROM local_worker").fetchone():
        if db.execute(
            "SELECT 1 FROM batch_boot UNION ALL SELECT 1 FROM boot_interruptions"
        ).fetchone():
            raise ValueError("Missing worker association")
        return False
    identity, current = worker_identity.local_identity(path)
    previous = worker_identity.previous_boot(db, identity)
    verify_boot_ownership(db, previous)
    return current != previous


def offline_quiescent(path, *, null_only=False):
    """Only under the exclusive namespace lock, with no journal or WAL."""
    with closing(
        sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)
    ) as db:
        verify_current(db)
        if null_only:
            verify_null_history(db)
        offline_boot_change(db, path)
        return quiescent(db)


class DeclarationConflict(ValueError):
    pass


def associate_batch(db, batch):
    db.execute(
        """INSERT OR REPLACE INTO batch_boot(batch_id,boot)
        SELECT ?,boot FROM local_worker WHERE singleton=1""",
        (batch,),
    )


def record_event(db, batch, kind, detail=None):
    db.execute(
        "INSERT INTO batch_events(batch_id,timestamp,kind,detail) VALUES (?,?,?,?)",
        (batch, time.time(), kind, detail),
    )


def allocate_execution(db: sqlite3.Connection, batch: str, attempt: str) -> int:
    """Append inside the intent or quota claim transaction. Never recycle IDs."""
    if not db.in_transaction:
        raise ValueError("Execution allocation requires a transaction")
    execution = db.execute(
        """INSERT INTO executions(batch_id, execution_id, attempt_id)
        SELECT ?, coalesce(max(execution_id), 0) + 1, ? FROM executions WHERE batch_id=?
        RETURNING execution_id""",
        (batch, attempt, batch),
    ).fetchone()[0]
    record_event(db, batch, "execution_allocated", str(execution))
    return execution


class Store:
    def __init__(self, path: Path, *, startup=None):
        self.path = path
        initialize(path, BUSY_SECONDS, startup=startup)
        with closing(self._connect()) as db:
            if db.execute("PRAGMA journal_mode = WAL").fetchone()[0] != "wal":
                raise sqlite3.OperationalError("WAL unavailable")

    def _connect(self):
        db = sqlite3.connect(self.path, isolation_level=None, timeout=BUSY_SECONDS)
        try:
            db.execute("PRAGMA foreign_keys = ON")
            if db.execute("PRAGMA foreign_keys").fetchone() != (1,):
                raise sqlite3.OperationalError("Foreign keys unavailable")
            return db
        except BaseException:
            db.close()
            raise

    @contextmanager
    def transaction(self) -> Generator[sqlite3.Connection]:
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            yield db

    @contextmanager
    def snapshot(self):
        with closing(self._connect()) as db, db:
            db.execute("BEGIN")
            yield db

    def insert_batch(
        self,
        db: sqlite3.Connection,
        batch_id: str,
        manifest: dict,
        frozen_settings: dict,
        *,
        digest=None,
        conversation=None,
        resources=None,
        recovery=None,
    ):
        """Publish a prepared snapshot inside the caller's admission transaction."""
        if not db.in_transaction:
            raise ValueError("Batch publication requires an admission transaction")
        if db.execute(
            "SELECT 1 FROM retired_batches WHERE id=?", (batch_id,)
        ).fetchone():
            raise ValueError("Retired batch ID")
        snapshot = normalize_manifest(manifest, None, snapshot=True)
        tasks = snapshot["tasks"]
        settings = handoff_config.validate(frozen_settings)
        if handoff_config.serialize_execution(settings) != frozen_settings:
            raise ValueError("Incomplete frozen settings")
        backends = resolved_backends(settings, snapshot)
        batch_backend(settings, backends.values())
        db.execute(
            """INSERT INTO submissions(id, snapshot, settings, request_digest,
               conversation, resources, recovery) VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (
                batch_id,
                json.dumps(snapshot),
                json.dumps(frozen_settings, allow_nan=False),
                digest,
                conversation,
                json.dumps(resources) if resources is not None else None,
                json.dumps(recovery) if recovery is not None else None,
            ),
        )
        parallel = min(
            snapshot["max_parallel"], settings.orchestration.host_max_parallel
        )
        db.execute("INSERT INTO batches VALUES (?, ?)", (batch_id, parallel))
        associate_batch(db, batch_id)
        record_event(db, batch_id, "submitted")
        for rank, task in enumerate(tasks, start=1):
            db.execute(
                """INSERT INTO tasks(submission_id, id, rank, project, backend)
                       VALUES (?, ?, ?, ?, ?)""",
                (batch_id, task["id"], rank, task["project"], backends[task["id"]]),
            )
        db.executemany(
            "INSERT INTO dependencies VALUES (?, ?, ?)",
            (
                (batch_id, task["id"], dep)
                for task in tasks
                for dep in task["depends_on"]
            ),
        )

    def lookup(self, submission_id):
        with closing(self._connect()) as db:
            row = db.execute(
                """SELECT state, max_parallel FROM submissions JOIN batches USING(id)
                   WHERE id = ?""",
                (submission_id,),
            ).fetchone()
            return row

    def record_declaration(self, batch_id: str, execution_id: int, document: str):
        """Record a self-report without changing execution state or evidence."""
        if type(execution_id) is not int or not 0 < execution_id < 2**63:
            raise ValueError("Invalid execution ID")
        result = FunctionalResult.parse_document(document)
        identity = (batch_id, execution_id)
        with self.transaction() as db:
            attempt = db.execute(
                """SELECT a.submission_id, a.task_id, a.state, s.cancelled,
                          EXISTS(SELECT 1 FROM evidence WHERE batch_id=x.batch_id AND execution_id=x.execution_id)
                          OR a.retry_state IN ('waiting','cancelled')
                   FROM attempts a JOIN submissions s ON s.id = a.submission_id
                   JOIN executions x ON x.attempt_id=a.id
                   WHERE (x.batch_id,x.execution_id) = (?,?) AND x.execution_id = (
                       SELECT max(execution_id) FROM executions WHERE attempt_id=a.id
                   ) AND a.number = (
                       SELECT max(number) FROM attempts
                       WHERE submission_id = a.submission_id AND task_id = a.task_id
                   )""",
                identity,
            ).fetchone()
            if attempt is None:
                raise DeclarationConflict("Unknown or stale execution")
            submission, task, state, cancelled, finished = attempt
            existing = db.execute(
                "SELECT outcome, summary FROM declarations WHERE (batch_id,execution_id) = (?,?)",
                identity,
            ).fetchone()
            values = (result.outcome, result.summary)
            if existing is not None:
                if existing != values:
                    raise DeclarationConflict("Conflicting declaration for execution")
                return
            if state != "running" or cancelled or finished:
                raise DeclarationConflict("Execution is closed to new declarations")
            db.execute(
                """DELETE FROM declarations WHERE (batch_id,execution_id) IN (
                       SELECT x.batch_id,x.execution_id FROM executions x
                       JOIN attempts a ON a.id=x.attempt_id
                       WHERE a.submission_id = ? AND a.task_id = ?
                   )""",
                (submission, task),
            )
            db.execute(
                "INSERT INTO declarations VALUES (?, ?, ?, ?)", (*identity, *values)
            )
            record_event(db, batch_id, "declared", str(execution_id))
