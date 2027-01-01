"""Initial control-plane schema."""

from alembic import op

revision = "319f6226f22f"
down_revision = None

SCHEMA = (
    """CREATE TABLE submissions (
        id TEXT PRIMARY KEY NOT NULL, snapshot TEXT NOT NULL, settings TEXT NOT NULL,
        request_digest TEXT, conversation TEXT, resources TEXT, recovery TEXT,
        direct INTEGER NOT NULL DEFAULT 0, requested_session TEXT,
        state TEXT NOT NULL DEFAULT 'pending', cancelled INTEGER NOT NULL DEFAULT 0, started_at REAL, completed_at REAL, reviewed_at REAL
    )""",
    """CREATE TABLE batches (
        id TEXT PRIMARY KEY NOT NULL REFERENCES submissions(id) ON DELETE CASCADE,
        max_parallel INTEGER NOT NULL CHECK(max_parallel > 0)
    )""",
    """CREATE TABLE batch_events (
        id INTEGER PRIMARY KEY, batch_id TEXT NOT NULL REFERENCES batches(id) ON DELETE CASCADE,
        timestamp REAL NOT NULL, kind TEXT NOT NULL, detail TEXT
    )""",
    "CREATE INDEX batch_event_order ON batch_events(batch_id, id)",
    "CREATE TABLE retired_batches (id TEXT PRIMARY KEY NOT NULL)",
    """CREATE TABLE artifacts (
        batch_id TEXT NOT NULL, attempt_id TEXT NOT NULL, name TEXT NOT NULL,
        device INTEGER NOT NULL, inode INTEGER NOT NULL,
        PRIMARY KEY(batch_id, attempt_id, name)
    )""",
    """CREATE TABLE tasks (
        submission_id TEXT NOT NULL REFERENCES submissions(id) ON DELETE CASCADE,
        id TEXT NOT NULL, rank INTEGER NOT NULL CHECK(rank > 0), project TEXT NOT NULL,
        backend TEXT NOT NULL,
        state TEXT NOT NULL DEFAULT 'pending',
        PRIMARY KEY(submission_id, id), UNIQUE(submission_id, rank)
    )""",
    "CREATE INDEX pending_tasks ON tasks(state, submission_id, rank)",
    """CREATE TABLE dependencies (
        batch_id TEXT NOT NULL REFERENCES batches(id) ON DELETE CASCADE,
        task_id TEXT NOT NULL, prerequisite TEXT NOT NULL,
        PRIMARY KEY(batch_id, task_id, prerequisite),
        FOREIGN KEY(batch_id, task_id) REFERENCES tasks(submission_id, id) ON DELETE CASCADE,
        FOREIGN KEY(batch_id, prerequisite) REFERENCES tasks(submission_id, id) ON DELETE CASCADE
    )""",
    """CREATE TABLE claims (
        submission_id TEXT NOT NULL REFERENCES submissions(id),
        root TEXT NOT NULL, scope TEXT NOT NULL, mode TEXT NOT NULL CHECK(mode IN ('ro','rw')),
        device INTEGER NOT NULL, inode INTEGER NOT NULL, identity TEXT NOT NULL,
        barrier_boot TEXT, PRIMARY KEY(submission_id, root, scope)
    )""",
    "CREATE INDEX claim_identity ON claims(device, inode)",
    "CREATE INDEX claim_root ON claims(root)",
    """CREATE TABLE attempts (
        id TEXT PRIMARY KEY NOT NULL, submission_id TEXT NOT NULL, task_id TEXT NOT NULL,
        number INTEGER NOT NULL CHECK(number > 0), state TEXT NOT NULL, log_path TEXT,
        pid INTEGER, start_ticks INTEGER, boot_id TEXT, binding TEXT,
        provisional TEXT, retry_state TEXT, retry_deadline REAL,
        UNIQUE(submission_id, id),
        UNIQUE(submission_id, task_id, number),
        FOREIGN KEY(submission_id, task_id) REFERENCES tasks(submission_id, id) ON DELETE CASCADE
    )""",
    "CREATE INDEX attempt_state ON attempts(state)",
    """CREATE TABLE executions (
        batch_id TEXT NOT NULL, execution_id INTEGER NOT NULL
            CHECK(typeof(execution_id)='integer' AND execution_id > 0),
        attempt_id TEXT NOT NULL, initial_receipt TEXT,
        PRIMARY KEY(batch_id, execution_id),
        FOREIGN KEY(batch_id, attempt_id) REFERENCES attempts(submission_id, id) ON DELETE CASCADE
    )""",
    "CREATE INDEX attempt_executions ON executions(attempt_id, execution_id)",
    """CREATE TABLE barriers (
        attempt_id TEXT NOT NULL REFERENCES attempts(id), scope TEXT NOT NULL,
        boot_id TEXT NOT NULL, PRIMARY KEY(attempt_id, scope)
    )""",
    """CREATE TABLE session_leases (
        backend TEXT NOT NULL, session_id TEXT NOT NULL,
        attempt_id TEXT NOT NULL REFERENCES attempts(id),
        PRIMARY KEY(backend, session_id)
    )""",
    """CREATE TABLE declarations (
        batch_id TEXT NOT NULL, execution_id INTEGER NOT NULL,
        outcome TEXT NOT NULL, summary TEXT NOT NULL,
        PRIMARY KEY(batch_id, execution_id),
        FOREIGN KEY(batch_id, execution_id) REFERENCES executions(batch_id, execution_id) ON DELETE CASCADE
    )""",
    """CREATE TABLE evidence (
        batch_id TEXT NOT NULL, execution_id INTEGER NOT NULL,
        exit_code INTEGER, capture_failed INTEGER, session_id TEXT,
        receipt TEXT NOT NULL,
        PRIMARY KEY(batch_id, execution_id),
        FOREIGN KEY(batch_id, execution_id) REFERENCES executions(batch_id, execution_id) ON DELETE CASCADE
    )""",
    """CREATE TABLE recoveries (
        attempt_id TEXT PRIMARY KEY NOT NULL REFERENCES attempts(id) ON DELETE CASCADE,
        previous_id TEXT NOT NULL REFERENCES attempts(id), outcome TEXT NOT NULL,
        UNIQUE(previous_id)
    )""",
    """CREATE TABLE notices (
        id TEXT PRIMARY KEY NOT NULL, manual INTEGER NOT NULL, project TEXT NOT NULL,
        label TEXT NOT NULL, started REAL NOT NULL, finished REAL, exit_code INTEGER,
        outcome TEXT, pid INTEGER, start_ticks INTEGER, boot_id TEXT, session_id TEXT
    )""",
    """CREATE TABLE caches (
        backend TEXT NOT NULL, name TEXT NOT NULL, payload TEXT NOT NULL,
        PRIMARY KEY(backend, name)
    )""",
    """CREATE TABLE local_worker (
        singleton INTEGER PRIMARY KEY CHECK(singleton=1),
        identity TEXT NOT NULL, boot TEXT NOT NULL, binding TEXT NOT NULL
    )""",
    """CREATE TABLE batch_boot (
        batch_id TEXT PRIMARY KEY NOT NULL REFERENCES batches(id) ON DELETE CASCADE,
        boot TEXT NOT NULL
    )""",
    """CREATE TABLE boot_interruptions (
        attempt_id TEXT UNIQUE REFERENCES attempts(id) ON DELETE CASCADE,
        notice_id TEXT UNIQUE REFERENCES notices(id) ON DELETE CASCADE,
        reason TEXT NOT NULL,
        CHECK((attempt_id IS NULL) != (notice_id IS NULL))
    )""",
)


def upgrade():
    for statement in SCHEMA:
        op.execute(statement)
