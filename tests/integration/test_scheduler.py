"""Private service, real subreaper and a disposable native executable."""

import io
import json
import multiprocessing
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import closing, redirect_stderr, redirect_stdout
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from isolated_tests import control_root

from few_chat2agent import dispatch as cli
from few_chat2agent.client import banner, monitor
from few_chat2agent.client.transport import Client, ClientError
from few_chat2agent.server import service
from few_chat2agent.server.api import application
from few_chat2agent.server.orchestration import (
    boot_recovery,
    history,
    notices,
    scheduler,
)
from few_chat2agent.server.persistence import control_plane, migrations, worker_identity
from few_chat2agent.server.persistence.control_plane import Store
from few_chat2agent.shared import endpoint
from few_chat2agent.shared import runtime as runtime_context
from few_chat2agent.shared.bundle import public_command
from few_chat2agent.shared.config import common
from few_chat2agent.shared.contracts.task_result import FunctionalResult, RunResult
from few_chat2agent.shared.contracts.wire import Notice, Submission
from few_chat2agent.shared.file_operations import locked_directory
from few_chat2agent.worker.engines import handoff_config

FIXTURE = r"""
import json, os, signal, sys, time, uuid
from pathlib import Path
if "--help" in sys.argv:
    print(" --json ")
    sys.exit()
from few_chat2agent.client.transport import Client
from few_chat2agent.shared.contracts.task_result import FunctionalResult, RunResult
mode = sys.stdin.readline().strip()
batch = os.environ["FEW_CHAT2AGENT_BATCH_ID"]
execution = int(os.environ["FEW_CHAT2AGENT_EXECUTION_ID"])
root = Path(os.environ["HOME"])
with (root/"started").open("a") as out:
    print(mode,flush=True,file=out)
if mode != "missing":
    identity = sys.argv[-2] if "resume" in sys.argv else str(uuid.uuid4())
    print(json.dumps(dict(type="thread.started", thread_id=identity)),flush=True)
print(json.dumps(dict(type="turn.started")),flush=True)
if mode in ("quota", "stale"):
    if mode == "stale":
        Client(root/"data").submit_result(batch, execution, FunctionalResult(
            type="few-chat2agent.functional-result",version=2,outcome="SUCCEEDED",summary=mode))
        (root/"omit").touch()
    limits = dict(limit_id="codex", primary=None, secondary=dict(
        window_minutes=10080, used_percent=100, resets_at=int(time.time())+30))
    print(json.dumps(dict(type="turn.failed", error=dict(message="limit",
        codexErrorInfo="usageLimitExceeded", rate_limits=limits))))
    sys.exit(1)
if mode == "hang":
    signal.signal(signal.SIGINT,signal.SIG_IGN)
    signal.signal(signal.SIGTERM,signal.SIG_IGN)
    while True:
        time.sleep(1)
if mode == "orphan":
    pid = os.fork()
    if not pid:
        os.setsid()
        os.close(1)
        time.sleep(4)
        (root/"orphan-done").touch()
        os._exit(0)
if mode == "pause" or (mode.startswith("Continue") and (root/"omit").exists()):
    while not (root/"release").exists() and not (Path.cwd()/"release").exists():
        time.sleep(.02)
outcome = "PARTIAL" if mode == "partial" or mode == "recover" and "-r" not in os.environ["FEW_CHAT2AGENT_ATTEMPT"] else "WARNING" if mode == "warn" else "SUCCEEDED"
result = FunctionalResult(type="few-chat2agent.functional-result",version=2,outcome=outcome,summary=mode)
if mode in ("instance", "minimal"):
    import subprocess
    from few_chat2agent.shared.bundle import public_command
    command = public_command("agent", "result", "submit")
    if mode == "minimal":
        import shutil
        assert shutil.which("few-chat2agent") == command[0]
        assert os.environ["PATH"].split(":") == [
            str(Path(command[0]).parent), str(root / ".bun/bin"),
            str(root / ".local/bin"), str(root / "node"), "/usr/bin", "/bin"]
        command[0] = "few-chat2agent"
    subprocess.run(command,
                   input=result.model_dump_json(), text=True, check=True, timeout=10)
elif mode != "native" and not (root/"omit").exists():
    Client(root/"data").submit_result(batch, execution,result)
print(json.dumps(dict(type="item.completed",item=dict(type="agent_message",text=result.model_dump_json()))))
print(json.dumps(dict(type="turn.completed")))
if mode == "failed":
    sys.exit(7)
"""


def settings():
    return handoff_config.Settings(
        orchestration=common.OrchestrationSettings(host_max_parallel=2),
        cancellation=common.CancellationSettings(0.1, 0.1),
    )


