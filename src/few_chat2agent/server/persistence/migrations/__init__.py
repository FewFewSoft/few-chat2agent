"""Private SQLite schema lifecycle. Only startup may write."""

import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path
from threading import Lock

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, event
from sqlalchemy.dialects.sqlite import dialect
from sqlalchemy.exc import DBAPIError
from sqlalchemy.pool import NullPool
from sqlalchemy.schema import CreateTable

from few_chat2agent.shared import runtime_storage

# Alembic's environment and operation proxies are process-global.
_migration_lock = Lock()


def version_table_sql():
    sqlite = dialect()
    context = MigrationContext.configure(dialect=sqlite)
    table = context.impl.version_table_impl(
        version_table="alembic_version",
        version_table_schema=None,
        version_table_pk=True,
    )
    return str(CreateTable(table).compile(dialect=sqlite)).strip()


VERSION_TABLE = version_table_sql()


class UnsupportedSchema(ValueError):
    pass


def configuration():
    config = Config()
    config.set_main_option(
        "script_location", str(Path(__file__).parent).replace("%", "%%")
    )
    return config


def verify(db, scripts, revision):
    definitions = {
        row[0]
        for row in db.execute(
            "SELECT sql FROM sqlite_schema WHERE name NOT GLOB 'sqlite_*'"
        )
    }
    expected = set(scripts.get_revision(revision).module.SCHEMA)
    expected.add(VERSION_TABLE)
    if definitions != expected or db.execute("PRAGMA application_id").fetchone() != (
        0,
    ):
        raise UnsupportedSchema("Unsupported or incomplete database schema")
    if db.execute("SELECT version_num FROM alembic_version").fetchall() != [
        (revision,)
    ]:
        raise UnsupportedSchema("Unsupported Alembic revision")
    if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
        raise UnsupportedSchema("Corrupt database")
    if db.execute("PRAGMA foreign_key_check").fetchone():
        raise UnsupportedSchema("Broken database references")


def verify_current(db):
    scripts = ScriptDirectory.from_config(configuration())
    head = current_head(scripts)
    verify(db, scripts, head)
    return head


def current_head(scripts: ScriptDirectory | None = None) -> str:
    if scripts is None:
        scripts = ScriptDirectory.from_config(configuration())
    head = scripts.get_current_head()
    if head is None:
        raise UnsupportedSchema("Missing packaged Alembic revisions")
    return head


def backup_database(path, scripts, revision):
    # A separate reader includes committed WAL frames without blocking
    # on the writer's own BEGIN IMMEDIATE reservation.
    directory = path.parent / "backups"
    with runtime_storage.directory(path.parent):
        directory.mkdir(mode=0o700, exist_ok=True)
        with runtime_storage.directory(directory):
            with tempfile.NamedTemporaryFile(
                dir=directory, prefix=f"{revision}-", suffix=".sqlite3", delete=False
            ) as file:
                destination = file.name
            with (
                closing(
                    sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
                ) as source,
                closing(sqlite3.connect(destination)) as copy,
            ):
                source.backup(copy)
                verify(copy, scripts, revision)


def classify(db, scripts):
    """Return the verified starting revision or None for a pristine database."""
    table = db.execute(
        "SELECT sql FROM sqlite_schema WHERE name='alembic_version'"
    ).fetchone()
    if table is None:
        if (
            db.execute("PRAGMA user_version").fetchone() == (0,)
            and db.execute("PRAGMA schema_version").fetchone() == (0,)
            and db.execute("PRAGMA application_id").fetchone() == (0,)
            and db.execute("PRAGMA page_count").fetchone()[0] <= 1
            and not db.execute("SELECT 1 FROM sqlite_schema").fetchone()
        ):
            return None
        raise UnsupportedSchema("Unsupported unversioned database")
    if table != (VERSION_TABLE,):
        raise UnsupportedSchema("Unsupported Alembic version table")
    rows = db.execute("SELECT version_num FROM alembic_version").fetchall()
    if len(rows) != 1 or rows[0][0] not in {
        step.revision for step in scripts.walk_revisions()
    }:
        raise UnsupportedSchema("Unsupported Alembic revision")
    revision = rows[0][0]
    verify(db, scripts, revision)
    return revision


def migrate(path, connection):
    config = configuration()
    config.attributes["connection"] = connection
    scripts = ScriptDirectory.from_config(config)
    head = current_head(scripts)
    db = connection.connection.driver_connection
    revision = classify(db, scripts)
    if revision == head:
        return
    if revision is not None:
        backup_database(path, scripts, revision)
    with _migration_lock:
        command.upgrade(config, head)
    verify(db, scripts, head)


def initialize(path: Path, timeout: int, *, startup=None):
    engine = create_engine(
        "sqlite://",
        creator=lambda: sqlite3.connect(path, timeout=timeout),
        poolclass=NullPool,
    )

    @event.listens_for(engine, "connect")
    def connect(db, _record):
        db.isolation_level = None
        db.execute("PRAGMA foreign_keys = ON")
        if db.execute("PRAGMA foreign_keys").fetchone() != (1,):
            raise sqlite3.OperationalError("Foreign keys unavailable")

    @event.listens_for(engine, "begin")
    def begin(connection):
        connection.exec_driver_sql("BEGIN IMMEDIATE")

    try:
        with engine.begin() as connection:
            migrate(path, connection)
            if startup is not None:
                startup(connection.connection.driver_connection)
    except DBAPIError as error:
        if isinstance(error.orig, sqlite3.Error):
            raise error.orig from error
        raise
    finally:
        engine.dispose()
