import io
import json
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from few_chat2agent import dispatch as cli
from few_chat2agent.client import monitor
from few_chat2agent.client.cli import monitor as tui
from few_chat2agent.client.cli import task_registry_cli
from few_chat2agent.server.orchestration import (
    history,
    intake,
    notices,
    projection,
    scheduler,
)
from few_chat2agent.server.persistence import control_plane
from few_chat2agent.shared.config import common
from few_chat2agent.shared.contracts.task_result import (
    FunctionalResult,
    valid_functional,
)
from few_chat2agent.shared.contracts.wire import Completion, Notice
from few_chat2agent.worker.engines import handoff_config

RESULT = dict(
    type="few-chat2agent.functional-result",
    version=2,
    outcome="WARNING",
    summary="Checks passed",
)
MANIFEST = dict(
    type="few-chat2agent.batch-manifest",
    version=2,
    tasks=[
        dict(id="second", project="/fixture", prompt="B", depends_on=["first"]),
        dict(id="first", project="/fixture", prompt="A"),
    ],
)


class ContractTests(unittest.TestCase):
    def test_schema_and_validation(self):
        schema = FunctionalResult.model_json_schema()
        self.assertFalse(schema["additionalProperties"])
        self.assertEqual(set(schema["required"]), RESULT.keys())
        for outcome in schema["properties"]["outcome"]["enum"]:
            self.assertTrue(valid_functional(dict(RESULT, outcome=outcome)))
        self.assertTrue(valid_functional(dict(RESULT, summary="é" * 250)))
        for invalid in (
            dict(version=True),
            dict(version=2.0),
            dict(outcome="UNKNOWN"),
            dict(extra=True),
            dict(summary=" "),
            dict(summary="\ud800"),
            dict(summary="é" * 501),
            dict(summary="é" * 500),
        ):
            self.assertFalse(valid_functional(RESULT | invalid))
        with self.assertRaises(ValueError):
            FunctionalResult.parse_document(json.dumps(RESULT)[:-1] + ', "version":2}')

    def test_stdin_validation_and_structured_errors(self):
        with (
            patch.object(cli.bundle, "public_command", return_value=["fixture"]),
            patch.object(cli.runtime_context, "bind", return_value=None),
            patch.dict("os.environ", {}, clear=True),
        ):
            for raw in (
                b"{}",
                b"\\xff",
                json.dumps(RESULT | dict(version=True)).encode(),
            ):
                with (
                    patch("sys.stdin", io.TextIOWrapper(io.BytesIO(raw))),
                    redirect_stderr(io.StringIO()) as err,
                ):
                    self.assertEqual(cli.main(["agent", "result", "validate"]), 2)
                    self.assertEqual(
                        json.loads(err.getvalue())["type"], "few-chat2agent.api-error"
                    )
            with (
                patch(
                    "sys.stdin",
                    io.TextIOWrapper(io.BytesIO(json.dumps(RESULT).encode())),
                ),
                redirect_stdout(io.StringIO()) as out,
            ):
                self.assertEqual(cli.main(["agent", "result", "validate"]), 0)
                self.assertEqual(json.loads(out.getvalue()), RESULT)

    def test_agent_schema_and_file_validation(self):
        result = dict(
            type="few-chat2agent.functional-result",
            version=2,
            outcome="WARNING",
            summary="Fixture",
        )
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "result.json"
        path.write_text(json.dumps(result))
        with (
            patch.dict("os.environ", {}, clear=True),
            patch.object(cli.bundle, "public_command", return_value=["fixture"]),
            patch.object(cli.runtime_context, "bind", return_value=None),
            redirect_stderr(io.StringIO()),
        ):
            with redirect_stdout(io.StringIO()) as out:
                self.assertEqual(cli.main(["agent", "result", "schema"]), 0)
                self.assertEqual(
                    set(json.loads(out.getvalue())["required"]), result.keys()
                )
            with redirect_stdout(io.StringIO()) as out:
                self.assertEqual(
                    cli.main(["agent", "result", "validate", str(path)]), 0
                )
                self.assertEqual(json.loads(out.getvalue()), result)
            self.assertEqual(cli.main(["agent", "result", "submit", str(path)]), 2)


class StoreTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "control.sqlite3"
        self.store = control_plane.Store(self.path)
        self.settings = handoff_config.serialize_execution(handoff_config.Settings())

    def publish(self, db):
        self.store.insert_batch(db, "batch", MANIFEST, self.settings)

    def test_invalid_machine_identity(self):
        from few_chat2agent.server.persistence import worker_identity

        for raw in (b"", b"0" * 32 + b"\n", b"a" * 32, b"g" * 32 + b"\n"):
            with (
                patch.object(Path, "read_bytes", return_value=raw),
                self.assertRaises(ValueError),
            ):
                worker_identity.machine_id()

    def test_monitor_projects_notices_and_batch_workers_without_mutation(self):
        now = 100
        with patch.object(notices.time, "time", return_value=now):
            token = notices.start(
                self.store, Notice(manual=True, project="p", label="work"), None
            )["id"]
        with self.store.transaction() as db:
            self.publish(db)
            db.execute("UPDATE tasks SET state='running' WHERE id='first'")
            db.execute("UPDATE submissions SET state='running',started_at=?", (now,))
            db.execute(
                """INSERT INTO attempts(id,submission_id,task_id,number,state)
                VALUES ('worker','batch','first',1,'running')"""
            )
            control_plane.allocate_execution(db, "batch", "worker")
        with (
            patch.object(projection, "quota_view", return_value=monitor.QuotaView()),
            patch.object(scheduler, "verified", return_value=True) as verified,
            patch.object(projection.time, "time", return_value=now + 5) as clock,
        ):
            view = projection.monitor(self.store)
            self.assertEqual(view["active_count"], 2)
            self.assertEqual(len(view["tasks"]), 1)
            self.assertEqual(view["tasks"][0]["mode"], "ChatGPT")
            batch = view["batches"][0]
            self.assertEqual(
                (batch["current"], batch["done"], batch["maximum"]), (1, 0, 2)
            )
            self.assertIsNone(batch["status"])
            self.assertEqual((batch["pending"], batch["unknown"]), (1, 0))
            self.assertIsNone(batch["accepted"])
            self.assertEqual(view["version"], 2)
            self.assertEqual(batch["prompt"], "A")
            notices.end(self.store, token, Completion(manual=True, exit_code=7), None)
            verified.return_value = False
            view = projection.monitor(self.store)
            self.assertEqual(view["active_count"], 0)
            self.assertEqual(view["tasks"][0]["status"], "failed")
            self.assertEqual(view["tasks"][0]["finished"], now + 5)
            self.assertTrue(view["errors"])
            self.assertIsNone(view["batches"][0]["status"])
            self.assertIsNone(view["batches"][0]["prompt"])
            self.assertEqual(view["batches"][0]["pending"], 1)
            self.assertEqual(view["batches"][0]["unknown"], 1)
            clock.return_value += projection.TTL
            view = projection.monitor(self.store)
            self.assertEqual(view["tasks"], ())
            self.assertEqual(view["active_count"], 0)
            self.assertIsNone(view["batches"][0]["status"])
        with self.store.snapshot() as db:
            self.assertEqual(
                db.execute("SELECT exit_code FROM notices").fetchone(), (7,)
            )
            self.assertEqual(
                db.execute("SELECT state FROM attempts").fetchone(), ("running",)
            )
            self.assertIsNone(
                db.execute("SELECT reviewed_at FROM submissions").fetchone()[0]
            )

    def test_monitor_batch_prompt_uses_frozen_manifest_order_and_status(self):
        manifest = dict(
            MANIFEST,
            tasks=[
                dict(
                    MANIFEST["tasks"][0],
                    prompt="Second in dependency order " + "X" * 300,
                ),
                dict(MANIFEST["tasks"][1], prompt="First dependency " + "Y" * 300),
            ],
        )
        with self.store.transaction() as db:
            self.store.insert_batch(db, "batch", manifest, self.settings)
            db.execute("UPDATE batch_events SET timestamp=50 WHERE kind='submitted'")
            db.execute("UPDATE submissions SET started_at=100 WHERE id='batch'")
        task_rows = [
            {"id": "first", "project": "/fixture", "status": "running"},
            {"id": "second", "project": "/fixture", "status": "running"},
        ]
        report = {"tasks": task_rows, "status": "running"}
        with (
            patch.object(projection, "report", return_value=report),
            patch.object(projection, "quota_view", return_value=monitor.QuotaView()),
            patch.object(projection.time, "time", return_value=110),
        ):
            view = projection.monitor(self.store)
            self.assertEqual(view["version"], 2)
            self.assertEqual(view["batches"][0]["submitted"], 50)
            self.assertEqual(view["batches"][0]["updated"], 100)
            self.assertEqual(
                view["batches"][0]["prompt"], manifest["tasks"][0]["prompt"]
            )
            task_rows[1]["status"] = "pending"
            view = projection.monitor(self.store)
            self.assertEqual(
                view["batches"][0]["prompt"], manifest["tasks"][1]["prompt"]
            )
            task_rows[0]["status"] = "succeeded"
            self.assertIsNone(projection.monitor(self.store)["batches"][0]["prompt"])
            task_rows[1]["status"] = "skipped"
            report["status"] = "warning"
            with self.store.transaction() as db:
                db.execute("UPDATE submissions SET completed_at=109 WHERE id='batch'")
            view = projection.monitor(self.store)
            self.assertEqual(view["batches"][0]["accepted"], 1)
            self.assertEqual(
                view["batches"][0]["prompt"], manifest["tasks"][0]["prompt"]
            )

    def test_monitor_origin_includes_queue_and_cancellation_before_start(self):
        manifest = dict(
            MANIFEST,
            tasks=[
                dict(task, project="/fixture/" + task["id"] * 30)
                for task in MANIFEST["tasks"]
            ],
        )
        with self.store.transaction() as db:
            self.store.insert_batch(db, "batch", manifest, self.settings)
            db.execute("UPDATE batch_events SET timestamp=100 WHERE kind='submitted'")
            db.execute(
                "INSERT INTO batch_events(batch_id,timestamp,kind) "
                "VALUES ('batch',150,'submitted')"
            )
        with (
            patch.object(projection, "quota_view", return_value=monitor.QuotaView()),
            patch.object(projection.time, "time", return_value=161),
        ):
            queued = projection.monitor(self.store)["batches"][0]
            self.assertEqual(queued["submitted"], 100)
            self.assertEqual(queued["pending"], 2)
            self.assertEqual(
                set(queued["projects"].split(", ")),
                {task["project"] for task in manifest["tasks"]},
            )
            with self.store.transaction() as db:
                db.execute("UPDATE submissions SET cancelled=1")
                db.execute("UPDATE tasks SET state='aborted'")
                scheduler.settle(db, "batch")
            cancelled = projection.monitor(self.store)["batches"][0]
            self.assertEqual(cancelled["status"], "aborted")
            self.assertEqual((cancelled["done"], cancelled["accepted"]), (2, 0))
            snapshot = monitor.Snapshot((), (monitor.BatchView(**cancelled),), ())
            self.assertIn(
                "ABORTED  ❌ 0/2  ⌛ 1m 1s", tui.lines(snapshot, 200)[-1].text
            )
            with self.store.transaction() as db:
                db.execute("DELETE FROM batch_events WHERE kind='submitted'")
                db.execute("UPDATE submissions SET started_at=130")
            missing = projection.monitor(self.store)["batches"][0]
            self.assertIsNone(missing["submitted"])
            self.assertEqual(missing["updated"], 130)

    def test_monitor_counts_verified_workers_across_boot_reconciliation(self):
        dispatcher = scheduler.Scheduler(self.store)
        with self.store.transaction() as db:
            for pid in range(1, 6):
                batch = f"batch-{pid}"
                boot = "current" if pid <= 2 else "previous"
                manifest = dict(MANIFEST, tasks=[MANIFEST["tasks"][1]])
                self.store.insert_batch(db, batch, manifest, self.settings)
                db.execute(
                    "UPDATE submissions SET state='running' WHERE id=?", (batch,)
                )
                db.execute(
                    "UPDATE tasks SET state='running' WHERE submission_id=? AND id='first'",
                    (batch,),
                )
                db.execute(
                    """INSERT INTO attempts(id,submission_id,task_id,number,state,pid,start_ticks,boot_id)
                    VALUES (?,?,'first',1,'running',?,10,?)""",
                    (batch, batch, pid, boot),
                )
                control_plane.allocate_execution(db, batch, batch)
                db.execute("INSERT INTO barriers VALUES (?,'scope',?)", (batch, boot))
            db.execute(
                """INSERT INTO notices(id,manual,project,label,started,pid,start_ticks,boot_id)
                VALUES ('stale',0,'p','stale',100,6,10,'previous')"""
            )
        with (
            patch.object(projection, "quota_view", return_value=monitor.QuotaView()),
            patch.object(scheduler.process_identity, "worker_identity") as identity,
            patch("few_chat2agent.client.transport.Client") as client,
        ):
            identity.side_effect = lambda pid: dict(
                pid=pid, start_ticks=10, boot_id="current"
            )
            for reconciled in (False, True):
                if reconciled:
                    dispatcher.reconcile()
                view = projection.monitor(self.store)
                client.return_value.read.return_value.model_dump.return_value = view
                snapshot = monitor.snapshot()
                self.assertEqual(snapshot.active_count, 2)
                self.assertEqual(tui.title_summary(snapshot, 100).text(), "🤖2")
                self.assertEqual([b.current for b in snapshot.batches], [1, 1, 0, 0, 0])
                with (
                    patch.object(
                        task_registry_cli, "public_command", return_value=["fixture"]
                    ),
                    redirect_stdout(io.StringIO()) as output,
                ):
                    task_registry_cli.main(["status"])
                self.assertEqual(output.getvalue().splitlines()[0], "🤖 2 active tasks")
                self.assertEqual(snapshot.tasks[0].status, "unknown")
                self.assertEqual(
                    snapshot.errors,
                    tuple(f"Unconfirmed execution for batch-{i}" for i in range(3, 6)),
                )
            with self.store.snapshot() as db:
                self.assertEqual(
                    db.execute("SELECT count(*) FROM barriers").fetchone(), (5,)
                )
                self.assertEqual(
                    db.execute(
                        "SELECT count(*) FROM attempts WHERE state='unknown'"
                    ).fetchone(),
                    (3,),
                )
                self.assertEqual(
                    db.execute("SELECT count(*) FROM executions").fetchone(), (5,)
                )
            with self.store.transaction() as db:
                db.execute("UPDATE notices SET boot_id='current'")
                db.execute("UPDATE submissions SET direct=1 WHERE id='batch-1'")
                db.execute("UPDATE attempts SET retry_state='waiting' WHERE pid=1")
            view = projection.monitor(self.store)
            self.assertEqual(view["active_count"], 3)
            self.assertEqual(
                [t["status"] for t in view["tasks"]], ["quota wait", "running"]
            )
            identity.side_effect = PermissionError
            view = projection.monitor(self.store)
            self.assertEqual(view["active_count"], 0)
            self.assertEqual(view["tasks"][1]["status"], "unknown")
            self.assertEqual(len(view["errors"]), 5)

    def test_monitor_excludes_terminal_rows_and_rejects_missing_evidence(self):
        terminal = (
            "succeeded",
            "warning",
            "failed",
            "partial",
            "skipped",
            "aborted",
            "blocked",
        )
        tasks = [dict(id=state, project="/fixture", prompt=state) for state in terminal]
        with self.store.transaction() as db:
            self.store.insert_batch(
                db, "batch", dict(MANIFEST, tasks=tasks), self.settings
            )
        with (
            patch.object(projection, "quota_view", return_value=monitor.QuotaView()),
            patch.object(projection, "report") as report,
        ):
            report.return_value = dict(
                status="failed",
                tasks=[dict(task, status=task["id"]) for task in tasks],
            )
            view = projection.monitor(self.store)
            self.assertEqual(view["active_count"], 0)
            self.assertEqual(view["batches"][0]["done"], len(terminal))
            self.assertIsNone(view["batches"][0]["accepted"])
            with self.store.transaction() as db:
                db.execute(
                    "UPDATE submissions SET completed_at=?", (projection.time.time(),)
                )
            batch = projection.monitor(self.store)["batches"][0]
            self.assertEqual(
                (batch["done"], batch["accepted"], batch["maximum"]), (7, 2, 7)
            )
        with self.store.transaction() as db:
            db.execute("UPDATE tasks SET state='succeeded' WHERE id='succeeded'")
        with patch.object(projection, "quota_view", return_value=monitor.QuotaView()):
            view = projection.monitor(self.store)
            self.assertIsNone(view["active_count"])
            self.assertEqual(view["errors"], ("Unavailable evidence for batch",))

    def test_review_and_expiry(self):
        with self.store.transaction() as db:
            self.publish(db)
        with self.assertRaises(intake.Conflict):
            history.review(self.store, "batch")
        with self.store.transaction() as db:
            db.execute("UPDATE tasks SET state='aborted'")
            scheduler.settle(db, "batch")
            db.execute("UPDATE submissions SET completed_at=100")
        policy = common.HistorySettings()
        self.assertEqual(history.purge(self.store, policy, 100 + 30 * 86400 - 1, {}), 0)
        with ThreadPoolExecutor(4) as pool:
            receipts = list(
                pool.map(lambda _: history.review(self.store, "batch"), range(4))
            )
        reviewed = receipts[0]["reviewed_at"]
        self.assertTrue(all(item == receipts[0] for item in receipts))
        with self.store.snapshot() as db:
            self.assertEqual(
                db.execute("SELECT kind FROM batch_events ORDER BY id").fetchall(),
                [("submitted",), ("completed",), ("reviewed",)],
            )
        self.assertEqual(
            history.purge(self.store, policy, reviewed + 7 * 86400 - 1, {}), 0
        )
        self.assertEqual(history.purge(self.store, policy, reviewed + 7 * 86400, {}), 1)
        self.assertIsNone(self.store.lookup("batch"))
        with self.store.transaction() as db, self.assertRaises(ValueError):
            self.publish(db)

    def test_purge_protections_and_cascade(self):
        with self.store.transaction() as db:
            self.publish(db)
            db.execute("UPDATE tasks SET state='failed'")
            db.execute("UPDATE submissions SET state='failed',completed_at=100")
            db.execute(
                "INSERT INTO attempts(id,submission_id,task_id,number,state) VALUES ('one','batch','first',1,'failed')"
            )
            control_plane.allocate_execution(db, "batch", "one")
            db.execute("INSERT INTO evidence VALUES ('batch',1,1,0,NULL,'receipt')")
            db.execute("INSERT INTO declarations VALUES ('batch',1,'FAILED','private')")
            db.execute(
                "INSERT INTO claims VALUES ('batch','/fixture','/fixture','rw',1,2,'chain',NULL)"
            )
            db.execute("INSERT INTO barriers VALUES ('one','scope','boot')")
            db.execute("INSERT INTO session_leases VALUES ('codex','session','one')")
        policy = common.HistorySettings(2, 1, 1)
        deadline = 100 + 2 * 86400
        for table in ("claims", "barriers", "session_leases"):
            self.assertEqual(history.purge(self.store, policy, deadline, {}), 0)
            with self.store.transaction() as db:
                db.execute(f"DELETE FROM {table}")
        with self.store.transaction() as db:
            db.execute("UPDATE attempts SET state='unknown'")
        self.assertEqual(history.purge(self.store, policy, deadline, {}), 0)
        with self.store.transaction() as db:
            db.execute("UPDATE attempts SET state='failed'")
        self.assertEqual(
            history.purge(self.store, policy, deadline, {"one": object()}), 0
        )
        self.assertEqual(history.purge(self.store, policy, deadline - 1, {}), 0)
        with self.store.transaction() as db:
            db.execute("DELETE FROM evidence")
        self.assertEqual(history.purge(self.store, policy, deadline, {}), 0)
        with self.store.transaction() as db:
            db.execute("INSERT INTO evidence VALUES ('batch',1,1,0,NULL,'receipt')")
        self.assertEqual(history.purge(self.store, policy, deadline, {}), 1)
        with self.store.snapshot() as db:
            for table in (
                "submissions",
                "batches",
                "tasks",
                "dependencies",
                "attempts",
                "executions",
                "evidence",
                "declarations",
                "batch_events",
            ):
                self.assertIsNone(db.execute(f"SELECT 1 FROM {table}").fetchone())

    def test_periodic_purge_recovers_after_failure(self):
        dispatcher = scheduler.Scheduler(self.store)
        dispatcher.load_settings = lambda: handoff_config.Settings(
            history=common.HistorySettings(2, 1, 3)
        )
        with (
            patch.object(scheduler, "monotonic", side_effect=[10, 189, 190]),
            patch.object(history, "purge", side_effect=[OSError, 0]) as purge,
            self.assertLogs(scheduler.LOG, "ERROR"),
        ):
            dispatcher.purge_due()
            dispatcher.purge_due()
            dispatcher.purge_due()
        self.assertEqual(purge.call_count, 2)

    def test_rollback_and_reopen(self):
        with self.assertRaises(sqlite3.IntegrityError), self.store.transaction() as db:
            self.publish(db)
            db.execute("INSERT INTO dependencies VALUES ('batch','first','missing')")
        with self.store.transaction() as db:
            self.assertEqual(
                db.execute("SELECT count(*) FROM submissions").fetchone(), (0,)
            )
            self.publish(db)
        with control_plane.Store(self.path).transaction() as db:
            self.assertEqual(db.execute("PRAGMA journal_mode").fetchone(), ("wal",))
            self.assertEqual(
                db.execute("SELECT id FROM tasks ORDER BY rank").fetchall(),
                [("second",), ("first",)],
            )
            self.assertEqual(
                db.execute("SELECT prerequisite FROM dependencies").fetchone(),
                ("first",),
            )

    def test_schema_refusal(self):
        for sql in (
            "DROP TABLE evidence",
            "UPDATE alembic_version SET version_num='unknown'",
        ):
            with self.store.transaction() as db:
                db.execute(sql)
            before = self.path.read_bytes()
            with self.assertRaises(control_plane.UnsupportedSchema):
                control_plane.Store(self.path)
            self.assertEqual(self.path.read_bytes(), before)

    def test_failed_initialization_rolls_back(self):
        path = self.path.with_name("new.sqlite3")
        from few_chat2agent.server.persistence import migrations

        with patch.object(migrations, "verify", side_effect=sqlite3.OperationalError):
            with self.assertRaises(sqlite3.OperationalError):
                control_plane.Store(path)
        control_plane.Store(path)

    def test_unversioned_data_is_preserved(self):
        path = self.path.with_name("legacy.sqlite3")
        with sqlite3.connect(path) as db:
            db.execute("CREATE TABLE legacy(id)")
            db.execute("INSERT INTO legacy VALUES (1)")
        db.close()
        before = path.read_bytes()
        with self.assertRaises(control_plane.UnsupportedSchema):
            control_plane.Store(path)
        self.assertEqual(path.read_bytes(), before)

    def test_invalid_snapshots(self):
        with self.store.transaction() as db:
            with self.assertRaises(ValueError):
                self.store.insert_batch(db, "batch", MANIFEST, {})
            with self.assertRaises(ValueError):
                self.store.insert_batch(
                    db, "batch", dict(MANIFEST, version=True), self.settings
                )
            self.assertEqual(
                db.execute("SELECT count(*) FROM submissions").fetchone(), (0,)
            )

    def test_contention(self):
        with (
            self.store.transaction(),
            patch.object(control_plane, "BUSY_SECONDS", 0.01),
        ):
            with self.assertRaisesRegex(sqlite3.OperationalError, "locked"):
                with self.store.transaction():
                    self.fail()

    def test_closed_attempt_rejects_late_first_declaration(self):
        with self.store.transaction() as db:
            self.publish(db)
            db.execute("""INSERT INTO attempts(id, submission_id, task_id, number, state)
                       VALUES ('one','batch','first',1,'running')""")
            control_plane.allocate_execution(db, "batch", "one")
            db.execute("UPDATE submissions SET cancelled=1")
        with self.assertRaises(control_plane.DeclarationConflict):
            self.store.record_declaration("batch", 1, json.dumps(RESULT))
        with self.store.transaction() as db:
            db.execute("UPDATE submissions SET cancelled=0")
            db.execute("UPDATE attempts SET state='unknown'")
        with self.assertRaises(control_plane.DeclarationConflict):
            self.store.record_declaration("batch", 1, json.dumps(RESULT))
        with self.store.transaction() as db:
            db.execute("UPDATE attempts SET state='running'")
            db.execute(
                "INSERT INTO evidence VALUES ('batch', 1, 0, 0, 'session', 'receipt')"
            )
        with self.assertRaises(control_plane.DeclarationConflict):
            self.store.record_declaration("batch", 1, json.dumps(RESULT))
        with self.store.transaction() as db:
            self.assertFalse(db.execute("SELECT * FROM declarations").fetchall())

    def test_concurrent_batch_local_allocation(self):
        with self.store.transaction() as db:
            self.publish(db)
            self.store.insert_batch(db, "other", MANIFEST, self.settings)
            for batch in ("batch", "other"):
                db.execute(
                    "INSERT INTO attempts(id,submission_id,task_id,number,state) VALUES (?,?,'first',1,'intent')",
                    (batch, batch),
                )

        def allocate(batch):
            with self.store.transaction() as db:
                return control_plane.allocate_execution(db, batch, batch)

        with ThreadPoolExecutor(4) as pool:
            ids = list(pool.map(allocate, ["batch"] * 8))
        self.assertEqual(sorted(ids), list(range(1, 9)))
        self.assertEqual(allocate("other"), 1)
        self.store = control_plane.Store(self.path)
        self.assertEqual(allocate("batch"), 9)
        with self.assertRaises(sqlite3.IntegrityError), self.store.transaction() as db:
            control_plane.allocate_execution(db, "batch", "other")

    def test_concurrent_replay_and_binding(self):
        with self.store.transaction() as db:
            self.publish(db)
            db.execute("""INSERT INTO attempts(id, submission_id, task_id, number, state)
                       VALUES ('one','batch','first',1,'running')""")
            control_plane.allocate_execution(db, "batch", "one")
        raw = json.dumps(RESULT)
        with ThreadPoolExecutor(2) as pool:
            list(
                pool.map(
                    self.store.record_declaration, ["batch"] * 2, [1] * 2, [raw] * 2
                )
            )
        with self.assertRaises(ValueError):
            self.store.record_declaration(
                "batch", 1, json.dumps(dict(RESULT, outcome="FAILED"))
            )
        with self.assertRaises(control_plane.DeclarationConflict):
            self.store.record_declaration("other", 1, raw)
        with self.store.transaction() as db:
            self.assertEqual(
                db.execute("SELECT outcome FROM declarations").fetchall(),
                [("WARNING",)],
            )
            self.assertEqual(
                db.execute("SELECT state FROM tasks WHERE id='second'").fetchone(),
                ("pending",),
            )
