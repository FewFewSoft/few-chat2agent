"""Private SQLite databases and temporary Alembic revision scripts."""

import hashlib
import json
import shutil
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from few_chat2agent.server.persistence import migrations
from few_chat2agent.server.persistence.control_plane import Store
from few_chat2agent.shared import endpoint


def future_scripts(case, root):
    scripts = root / "scripts"
    versions = scripts / "versions"
    versions.mkdir(parents=True)
    config = migrations.configuration()
    packaged = migrations.ScriptDirectory.from_config(config)
    initial = packaged.get_revision(migrations.current_head(packaged))
    shutil.copy(Path(migrations.__file__).with_name("env.py"), scripts)
    shutil.copy(initial.path, versions)
    config.set_main_option("script_location", str(scripts))
    case.enterContext(patch.object(migrations, "configuration", return_value=config))
    return (
        versions,
        f"""
from alembic import op
from importlib import import_module
SCHEMA = import_module("few_chat2agent.server.persistence.migrations.versions.{Path(initial.path).stem}").SCHEMA
down_revision = {initial.revision!r}
""",
    )


def add_future_revision(case, root):
    versions, header = future_scripts(case, root)
    (versions / "first.py").write_text(
        header
        + """
revision = 'first'
SCHEMA = SCHEMA + ("CREATE TABLE history(id INTEGER PRIMARY KEY)",)
def upgrade():
    op.execute(SCHEMA[-1])
    op.execute("INSERT INTO history VALUES (1)")
"""
    )
    return versions, header


