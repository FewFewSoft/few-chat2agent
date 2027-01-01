"""Review and retention of committed batches. Never infer state from events."""

import logging
import os
import re
import stat
import time

from few_chat2agent.server.orchestration import intake
from few_chat2agent.server.persistence.control_plane import record_event
from few_chat2agent.shared import runtime_storage

LOG = logging.getLogger(__name__)
TERMINAL = (
    "failed",
    "blocked",
    "partial",
    "skipped",
    "aborted",
    "succeeded",
    "warning",
)
FILES = ("log", "prompt", "metadata", "prompt-retry", "metadata-retry")


def boot_interrupted(db, attempt):
    return (
        db.execute(
            "SELECT 1 FROM boot_interruptions WHERE attempt_id=? AND reason='worker_reboot'",
            (attempt,),
        ).fetchone()
        is not None
    )


def review(store, batch):
    with store.transaction() as db:
        row = db.execute(
            "SELECT state,completed_at,reviewed_at FROM submissions WHERE id=?",
            (batch,),
        ).fetchone()
        if row is None:
            return None
        state, completed, reviewed = row
        if state not in TERMINAL or completed is None:
            raise intake.Conflict("Only completed batches can be reviewed")
        if reviewed is None:
            reviewed = time.time()
            db.execute(
                "UPDATE submissions SET reviewed_at=? WHERE id=?", (reviewed, batch)
            )
            record_event(db, batch, "reviewed")
        return dict(
            type="few-chat2agent.batch-review",
            version=1,
            batch_id=batch,
            reviewed_at=reviewed,
        )


def remember(db, batch, attempt, name, info):
    if name not in FILES or not private_file(info):
        raise ValueError("Unsafe execution artifact")
    db.execute(
        "INSERT INTO artifacts VALUES (?,?,?,?,?)",
        (batch, attempt, name, info.st_dev, info.st_ino),
    )


def private_file(info):
    return (
        stat.S_ISREG(info.st_mode)
        and info.st_uid == os.getuid()
        and stat.S_IMODE(info.st_mode) == 0o600
        and info.st_nlink == 1
    )


def remove_artifact(root, batch, attempt, name, device, inode):
    if not (
        re.fullmatch(r"[0-9a-f]{32}", batch)
        and re.fullmatch(r"[0-9a-f]{32}(-r[0-9]+)?", attempt)
        and name in FILES
    ):
        raise ValueError("Invalid execution artifact identity")
    directory = root / batch / attempt
    with runtime_storage.directory(directory) as fd:
        info = os.stat(name, dir_fd=fd, follow_symlinks=False)
        if not private_file(info) or (info.st_dev, info.st_ino) != (device, inode):
            raise ValueError("Changed execution artifact")
        os.unlink(name, dir_fd=fd)


def cleanup(store):
    # A committed retirement is the durable cleanup queue. Retry after interruption.
    with store.snapshot() as db:
        files = db.execute(
            "SELECT a.* FROM artifacts a JOIN retired_batches r ON a.batch_id=r.id"
        ).fetchall()
    for batch, attempt, name, device, inode in files:
        try:
            try:
                remove_artifact(
                    store.path.parent / "execution", batch, attempt, name, device, inode
                )
            except FileNotFoundError:
                pass
            with store.transaction() as db:
                db.execute(
                    "DELETE FROM artifacts WHERE batch_id=? AND attempt_id=? AND name=?",
                    (batch, attempt, name),
                )
        except Exception:
            LOG.exception("Cannot clean execution artifact for batch %s", batch)


def expired(row, policy, now):
    state, completed, reviewed = row
    if state not in TERMINAL or completed is None:
        return False
    if reviewed is None:
        return now - completed >= policy.retention_unreviewed_days * 86400
    return now - reviewed >= policy.retention_reviewed_days * 86400


def retire(store, batch, policy, now, children):
    with store.transaction() as db:
        row = db.execute(
            "SELECT state,completed_at,reviewed_at FROM submissions WHERE id=?",
            (batch,),
        ).fetchone()
        if not row or not expired(row, policy, now):
            return False
        if db.execute(
            """SELECT 1 FROM claims WHERE submission_id=?
            UNION ALL SELECT 1 FROM tasks WHERE submission_id=? AND state NOT IN
                ('failed','blocked','partial','skipped','aborted','succeeded','warning')
            UNION ALL SELECT 1 FROM attempts a WHERE submission_id=? AND (
                state NOT IN ('failed','blocked','partial','skipped','aborted','succeeded','warning')
                OR retry_state='waiting'
                OR EXISTS(SELECT 1 FROM barriers WHERE attempt_id=a.id)
                OR EXISTS(SELECT 1 FROM session_leases WHERE attempt_id=a.id)
                OR NOT EXISTS(SELECT 1 FROM boot_interruptions i WHERE i.attempt_id=a.id AND i.reason='worker_reboot' AND a.state='aborted')
                AND NOT EXISTS(SELECT 1 FROM executions x JOIN evidence e USING(batch_id,execution_id)
                    WHERE x.attempt_id=a.id AND x.execution_id=(SELECT max(execution_id)
                        FROM executions WHERE attempt_id=a.id)))""",
            (batch, batch, batch),
        ).fetchone():
            return False
        if any(
            attempt in children
            for (attempt,) in db.execute(
                "SELECT id FROM attempts WHERE submission_id=?", (batch,)
            )
        ):
            return False
        db.execute("INSERT INTO retired_batches VALUES (?)", (batch,))
        db.execute("DELETE FROM submissions WHERE id=?", (batch,))
        return True


def purge(store, policy, now, children):
    count = 0
    with store.snapshot() as db:
        candidates = [
            batch
            for batch, *row in db.execute(
                "SELECT id,state,completed_at,reviewed_at FROM submissions WHERE completed_at IS NOT NULL"
            )
            if expired(row, policy, now)
        ]
    for batch in candidates:
        try:
            count += retire(store, batch, policy, now, children)
        except Exception:
            LOG.exception("Cannot purge batch %s", batch)
    LOG.info("Purged %d batches", count)
    cleanup(store)
    return count
