"""Private service tests with temporary storage and no worker launch."""

import io
import json
import multiprocessing
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from fixture_bundle import prepare_bundle
from isolated_tests import control_root

from few_chat2agent import dispatch as cli
from few_chat2agent.client.transport import Client, ClientError
from few_chat2agent.server import service
from few_chat2agent.server.persistence import migrations
from few_chat2agent.server.persistence.control_plane import Store, allocate_execution
from few_chat2agent.shared import endpoint, resources
from few_chat2agent.shared import runtime as runtime_context
from few_chat2agent.shared.bundle import public_command
from few_chat2agent.shared.contracts.task_result import FunctionalResult
from few_chat2agent.shared.contracts.wire import (
    RESULT_ROUTE,
    ROUTE,
    Completion,
    Notice,
    ResultReceipt,
    Submission,
)
from few_chat2agent.worker.engines import handoff_config


class ServiceTests(unittest.TestCase):
    def setUp(self):
        root = control_root()
        self.data = root / "data"
        self.enterContext(
            patch.dict(os.environ, {runtime_context.RUNTIME_ROOT: str(root)})
        )
        self.assertEqual(runtime_context.commission_setup(lambda: True), self.data)
        self.project = root / "fixture"
        self.project.mkdir()
        self.path = self.data / endpoint.SOCKET
        self.client = Client(self.data)
        self.item = Submission(
            id="a" * 32,
            conversation=None,
            manifest=dict(
                type="few-chat2agent.batch-manifest",
                version=2,
                tasks=[dict(id="one", project=str(self.project), prompt="Test")],
            ),
        )
        self.enterContext(patch.object(resources, "checked_root", side_effect=Path))

    def start(self):
        process = multiprocessing.get_context("fork").Process(
            target=service.serve,
            args=(self.data, handoff_config.Settings),
            kwargs={"execute": False},
        )
        process.start()
        print(f"Fixture service PID {process.pid}", file=sys.stderr, flush=True)
        self.addCleanup(self.stop, process)
        for _ in range(100):
            if not process.is_alive():
                self.fail("Server exited")
            try:
                self.client.lookup(self.item.id)
            except ClientError as error:
                if str(error) == "Unknown submission ID":
                    return process
            else:
                return process
            time.sleep(0.02)
        self.fail("Service unavailable")

    def stop(self, process):
        if process.is_alive():
            process.terminate()
            process.join(5)
            if process.is_alive():
                process.kill()
                process.join(2)
                self.fail("Shutdown timed out")

    def test_systemd_readiness_after_socket_startup(self):
        address = str(self.data.parent / "notify")
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as receiver:
            receiver.bind(address)
            receiver.settimeout(3)
            with patch.dict(os.environ, NOTIFY_SOCKET=address):
                process = self.start()
            self.assertEqual(receiver.recv(256), b"READY=1")
            self.assertTrue(process.is_alive())
            self.assertTrue(self.path.is_socket())

    def test_explicit_instances(self):
        executable = public_command("batch", "lookup", self.item.id)
        roots = [self.data.parent, self.data.parent / "other"]
        roots[1].mkdir(mode=0o700)
        for root in roots:
            with patch.dict(os.environ, {runtime_context.RUNTIME_ROOT: str(root)}):
                self.data = runtime_context.commission_setup(lambda: True)
                self.client = Client()
                self.assertEqual(self.client.data, root / "data")
                self.start()
                self.assertTrue((self.data / endpoint.SOCKET).is_socket())
                self.assertTrue((self.data / endpoint.DATABASE).is_file())
                if root == roots[0]:
                    self.client.submit(self.item)
        for root, code in zip(roots, (0, 2)):
            result = subprocess.run(
                executable,
                env=dict(os.environ, FEW_CHAT2AGENT_RUNTIME_ROOT=str(root)),
                cwd=self.project,
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertEqual(result.returncode, code, result.stderr)
            if code:
                self.assertIn("Unknown submission ID", result.stderr)
            else:
                self.assertEqual(json.loads(result.stdout)["id"], self.item.id)
        invalid = subprocess.run(
            public_command("serve"),
            env=dict(os.environ, FEW_CHAT2AGENT_RUNTIME_ROOT=""),
            cwd=self.project,
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(invalid.returncode, 2)
        self.assertIn(runtime_context.RUNTIME_ROOT, invalid.stderr)

    def test_disconnect_restart_and_conflict(self):
        with self.assertRaises(ClientError):
            self.client.lookup(self.item.id)
        self.assertFalse(list(self.data.iterdir()))
        process = self.start()
        with self.assertRaisesRegex(ValueError, "already running"):
            with endpoint.namespace(self.data):
                self.fail()
        body = self.item.model_dump_json().encode()
        with endpoint.connect(self.path) as peer:
            peer.sendall(
                f"POST {ROUTE} HTTP/1.1\r\nHost: local\r\nContent-Length: {len(body)}\r\n\r\n".encode()
                + body
            )
            self.assertIn(b"200 OK", peer.recv(1024))
        process.kill()
        process.join(5)
        self.assertFalse(process.is_alive())
        self.assertTrue(self.path.exists())
        process = self.start()
        self.assertEqual(self.client.lookup(self.item.id).state, "pending")
        with ThreadPoolExecutor(4) as pool:
            receipts = list(pool.map(self.client.submit, [self.item] * 4))
        self.assertEqual(receipts, [receipts[0]] * 4)
        with self.assertRaisesRegex(ClientError, "different input"):
            self.client.submit(self.item.model_copy(update={"conversation": "b" * 32}))
        with self.assertRaises(ClientError) as busy:
            self.client.submit(self.item.model_copy(update={"id": "b" * 32}))
        self.assertEqual(busy.exception.code, 75)
        self.stop(process)
        self.assertFalse(self.path.exists())
        with Store(self.data / endpoint.DATABASE).transaction() as db:
            for table in ("submissions", "tasks", "claims"):
                self.assertEqual(
                    db.execute(f"SELECT count(*) FROM {table}").fetchone(), (1,)
                )
            self.assertEqual(
                json.loads(
                    db.execute("SELECT recovery FROM submissions").fetchone()[0]
                )["host_cap"],
                8,
            )

    def test_unsafe_and_live_sockets(self):
        self.path.symlink_to(self.project)
        with self.assertRaises(ValueError):
            with endpoint.namespace(self.data):
                self.fail()
        self.assertTrue(self.path.is_symlink())
        self.path.unlink()
        with socket.socket(socket.AF_UNIX) as live:
            live.bind(str(self.path))
            self.path.chmod(0o600)
            os.link(self.path, self.data / endpoint.WITNESS)
            for listening in (False, True):
                if listening:
                    live.listen()
                with self.assertRaises(ValueError):
                    with endpoint.namespace(self.data):
                        self.fail()
                self.assertTrue(self.path.exists())

    def test_reject_invalid_graph_and_partial_request(self):
        self.start()
        self.item.manifest["tasks"][0]["depends_on"] = ["one"]
        with self.assertRaisesRegex(ClientError, "Check manifest"):
            self.client.submit(self.item)
        with endpoint.connect(self.path) as peer:
            peer.sendall(
                b"POST /v1/submissions HTTP/1.1\r\nHost: local\r\nContent-Length: 500\r\n\r\n{"
            )
        with self.assertRaisesRegex(ClientError, "Unknown submission"):
            self.client.lookup(self.item.id)

    def test_cli_submit_and_lookup(self):
        self.start()
        manifest = self.data.parent / "manifest.json"
        manifest.write_text(json.dumps(self.item.manifest))
        out = io.StringIO()
        with (
            patch.object(cli.bundle, "public_command", return_value=["fixture"]),
            patch.object(cli.runtime_context, "bind", return_value=None),
            patch.object(
                cli.runtime_context, "coordination_path", return_value=self.data
            ),
            patch.dict(os.environ, {"FEW_CHAT2AGENT_CONVERSATION": "c" * 32}),
            redirect_stdout(out),
            redirect_stderr(io.StringIO()),
        ):
            self.assertEqual(
                cli.main(["batch", "submit", str(manifest), "--id", self.item.id]), 0
            )
            self.assertEqual(out.getvalue(), f"BATCH_ID={self.item.id}\n")
            out.seek(0)
            out.truncate()
            self.assertEqual(cli.main(["batch", "lookup", self.item.id]), 0)
            self.assertEqual(json.loads(out.getvalue())["state"], "pending")

    def test_pending_review_refused(self):
        self.start()
        self.client.submit(self.item)
        with self.assertRaisesRegex(ClientError, "Only completed"):
            self.client.review(self.item.id)

    def test_concurrent_notice_completion_is_exclusive(self):
        self.start()

        request = Notice(project="fixture", label="work", manual=True)
        token = self.client.action("/v1/notices", request).model_dump()["id"]

        def complete(_):
            try:
                self.client.action(
                    f"/v1/notices/{token}/end",
                    Completion(manual=True, exit_code=7, warning=True),
                )
            except ClientError as error:
                return error.code
            return 0

        with ThreadPoolExecutor(4) as pool:
            self.assertCountEqual(pool.map(complete, range(4)), [0, 3, 3, 3])
        self.assertEqual(
            self.client.read("/v1/monitor").model_dump()["active_count"], 0
        )

    def test_competing_admission(self):
        self.start()

        def submit(item):
            try:
                return self.client.submit(item).state
            except ClientError as error:
                return error.code

        other = self.item.model_copy(update={"id": "b" * 32})
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(submit, [self.item, other]))
        self.assertCountEqual(results, ["pending", 75])

    def test_refuse_legacy_and_unsupported_database(self):
        for name in ("locks", "tasks", "batches", "unexpected"):
            directory = self.data / name
            directory.mkdir()
            evidence = directory / "evidence"
            evidence.write_bytes(b"unresolved")
            with self.assertRaisesRegex(ValueError, "legacy"):
                service.serve(self.data)
            self.assertEqual(evidence.read_bytes(), b"unresolved")
            self.assertFalse((self.data / endpoint.DATABASE).exists())
            self.assertFalse(self.path.exists())
            evidence.unlink()
            directory.rmdir()
        path = self.data / endpoint.DATABASE
        store = Store(path)
        path.chmod(0o600)
        for revision in ("unknown", "v8", "v7", None):
            with store.transaction() as db:
                if revision is None:
                    db.execute("DROP TABLE alembic_version")
                    db.execute("PRAGMA user_version=7")
                else:
                    db.execute("UPDATE alembic_version SET version_num=?", (revision,))
            before = path.read_bytes()
            with self.assertRaisesRegex(ValueError, "Unsupported"):
                service.serve(self.data)
            self.assertEqual(before, path.read_bytes())
            self.assertFalse(self.path.exists())
            self.assertFalse((self.data / "backups").exists())

    def test_database_failure_prevents_manager_retry(self):
        path = self.data / endpoint.DATABASE
        with Store(path).transaction() as db:
            db.execute("UPDATE alembic_version SET version_num='unknown'")
        path.chmod(0o600)
        before = path.read_bytes()
        with patch.object(runtime_context, "coordination_path", return_value=self.data):
            self.assertEqual(service.main(), 78)
        self.assertEqual(path.read_bytes(), before)
        self.assertFalse(self.path.exists())
        self.assertFalse((self.data / "execution").exists())

    def test_namespace_excludes_competing_upgrade(self):
        path = self.data / endpoint.DATABASE
        with Store(path).transaction() as db:
            db.execute("INSERT INTO retired_batches VALUES ('held')")
        path.chmod(0o600)
        initial = migrations.current_head()
        scripts = self.data.parent / "migrations"
        shutil.copytree(Path(migrations.__file__).parent, scripts)
        config = migrations.configuration()
        config.set_main_option("script_location", str(scripts))
        (scripts / "versions" / "future.py").write_text(f"""
from alembic import op
from importlib import import_module

revision = "future"
down_revision = {initial!r}
initial = import_module("few_chat2agent.server.persistence.migrations.versions." + down_revision + "_initial_schema")
SCHEMA = initial.SCHEMA + ("CREATE TABLE history(id INTEGER PRIMARY KEY)",)

def upgrade():
    op.execute(SCHEMA[-1])
""")
        self.enterContext(
            patch.object(migrations, "configuration", return_value=config)
        )
        with endpoint.namespace(self.data):
            with self.assertRaisesRegex(ValueError, "already running"):
                service.serve(self.data)
            self.assertFalse((self.data / "backups").exists())
            self.assertFalse(self.path.exists())
        process = self.start()
        with self.assertRaisesRegex(ValueError, "already running"):
            service.serve(self.data)
        self.stop(process)
        with Store(path).snapshot() as db:
            self.assertEqual(
                db.execute("SELECT version_num FROM alembic_version").fetchone(),
                ("future",),
            )
            self.assertEqual(
                db.execute("SELECT * FROM retired_batches").fetchall(), [("held",)]
            )
        (backup,) = (self.data / "backups").iterdir()
        with closing(sqlite3.connect(backup)) as db:
            self.assertEqual(
                db.execute("SELECT * FROM retired_batches").fetchall(), [("held",)]
            )
            self.assertEqual(
                db.execute("SELECT * FROM alembic_version").fetchone(), (initial,)
            )

    def test_bad_socket_mode_and_missing_witness(self):
        with socket.socket(socket.AF_UNIX) as sock:
            sock.bind(str(self.path))
        self.path.chmod(0o600)
        with self.assertRaises(ValueError):
            service.serve(self.data)
        os.link(self.path, self.data / endpoint.WITNESS)
        self.path.chmod(0o666)
        with self.assertRaises(ValueError):
            service.serve(self.data)
        self.assertTrue(self.path.exists())

    def test_wire_validation(self):
        self.start()
        raw = self.item.model_dump_json().encode()
        for invalid in (
            raw.replace(b'"version":1', b'"version":true'),
            raw[:-1] + b',"version":1}',
            raw[:-1] + b',"extra":1}',
        ):
            with self.assertRaisesRegex(ClientError, "complete v1"):
                self.client.request(self.item.id, invalid)
        with self.assertRaisesRegex(ClientError, "Unknown submission"):
            self.client.lookup(self.item.id)

    def test_result_intake_and_supersession(self):
        result = FunctionalResult(
            type="few-chat2agent.functional-result",
            version=2,
            outcome="WARNING",
            summary="Fixture",
        )
        with self.assertRaisesRegex(ClientError, "Explicitly retry"):
            self.client.submit_result(self.item.id, 1, result)
        self.item.manifest["max_parallel"] = 20
        process = self.start()
        receipt = self.client.submit(self.item)
        self.assertEqual(receipt.max_parallel, 8)
        self.assertEqual(self.client.lookup(self.item.id), receipt)
        self.stop(process)
        store = Store(self.data / endpoint.DATABASE)
        with store.transaction() as db:
            db.execute("UPDATE claims SET barrier_boot='boot'")
            db.execute(
                """INSERT INTO attempts(id, submission_id, task_id, number, state,boot_id)
                          SELECT 'first', ?, 'one', 1, 'running',boot FROM local_worker""",
                (self.item.id,),
            )
            allocate_execution(db, self.item.id, "first")
        process = self.start()
        with self.assertRaisesRegex(ClientError, "stale"):
            self.client.submit_result(self.item.id, 99, result)
        raw = result.model_dump_json().encode()
        for invalid in ("0", "-1", "01", "1.0", "true", str(2**63)):
            with self.assertRaisesRegex(ClientError, "Invalid"):
                self.client._send(
                    RESULT_ROUTE.format(batch_id=self.item.id, execution_id=invalid),
                    raw,
                    ResultReceipt,
                    "",
                )
        path = self.data.parent / "result.json"
        path.write_bytes(raw)
        with (
            patch.object(cli.bundle, "public_command", return_value=["fixture"]),
            patch.object(cli.runtime_context, "bind", return_value=None),
            patch.object(
                cli.runtime_context, "coordination_path", return_value=self.data
            ),
            patch.dict(
                os.environ,
                FEW_CHAT2AGENT_BATCH_ID=self.item.id,
                FEW_CHAT2AGENT_EXECUTION_ID="1",
            ),
            redirect_stdout(io.StringIO()) as out,
            redirect_stderr(io.StringIO()),
        ):
            self.assertEqual(cli.main(["agent", "result", "submit", str(path)]), 0)
            receipt = ResultReceipt.model_validate_json(out.getvalue())
            out.seek(0)
            out.truncate()
            with patch("sys.stdin", io.TextIOWrapper(io.BytesIO(raw))):
                self.assertEqual(cli.main(["agent", "result", "submit"]), 0)
            self.assertEqual(ResultReceipt.model_validate_json(out.getvalue()), receipt)
            self.assertEqual(
                (receipt.batch_id, receipt.execution_id), (self.item.id, 1)
            )
        for body in (
            raw[:-1] + b',"version":2}',
            raw.replace(b"WARNING", b"UNKNOWN"),
            raw[:-1] + b',"attempt_id":"first"}',
            b" " * 65537,
        ):
            with self.assertRaises(ClientError):
                self.client._send(
                    RESULT_ROUTE.format(batch_id=self.item.id, execution_id=1),
                    body,
                    ResultReceipt,
                    "",
                )
        self.assertEqual(
            self.client.submit_result(self.item.id, 1, result).execution_id, 1
        )
        self.stop(process)
        process = self.start()
        self.assertEqual(
            self.client.submit_result(self.item.id, 1, result).execution_id, 1
        )
        with self.assertRaisesRegex(ClientError, "Conflicting"):
            self.client.submit_result(
                self.item.id, 1, result.model_copy(update={"summary": "Other"})
            )
        self.stop(process)
        with store.transaction() as db:
            db.execute("UPDATE attempts SET state='failed'")
            db.execute(
                "INSERT INTO evidence VALUES (?, 1, 1, 0, 'session', 'receipt')",
                (self.item.id,),
            )
            db.execute(
                """INSERT INTO attempts(id, submission_id, task_id, number, state,boot_id)
                          SELECT 'first-r2', ?, 'one', 2, 'running',boot FROM local_worker""",
                (self.item.id,),
            )
            allocate_execution(db, self.item.id, "first-r2")
        process = self.start()
        with self.assertRaisesRegex(ClientError, "stale"):
            self.client.submit_result(self.item.id, 1, result)

        def send(summary):
            try:
                self.client.submit_result(
                    self.item.id, 2, result.model_copy(update={"summary": summary})
                )
                return summary
            except ClientError as error:
                self.assertIn("Conflicting", str(error))
                return None

        with ThreadPoolExecutor(2) as pool:
            outcomes = list(pool.map(send, ["A", "B"]))
        self.assertEqual(outcomes.count(None), 1)
        self.stop(process)
        with store.transaction() as db:
            self.assertEqual(
                db.execute(
                    "SELECT attempt_id, summary FROM declarations JOIN executions USING(batch_id,execution_id)"
                ).fetchall(),
                [("first-r2", next(value for value in outcomes if value))],
            )
            self.assertEqual(
                db.execute("SELECT receipt FROM evidence").fetchall(), [("receipt",)]
            )
            self.assertEqual(
                db.execute("SELECT rank, state FROM tasks").fetchall(), [(1, "pending")]
            )
            self.assertEqual(
                db.execute("SELECT barrier_boot FROM claims").fetchall(), [("boot",)]
            )


class NullLifecycleTests(unittest.TestCase):
    def setUp(self):
        from few_chat2agent.deployment import setup as setup_bootstrap
        from few_chat2agent.deployment import systemd as setup_files
        from few_chat2agent.deployment import uninstall

        self.root = prepare_bundle(control_root() / "bundle")
        self.home = Path(os.environ["HOME"])
        self.directory = self.home / ".config/systemd/user"
        self.data = self.root / "data"
        self.config = self.root / "conf/few-chat2agent.jsonc"
        self.config.parent.mkdir(mode=0o700)
        self.config.write_bytes((self.root / "conf.samples/null.jsonc").read_bytes())
        self.run_command = subprocess.run
        self.processes = {}
        self.actions = []
        self.enterContext(
            patch.object(runtime_context, "bundle_root", return_value=self.root)
        )
        self.enterContext(
            patch.object(setup_bootstrap, "CONVENTION", self.root / "convention")
        )
        for module in (cli.bundle, setup_bootstrap, setup_files):
            self.enterContext(patch.object(module, "public_command", self.command))
        for module in (setup_bootstrap, setup_files, uninstall):
            self.enterContext(patch.object(module, "manager", self.manager))
        self.enterContext(
            patch.object(setup_bootstrap.subprocess, "run", self.requirements)
        )
        self.enterContext(
            patch("builtins.input", side_effect=AssertionError("Unexpected prompt"))
        )
        self.assertFalse(sys.stdin.isatty())
        self.assertFalse(sys.stderr.isatty())

    def command(self, *args):
        return [str(self.root / ".venv/bin/few-chat2agent"), *args]

    def requirements(self, command, **kwargs):
        if command[0] == "loginctl":
            self.assertEqual(command[3], "show-user")
            return subprocess.CompletedProcess(command, 0, stdout=b"no\n")
        self.assertEqual(command[1], "requirements")
        return subprocess.CompletedProcess(command, 0)

    def manager(self, action, *args, **kwargs):
        from few_chat2agent.deployment.systemd import BACKEND

        name = args[-1] if args else ""
        unit = self.directory / name
        link = self.directory / "default.target.wants" / name
        process = self.processes.get(name)
        if action == "show":
            fields = {
                arg.split("=")[1]: "" for arg in args if arg.startswith("--property=")
            }
            fields.update(
                FragmentPath=str(unit) if unit.is_file() else "",
                LoadState="loaded" if unit.is_file() else "not-found",
                Names=name,
                NeedDaemonReload="no",
                ActiveState="active" if process else "inactive",
                MainPID=str(process.pid if process else 0),
                UnitFileState=("enabled" if link.is_symlink() else "disabled")
                if unit.is_file()
                else "",
            )
            return "\n".join(f"{key}={value}" for key, value in fields.items())
        self.actions.append((action, name))
        if action == "enable":
            link.parent.mkdir(exist_ok=True)
            link.symlink_to(unit)
        elif action == "disable":
            link.unlink()
        elif action == "start":
            self.assertIsNone(process)
            address = str(self.root / "notify")
            with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as receiver:
                receiver.bind(address)
                receiver.settimeout(8)
                args = ("serve",) if name == BACKEND else ("bridge", "--service")
                env = dict(os.environ, NOTIFY_SOCKET=address, INVOCATION_ID="fixture")
                if name != BACKEND:
                    env["FEW_CHAT2AGENT_MANAGED_BRIDGE"] = "null"
                child = subprocess.Popen(
                    self.command(*args), env=env, stdin=subprocess.DEVNULL
                )
                self.addCleanup(self.terminate, child)
                self.processes[name] = child
                self.assertEqual(receiver.recv(32), b"READY=1")
            Path(address).unlink()
        elif action == "stop":
            self.terminate(self.processes.pop(name))
        else:
            self.assertEqual(action, "daemon-reload")

    def terminate(self, child):
        if child.poll() is None:
            child.terminate()
            try:
                self.assertEqual(child.wait(timeout=8), 0)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
                self.fail("Fixture service did not stop")

    def test_null_only_refusals(self):
        from few_chat2agent.shared import runtime_storage

        binding = self.home / runtime_storage.BINDING
        before = binding.read_bytes()
        original = self.config.read_bytes()
        for backend, bridge in (
            ("null", "desktop-commander"),
            ("codex", "null"),
            ("codex", "desktop-commander"),
            ("unknown", "null"),
            ("null", "unknown"),
        ):
            self.config.write_text(
                json.dumps(
                    dict(
                        type="few-chat2agent.config",
                        version=2,
                        backend=backend,
                        bridge=bridge,
                    )
                )
            )
            for command in ("setup", "start", "stop", "uninstall"):
                self.assertNotEqual(cli.main([command, "--null-only"]), 0)
        self.config.write_bytes(original)
        with patch.dict(os.environ, FEW_CHAT2AGENT_CHECKOUT=str(self.root)):
            self.assertNotEqual(cli.main(["setup", "--null-only"]), 0)
        with self.assertRaises(SystemExit):
            cli.main(["uninstall", "--purge", "--null-only"])
        self.assertNotEqual(cli.main(["uninstall"]), 0)
        self.assertFalse(self.actions)
        self.assertFalse(self.data.exists())
        self.assertEqual(binding.read_bytes(), before)
        runtime_context.commission_setup(lambda: True)
        before = binding.read_bytes()
        self.assertNotEqual(cli.main(["setup", "--null-only"]), 0)
        self.assertEqual(binding.read_bytes(), before)
        self.assertFalse(self.actions)

    def test_noninteractive_lifecycle(self):
        from few_chat2agent.deployment import setup
        from few_chat2agent.shared import runtime_storage

        binding = self.home / runtime_storage.BINDING
        before = binding.read_bytes()
        self.assertEqual(cli.main(["setup", "--null-only", "--dry-run"]), 0)
        self.assertEqual(binding.read_bytes(), before)
        self.assertFalse(self.data.exists())
        self.assertFalse(self.directory.exists())
        self.assertFalse(self.actions)
        self.assertEqual(cli.main(["setup", "--null-only"]), 0)
        self.assertEqual(json.loads(binding.read_bytes())["backend"], "null")
        self.assertEqual(json.loads(binding.read_bytes())["bridge"], "null")
        client = Client(self.data)
        self.assertTrue(client.quiescent(self.processes[setup.BACKEND].pid))
        project = Path("/tmp/null-project")
        project.mkdir()
        env = dict(os.environ, FEW_CHAT2AGENT_CONVERSATION="a" * 32)
        for args, code in ((["--backend", "codex"], 2), ([], 0)):
            result = self.run_command(
                self.command(
                    "run", str(project), *args, "--task", "Synthetic lifecycle"
                ),
                env=env,
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(result.returncode, code, result.stderr + result.stdout)
        self.assertIn("few-chat2agent.result-receipt", result.stdout)
        self.assertEqual(list(project.iterdir()), [])
        batch = result.stdout.splitlines()[0].split("=")[1]
        task = client.batch(batch).model_dump()["tasks"][0]
        self.assertEqual(task["result"]["kind"], "null")
        self.assertEqual(task["result"]["process_exit"], 0)
        self.assertEqual(task["status"], "succeeded")
        previous_pid = self.processes[setup.BACKEND].pid
        with patch.object(setup, "application_fingerprint", return_value="0" * 64):
            self.assertNotEqual(cli.main(["start", "--null-only"]), 0)
        self.assertEqual(self.processes[setup.BACKEND].pid, previous_pid)
        self.assertEqual(cli.main(["stop", "--null-only"]), 0)
        self.assertFalse(self.processes)
        actions = self.actions.copy()
        for name in ("model-catalog.json", "quota.json", "desktop-commander"):
            artifact = self.data / name
            artifact.touch()
            for command in ("setup", "start", "stop", "uninstall"):
                self.assertNotEqual(cli.main([command, "--null-only"]), 0)
            artifact.unlink()
        backup = (self.directory / setup.BRIDGE).with_suffix(".service.backup")
        backup.write_text(setup.render_unit(self.home))
        self.assertNotEqual(cli.main(["uninstall", "--null-only"]), 0)
        backup.unlink()
        self.assertEqual(self.actions, actions)
        with closing(sqlite3.connect(self.data / endpoint.DATABASE)) as db:
            db.execute("UPDATE tasks SET backend='codex'")
            db.commit()
        for command in ("setup", "start", "stop", "uninstall"):
            with redirect_stderr(io.StringIO()) as errors:
                self.assertNotEqual(cli.main([command, "--null-only"]), 0)
            self.assertIn("Non-null task history", errors.getvalue())
        with closing(sqlite3.connect(self.data / endpoint.DATABASE)) as db:
            db.execute("UPDATE tasks SET backend='null'")
            db.commit()
        self.assertEqual(self.actions, actions)
        backend = self.directory / setup.BACKEND
        legacy = setup.render_unit(
            self.home, service=setup.BACKEND, legacy_backend=True
        )
        backend.write_text(legacy)
        self.assertEqual(cli.main(["setup", "--null-only"]), 0)
        self.assertEqual(backend.with_suffix(".service.backup").read_text(), legacy)
        self.assertEqual(cli.main(["stop", "--null-only"]), 0)
        self.assertEqual(cli.main(["start", "--null-only"]), 0)
        self.assertEqual(cli.main(["uninstall", "--null-only"]), 0)
        self.assertFalse(self.processes)
        self.assertFalse(backend.exists())
        self.assertFalse((self.directory / setup.BRIDGE).exists())
        self.assertTrue(binding.exists())
        with closing(
            sqlite3.connect(
                (self.data / endpoint.DATABASE).as_uri() + "?mode=ro", uri=True
            )
        ) as db:
            self.assertEqual(
                db.execute("SELECT version_num FROM alembic_version").fetchone(),
                (migrations.current_head(),),
            )