class MigrationTests(unittest.TestCase):
    def setUp(self):
        self.data = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.scripts = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.data / endpoint.DATABASE
        self.backups = self.data / "backups"

        scripts = migrations.ScriptDirectory.from_config(migrations.configuration())
        self.head = migrations.current_head(scripts)
        self.initial = scripts.get_revision(self.head)

    def test_exact_initial_schema(self):
        self.assertIsNone(self.initial.down_revision)
        self.assertRegex(self.head, r"^[0-9a-f]{12}$")
        self.assertEqual(Path(self.initial.path).name, f"{self.head}_initial_schema.py")
        # Ordered SQL strings from the combined pre-release schema.
        self.assertEqual(
            hashlib.sha256(json.dumps(self.initial.module.SCHEMA).encode()).hexdigest(),
            "f9b01d477ae9eb2e5153f5d97da466d9fcf6f2e6592c1e45f9665e070ff4f2fc",
        )
        with Store(self.path).snapshot() as db:
            self.assertEqual(
                [
                    row[0]
                    for row in db.execute(
                        "SELECT sql FROM sqlite_schema WHERE name NOT GLOB 'sqlite_*' "
                        "AND name != 'alembic_version' ORDER BY rowid"
                    )
                ],
                list(self.initial.module.SCHEMA),
            )

    def predecessor(self):
        with Store(self.path).transaction() as db:
            db.execute("INSERT INTO retired_batches VALUES ('held')")
        db = self.enterContext(closing(sqlite3.connect(self.path)))
        db.execute("INSERT INTO retired_batches VALUES ('wal')")
        db.commit()
        self.path.chmod(0o600)
        self.versions, self.header = add_future_revision(self, self.scripts)
        return db

    def check_predecessor(self, db):
        self.assertEqual(
            db.execute("SELECT * FROM alembic_version").fetchall(), [(self.head,)]
        )
        self.assertEqual(
            db.execute("SELECT * FROM retired_batches ORDER BY id").fetchall(),
            [("held",), ("wal",)],
        )
        self.assertIsNone(
            db.execute("SELECT 1 FROM sqlite_schema WHERE name='history'").fetchone()
        )

    def test_concurrent_upgrade_and_restart(self):
        db = self.predecessor()
        self.assertTrue(self.path.with_name(self.path.name + "-wal").exists())
        with ThreadPoolExecutor(4) as pool:
            list(pool.map(Store, [self.path] * 4))
        with endpoint.namespace(self.data):
            Store(self.path)
        self.assertEqual(migrations.verify_current(db), "first")
        self.assertEqual(db.execute("SELECT * FROM history").fetchall(), [(1,)])
        (backup,) = self.backups.iterdir()
        self.assertEqual(self.backups.stat().st_mode & 0o777, 0o700)
        self.assertEqual(backup.stat().st_mode & 0o777, 0o600)
        with closing(sqlite3.connect(backup)) as copy:
            self.check_predecessor(copy)

    def test_backup_failure(self):
        db = self.predecessor()
        with (
            patch.object(
                migrations, "backup_database", side_effect=sqlite3.OperationalError
            ),
            self.assertRaises(sqlite3.OperationalError),
        ):
            Store(self.path)
        self.check_predecessor(db)

    def test_malformed_revision_table(self):
        db = self.predecessor()
        db.execute("DROP TABLE alembic_version")
        db.execute("CREATE TABLE alembic_version(version_num TEXT)")
        db.execute("INSERT INTO alembic_version VALUES (?)", (self.head,))
        db.commit()
        with self.assertRaises(migrations.UnsupportedSchema):
            Store(self.path)
        self.assertFalse(self.backups.exists())

    def test_incomplete_schema(self):
        db = self.predecessor()
        db.execute("DROP TABLE evidence")
        with self.assertRaises(migrations.UnsupportedSchema):
            Store(self.path)
        self.check_predecessor(db)
        self.assertFalse(self.backups.exists())

    def test_unsafe_backup_directory(self):
        db = self.predecessor()
        self.backups.symlink_to(self.data)
        with self.assertRaises(OSError):
            Store(self.path)
        self.check_predecessor(db)

    def test_refuse_broken_references(self):
        db = self.predecessor()
        db.execute("INSERT INTO batch_events VALUES (1,'missing',0,'event',NULL)")
        db.commit()
        with self.assertRaises(migrations.UnsupportedSchema):
            Store(self.path)
        self.assertFalse(self.backups.exists())

    def test_offline_refuses_predecessor(self):
        self.predecessor().close()
        before = self.path.read_bytes()
        with (
            endpoint.namespace(self.data, inspect_only=True),
            self.assertRaises(migrations.UnsupportedSchema),
        ):
            from few_chat2agent.server.persistence.control_plane import (
                offline_quiescent,
            )

            offline_quiescent(self.path)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertFalse(self.backups.exists())

    def test_fresh_current_and_unsupported(self):
        with Store(self.path).transaction() as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone(), (0,))
            db.execute("PRAGMA user_version=99")
        Store(self.path)
        for sql in (
            "UPDATE alembic_version SET version_num='future'",
            "INSERT INTO alembic_version VALUES ('extra')",
            "DELETE FROM alembic_version",
        ):
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute(sql)
            before = self.path.read_bytes()
            with self.assertRaises(migrations.UnsupportedSchema):
                Store(self.path)
            self.assertEqual(self.path.read_bytes(), before)
        self.assertFalse(self.backups.exists())

    def test_refuse_experimental_and_unversioned(self):
        for revision in ("v7", "v8", None):
            with (
                self.subTest(revision=revision),
                tempfile.TemporaryDirectory(dir=self.data) as root,
            ):
                path = Path(root) / endpoint.DATABASE
                with Store(path).transaction() as db:
                    db.execute("INSERT INTO retired_batches VALUES ('held')")
                    if revision != "v8":
                        for name in (
                            "local_worker",
                            "batch_boot",
                            "boot_interruptions",
                        ):
                            db.execute(f"DROP TABLE {name}")
                        db.execute("PRAGMA user_version=7")
                    if revision is None:
                        db.execute("DROP TABLE alembic_version")
                    else:
                        db.execute(
                            "UPDATE alembic_version SET version_num=?", (revision,)
                        )
                before = path.read_bytes()
                with self.assertRaises(migrations.UnsupportedSchema):
                    Store(path)
                self.assertEqual(path.read_bytes(), before)
                self.assertFalse((path.parent / "backups").exists())

    def test_unversioned_user_versions(self):
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("CREATE TABLE evidence(id INTEGER)")
            for version in (0, 1, 2, 3, 4, 5, 6, 7, 8, -1):
                db.execute(f"PRAGMA user_version={version}")
                before = self.path.read_bytes()
                with self.assertRaises(migrations.UnsupportedSchema):
                    Store(self.path)
                self.assertEqual(self.path.read_bytes(), before)
        self.assertFalse(self.backups.exists())

    def test_corrupt_file(self):
        self.path.write_bytes(b"damaged")
        with self.assertRaises(sqlite3.DatabaseError):
            Store(self.path)
        self.assertEqual(self.path.read_bytes(), b"damaged")

    def test_unassociated_predecessor_work_refuses_startup(self):
        from few_chat2agent.server.orchestration import boot_recovery

        db = self.predecessor()
        db.execute(
            "INSERT INTO notices VALUES ('legacy',1,'p','label',1,NULL,NULL,NULL,NULL,NULL,NULL,NULL)"
        )
        db.commit()
        with self.assertRaisesRegex(ValueError, "Unassociated"):
            Store(
                self.path,
                startup=lambda db: boot_recovery.reconcile(
                    db, self.data, "a" * 64, "12345678-1234-4234-8234-123456789abc"
                ),
            )
        self.assertEqual(
            db.execute("SELECT version_num FROM alembic_version").fetchone(),
            (self.head,),
        )
        self.assertEqual(
            db.execute("SELECT finished,boot_id FROM notices").fetchone(), (None, None)
        )
        (backup,) = self.backups.iterdir()
        with closing(sqlite3.connect(backup)) as copy:
            self.assertEqual(
                copy.execute("SELECT * FROM notices").fetchall(),
                db.execute("SELECT * FROM notices").fetchall(),
            )

    def test_predecessor_upgrade_and_rollback(self):
        db = self.predecessor()
        with self.assertRaisesRegex(RuntimeError, "startup failure"):
            Store(self.path, startup=self.fail_startup)
        self.assertEqual(
            db.execute("SELECT * FROM alembic_version").fetchall(), [(self.head,)]
        )
        self.assertIsNone(
            db.execute("SELECT 1 FROM sqlite_schema WHERE name='history'").fetchone()
        )
        (backup,) = self.backups.iterdir()
        with closing(sqlite3.connect(backup)) as copy:
            self.assertEqual(
                copy.execute("SELECT * FROM retired_batches ORDER BY id").fetchall(),
                [("held",), ("wal",)],
            )
            self.assertEqual(
                copy.execute("SELECT * FROM alembic_version").fetchall(), [(self.head,)]
            )
        Store(self.path)
        self.assertEqual(migrations.verify_current(db), "first")
        self.assertEqual(db.execute("SELECT * FROM history").fetchall(), [(1,)])
        self.assertEqual(
            db.execute("SELECT * FROM retired_batches ORDER BY id").fetchall(),
            [("held",), ("wal",)],
        )

    def fail_startup(self, db):
        self.assertEqual(
            db.execute("SELECT * FROM alembic_version").fetchall(), [("first",)]
        )
        db.execute("DELETE FROM retired_batches")
        raise RuntimeError("startup failure")

    def test_rebuild_refuses_broken_references(self):
        Store(self.path)
        db = self.enterContext(closing(sqlite3.connect(self.path)))
        versions, header = future_scripts(self, self.scripts)
        (versions / "rebuild.py").write_text(
            header
            + r"""
revision = 'rebuild'
SCHEMA = tuple(sql for sql in SCHEMA if not sql.startswith("CREATE TABLE batch_events"))
SCHEMA = tuple(sql.replace("ON batch_events(", "ON batch_events (") for sql in SCHEMA)
SCHEMA += (
    'CREATE TABLE "batch_events" (\n'
    '\tid INTEGER, \n'
    '\tbatch_id TEXT NOT NULL, \n'
    '\ttimestamp REAL NOT NULL, \n'
    '\tkind TEXT NOT NULL, \n'
    '\tdetail TEXT, \n'
    '\tPRIMARY KEY (id), \n'
    '\tFOREIGN KEY(batch_id) REFERENCES batches (id)\n)',
)
def upgrade():
    with op.batch_alter_table("batch_events", recreate="always"):
        pass
    op.execute("PRAGMA defer_foreign_keys=ON")
    op.execute("INSERT INTO batch_events VALUES (1,'missing',0,'event',NULL)")
"""
        )
        with (
            self.assertRaisesRegex(
                migrations.UnsupportedSchema, "Broken database references"
            ),
        ):
            Store(self.path)
        with db:
            migrations.verify(
                db,
                migrations.ScriptDirectory.from_config(migrations.configuration()),
                self.head,
            )
            self.assertEqual(db.execute("SELECT * FROM batch_events").fetchall(), [])
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_chain_rollback_after_revision_update(self):
        db = self.predecessor()
        (self.versions / "second.py").write_text(
            self.header
            + r"""
revision = 'second'
down_revision = 'first'
SCHEMA = SCHEMA + ("CREATE TABLE history(id INTEGER PRIMARY KEY)", "CREATE INDEX events ON history(id)")
def upgrade():
    op.execute("CREATE INDEX events ON history(id)")
    op.execute("DELETE FROM retired_batches")
"""
        )
        original = migrations.verify

        def fail_after_update(db, scripts, revision, **kwargs):
            original(db, scripts, revision, **kwargs)
            if revision == "second":
                self.assertEqual(db.execute("SELECT * FROM history").fetchall(), [(1,)])
                self.assertEqual(
                    db.execute("SELECT * FROM retired_batches").fetchall(), []
                )
                raise RuntimeError("after revision update")

        with (
            patch.object(migrations, "verify", side_effect=fail_after_update),
            self.assertRaisesRegex(RuntimeError, "after revision update"),
        ):
            Store(self.path)
        with db:
            self.assertEqual(
                db.execute("SELECT version_num FROM alembic_version").fetchone(),
                (self.head,),
            )
            self.assertIsNone(
                db.execute(
                    "SELECT 1 FROM sqlite_schema WHERE name='history'"
                ).fetchone()
            )
            self.assertEqual(
                db.execute("SELECT * FROM retired_batches ORDER BY id").fetchall(),
                [("held",), ("wal",)],
            )
        (backup,) = self.backups.iterdir()
        with closing(sqlite3.connect(backup)) as db:
            self.assertEqual(
                db.execute("SELECT version_num FROM alembic_version").fetchone(),
                (self.head,),
            )
            self.assertEqual(
                db.execute("SELECT * FROM retired_batches ORDER BY id").fetchall(),
                [("held",), ("wal",)],
            )
        Store(self.path)
        with Store(self.path).snapshot() as migrated:
            self.assertEqual(migrations.verify_current(migrated), "second")
            self.assertEqual(
                migrated.execute("SELECT * FROM history").fetchall(), [(1,)]
            )
            self.assertEqual(
                migrated.execute("SELECT * FROM retired_batches").fetchall(), []
            )