class SchedulerTests(unittest.TestCase):
    def setUp(self):
        self.root = control_root()
        # Resource validation rejects subtree binds such as /run.
        self.projects = Path("/tmp/projects")
        self.projects.mkdir(mode=0o700)
        self.data = self.root / "data"
        self.client = Client(self.data)
        self.batch = "a" * 32
        self.conversation = "b" * 32
        fake = self.root / "codex"
        fake.write_text(f"#!{sys.executable}\n" + FIXTURE)
        fake.chmod(0o700)
        self.enterContext(
            patch.dict(
                os.environ,
                dict(
                    PATH=f"{self.root}:/usr/bin",
                    TMPDIR=str(self.root),
                    HOME=str(self.root),
                    CODEX_HOME=str(self.root / "codex-home"),
                ),
                clear=True,
            )
        )
        self.enterContext(
            patch.dict(os.environ, FEW_CHAT2AGENT_RUNTIME_ROOT=str(self.root))
        )
        self.assertEqual(runtime_context.commission_setup(lambda: True), self.data)
        self.worker_command = scheduler.Scheduler.worker_command
        wrapper = """from few_chat2agent.worker import supervisor
import time
from pathlib import Path
from types import SimpleNamespace
def now():
    return time.time() + (120 if (Path.cwd().parents[3] / "advance").exists() else 0)
supervisor.time = SimpleNamespace(time=now, monotonic=time.monotonic, sleep=time.sleep)
original = supervisor.Supervisor.execute
def pause_before_retry(self, command, env, retry=False):
    if retry and (Path.cwd().parents[3] / "pause-retry").exists():
        (Path.cwd().parents[3] / "claimed").touch()
        while not self() and not (Path.cwd().parents[3] / "release").exists():
            time.sleep(.02)
    return original(self, command, env, retry)
supervisor.Supervisor.execute = pause_before_retry
supervisor.main()"""
        self.enterContext(
            patch.object(
                scheduler.Scheduler,
                "worker_command",
                return_value=[sys.executable, "-I", "-B", "-c", wrapper],
            )
        )
        clock = SimpleNamespace(
            time=lambda: time.time() + (120 if (self.root / "advance").exists() else 0)
        )
        self.enterContext(patch.object(scheduler, "time", clock))
        self.start()

    def start(self, load_settings=settings, *, method="fork"):
        process = multiprocessing.get_context(method).Process(
            target=service.serve, args=(self.data, load_settings)
        )
        process.start()
        print(f"Fixture service PID {process.pid}", file=sys.stderr, flush=True)
        self.process = process
        self.addCleanup(self.stop, process)

        def ready():
            try:
                self.client.lookup(self.batch)
            except ClientError as error:
                return str(error) == "Unknown submission ID"
            return True

        self.wait(ready)

    def stop(self, process):
        if process.is_alive():
            process.terminate()
            process.join(4)
            if process.is_alive():
                process.kill()
                process.join(2)
                self.fail("Service shutdown timed out")

    def wait(self, condition):
        for _ in range(250):
            if condition():
                return
            time.sleep(0.04)
        self.fail(
            f"Timeout: {[p.read_text() for p in self.data.glob('execution/*/*/log')]}"
        )

    def submit(self, *items, parallel=2):
        tasks = []
        for key, mode, parents, project in items:
            root = self.projects / project
            root.mkdir(exist_ok=True)
            tasks.append(
                dict(id=key, prompt=mode + "\n", project=str(root), depends_on=parents)
            )
        self.client.submit(
            Submission(
                id=self.batch,
                conversation=self.conversation,
                manifest=dict(
                    type="few-chat2agent.batch-manifest",
                    version=2,
                    max_parallel=parallel,
                    tasks=tasks,
                ),
            )
        )

    def state(self, state):
        self.wait(lambda: self.client.lookup(self.batch).state == state)

    def query(self, sql):
        with closing(
            sqlite3.connect(f"file:{self.data / endpoint.DATABASE}?mode=ro", uri=True)
        ) as db:
            return db.execute(sql).fetchall()

    def command(self, *args, code=0):
        with (
            patch.object(
                cli.runtime_context, "coordination_path", return_value=self.data
            ),
            patch.dict(os.environ, FEW_CHAT2AGENT_CONVERSATION=self.conversation),
            redirect_stdout(io.StringIO()) as out,
            redirect_stderr(io.StringIO()) as err,
        ):
            self.assertEqual(cli.main(args), code, err.getvalue())
        return out.getvalue()

    def test_uninstall_gate_and_backend_identity(self):

        self.assertTrue(self.client.quiescent(self.process.pid))
        with self.assertRaises(ClientError):
            self.client.quiescent(self.process.pid + 1)
        with locked_directory(self.data / "execution"):
            with self.assertRaisesRegex(
                ClientError, "Admission temporarily unavailable"
            ):
                self.submit(("one", "pause", [], "project"))
            self.assertTrue(self.client.quiescent(self.process.pid))

    def test_setup_live_backend_restart(self):
        from few_chat2agent.deployment import setup

        directory = self.root / ".config/systemd/user"
        directory.mkdir(parents=True)
        for name in setup.SERVICES:
            (directory / name).write_text(setup.render_unit(self.root, service=name))
        actions = []

        def manager(action, name):
            actions.append((action, name))
            self.assertEqual(name, setup.BACKEND)
            with self.assertRaises(BlockingIOError):
                with locked_directory(self.data / "execution", nonblocking=True):
                    self.fail("Execution gate released during restart")
            if action == "stop":
                self.stop(self.process)
            elif action == "start":
                # A manager launches independently, without inheriting setup locks.
                self.start(method="spawn")
            else:
                self.fail(action)

        def preflight(path, home, **kwargs):
            active = path.name == setup.BRIDGE or self.process.is_alive()
            pid = os.getpid() if path.name == setup.BRIDGE else self.process.pid
            return (
                path.read_bytes(),
                path.stat(),
                dict(
                    MainPID=str(pid if active else 0),
                    ActiveState="active" if active else "inactive",
                    UnitFileState="enabled",
                ),
            )

        with patch.object(
            application, "application_fingerprint", return_value="0" * 64
        ):
            self.stop(self.process)
            self.start()
        with (
            patch.object(setup, "unit_preflight", side_effect=preflight),
            patch.object(setup, "manager", side_effect=manager),
            patch.object(setup, "confirm_restart", return_value=True) as confirm,
        ):
            status = self.client.setup_status(self.process.pid)
            self.assertEqual(status.revision, migrations.current_head())
            with self.assertRaises(ClientError):
                self.client.setup_status(self.process.pid + 1)
            setup.install_service(directory, self.root, dry_run=True)
            self.assertEqual(actions, [])
            setup.install_service(directory, self.root)
            setup.install_service(directory, self.root)
            confirm.assert_called_once_with([setup.BACKEND])
            self.assertEqual(
                actions, [("stop", setup.BACKEND), ("start", setup.BACKEND)]
            )

    def minimal_path(self):
        self.stop(self.process)
        self.enterContext(patch.dict(os.environ, PATH="/usr/bin:/bin"))
        nvm = self.root / ".nvm"
        nvm.mkdir()
        (nvm / "nvm.sh").write_text('export PATH="$HOME/node:$PATH"\n')
        local = self.root / ".local/bin"
        local.mkdir(parents=True)
        (self.root / "codex").rename(local / "codex")
        foreign = local / "few-chat2agent"
        foreign.write_text("#!/bin/sh\nexit 99\n")
        foreign.chmod(0o700)
        return local

    def test_minimal_path_result_submission(self):
        self.minimal_path()
        self.start()
        self.submit(("a", "minimal", [], "one"))
        self.state("succeeded")
        self.assertEqual(self.query("SELECT count(*) FROM declarations"), [(1,)])

    def test_toolchain_error_diagnostic_is_sanitized(self):
        self.minimal_path()
        (self.root / ".nvm/nvm.sh").write_text("echo secret-diagnostic >&2\nreturn 1\n")
        self.start()
        self.submit(("a", "secret-input", [], "one"))
        self.state("failed")
        (log,) = self.data.glob("execution/*/*/log")
        self.assertIn(
            "Supervisor preparation failed: Check native toolchain", log.read_text()
        )
        self.assertNotIn("secret", log.read_text())
        self.assertFalse((self.root / "started").exists())

    def test_missing_executable_preparation(self):
        local = self.minimal_path()
        (local / "codex").chmod(0o600)
        self.start()
        self.submit(("a", "secret-input", [], "one"))
        self.state("failed")
        result = self.client.batch(self.batch).model_dump()["tasks"][0]["result"]
        self.assertEqual(result["kind"], "infrastructure_error")
        self.assertEqual(result["stage"], "prepare")
        self.assertEqual(result["exit_code"], 2)
        self.assertIsNone(result["process_exit"])
        self.assertFalse((self.root / "started").exists())
        self.assertEqual(self.query("SELECT count(*) FROM declarations"), [(0,)])
        (log,) = self.data.glob("execution/*/*/log")
        self.assertIn(
            "Required executable codex missing after toolchain preparation",
            log.read_text(),
        )
        self.assertNotIn("secret-input", log.read_text())

    def test_instance_worker_submission(self):
        self.stop(self.process)
        instance = self.root / "instance"
        instance.mkdir(mode=0o700)
        self.enterContext(
            patch.dict(os.environ, {runtime_context.RUNTIME_ROOT: str(instance)})
        )
        self.data = runtime_context.commission_setup(lambda: True)
        self.client = Client()
        self.start()
        self.submit(("a", "instance", [], "one"))
        self.state("succeeded")
        self.assertEqual(self.query("SELECT count(*) FROM declarations"), [(1,)])
        self.assertFalse(
            any((self.data / name).exists() for name in ("tasks", "locks", "batches"))
        )
        self.assertEqual(len(list(self.data.glob("execution/*/*/log"))), 1)
        self.assertFalse((self.root / "data/execution" / self.batch).exists())

    def test_session_exclusion_and_project_identity(self):
        self.submit(("a", "pause", [], "one"))
        self.wait(lambda: self.query("SELECT count(*) FROM session_leases") == [(1,)])
        session = self.query("SELECT session_id FROM session_leases")[0][0]
        other = self.projects / "other"
        other.mkdir()
        self.command("run", str(other), "--resume", session, "--task", "ok", code=75)
        self.assertEqual(self.query("SELECT count(*) FROM submissions"), [(1,)])
        project = self.projects / "one"
        project.rename(self.projects / "original")
        project.mkdir()
        with self.assertRaises(ClientError):
            self.client.abort(self.batch, self.conversation, [str(project)])
        self.assertEqual(self.query("SELECT cancelled FROM submissions"), [(0,)])
        project.rmdir()
        (self.projects / "original").rename(project)
        (self.root / "release").touch()
        self.state("succeeded")
        self.assertEqual(self.query("SELECT count(*) FROM session_leases"), [(0,)])

    def use_null(self):
        self.stop(self.process)
        (self.root / "codex").unlink()
        conf = self.root / "conf"
        conf.mkdir(exist_ok=True)
        (conf / "few-chat2agent.jsonc").write_text(
            json.dumps(
                dict(
                    type="few-chat2agent.config",
                    version=2,
                    backend="null",
                    bridge="null",
                )
            )
        )
        self.start(handoff_config.load)

    def test_null_cli_and_monitor(self):
        # Exercise the installed private module directly, without the clock wrapper.
        with patch.object(scheduler.Scheduler, "worker_command", self.worker_command):
            self.use_null()
        project = self.projects / "synthetic"
        project.mkdir()
        (project / "original").write_text("preserved")
        result = subprocess.run(
            public_command("run", str(project), "--task", "touch forbidden"),
            env=dict(os.environ, FEW_CHAT2AGENT_CONVERSATION=self.conversation),
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("Synthetic null", result.stdout)
        self.assertIn("few-chat2agent.result-receipt", result.stdout)
        self.assertNotIn("FEW_CHAT2AGENT_SESSION_ID", result.stdout)
        self.assertEqual(list(project.iterdir()), [project / "original"])
        self.assertEqual((project / "original").read_text(), "preserved")
        batch = result.stdout.splitlines()[0].split("=")[1]
        row = self.client.batch(batch).model_dump()["tasks"][0]
        self.assertEqual(row["status"], "succeeded")
        self.assertEqual(row["result"]["kind"], "null")
        self.assertEqual(row["result"]["process_exit"], 0)
        self.assertIsNone(row["result"]["model_settings"])
        self.assertNotIn("session_id", row)
        self.assertIn("Synthetic", row["result"]["functional"]["summary"])
        self.assertEqual(
            self.query("SELECT session_id,exit_code,capture_failed FROM evidence"),
            [(None, 0, 0)],
        )
        self.assertEqual(self.query("SELECT count(*) FROM session_leases"), [(0,)])
        self.assertEqual(self.query("SELECT count(*) FROM declarations"), [(1,)])
        self.assertEqual(
            self.query("SELECT count(*) FROM artifacts WHERE name='metadata'"), [(0,)]
        )
        view = self.client.read("/v1/monitor").model_dump()
        self.assertEqual(view["tasks"][0]["mode"], "Null")
        self.assertEqual(view["quota"]["status"], "Not implemented")
        self.assertIn("Not implemented", self.command("models", "status"))
        output = io.StringIO()
        banner.show_catalog(output)
        self.assertEqual(output.getvalue(), "Model catalog: Not implemented\n")
        self.command("models", "refresh", code=2)
        self.assertEqual(self.query("SELECT count(*) FROM caches"), [(0,)])
        self.command(
            "run",
            str(project),
            "--resume",
            "01234567-89ab-4def-8123-0123456789ab",
            "--task",
            "resume",
            code=2,
        )
        self.assertEqual(self.query("SELECT count(*) FROM submissions"), [(1,)])

    def test_null_dag_and_replay(self):
        self.use_null()
        self.submit(("a", "ignored", [], "one"), ("b", "ignored", ["a"], "two"))
        self.state("succeeded")
        rows = self.client.batch(self.batch).model_dump()["tasks"]
        self.assertEqual([row["execution_id"] for row in rows], [1, 2])
        self.assertEqual([row["status"] for row in rows], ["succeeded", "succeeded"])
        for (raw,) in self.query("SELECT receipt FROM evidence"):
            receipt = json.loads(raw)
            self.assertIs(receipt["quiescent"], True)
            self.assertIsNone(receipt["session"])
        declaration = FunctionalResult.model_validate(rows[0]["result"]["functional"])
        self.client.submit_result(self.batch, 1, declaration)
        with self.assertRaises(ClientError):
            self.client.submit_result(
                self.batch, 1, declaration.model_copy(update={"summary": "conflict"})
            )
        self.assertEqual(self.query("SELECT count(*) FROM declarations"), [(2,)])
        self.stop(self.process)
        self.start(handoff_config.load)
        self.assertEqual(self.client.batch(self.batch).model_dump()["tasks"], rows)

    def test_null_failed_submission(self):
        from few_chat2agent.worker.engines.backends import get_backend

        self.use_null()
        project = self.projects / "one"
        project.mkdir()
        engine = get_backend("null")
        env = dict(
            os.environ,
            FEW_CHAT2AGENT_BATCH_ID=self.batch,
            FEW_CHAT2AGENT_EXECUTION_ID="1",
        )
        command, capture = engine.command(
            engine.executable(),
            project,
            None,
            env,
            lambda: 0,
            scoped=False,
            settings=handoff_config.load(),
        )
        self.assertFalse(capture)
        result = engine.execute(
            command, project, env, self.root / "task", None, lambda: 0, None
        )
        self.assertNotEqual(result.process_exit, 0)
        self.assertEqual(result.exit_code, result.process_exit)
        self.assertEqual(self.query("SELECT count(*) FROM declarations"), [(0,)])
        self.assertEqual(list(project.iterdir()), [])

    def test_null_override_and_provider_failure(self):
        (self.root / "codex").unlink()
        project = self.projects / "one"
        project.mkdir()
        self.assertIn(
            "Synthetic null",
            self.command("run", str(project), "--backend", "null", "--task", "ignored"),
        )
        self.command("run", str(project), "--task", "missing provider", code=2)
        self.assertEqual(self.query("SELECT count(*) FROM declarations"), [(1,)])
        self.assertEqual(
            self.query("SELECT state FROM tasks ORDER BY rowid"),
            [("succeeded",), ("failed",)],
        )

    def test_direct_and_scoped_commands(self):
        project = self.projects / "one"
        project.mkdir()
        output = self.command("run", str(project), "--task", "warn")
        task = output.splitlines()[0].split("=")[1]
        self.assertIn("FEW_CHAT2AGENT_SESSION_ID=", output)
        self.assertIn("FEW_CHAT2AGENT_EXIT_CODE=0", output)
        status = json.loads(self.command("tasks", str(project), "status", "task", task))
        self.assertEqual((status["status"], status["exit_code"]), ("finished", 0))
        self.assertEqual(
            json.loads(self.command("tasks", str(project), "list"))["tasks"], []
        )
        self.command("tasks", str(project), "abort", "batch", task, code=2)
        self.command("run", str(project), "--task", "native", code=1)
        self.assertEqual(self.query("SELECT count(*) FROM declarations"), [(1,)])
        self.assertFalse(
            any((self.data / name).exists() for name in ("tasks", "locks", "batches"))
        )

    def test_batch_cli_recovery_and_monitor(self):
        self.submit(
            ("a", "recover", [], "one"),
            ("b", "ok", ["a"], "one"),
            ("c", "warn", [], "two"),
        )
        self.state("blocked")
        primary = str(self.projects / "one")
        other = str(self.projects / "two")
        self.command("tasks", primary, "status", "batch", self.batch, code=2)
        report = json.loads(
            self.command(
                "tasks",
                primary,
                "status",
                "batch",
                self.batch,
                "--batch-project",
                other,
            )
        )
        self.assertEqual(report["tasks"][1]["blocked_by"], ["a"])
        self.assertEqual(report["tasks"][0]["functional_outcome"], "PARTIAL")
        self.assertEqual(report["tasks"][2]["status"], "warning")
        with patch.object(
            cli.runtime_context, "coordination_path", return_value=self.data
        ):
            snapshot = monitor.snapshot()
        self.assertEqual(snapshot.active_count, 0)
        self.assertEqual(snapshot.batches[0].done, 3)
        self.assertEqual(snapshot.batches[0].status, "blocked")
        self.assertEqual(self.query("SELECT count(*) FROM claims"), [(0,)])
        self.assertEqual(self.query("SELECT reviewed_at FROM submissions"), [(None,)])
        receipt = json.loads(self.command("batch", "review", self.batch))
        self.assertEqual(self.client.review(self.batch).model_dump(), receipt)
        self.assertEqual(
            self.client.batch(self.batch).reviewed_at, receipt["reviewed_at"]
        )
        # A terminal receipt can be committed before its supervisor exits.
        # Test consent only after the recorded workers have actually stopped.
        workers = self.query("SELECT pid,start_ticks,boot_id FROM attempts")
        self.assertEqual(len(workers), 2)
        self.wait(lambda: not any(scheduler.verified(*worker) for worker in workers))
        args = (
            "batch",
            "resume",
            self.batch,
            "--retry-failed",
            "--project",
            primary,
            "--project",
            other,
        )
        self.command(*args, code=2)
        self.command(*args, "--accept-partial", "a", "--resolved-blocked", "b", code=2)
        self.stop(self.process)
        self.start(handoff_config.Settings)
        self.command(*args, "--accept-partial", "a", code=2)
        self.assertEqual(
            self.query("SELECT completed_at FROM submissions"),
            [(report["completed_at"],)],
        )
        self.stop(self.process)
        self.start()
        self.assertEqual(self.query("SELECT count(*) FROM attempts"), [(2,)])
        self.command(*args, "--accept-partial", "a")
        report = json.loads(self.command("batch", "status", self.batch))
        self.assertEqual(report["status"], "warning")
        self.assertIsNone(report["reviewed_at"])
        self.assertGreater(report["completed_at"], receipt["reviewed_at"])
        self.assertEqual(
            self.query(
                "SELECT kind FROM batch_events WHERE kind IN ('reviewed','reopened','completed') ORDER BY id"
            ),
            [("completed",), ("reviewed",), ("reopened",), ("completed",)],
        )
        self.assertEqual(report["tasks"][0]["attempt_history"][0]["status"], "partial")
        self.assertTrue(report["tasks"][0]["attempt_id"].endswith("-r2"))
        self.assertEqual(self.query("SELECT count(*) FROM attempts"), [(4,)])
        self.assertEqual(self.query("SELECT count(*) FROM declarations"), [(3,)])
        self.assertEqual(self.query("SELECT outcome FROM recoveries"), [("partial",)])
        self.assertEqual(self.query("SELECT count(*) FROM claims"), [(0,)])
        self.stop(self.process)
        with closing(sqlite3.connect(self.data / endpoint.DATABASE)) as db, db:
            db.execute("UPDATE submissions SET completed_at=1")
        self.start()
        self.assertEqual(self.query("SELECT count(*) FROM recoveries"), [(0,)])
        self.assertEqual(self.query("SELECT count(*) FROM artifacts"), [(0,)])

    def test_startup_purge_and_artifact_safety(self):
        self.submit(("a", "ok", [], "one"))
        self.state("succeeded")
        self.stop(self.process)
        project = self.projects / "one" / "keep"
        project.write_text("external")
        directory = next(self.data.glob("execution/*/*"))
        (directory / "prompt").unlink()
        (directory / "prompt").symlink_to(project)
        (directory / "foreign").write_text("keep")
        with closing(sqlite3.connect(self.data / endpoint.DATABASE)) as db, db:
            db.execute("UPDATE submissions SET completed_at=1")
        self.start()
        self.assertEqual(self.query("SELECT count(*) FROM submissions"), [(0,)])
        self.assertEqual(self.query("SELECT count(*) FROM batch_events"), [(0,)])
        self.assertEqual(self.query("SELECT name FROM artifacts"), [("prompt",)])
        self.assertEqual(project.read_text(), "external")
        self.assertTrue((directory / "prompt").is_symlink())
        self.assertTrue((directory / "foreign").exists())
        self.assertFalse((directory / "metadata").exists())
        self.assertFalse((directory / "log").exists())
        with self.assertRaisesRegex(ClientError, "retired"):
            self.submit(("a", "ok", [], "one"))

    def test_direct_session_resume(self):
        project = self.projects / "one"
        project.mkdir()
        identity = "01234567-89ab-4def-8123-0123456789ab"
        args = ("run", str(project), "--resume", identity, "--task", "warn")
        self.command(*args, code=2)
        self.assertFalse((self.root / "started").exists())
        sessions = self.root / "codex-home/sessions/2026/12/30"
        sessions.mkdir(parents=True)
        (sessions / f"rollout-fixture-{identity}.jsonl").write_text(
            json.dumps(dict(type="session_meta", payload=dict(id=identity))) + "\n"
        )
        output = self.command(*args)
        self.assertIn("FEW_CHAT2AGENT_SESSION_ID=" + identity, output)
        self.assertEqual(
            self.query("SELECT session_id FROM evidence WHERE session_id IS NOT NULL"),
            [(identity,)],
        )
        self.assertEqual(self.query("SELECT count(*) FROM session_leases"), [(0,)])

    def test_scoped_abort_and_monitor(self):
        project = self.projects / "one"
        project.mkdir()
        item = Submission(
            id=self.batch,
            conversation=self.conversation,
            direct=True,
            manifest=dict(
                type="few-chat2agent.batch-manifest",
                version=2,
                tasks=[dict(id="direct", project=str(project), prompt="hang\n")],
            ),
        )
        self.client.submit(item)
        self.wait(lambda: (self.root / "started").exists())
        tasks = json.loads(self.command("tasks", str(project), "list"))["tasks"]
        self.assertEqual(tasks[0]["id"], self.batch)
        self.assertEqual(tasks[0]["status"], "running")
        self.assertEqual(
            self.client.read("/v1/monitor").model_dump()["active_count"], 1
        )
        self.command("tasks", str(project), "abort", "task", self.batch)
        self.state("aborted")
        self.assertEqual(
            self.client.read("/v1/monitor").model_dump()["active_count"], 0
        )
        self.assertEqual(self.query("SELECT count(*) FROM barriers"), [(0,)])

    def test_catalog_commands(self):
        from datetime import UTC, datetime

        home = self.root / "codex-home"
        home.mkdir()
        source = home / "models_cache.json"
        source.write_text(
            json.dumps(
                dict(
                    fetched_at=datetime.now(UTC).isoformat(),
                    client_version="0.169.0",
                    models=[
                        dict(
                            slug="fixture-model",
                            visibility="list",
                            supported_reasoning_levels=[dict(effort="medium")],
                            default_reasoning_level="medium",
                        )
                    ],
                )
            )
        )
        cache_file = self.data / "model-catalog.json"

        def render():
            output = io.StringIO()
            banner.show_catalog(output)
            self.assertFalse(cache_file.exists())
            self.assertNotIn("Resource temporarily unavailable", output.getvalue())
            return output.getvalue()

        with (
            self.assertRaisesRegex(ValueError, "already running"),
            endpoint.namespace(self.data),
        ):
            pass
        self.assertIn("fixture-model", render())
        self.assertEqual(
            self.command("models", "status"), self.command("models", "refresh")
        )
        self.assertIn("fixture-model", self.command("models", "status"))
        cache = "SELECT payload FROM caches WHERE name='models'"
        before = self.query(cache)
        source.write_text("{")
        self.command("models", "refresh", code=2)
        self.assertIn("fixture-model", self.command("models", "status"))
        self.assertEqual(self.query(cache), before)

    def test_banner_stale_refresh_and_retention(self):
        from datetime import UTC, datetime, timedelta

        from few_chat2agent.server.orchestration import catalog

        home = self.root / "codex-home"
        home.mkdir()
        source = home / "models_cache.json"
        now = datetime.now(UTC)
        old = now - timedelta(days=2)

        def write(stamp, slug):
            source.write_text(
                json.dumps(
                    dict(
                        fetched_at=stamp.isoformat(),
                        client_version="fixture",
                        models=[
                            dict(
                                slug=slug,
                                visibility="list",
                                supported_reasoning_levels=[],
                                default_reasoning_level=None,
                            )
                        ],
                    )
                )
            )

        def render():
            output = io.StringIO()
            banner.show_catalog(output)
            self.assertFalse((self.data / "model-catalog.json").exists())
            return output.getvalue()

        self.assertIn("Unavailable", render())
        cache = "SELECT payload FROM caches WHERE name='models'"
        self.assertEqual(self.query(cache), [])
        self.stop(self.process)
        write(old, "old-model")
        with patch.object(catalog, "datetime", wraps=datetime) as clock:
            clock.now.return_value = old
            self.start()
            self.assertIn("old-model", render())
        self.stop(self.process)
        self.start()
        before = self.query(cache)
        self.assertIn("(stale)", self.command("models", "status"))
        for raw in (None, "{", source.read_text()):
            if raw is None:
                source.unlink()
            else:
                source.write_text(raw)
            output = render()
            self.assertIn("old-model", output)
            self.assertIn("(stale)", output)
            self.assertIn("refresh unavailable", output)
            self.assertEqual(self.query(cache), before)
        write(now, "new-model")
        output = render()
        self.assertIn("+ new-model", output)
        self.assertIn("- old-model", output)
        self.assertNotIn("(stale)", output)
        self.assertNotEqual(self.query(cache), before)
        self.assertIn("new-model", self.command("models", "status"))

    def test_banner_offline_and_socket_identity(self):
        from datetime import UTC, datetime

        home = self.root / "codex-home"
        home.mkdir()
        source = home / "models_cache.json"
        source.write_text(
            json.dumps(
                dict(
                    fetched_at=datetime.now(UTC).isoformat(),
                    client_version="fixture",
                    models=[
                        dict(
                            slug="offline",
                            visibility="list",
                            supported_reasoning_levels=[],
                            default_reasoning_level=None,
                        )
                    ],
                )
            )
        )
        self.stop(self.process)
        before = {path: path.stat().st_mtime_ns for path in self.root.rglob("*")}
        output = io.StringIO()
        banner.show_catalog(output)
        self.assertIn("offline", output.getvalue())
        self.assertEqual(
            before, {path: path.stat().st_mtime_ns for path in self.root.rglob("*")}
        )
        (self.data / endpoint.SOCKET).touch()
        output = io.StringIO()
        banner.show_catalog(output)
        self.assertIn("Unavailable", output.getvalue())
        self.assertNotIn("offline", output.getvalue())

    def test_banner_unresponsive_service(self):
        self.stop(self.process)
        with endpoint.listener(self.data):
            output = io.StringIO()
            started = time.monotonic()
            banner.show_catalog(output)
            self.assertLess(time.monotonic() - started, 2)
            self.assertIn("service unavailable", output.getvalue())
            self.assertIn("gpt-6.2-sol", output.getvalue())
            self.assertIn("medium", output.getvalue())
            self.assertFalse((self.data / "model-catalog.json").exists())

    def test_batch_run_and_notices(self):
        project = self.projects / "work"
        project.mkdir()
        manifest = self.root / "manifest"
        manifest.write_text(
            json.dumps(
                dict(
                    type="few-chat2agent.batch-manifest",
                    version=2,
                    tasks=[dict(id="one", project=str(project), prompt="failed\n")],
                )
            )
        )
        self.assertIn("BATCH_ID=", self.command("batch", "run", str(manifest), code=7))
        token = self.command("manual", "start", "test", "work").strip()
        self.assertIn("🤖 1", self.command("manual", "status"))
        self.command("notify", "end", token, "0", code=3)
        self.assertIn(
            "WARN", self.command("manual", "end", token, "7", "--outcome", "warning")
        )
        self.assertEqual(
            self.query("SELECT exit_code,outcome FROM notices"), [(7, "warning")]
        )
        self.assertIn("🤖 0", self.command("manual", "status"))
        self.assertIn("No pending", self.command("cancel-quota-wait", "--all"))
        token = self.command("notify", "start", "test", "work").strip()
        self.command("manual", "end", token, "0", code=3)
        self.assertIn("END", self.command("notify", "end", token, "0"))

    def test_parallel_cap_and_resource_order(self):
        self.submit(
            ("a", "pause", [], "one"),
            ("b", "ok", [], "one"),
            ("c", "pause", [], "two"),
            ("d", "ok", [], "three"),
            parallel=4,
        )
        self.wait(lambda: self.query("SELECT count(*) FROM session_leases") == [(2,)])
        self.assertEqual(
            self.query("SELECT task_id FROM attempts ORDER BY rowid"), [("a",), ("c",)]
        )
        (self.projects / "two" / "release").touch()
        self.wait(
            lambda: (
                self.query("SELECT state FROM tasks WHERE id='d'") == [("succeeded",)]
            )
        )
        (self.root / "release").touch()
        self.state("succeeded")
        self.assertEqual(
            self.query("SELECT task_id FROM attempts ORDER BY rowid"),
            [("a",), ("c",), ("d",), ("b",)],
        )

    def test_snapshot_and_reservation_between_tasks(self):
        self.submit(
            ("a", "ok", [], "one"),
            ("b", "pause", ["a"], "two"),
            ("c", "ok", ["b"], "three"),
        )
        self.wait(
            lambda: self.query("SELECT state FROM tasks WHERE id='b'") == [("running",)]
        )
        self.assertEqual(self.query("SELECT count(*) FROM claims"), [(3,)])
        for project in ("one", "three"):
            self.command("run", str(self.projects / project), "--task", "ok", code=75)
        self.assertEqual(self.query("SELECT count(*) FROM submissions"), [(1,)])
        self.assertEqual(
            self.query("SELECT state FROM tasks WHERE id='c'"), [("pending",)]
        )
        (self.root / "release").touch()
        self.state("succeeded")
        self.assertEqual(
            (self.root / "started").read_text().splitlines(), ["ok", "pause", "ok"]
        )
        self.assertEqual(self.query("SELECT count(*) FROM claims"), [(0,)])

    def test_graph(self):
        self.submit(
            ("a", "warn", [], "one"),
            ("b", "partial", ["a"], "one"),
            ("c", "ok", ["a"], "two"),
            ("d", "ok", ["b", "c"], "three"),
            ("e", "ok", ["d"], "four"),
        )
        self.state("blocked")
        self.assertEqual(
            self.query("SELECT state FROM tasks ORDER BY rank"),
            [(s,) for s in ("warning", "partial", "succeeded", "blocked", "blocked")],
        )
        self.assertEqual(self.query("SELECT count(*) FROM claims"), [(0,)])
        self.assertEqual(
            self.query("SELECT count(*) FROM evidence WHERE session_id IS NOT NULL"),
            [(3,)],
        )

    def test_missing_and_failed(self):
        self.submit(
            ("a", "native", [], "one"),
            ("b", "failed", [], "two"),
            ("c", "missing", [], "three"),
        )
        self.state("failed")
        self.assertEqual(
            self.query("SELECT exit_code FROM evidence ORDER BY exit_code"),
            [(0,), (0,), (7,)],
        )
        self.assertEqual(
            self.query("SELECT count(*) FROM tasks WHERE state='failed'"), [(3,)]
        )

    def test_cancel(self):
        self.submit(("a", "hang", [], "one"), ("b", "ok", ["a"], "two"))
        self.wait(lambda: (self.root / "started").exists())
        target = [str(self.projects / "one"), str(self.projects / "two")]
        with self.assertRaises(ClientError):
            self.client.abort(self.batch, "c" * 32, target)
        with self.assertRaises(ClientError):
            self.client.abort(self.batch, self.conversation, target[:1])
        with self.assertRaises(ClientError):
            self.client.abort(self.batch, self.conversation, target + ["/wrong"])
        self.assertEqual(self.query("SELECT cancelled FROM submissions"), [(0,)])
        self.client.abort(self.batch, self.conversation, target)
        self.state("aborted")
        self.assertEqual(
            self.client.abort(self.batch, self.conversation, target).state, "aborted"
        )
        self.assertEqual(self.query("SELECT count(*) FROM attempts"), [(1,)])
        self.assertEqual(self.query("SELECT count(*) FROM barriers"), [(0,)])

    def test_quota_resume_once(self):
        self.submit(("a", "quota", [], "one"))
        self.wait(
            lambda: self.query("SELECT retry_state FROM attempts") == [("waiting",)]
        )
        deadline, session = self.query(
            "SELECT retry_deadline,provisional FROM attempts"
        )[0]
        self.assertGreater(deadline - time.time(), 80)
        attempt = self.query("SELECT id FROM attempts")[0][0]
        self.assertEqual(
            self.query("SELECT session_id FROM session_leases"), [(session,)]
        )
        self.assertEqual(self.query("SELECT count(*) FROM barriers"), [(1,)])
        (self.root / "advance").touch()
        self.state("succeeded")
        self.assertEqual(self.query("SELECT retry_state FROM attempts"), [("claimed",)])
        with self.assertRaises(ClientError) as late:
            self.client.cancel_wait(attempt)
        self.assertEqual(late.exception.code, 3)
        self.assertEqual(self.query("SELECT session_id FROM evidence"), [(session,)])
        rows = self.query(
            "SELECT execution_id, attempt_id, initial_receipt FROM executions ORDER BY execution_id"
        )
        self.assertEqual([row[0] for row in rows], [1, 2])
        self.assertEqual(rows[0][1], rows[1][1])
        self.assertEqual(json.loads(rows[0][2])["execution_id"], 1)
        self.assertEqual(self.query("SELECT execution_id FROM declarations"), [(2,)])
        self.assertEqual(
            json.loads(self.query("SELECT receipt FROM evidence")[0][0])[
                "execution_id"
            ],
            2,
        )
        self.assertEqual(len((self.root / "started").read_text().splitlines()), 2)
        result = FunctionalResult(
            type="few-chat2agent.functional-result",
            version=2,
            outcome="SUCCEEDED",
            summary=(self.root / "started").read_text().splitlines()[1],
        )
        self.assertEqual(
            self.client.submit_result(self.batch, 2, result).execution_id, 2
        )
        with self.assertRaisesRegex(ClientError, "stale"):
            self.client.submit_result(self.batch, 1, result)
        with self.assertRaisesRegex(ClientError, "Conflicting"):
            self.client.submit_result(
                self.batch, 2, result.model_copy(update={"summary": "other"})
            )

    def test_abort_after_quota_claim_prevents_launch(self):
        (self.root / "pause-retry").touch()
        self.submit(("a", "quota", [], "one"))
        self.wait(
            lambda: self.query("SELECT retry_state FROM attempts") == [("waiting",)]
        )
        (self.root / "advance").touch()
        self.wait(lambda: (self.root / "claimed").exists())
        self.assertEqual(self.query("SELECT retry_state FROM attempts"), [("claimed",)])
        self.client.abort(self.batch, self.conversation, [str(self.projects / "one")])
        self.state("aborted")
        self.assertEqual((self.root / "started").read_text().splitlines(), ["quota"])
        self.assertEqual(self.query("SELECT count(*) FROM barriers"), [(0,)])

    def test_quota_requires_fresh_declaration(self):
        self.submit(("a", "stale", [], "one"), ("b", "ok", ["a"], "two"))
        self.wait(
            lambda: self.query("SELECT retry_state FROM attempts") == [("waiting",)]
        )
        self.assertEqual(self.query("SELECT count(*) FROM declarations"), [(0,)])

        result = FunctionalResult(
            type="few-chat2agent.functional-result",
            version=2,
            outcome="SUCCEEDED",
            summary="stale",
        )
        with self.assertRaises(ClientError):
            self.client.submit_result(self.batch, 1, result)
        (self.root / "advance").touch()
        self.wait(lambda: len((self.root / "started").read_text().splitlines()) == 2)
        attempt, binding, pid, ticks, boot = self.query(
            "SELECT id,binding,pid,start_ticks,boot_id FROM attempts"
        )[0]
        self.stop(self.process)
        self.start()
        with self.assertRaisesRegex(ClientError, "stale"):
            self.client.submit_result(self.batch, 1, result)
        with self.assertRaisesRegex(ClientError, "stale"):
            self.client.control(
                f"/v1/attempts/{attempt}/worker/finish",
                dict(
                    batch_id=self.batch,
                    execution_id=1,
                    binding=binding,
                    identity=dict(pid=pid, start_ticks=ticks, boot_id=boot),
                ),
            )
        self.assertEqual(self.query("SELECT count(*) FROM declarations"), [(0,)])
        (self.root / "release").touch()
        self.state("failed")
        self.assertEqual(
            self.query("SELECT state FROM tasks ORDER BY rank"),
            [("failed",), ("blocked",)],
        )
        self.assertEqual(self.query("SELECT exit_code FROM evidence"), [(0,)])

    def test_inconsistent_receipt_refuses_recovery(self):
        self.submit(("a", "failed", [], "one"))
        self.state("failed")
        self.stop(self.process)
        with closing(sqlite3.connect(self.data / endpoint.DATABASE)) as db, db:
            receipt = json.loads(
                db.execute("SELECT receipt FROM evidence").fetchone()[0]
            )
            receipt["execution_id"] += 1
            db.execute("UPDATE evidence SET receipt=?", (json.dumps(receipt),))
        self.start()
        self.command("batch", "status", self.batch, code=76)
        self.command(
            "batch",
            "resume",
            self.batch,
            "--retry-failed",
            "--project",
            str(self.projects / "one"),
            code=76,
        )
        self.assertEqual(self.query("SELECT count(*) FROM attempts"), [(1,)])
        self.assertEqual(self.query("SELECT count(*) FROM claims"), [(0,)])
        self.assertEqual(
            self.query("SELECT receipt FROM evidence"), [(json.dumps(receipt),)]
        )

    def test_missing_scope_barrier_retains_claims(self):
        self.submit(("a", "pause", [], "one"), ("b", "ok", ["a"], "two"))
        self.wait(lambda: self.query("SELECT count(*) FROM session_leases") == [(1,)])
        self.stop(self.process)
        with closing(sqlite3.connect(self.data / endpoint.DATABASE)) as db, db:
            db.execute("UPDATE barriers SET scope=?", (str(self.projects / "two"),))
        self.start()
        (self.root / "release").touch()
        self.state("unknown")
        self.assertEqual(self.query("SELECT count(*) FROM claims"), [(2,)])
        self.assertEqual(self.query("SELECT count(*) FROM barriers"), [(1,)])
        self.assertEqual(self.query("SELECT count(*) FROM session_leases"), [(1,)])
        self.assertEqual(self.query("SELECT count(*) FROM attempts"), [(1,)])

    def test_reused_pid_keeps_protection(self):
        self.submit(("a", "pause", [], "one"))
        self.wait(lambda: self.query("SELECT count(*) FROM session_leases") == [(1,)])
        self.stop(self.process)
        with closing(sqlite3.connect(self.data / endpoint.DATABASE)) as db, db:
            db.execute("UPDATE attempts SET start_ticks=start_ticks+1")
        self.start()
        self.state("unknown")
        (self.root / "release").touch()
        self.wait(
            lambda: any(
                "ClientError" in path.read_text()
                for path in self.data.glob("execution/*/*/log")
            )
        )
        self.assertEqual(self.query("SELECT count(*) FROM session_leases"), [(1,)])
        self.assertEqual(self.query("SELECT count(*) FROM barriers"), [(1,)])
        self.assertEqual(self.query("SELECT count(*) FROM claims"), [(1,)])

    def test_interrupted_intent(self):
        self.stop(self.process)
        with patch.object(scheduler.Scheduler, "launch", side_effect=OSError):
            self.start()
            self.submit(("a", "ok", [], "one"))
            self.state("unknown")
            self.stop(self.process)
        self.start()
        self.state("unknown")
        self.assertFalse((self.root / "started").exists())
        self.assertEqual(self.query("SELECT execution_id FROM executions"), [(1,)])
        self.assertEqual(self.query("SELECT count(*) FROM barriers"), [(1,)])
        self.assertEqual(self.query("SELECT count(*) FROM claims"), [(1,)])

    def test_quota_wait_cancel(self):
        self.submit(
            ("a", "quota", [], "one"),
            ("b", "ok", [], "two"),
            ("c", "ok", [], "three"),
            parallel=1,
        )
        self.wait(
            lambda: self.query("SELECT retry_state FROM attempts") == [("waiting",)]
        )
        attempt = self.query("SELECT id FROM attempts")[0][0]
        self.assertEqual(self.query("SELECT count(*) FROM session_leases"), [(1,)])
        self.assertEqual(self.query("SELECT count(*) FROM barriers"), [(1,)])
        self.client.cancel_wait(attempt)
        with self.assertRaises(ClientError) as late:
            self.client.cancel_wait(attempt)
        self.assertEqual(late.exception.code, 3)
        self.state("aborted")
        self.assertEqual(
            self.query("SELECT exit_code FROM evidence ORDER BY exit_code"),
            [(0,), (0,), (143,)],
        )

    def test_boot_refusal_and_atomic_rollback(self):
        from few_chat2agent.deployment import setup

        self.stop(self.process)
        with patch.object(scheduler.Scheduler, "launch", side_effect=OSError):
            self.start()
            self.submit(("a", "ok", [], "one"), ("b", "ok", ["a"], "two"))
            self.state("unknown")
            self.client.action(
                "/v1/notices", Notice(manual=True, project="fixture", label="old")
            )
            self.stop(self.process)
        path = self.data / endpoint.DATABASE
        store = Store(path)
        new_boot = b"12345678-1234-4234-8234-123456789abc\n"
        with patch.object(scheduler.process_identity, "boot_id", return_value=new_boot):
            before = path.read_bytes()
            self.assertIn("Reconcile interrupted work", setup.offline_plan(self.data))
            self.assertFalse(control_plane.offline_quiescent(path))
            self.assertEqual(path.read_bytes(), before)
            for mod, field, value in (
                (worker_identity, "machine_id", b"f" * 32 + b"\n"),
                (worker_identity, "machine_id", FileNotFoundError()),
                (scheduler.process_identity, "boot_id", b"bad"),
                (scheduler.process_identity, "boot_id", FileNotFoundError()),
                (runtime_context, "installed_data", self.root / "wrong"),
            ):
                options = (
                    {"side_effect": value}
                    if isinstance(value, Exception)
                    else {"return_value": value}
                )
                with (
                    self.subTest(field=field),
                    patch.object(mod, field, **options),
                    self.assertRaises(service.DatabaseStartupError),
                ):
                    service.serve(self.data, settings)
            for sql in (
                "UPDATE local_worker SET boot='bad'",
                "DELETE FROM local_worker",
                "UPDATE batch_boot SET boot='bad'",
                "DELETE FROM batch_boot",
                "UPDATE barriers SET boot_id='bad'",
                "DELETE FROM barriers",
                "UPDATE claims SET inode=inode+1",
                "UPDATE notices SET boot_id=NULL",
                "UPDATE attempts SET boot_id='bad'",
                "UPDATE attempts SET binding='bad'",
            ):
                with self.subTest(sql=sql):
                    with store.transaction() as db:
                        db.execute(sql)
                    changed = path.read_bytes()
                    with self.assertRaises(service.DatabaseStartupError):
                        service.serve(self.data, settings)
                    self.assertEqual(path.read_bytes(), changed)
                    path.write_bytes(before)
            with patch.object(
                boot_recovery, "close_batch", wraps=boot_recovery.close_batch
            ) as close:
                with (
                    patch.object(
                        control_plane, "quiescent", side_effect=sqlite3.OperationalError
                    ),
                    self.assertRaises(service.DatabaseStartupError),
                ):
                    service.serve(self.data, settings)
                close.assert_called_once()
            self.assertFalse((self.data / endpoint.SOCKET).exists())
            self.assertEqual(path.read_bytes(), before)
            copy = self.root / "copy"
            shutil.copyfile(path, copy)
            copy.replace(path)
            with self.assertRaises(service.DatabaseStartupError):
                service.serve(self.data, settings)
            self.assertEqual(path.read_bytes(), before)

    def test_verified_reboot_closes_interrupted_work(self):
        self.stop(self.process)
        original = scheduler.Scheduler.select

        def first_only(dispatcher):
            with dispatcher.store.snapshot() as db:
                if db.execute("SELECT 1 FROM attempts").fetchone():
                    return None
            return original(dispatcher)

        with patch.object(scheduler.Scheduler, "select", first_only):
            self.start(
                lambda: handoff_config.Settings(
                    orchestration=common.OrchestrationSettings(host_max_parallel=3)
                )
            )
            self.submit(
                ("done", "warn", [], "one"),
                ("wait", "ok", ["done"], "two"),
                ("intent", "ok", ["done"], "three"),
                ("uncertain", "ok", ["done"], "five"),
                ("pending", "ok", ["wait"], "four"),
                parallel=3,
            )
            self.wait(
                lambda: self.query("SELECT state FROM attempts") == [("warning",)]
            )
            for manual, pid in ((True, None), (False, os.getpid())):
                self.client.action(
                    "/v1/notices",
                    Notice(manual=manual, project="fixture", label="old", pid=pid),
                )
            self.stop(self.process)
        store = Store(self.data / endpoint.DATABASE)
        dispatcher = scheduler.Scheduler(store)
        wait = dispatcher.select()
        intent = dispatcher.select()
        uncertain = dispatcher.select()
        self.assertEqual(intent["task"]["id"], "intent")
        worker = scheduler.process_identity.worker_identity(os.getpid())
        dispatcher.children[wait["attempt"]] = SimpleNamespace(pid=os.getpid())
        payload = dict(
            batch_id=self.batch,
            execution_id=wait["execution_id"],
            binding=wait["binding"],
            identity=worker,
        )
        session = "01234567-89ab-4def-8123-0123456789ab"
        dispatcher.transition(wait["attempt"], "start", payload.copy())
        dispatcher.transition(
            wait["attempt"], "session", dict(payload, session=session)
        )
        dispatcher.transition(
            wait["attempt"],
            "wait",
            dict(
                payload,
                session=session,
                result=asdict(RunResult("codex", 1, process_exit=1)),
                deadline=time.time() + 180,
            ),
        )
        self.assertEqual(
            self.query("SELECT boot_id FROM notices"), [(worker["boot_id"],)] * 2
        )
        dispatcher.children[uncertain["attempt"]] = SimpleNamespace(pid=os.getpid())
        dispatcher.transition(
            uncertain["attempt"],
            "start",
            dict(
                payload,
                execution_id=uncertain["execution_id"],
                binding=uncertain["binding"],
            ),
        )
        result = FunctionalResult(
            type="few-chat2agent.functional-result",
            version=2,
            outcome="SUCCEEDED",
            summary="Unconfirmed",
        )
        store.record_declaration(
            self.batch, uncertain["execution_id"], result.model_dump_json()
        )
        with store.transaction() as db:
            # A separate, previously uncertain execution remains protected.
            scheduler.change(db, uncertain["attempt"], "unknown")
            db.execute("UPDATE submissions SET state='unknown'")
            db.execute("UPDATE claims SET barrier_boot=?", (worker["boot_id"],))
        logs = {p: p.read_bytes() for p in self.data.glob("execution/*/*/log")}
        self.assertTrue(logs)
        events = self.query("SELECT * FROM batch_events ORDER BY id")
        before = self.query(
            "SELECT snapshot, settings, resources, recovery FROM submissions"
        )
        evidence = self.query("SELECT * FROM evidence")
        executions = self.query("SELECT * FROM executions")
        declarations = self.query("SELECT * FROM declarations")
        with (
            patch.object(
                scheduler.process_identity,
                "boot_id",
                return_value=b"12345678-1234-4234-8234-123456789abc\n",
            ),
            patch.object(scheduler, "interrupt", side_effect=AssertionError),
            patch.object(notices, "managed", side_effect=AssertionError),
        ):
            self.start()
            self.state("aborted")
            view = self.client.batch(self.batch).model_dump()
            self.assertEqual(
                [task["status"] for task in view["tasks"]],
                ["warning", "aborted", "aborted", "aborted", "aborted"],
            )
            self.assertEqual(view["tasks"][0]["functional_source"], "self_reported")
            for row in view["tasks"][1:]:
                self.assertEqual(row["functional_outcome"], "ABORTED")
                self.assertFalse(
                    {"result", "session_id", "functional_source", "waiting"}
                    & row.keys()
                )
            self.assertNotIn("attempt_id", view["tasks"][-1])
            self.assertEqual(
                self.query(
                    "SELECT snapshot, settings, resources, recovery FROM submissions"
                ),
                before,
            )
            self.assertEqual(self.query("SELECT * FROM evidence"), evidence)
            self.assertEqual(self.query("SELECT * FROM executions"), executions)
            self.assertEqual(self.query("SELECT * FROM declarations"), declarations)
            self.assertEqual({p: p.read_bytes() for p in logs}, logs)
            self.assertEqual(
                self.query("SELECT * FROM batch_events ORDER BY id")[: len(events)],
                events,
            )
            self.assertIsNotNone(view["completed_at"])
            self.assertEqual(
                self.query(
                    "SELECT outcome,exit_code,finished IS NOT NULL FROM notices"
                ),
                [("aborted", None, 1)] * 2,
            )
            self.assertEqual(
                self.query("SELECT retry_state FROM attempts WHERE task_id='wait'"),
                [("cancelled",)],
            )
            for table in ("claims", "barriers", "session_leases"):
                self.assertEqual(self.query(f"SELECT count(*) FROM {table}"), [(0,)])
            with store.snapshot() as db:
                self.assertEqual(notices.count(db, time.time()), 0)
            self.assertTrue(self.client.quiescent(self.process.pid))
            snapshot = monitor.snapshot()
            self.assertEqual(snapshot.active_count, 0)
            self.assertEqual(
                [row.status for row in snapshot.tasks], ["aborted", "aborted"]
            )
            self.assertEqual(snapshot.batches[0].current, 0)
            self.assertEqual(
                self.command("manual", "status").splitlines(), ["🤖 0 active tasks"]
            )
            with (
                patch.object(banner, "show_catalog"),
                patch.object(banner, "show_service", return_value=False),
                tempfile.TemporaryFile(mode="w+") as output,
                redirect_stderr(output),
            ):
                banner.show_reminder(advise_linger=False)
                output.seek(0)
                text = output.read()
            self.assertIn("🤖 0 active tasks", text)
            self.assertNotIn(self.batch, text)
            self.assertEqual((self.root / "started").read_text().splitlines(), ["warn"])
            self.stop(self.process)
            self.start()
            self.assertEqual(self.client.batch(self.batch).model_dump(), view)
            self.assertEqual(
                self.query("SELECT count(*) FROM boot_interruptions"), [(5,)]
            )
            reviewed = self.client.review(self.batch).reviewed_at
            self.stop(self.process)
        self.start()
        self.batch = "c" * 32
        self.submit(("new", "ok", [], "one"))
        self.state("succeeded")
        self.assertEqual(
            (self.root / "started").read_text().splitlines(), ["warn", "ok"]
        )
        self.stop(self.process)
        policy = settings().history
        self.assertFalse(
            history.retire(store, "a" * 32, policy, reviewed + 7 * 86400 - 1, {})
        )
        self.assertTrue(
            history.retire(store, "a" * 32, policy, reviewed + 7 * 86400, {})
        )

    def test_restart_before_dispatch_and_after_commit(self):
        self.stop(self.process)
        with patch.object(scheduler.Scheduler, "select", return_value=None):
            self.start()
            self.submit(("a", "warn", [], "one"), ("b", "ok", ["a"], "two"))
            self.state("pending")
            self.assertEqual(self.query("SELECT count(*) FROM claims"), [(2,)])
            self.assertEqual(self.query("SELECT count(*) FROM attempts"), [(0,)])
            self.stop(self.process)
        self.start()
        self.state("warning")
        self.stop(self.process)
        self.start()
        self.state("warning")
        self.assertEqual(self.query("SELECT count(*) FROM evidence"), [(2,)])
        self.assertEqual(
            self.query("SELECT execution_id FROM executions ORDER BY execution_id"),
            [(1,), (2,)],
        )
        self.assertEqual(self.query("SELECT count(*) FROM claims"), [(0,)])
        self.assertEqual(
            (self.root / "started").read_text().splitlines(), ["warn", "ok"]
        )

    def test_restart(self):
        self.submit(("a", "pause", [], "one"), ("b", "ok", ["a"], "two"))
        self.wait(lambda: (self.root / "started").exists())
        self.wait(lambda: self.query("SELECT count(*) FROM session_leases") == [(1,)])
        self.process.kill()
        self.process.join(5)
        self.assertFalse(self.process.is_alive())
        self.start()
        (self.root / "release").touch()
        self.state("succeeded")
        self.assertEqual(
            (self.root / "started").read_text().splitlines(), ["pause", "ok"]
        )

    def test_orphan(self):
        self.submit(("a", "orphan", [], "one"), ("b", "ok", ["a"], "two"))
        self.state("unknown")
        self.wait(lambda: (self.root / "orphan-done").exists())
        self.assertEqual(self.query("SELECT count(*) FROM barriers"), [(1,)])
        self.assertEqual(self.query("SELECT count(*) FROM claims"), [(2,)])
        self.assertEqual(self.query("SELECT count(*) FROM attempts"), [(1,)])
