"""Offline batch CLI tests with a copied bootstrap and private test state."""

import fcntl
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import tempfile
import time
import unittest
from contextlib import contextmanager
from pathlib import Path

from fixture_bundle import prepare_bundle, public_command
from isolated_tests import NAMESPACES, require_isolation

CONVENTION = Path(__file__).resolve().parents[2] / "convention"
FAKE_CODEX = """#!/usr/bin/env python3
from pathlib import Path
import json, os, signal, sys, time, uuid

if '--help' in sys.argv:
    print(' --json ')
    raise SystemExit(0)
body, separator, scope = sys.stdin.read().partition('Repository access for this mission (canonical paths and modes): ')
assert separator
prompt = body.partition('\\n\\nFor the batch receipt,')[0].strip()
retry = '\\n\\nThis is an explicitly authorized new batch attempt.' in prompt
prompt = prompt.partition('\\n\\nThis is an explicitly authorized new batch attempt.')[0]
capture = '--json' in sys.argv
if os.environ.get('FIXTURE_EXPECT_MODEL'):
    assert sys.argv[sys.argv.index('--model') + 1] == os.environ['FIXTURE_EXPECT_MODEL']
    assert 'model_reasoning_effort="high"' in sys.argv
if os.environ.get("FIXTURE_EXPECT_EXTRA_ARG"):
    assert os.environ["FIXTURE_EXPECT_EXTRA_ARG"] in sys.argv
    assert "Workflow policy: do not perform Git operations" in body + scope
if capture:
    session = (sys.argv[-2] if 'resume' in sys.argv else
               '12345678-1234-1234-1234-123456789abc' if prompt == 'quota' else str(uuid.uuid4()))
    print(json.dumps({'type': 'thread.started', 'thread_id': session}), flush=True)
    print(json.dumps({'type': 'turn.started'}), flush=True)

def complete():
    if capture:
        if prompt != 'missing-functional' or retry:
            outcome = ('PARTIAL' if prompt == 'partial-functional' or prompt == 'recover-partial' and not retry else
                       'BLOCKED' if prompt == 'recover-blocked' and not retry else
                       'WARNING' if prompt.startswith('warning-') else 'SUCCEEDED')
            report = dict(type="few-chat2agent.functional-result", version=2, outcome=outcome, summary='Synthetic fixture completed')
            if prompt == 'warning-invalid':
                report['version'] = True
            print(json.dumps(dict(type='item.completed', item=dict(type='agent_message', text=json.dumps(report)))), flush=True)
        print(json.dumps(dict(type='turn.completed')), flush=True)
        if prompt == 'warning-session':
            print(json.dumps(dict(type='thread.started', thread_id=str(uuid.uuid4()))), flush=True)
        if prompt == 'warning-capture':
            print('malformed fixture event', flush=True)
    raise SystemExit(19 if prompt == 'warning-nonzero' else 0)

scoped = scope.partition('Primary project write scopes: ')[2]
if scoped:
    declared, _ = json.JSONDecoder().raw_decode(scoped)
    control = Path(os.environ['SCOPE_TEST_CONTROL'])
    assert Path.cwd() == Path(os.environ['SCOPE_TEST_PROJECT'])
    (control / (prompt + '.scopes')).write_text(json.dumps(declared))
    if prompt.startswith('create'):
        for directory in declared:
            (Path.cwd() / directory[1:]).mkdir(parents=True, exist_ok=True)
    if prompt.startswith('wait'):
        (control / (prompt + '.supervisor')).write_text(str(os.getppid()))
        deadline = time.monotonic() + 7
        while not (control / (prompt + '.release')).exists() and time.monotonic() < deadline:
            time.sleep(0.02)
    complete()
Path('scope').write_text(scope.splitlines()[0])
if any(target.endswith(('.lock', '.active')) for fd in Path('/proc/self/fd').iterdir()
       if (target := os.path.realpath(fd))) and 'For the batch receipt,' in body:
    raise SystemExit(97)
with open('order', 'a') as output:
    output.write(prompt + chr(10))
if prompt == 'quota' or prompt.startswith('Continue the previous task'):
    retry_exit = int(os.environ['FIXTURE_QUOTA_EXIT'])
    if prompt == 'quota':
        Path('initial-scope').write_text(Path('scope').read_text())
    else:
        assert 'resume' in sys.argv
        assert sys.argv[-2] == '12345678-1234-1234-1234-123456789abc'
        assert 'partial effects' in prompt
        assert Path('scope').read_text() == Path('initial-scope').read_text()
        if not retry_exit:
            complete()
    now = int(time.time())
    primary = dict(window_minutes=300, used_percent=100, resets_at=now + 30)
    secondary = dict(window_minutes=10080, used_percent=20, resets_at=now + 86400)
    if os.environ.get('FIXTURE_QUOTA_WEEKLY'):
        primary, secondary = dict(secondary, used_percent=100), None
    print(json.dumps(dict(type='turn.failed', error=dict(
        codexErrorInfo='usageLimitExceeded', rate_limits=dict(
            limit_id='codex', rate_limit_reached_type='rate_limit_reached',
            primary=primary, secondary=secondary)))), flush=True)
    raise SystemExit(19 if prompt == 'quota' else retry_exit)
if prompt == 'escape':
    def mark(number, frame):
        with open('signals', 'a') as output:
            output.write(str(number) + chr(10))
    signal.signal(signal.SIGINT, mark)
    signal.signal(signal.SIGTERM, mark)
    if os.fork() == 0:
        os.setsid()
        Path('escaped').touch()
    while True:
        time.sleep(0.02)
if prompt.startswith('wait'):
    Path(prompt + '.supervisor').write_text(str(os.getppid()))
    deadline = time.monotonic() + 7
    while not Path(prompt + '.release').exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    Path(prompt + '.done').touch()
if prompt.startswith('recover-'):
    partial = Path(prompt + '.partial')
    if retry:
        assert 'resume' not in sys.argv
        assert partial.read_text() == 'original partial effect'
        assert 'inspect the current' in body and 'non-idempotent' in body
        if os.environ.get('FIXTURE_RETRY_FAIL') == '1':
            raise SystemExit(18)
        if os.environ.get('FIXTURE_RETRY_WAIT') == '1':
            Path('retry-ready').touch()
            deadline = time.monotonic() + 7
            while not Path('retry-release').exists() and time.monotonic() < deadline:
                time.sleep(.02)
    else:
        partial.write_text('original partial effect')
        if prompt == 'recover-auth':
            print(json.dumps(dict(type='turn.failed', error=dict(message='Authentication fixture failure'))), flush=True)
            raise SystemExit(18)
        if prompt == 'recover-quota':
            print(json.dumps(dict(type='turn.failed', error=dict(codexErrorInfo='usageLimitExceeded',
                rate_limits=dict(limit_id='codex', rate_limit_reached_type='rate_limit_reached', plan_type='prolite',
                    primary=dict(window_minutes=10080, used_percent=100), secondary=None)))), flush=True)
            raise SystemExit(19)
if prompt == 'fail':
    raise SystemExit(19)
complete()
"""


class BatchCliTests(unittest.TestCase):
    def setUp(self):
        require_isolation()
        temporary = tempfile.TemporaryDirectory(prefix="kit-batch-tests-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.home = self.root / "home"
        self.home.mkdir()
        self.project = self.home / "project"
        self.project.mkdir()
        (self.root / "project").symlink_to(self.project)
        (self.root / "alias").symlink_to(self.project)
        bundle = self.root / "bundle"
        self.internal = self.root / "src/few_chat2agent"
        self.orchestration = bundle / "orchestration"
        prepare_bundle(self.root)
        self.locks = self.root / "data/locks"
        executable = self.root / "codex"
        executable.write_text(FAKE_CODEX)
        executable.chmod(0o755)
        self.env = {
            "HOME": str(self.home),
            "PATH": f"{self.root}:/source/tools:/usr/bin:/bin",
            "UV_OFFLINE": "1",
            "UV_NO_CONFIG": "1",
            "UV_PYTHON_DOWNLOADS": "never",
            "UV_CACHE_DIR": str(self.root / "uv-cache"),
        }
        git = self.root / "git"
        git.write_text("#!/bin/sh\nexit 1\n")
        git.chmod(0o700)
        self.configure("orchestration", host_max_parallel=2, live_inspect=False)
        for name in NAMESPACES:
            key = "FIXTURE_HOST_" + name.upper()
            self.env[key] = os.environ[key]
        self.env["SCOPE_TEST_CONTROL"] = str(self.root)
        self.env["SCOPE_TEST_PROJECT"] = str(self.project)
        self.store = self.root / "data/batches"
        self.other = self.home / "other"
        self.third = self.home / "third"
        for project in (self.other, self.third):
            project.mkdir()
            (self.root / project.name).symlink_to(project)

    def configure(self, section, **values):
        path = self.root / "conf/few-chat2agent.jsonc"
        path.parent.mkdir(exist_ok=True)
        config = (
            json.loads(path.read_text())
            if path.exists()
            else {"type": "few-chat2agent.config", "version": 2}
        )
        if section == "codex":
            config.setdefault("agents", {}).setdefault("codex", {}).update(values)
        elif section == "broadcast":
            config.setdefault("notifications", {}).setdefault("broadcast", {}).update(values)
        else:
            config.setdefault(section, {}).update(values)
        path.write_text(json.dumps(config))

    def batch(self, *args, background=False):
        command = [*public_command(self.root), "batch", *map(str, args)]
        options = dict(
            cwd=self.root,
            env=self.env,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        if background:
            child = subprocess.Popen(command, **options)
            self.addCleanup(self.clean_child, child)
            return child
        return subprocess.run(command, **options, timeout=10)

    def kill_supervisor(self, child):
        require_isolation()
        # The installed console entry point is the supervisor itself.
        with self.supervisor_pidfd(child.pid, os.getpid()) as fd:
            signal.pidfd_send_signal(fd, signal.SIGKILL)

    @contextmanager
    def supervisor_pidfd(self, pid, parent):
        fd = os.pidfd_open(pid)
        try:
            fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
            if int(fields[1]) != parent:
                raise AssertionError("Supervisor parent identity changed")
            args = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
            if os.fsencode(public_command(self.root)[0]) not in args[:3]:
                raise AssertionError("Expected package entry point process")
            yield fd
        finally:
            os.close(fd)

    def clean_child(self, child):
        if child.poll() is None:
            child.kill()
        child.communicate(timeout=8)

    def batch_id(self, stdout):
        match = re.search(r"^BATCH_ID=([a-f0-9]{32})$", stdout, re.MULTILINE)
        self.assertIsNotNone(match, stdout)
        return match[1]

    def wait_for(self, path, content=None):
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            if path.exists() and (content is None or content in path.read_text()):
                return
            time.sleep(0.02)
        self.fail(f"Not observed: {path}")

    def fault(self, name):
        fixture = self.root / "faults"
        fixture.mkdir(exist_ok=True)
        shutil.copy2(
            Path(__file__).with_name("subprocess_faults.py"),
            fixture / "sitecustomize.py",
        )
        self.env.update(
            PYTHONPATH=str(fixture),
            FIXTURE_INTERNAL=str(self.internal),
            FIXTURE_FAULT=name,
        )

    def test_fault_adapter_refuses_source_outside_fixture(self):
        self.fault("before-admission")
        result = subprocess.run(
            [
                "/source/.venv/bin/python",
                "-B",
                "-m",
                "few_chat2agent.orchestration.batch.batch",
                "--v2-worker",
            ],
            cwd=self.root,
            env=self.env,
            capture_output=True,
            text=True,
            timeout=5,
        )
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("Fault target is outside the private fixture", result.stderr)

    def quota_fixture(self, retry_exit):
        self.fault("quota-clock")
        gate = self.project / "reset"
        self.env.update(
            FIXTURE_QUOTA_GATE=str(gate), FIXTURE_QUOTA_EXIT=str(retry_exit)
        )
        return gate

    def task_manager(self, *args, scope="a" * 32, project=None):
        return subprocess.run(
            [*public_command(self.root), "tasks", project or self.project, *args],
            env=dict(self.env, FEW_CHAT2AGENT_CONVERSATION=scope),
            capture_output=True,
            text=True,
            timeout=5,
        )

    def enable_emergency_abort(self):
        self.env.update(FEW_CHAT2AGENT_CONVERSATION="a" * 32)
        self.configure(
            "cancellation", sigint_timeout_seconds=0.25, sigterm_timeout_seconds=0.25
        )

    def test_emergency_abort_stops_escaped_descendant_and_cancels_batch(self):
        self.enable_emergency_abort()
        child = self.start(
            ("first", "alias", "escape"), ("next", "alias", "dependent", ["first"])
        )
        batch_id = self.batch_id(child.stdout.readline())
        self.wait_for(self.project / "escaped")
        self.assertEqual(
            self.task_manager("abort", "batch", batch_id, scope="b" * 32).returncode, 2
        )
        self.assertEqual(
            self.task_manager(
                "abort", "batch", batch_id, project=self.other
            ).returncode,
            2,
        )
        requested = self.task_manager("abort", "batch", batch_id)
        self.assertEqual(requested.returncode, 0, requested.stderr)
        stdout, stderr = child.communicate(timeout=8)
        self.assertEqual(child.returncode, 130, (stdout, stderr))
        self.assertEqual(stdout.count("❌ ERROR Codex"), 1)
        self.assertEqual(
            sorted((self.project / "signals").read_text().splitlines()),
            ["15", "15", "2", "2"],
        )
        status = json.loads(self.task_manager("abort", "batch", batch_id).stdout)
        self.assertEqual(status["status"], "aborted")
        self.assertEqual(
            [row["status"] for row in status["tasks"]], ["aborted", "aborted"]
        )
        self.assertEqual(self.batch("resume", batch_id).returncode, 130)
        self.assertEqual((self.project / "order").read_text(), "escape\n")

    def test_emergency_abort_closes_scheduler_admission_race(self):
        self.enable_emergency_abort()
        self.fault("before-admission")
        child = self.start(("first", "alias", "never-admitted"))
        batch_id = self.batch_id(child.stdout.readline())
        self.wait_for(self.store / batch_id / "before-admission")
        result = self.task_manager("abort", "batch", batch_id)
        self.assertEqual(result.returncode, 0, result.stderr)
        stdout, stderr = child.communicate(timeout=8)
        self.assertEqual(child.returncode, 130, (stdout, stderr))
        self.assertFalse((self.project / "order").exists())

    def test_emergency_abort_requires_complete_multiproject_scope(self):
        self.enable_emergency_abort()
        child = self.start(
            ("first", "project", "escape"),
            ("second", "other", "escape"),
            ("next", "other", "never-admitted", ["first", "second"]),
        )
        batch_id = self.batch_id(child.stdout.readline())
        self.wait_for(self.project / "escaped")
        self.wait_for(self.other / "escaped")
        arguments = ("abort", "batch", batch_id)
        extra = ("--batch-project", self.other)
        marker = self.store / batch_id / "aborted.json"
        for result in (
            self.task_manager(*arguments),
            self.task_manager(*arguments, *extra, scope="b" * 32),
            self.task_manager(*arguments, *extra, "--batch-project", self.third),
            self.task_manager(*arguments, "--batch-project", self.third),
        ):
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertFalse(marker.exists())
        requested = self.task_manager(*arguments, *extra)
        self.assertEqual(requested.returncode, 0, requested.stderr)
        stdout, stderr = child.communicate(timeout=8)
        self.assertEqual(child.returncode, 130, (stdout, stderr))
        status = self.task_manager("status", "batch", batch_id, *extra)
        self.assertEqual(status.returncode, 0, status.stderr)
        report = json.loads(status.stdout)
        self.assertEqual(report["status"], "aborted")
        self.assertEqual([row["status"] for row in report["tasks"]], ["aborted"] * 3)
        self.assertEqual(self.batch("resume", batch_id).returncode, 130)
        for project in (self.project, self.other):
            self.assertEqual((project / "order").read_text(), "escape\n")
        self.assertFalse((self.third / "order").exists())

    def test_multiproject_abort_closes_scheduler_admission_race(self):
        self.enable_emergency_abort()
        self.fault("before-admission")
        child = self.start(
            ("first", "project", "never-admitted"),
            ("second", "other", "never-admitted"),
        )
        batch_id = self.batch_id(child.stdout.readline())
        self.wait_for(self.store / batch_id / "before-admission")
        result = self.task_manager(
            "abort", "batch", batch_id, "--batch-project", self.other
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        stdout, stderr = child.communicate(timeout=8)
        self.assertEqual(child.returncode, 130, (stdout, stderr))
        for project in (self.project, self.other):
            self.assertFalse((project / "order").exists())

    def test_multiproject_abort_leaves_foreign_task_running(self):
        self.enable_emergency_abort()
        child = self.start(
            ("first", "project", "escape"),
            ("next", "other", "never-admitted", ["first"]),
        )
        batch_id = self.batch_id(child.stdout.readline())
        self.wait_for(self.project / "escaped")
        foreign = self.manual("third", background=True, prompt="wait-foreign")
        self.addCleanup(self.release_waits)
        self.wait_for(self.third / "wait-foreign.supervisor")
        requested = self.task_manager(
            "abort", "batch", batch_id, "--batch-project", self.other
        )
        self.assertEqual(requested.returncode, 0, requested.stderr)
        stdout, stderr = child.communicate(timeout=8)
        self.assertEqual(child.returncode, 130, (stdout, stderr))
        self.assertIsNone(foreign.poll())
        (self.third / "wait-foreign.release").touch()
        stdout, stderr = foreign.communicate(timeout=8)
        self.assertEqual(foreign.returncode, 0, (stdout, stderr))
        self.assertTrue((self.third / "wait-foreign.done").exists())

    def test_multiproject_scope_rejects_replaced_project_identity(self):
        self.enable_emergency_abort()
        result = self.batch(
            "run",
            self.manifest(
                ("first", "project", "complete"), ("second", "other", "complete")
            ),
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        batch_id = self.batch_id(result.stdout)
        self.other.rename(self.home / "former-other")
        self.other.mkdir()
        for action in ("status", "abort"):
            refused = self.task_manager(
                action, "batch", batch_id, "--batch-project", self.other
            )
            self.assertEqual(refused.returncode, 2, refused.stderr)
            self.assertIn("Batch project identity changed", refused.stderr)
        self.assertFalse((self.store / batch_id / "aborted.json").exists())

    def test_abort_with_unconfirmed_quiescence_retains_fences_and_registry(self):
        self.check_abort_with_unconfirmed_quiescence("unconfirmed-quiescence")

    def test_abort_with_quiescence_error_retains_fences_and_registry(self):
        self.check_abort_with_unconfirmed_quiescence("quiescence-error")

    def check_abort_with_unconfirmed_quiescence(self, fault):
        self.enable_emergency_abort()
        self.fault(fault)
        child = self.start(
            ("first", "project", "escape"),
            ("next", "other", "never-admitted", ["first"]),
        )
        batch_id = self.batch_id(child.stdout.readline())
        self.wait_for(self.project / "escaped")
        requested = self.task_manager(
            "abort", "batch", batch_id, "--batch-project", self.other
        )
        self.assertEqual(requested.returncode, 0, requested.stderr)
        stdout, stderr = child.communicate(timeout=8)
        self.assertEqual(child.returncode, 76, (stdout, stderr))
        self.assertIn("UNKNOWN Codex", stdout)
        self.assertNotIn("END Codex", stdout)
        status = self.task_manager(
            "status", "batch", batch_id, "--batch-project", self.other
        )
        report = json.loads(status.stdout)
        self.assertEqual(report["status"], "unknown")
        self.assertTrue(report["cancellation_requested"])
        self.assertEqual(report["tasks"][0]["result"]["kind"], "unknown")
        registry = self.root / "data/tasks/tasks.json"
        entries = json.loads(registry.read_text())["tasks"]
        (entry,) = [
            task for task in entries.values() if task.get("batch_id") == batch_id
        ]
        self.assertTrue(entry["uncertain"])
        self.assertNotIn("finished", entry)
        self.assertEqual(self.manual("project").returncode, 76)
        self.assertEqual(self.batch("resume", batch_id).returncode, 130)
        self.assertFalse((self.other / "order").exists())

    def test_emergency_abort_after_quota_claim_prevents_launch(self):
        self.enable_emergency_abort()
        gate = self.quota_fixture(0)
        self.fault("quota-claimed")
        command = [*public_command(self.root), "run", self.project, "--task", "quota"]
        child = subprocess.Popen(
            command,
            cwd=self.project,
            env=self.env,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        self.addCleanup(self.clean_child, child)
        gate.touch()
        self.wait_for(self.project / "retry-claimed")
        tasks = json.loads(self.task_manager("list").stdout)["tasks"]
        self.assertEqual(len(tasks), 1)
        token = tasks[0]["id"]
        requested = self.task_manager("abort", "task", token)
        self.assertEqual(requested.returncode, 0, requested.stderr)
        stdout, stderr = child.communicate(timeout=8)
        self.assertEqual(child.returncode, 130, (stdout, stderr))
        self.assertEqual(stdout.count("❌ ERROR Codex"), 1)
        self.assertEqual((self.project / "order").read_text(), "quota\n")
        finished = json.loads(self.task_manager("abort", "task", token).stdout)
        self.assertEqual(finished["status"], "cancelled")

    def test_emergency_abort_keeps_already_finished_task_result(self):
        self.enable_emergency_abort()
        result = subprocess.run(
            [*public_command(self.root), "run", self.project, "--task", "complete"],
            env=self.env,
            capture_output=True,
            text=True,
            timeout=8,
        )
        self.assertEqual(result.returncode, 0, (result.stdout, result.stderr))
        token = re.search(r"task: ([0-9a-f]{32})", result.stderr)[1]
        for _ in range(2):
            finished = self.task_manager("abort", "task", token)
            self.assertEqual(finished.returncode, 0, finished.stderr)
            self.assertEqual(
                json.loads(finished.stdout),
                dict(
                    type="few-chat2agent.task-status",
                    version=1,
                    id=token,
                    status="finished",
                    exit_code=0,
                ),
            )
        self.assertEqual(result.stdout.count("END Codex"), 1)
        self.assertEqual((self.project / "order").read_text(), "complete\n")

    @unittest.skipUnless(shutil.which("tmux"), "tmux unavailable")
    def test_emergency_abort_stops_live_pane_execution(self):
        self.enable_emergency_abort()
        command = [
            *public_command(self.root),
            "run",
            self.project,
            "--task",
            "wait-pane",
        ]
        self.configure("orchestration", live_inspect=True)
        child = subprocess.Popen(
            command,
            env=self.env,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        self.addCleanup(self.clean_child, child)
        self.wait_for(self.project / "wait-pane.supervisor")
        token = json.loads(self.task_manager("list").stdout)["tasks"][0]["id"]
        requested = self.task_manager("abort", "task", token)
        self.assertEqual(requested.returncode, 0, requested.stderr)
        stdout, stderr = child.communicate(timeout=8)
        self.assertEqual(child.returncode, 130, (stdout, stderr))
        self.assertEqual(stdout.count("❌ ERROR Codex"), 1)
        self.assertFalse((self.project / "wait-pane.done").exists())
        self.assertEqual(
            json.loads(self.task_manager("status", "task", token).stdout)["status"],
            "cancelled",
        )
        self.configure("orchestration", live_inspect=False)
        self.assertEqual(self.manual("project").returncode, 0)

    def test_quota_wait_keeps_batch_slot_and_locks_until_same_session_resumes(self):
        gate = self.quota_fixture(0)
        self.configure("orchestration", host_max_parallel=1)
        child = self.start(
            ("first", "alias", dict(prompt="quota", repositories_rw=["third"])),
            ("next", "alias", "dependent", ["first"]),
        )
        self.batch_id(child.stdout.readline())
        waiting = child.stdout.readline()
        while waiting and "Waiting for Codex" not in waiting:
            waiting = child.stdout.readline()
        self.assertIn("cancel-quota-wait", waiting)
        self.assertEqual(self.manual("alias").returncode, 75)
        blocked = self.manual("other", "--repo-ro", "third")
        self.assertEqual(blocked.returncode, 75)
        self.assertIn(str(self.third), blocked.stderr)
        (slot,) = self.locks.glob("v2-slot-0")
        with slot.open("rb") as stream:
            with self.assertRaises(BlockingIOError):
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        competitor = self.batch(
            "run", self.manifest(("other", "other", "independent")), background=True
        )
        self.batch_id(competitor.stdout.readline())
        self.assertFalse((self.other / "order").exists())
        self.assertEqual((self.project / "order").read_text(), "quota\n")
        gate.touch()
        try:
            stdout, stderr = child.communicate(timeout=8)
        except subprocess.TimeoutExpired as error:
            self.fail(f"Quota fixture timeout: {error.stdout!r} {error.stderr!r}")
        self.assertEqual(child.returncode, 0, (stdout, stderr))
        self.assertEqual(stdout.count("Resuming Codex"), 1)
        self.assertEqual(stdout.count("END Codex"), 2)
        self.assertTrue((self.project / "order").read_text().endswith("dependent\n"))
        competitor.communicate(timeout=8)
        self.assertEqual(competitor.returncode, 0)

    def test_direct_quota_wait_can_cancel_and_second_failure_is_terminal(self):
        gate = self.quota_fixture(23)
        command = [
            *public_command(self.root),
            "run",
            str(self.project),
            "--task",
            "quota",
        ]
        for cancel in (True, False):
            child = subprocess.Popen(
                command,
                env=self.env,
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            self.addCleanup(self.clean_child, child)
            waiting = child.stdout.readline()
            while waiting and "Waiting for Codex" not in waiting:
                waiting = child.stdout.readline()
            match = re.search(r"task: ([0-9a-f]{32})", waiting)
            self.assertIsNotNone(match, waiting)
            if cancel:
                cancellation = shlex.split(waiting.partition(" | cancel: ")[2])[
                    : len(public_command(self.root)) + 2
                ]
                self.assertEqual(
                    cancellation,
                    [
                        *public_command(self.root),
                        "cancel-quota-wait",
                        match[1],
                    ],
                )
                cancelled = subprocess.run(
                    cancellation, env=self.env, capture_output=True, timeout=5
                )
                self.assertEqual(cancelled.returncode, 0, cancelled.stderr)
            else:
                gate.touch()
            stdout, stderr = child.communicate(timeout=8)
            self.assertEqual(child.returncode, 143 if cancel else 23, (stdout, stderr))
            self.assertEqual(stdout.count("Resuming Codex"), int(not cancel))
            self.assertNotIn("Waiting for Codex", stdout)
            self.assertEqual(stderr.count("START Codex"), 1)

    def test_weekly_quota_resumes_once_in_original_session(self):
        gate = self.quota_fixture(23)
        self.env["FIXTURE_QUOTA_WEEKLY"] = "1"
        self.configure("orchestration", live_inspect=False)
        command = [
            *public_command(self.root),
            "run",
            str(self.project),
            "--task",
            "quota",
        ]
        child = subprocess.Popen(
            command,
            env=self.env,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        self.addCleanup(self.clean_child, child)
        waiting = child.stdout.readline()
        while waiting and "Waiting for Codex" not in waiting:
            waiting = child.stdout.readline()
        self.assertIn("7-day quota", waiting)
        self.assertIn("remaining", waiting)
        gate.touch()
        stdout, stderr = child.communicate(timeout=8)
        self.assertEqual(child.returncode, 23, (stdout, stderr))
        self.assertEqual(stdout.count("Resuming Codex"), 1)
        self.assertIn("after 7-day quota reset", stdout)
        self.assertEqual(
            (self.project / "order").read_text().count("Continue the previous task"), 1
        )

    def test_quota_retry_rejects_a_selected_home_symlink_retarget(self):
        gate = self.quota_fixture(0)
        link = self.link("selected", self.third)
        child = self.start(
            ("first", "project", dict(prompt="quota", repositories_rw=["selected"]))
        )
        self.batch_id(child.stdout.readline())
        waiting = child.stdout.readline()
        while waiting and "Waiting for Codex" not in waiting:
            waiting = child.stdout.readline()
        self.assertIn("Waiting for Codex", waiting)
        link.unlink()
        link.symlink_to(self.other)
        gate.touch()
        stdout, stderr = child.communicate(timeout=8)
        self.assertEqual(child.returncode, 19, (stdout, stderr))
        self.assertIn("Repository resources changed before quota recovery", stderr)
        self.assertEqual((self.project / "order").read_text(), "quota\n")

    @unittest.skipUnless(shutil.which("tmux"), "tmux unavailable")
    def test_quota_wait_is_visible_and_resumes_in_the_live_pane(self):
        self.configure("orchestration", host_max_parallel=1, live_inspect=True)
        gate = self.quota_fixture(0)
        self.link("extra", self.third)
        command = [
            *public_command(self.root),
            "run",
            str(self.project),
            "--repo-ro",
            "extra",
            "--task",
            "quota",
        ]
        child = subprocess.Popen(
            command,
            env=self.env,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        self.addCleanup(self.clean_child, child)
        self.assertIn("FEW_CHAT2AGENT_TMUX_SESSION=", child.stdout.readline())
        attachment = child.stdout.readline().split(": ", 1)[1]
        tmux, socket_flag, socket, *_ = shlex.split(attachment)
        try:
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                pane = subprocess.run(
                    [tmux, socket_flag, socket, "capture-pane", "-p"],
                    text=True,
                    capture_output=True,
                    timeout=2,
                )
                if "Waiting for Codex" in pane.stdout:
                    break
                time.sleep(0.02)
            self.assertIn("Waiting for Codex", pane.stdout)
            blocked = self.manual("other")
            self.assertEqual(blocked.returncode, 75, blocked.stderr)
            self.assertIn("all 1 host slots occupied", blocked.stderr)
        finally:
            gate.touch()
        stdout, stderr = child.communicate(timeout=8)
        self.assertEqual(child.returncode, 0, (stdout, stderr))
        self.assertEqual(
            (self.project / "order").read_text().count("Continue the previous task"), 1
        )

    def test_snapshot_and_reservation_between_tasks(self):
        self.fault("between-tasks")
        prompt = self.root / "prompt.txt"
        prompt.write_text("second")
        alpha = self.link("alpha", self.other)
        beta = self.link("beta", self.third)
        manifest = self.manifest(
            ("first", "alias", "first"),
            (
                "second",
                "alias",
                {"prompt_file": "prompt.txt", "repositories_rw": ["beta", "alpha"]},
                ["first"],
            ),
        )
        child = self.batch("run", manifest, background=True)
        batch_id = self.batch_id(child.stdout.readline())
        self.wait_for(self.store / batch_id / "between")
        self.assertEqual(self.manual("alias").returncode, 75)
        self.assertEqual(self.manual("other").returncode, 75)
        self.assertEqual(json.loads((self.project / "scope").read_text()), {})
        self.assertEqual(self.batch("run", manifest).returncode, 75)
        child.send_signal(signal.SIGTERM)
        stdout, stderr = child.communicate(timeout=10)
        self.assertEqual(child.returncode, 143, (stdout, stderr))
        self.assertEqual(stderr.count("START Codex"), 1)
        self.assertEqual(stdout.count("END Codex"), 1)
        self.env.pop("FIXTURE_FAULT")
        prompt.write_text("changed")
        manifest.unlink()
        state_path = self.store / batch_id / "state.json"
        original = state_path.read_bytes()
        state = json.loads(original)
        self.assertEqual(
            [task["repositories_rw"] for task in state["manifest"]["tasks"]],
            [[], ["alpha", "beta"]],
        )
        self.assertEqual(
            state["resources"]["second"]["bindings"],
            {"alpha": str(self.other), "beta": str(self.third)},
        )
        # Swapping HOME symlinks preserves the root/mode union but changes the bindings.
        alpha.unlink()
        beta.unlink()
        alpha.symlink_to(self.third)
        beta.symlink_to(self.other)
        self.assertEqual(self.batch("resume", batch_id).returncode, 2)
        alpha.unlink()
        beta.unlink()
        alpha.symlink_to(self.other)
        beta.symlink_to(self.third)
        self.third.rename(self.root / "former-third")
        self.third.mkdir()
        self.assertEqual(self.batch("resume", batch_id).returncode, 2)
        self.third.rmdir()
        (self.root / "former-third").rename(self.third)
        self.link("unrelated-alias", self.third)
        self.link("unrelated-change", self.root / "missing")
        resumed = self.batch("resume", batch_id)
        self.assertEqual(resumed.returncode, 0, resumed.stderr)
        self.assertEqual(resumed.stderr.count("START Codex"), 1)
        self.assertEqual(resumed.stdout.count("END Codex"), 1)
        self.assertEqual(self.batch("resume", batch_id).returncode, 0)
        self.assertEqual((self.project / "order").read_text(), "first\nsecond\n")
        self.assertEqual(
            json.loads((self.project / "scope").read_text()),
            {str(self.other): "rw", str(self.third): "rw"},
        )
        self.assertEqual(state_path.read_bytes(), original)
        self.assertEqual(self.manual("alias").returncode, 0)

    def test_kill_after_codex_exit_but_before_receipt_does_not_replay(self):
        self.fault("before-receipt")
        child = self.start(
            ("first", "alias", "first"), ("next", "alias", "never", ["first"])
        )
        batch_id = self.batch_id(child.stdout.readline())
        marker = self.store / batch_id / "before-receipt"
        self.wait_for(marker)
        os.kill(int(marker.read_text()), signal.SIGKILL)
        child.communicate(timeout=8)
        self.assertEqual(child.returncode, 76)
        self.assertEqual(self.batch("resume", batch_id).returncode, 76)
        self.assertEqual((self.project / "order").read_text(), "first\n")
        self.assertEqual(self.manual("alias").returncode, 0)

    def test_fifo_prompt_fails_before_launch(self):
        os.mkfifo(self.root / "fifo")
        manifest = self.manifest(("a", "alias", {"prompt_file": "fifo"}))
        self.assertEqual(self.batch("run", manifest).returncode, 2)
        self.assertFalse(self.store.exists())
        self.assertFalse((self.project / "order").exists())

    def manifest(self, *tasks, parallel=2, name="manifest"):
        path = self.root / (name + ".json")
        path.write_text(
            json.dumps(
                dict(
                    type="few-chat2agent.batch-manifest",
                    version=2,
                    max_parallel=parallel,
                    tasks=[
                        dict(
                            id=task_id,
                            project=project,
                            **({"depends_on": deps} if deps else {}),
                            **(
                                prompt
                                if isinstance(prompt, dict)
                                else {"prompt": prompt}
                            ),
                        )
                        for task_id, project, prompt, *deps_list in tasks
                        for deps in [deps_list[0] if deps_list else []]
                    ],
                )
            )
        )
        return path

    def start(self, *tasks, **options):
        proc = self.batch("run", self.manifest(*tasks, **options), background=True)
        self.addCleanup(self.release_waits)
        return proc

    def release_waits(self):
        for directory in (self.root, self.project, self.other, self.third):
            for marker in directory.glob("wait*.supervisor"):
                marker.with_suffix(".release").touch()

    def manual(self, project, *options, background=False, prompt="manual"):
        command = [
            *public_command(self.root),
            "run",
            str(project),
            *options,
            "--task",
            prompt,
        ]
        settings = dict(
            cwd=self.root,
            env=self.env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        if background:
            child = subprocess.Popen(command, **settings)
            self.addCleanup(self.clean_child, child)
            return child
        return subprocess.run(command, **settings, timeout=10)

    def admission_clock(self, acquisition, timeout):
        """Pause the selected acquisition and advance only its retry clock."""
        self.fault("admission-clock")
        self.env.update(
            FIXTURE_ADMISSION_ROOT=str(self.root),
            FIXTURE_ADMISSION_RANK=str(acquisition),
            FIXTURE_ADMISSION_TIMEOUT=str(int(timeout)),
        )

    def check_admission_contention(self, entry, timeout):
        self.admission_clock(2 if entry == "batch reservation" else 1, timeout)
        if entry == "direct":
            child = self.manual(self.project, background=True)
        else:
            child = self.batch(
                "run", self.manifest(("a", "project", "batch")), background=True
            )
        self.wait_for(self.root / "admission-ready")
        directory = self.locks
        mutex = directory / "resource-admission"
        with os.fdopen(os.open(mutex, os.O_CREAT | os.O_RDWR, 0o600), "r+b") as held:
            fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
            (self.root / "admission-held").touch()
            self.wait_for(self.root / "admission-retried")
            self.assertFalse((self.project / "order").exists())
            self.assertFalse(self.store.exists())
            if timeout:
                stdout, stderr = child.communicate(timeout=8)
                self.assertEqual(child.returncode, 75, (stdout, stderr))
                self.assertEqual(
                    stderr.strip(), "BUSY: resource admission timeout after 15s"
                )
                self.assertTrue((self.root / "admission-deadline").exists())
        if timeout:
            self.assertFalse((self.project / "order").exists())
            self.assertFalse(self.store.exists())
        else:
            (self.root / "admission-released").touch()
            stdout, stderr = child.communicate(timeout=8)
            self.assertEqual(child.returncode, 0, (stdout, stderr))
            self.assertEqual(
                (self.project / "order").read_text(),
                "manual\n" if entry == "direct" else "batch\n",
            )

    def test_direct_admission_timeout(self):
        self.check_admission_contention("direct", timeout=True)

    def test_direct_admission_after_release(self):
        self.check_admission_contention("direct", timeout=False)

    def test_batch_host_policy_admission_timeout(self):
        self.check_admission_contention("batch policy", timeout=True)

    def test_batch_host_policy_admission_after_release(self):
        self.check_admission_contention("batch policy", timeout=False)

    def test_batch_resource_admission_timeout(self):
        self.check_admission_contention("batch reservation", timeout=True)

    def test_batch_resource_admission_after_release(self):
        self.check_admission_contention("batch reservation", timeout=False)

    def report(self, batch_id):
        report = self.batch("status", batch_id)
        self.assertEqual(report.returncode, 0, report.stderr)
        document = json.loads(report.stdout)
        self.assertEqual(document["type"], "few-chat2agent.batch-status")
        self.assertIs(type(document["version"]), int)
        self.assertEqual(document["version"], 2)
        return document

    def link(self, name, target):
        link = self.home / name
        link.symlink_to(target)
        return link

    def test_unknown_registry_refuses_new_batch_without_mutation(self):
        registered = subprocess.run(
            [*public_command(self.root), "manual", "start", "fixture", "old task"],
            env=self.env,
            capture_output=True,
            text=True,
            timeout=5,
        )
        self.assertEqual(registered.returncode, 0, registered.stderr)
        path = self.root / "data/tasks/tasks.json"
        old = json.loads(path.read_text())
        old["tasks"][registered.stdout.strip()]["version"] = 1
        path.write_text(json.dumps(old))
        before = path.read_bytes()
        result = self.batch("run", self.manifest(("a", "project", "never admitted")))
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual(path.read_bytes(), before)
        self.assertFalse(self.store.exists())
        self.assertFalse((self.project / "order").exists())

    def test_typed_v1_batch_is_rejected_without_mutation(self):
        manifest = self.manifest(("a", "project", "never"))
        old = json.loads(manifest.read_text())
        old["version"] = 1
        manifest.write_text(json.dumps(old))
        result = self.batch("run", manifest)
        self.assertEqual(result.returncode, 2)
        self.assertIn("Unsupported batch manifest version 1", result.stderr)
        self.assertFalse(self.store.exists())
        self.assertFalse((self.project / "order").exists())

        manifest = self.manifest(("a", "project", "first"))
        result = self.batch("run", manifest)
        self.assertEqual(result.returncode, 0)
        batch_id = self.batch_id(result.stdout)
        directory = self.store / batch_id
        state_path = directory / "state.json"
        state = json.loads(state_path.read_text())
        state["version"] = 1
        state["manifest"]["version"] = 1
        state_path.write_text(json.dumps(state))
        before = {p.name: p.read_bytes() for p in directory.iterdir()}
        for command in ("status", "resume"):
            result = self.batch(command, batch_id)
            self.assertEqual(result.returncode, 2)
            self.assertIn("Unsupported batch state version 1", result.stderr)
            self.assertEqual({p.name: p.read_bytes() for p in directory.iterdir()}, before)

    def test_old_batch_formats_are_rejected_without_mutation(self):
        project = str(self.project)
        task = dict(id="a", project=project, prompt="never", depends_on=[])
        identity = [
            [info.st_dev, info.st_ino]
            for info in (path.stat() for path in (self.project, *self.project.parents))
        ]
        roots = {project: dict(mode="rw", identity=identity)}
        cases = (
            (
                dict(version=1, project=project, tasks=[dict(id="a", prompt="never")]),
                {},
            ),
            (dict(version=2, max_parallel=1, tasks=[task]), {project: roots}),
            (
                dict(version=3, max_parallel=1, tasks=[dict(task, repositories=[])]),
                {"a": dict(roots=roots, bindings={})},
            ),
        )
        for index, (manifest, resources) in enumerate(cases):
            with self.subTest(manifest=manifest):
                path = self.root / "old.json"
                path.write_text(json.dumps(manifest))
                batch_ids = list(self.store.iterdir()) if self.store.exists() else []
                result = self.batch("run", path)
                self.assertEqual(result.returncode, 2)
                self.assertIn(
                    "Unsupported batch manifest type",
                    result.stderr,
                )
                self.assertEqual(
                    list(self.store.iterdir()) if self.store.exists() else [], batch_ids
                )

                batch_id = f"{index:032x}"
                directory = self.store / batch_id
                from few_chat2agent.system.runtime_storage import data_root

                data_root(self.root, write=True)
                self.store.mkdir(mode=0o700, exist_ok=True)
                directory.mkdir(mode=0o700)
                state = dict(batch_id=batch_id, manifest=manifest, resources=resources)
                files = {
                    "state.json": json.dumps(state).encode(),
                    f"{batch_id}-1.json.started": b'{"attempt": "preserve this record"}\n',
                }
                for name, data in files.items():
                    record = directory / name
                    record.write_bytes(data)
                    record.chmod(0o600)
                for command in ("status", "resume"):
                    result = self.batch(command, batch_id)
                    self.assertEqual(result.returncode, 2)
                    self.assertIn(
                        "Unsupported batch state type",
                        result.stderr,
                    )
                    self.assertEqual(
                        {
                            record.name: record.read_bytes()
                            for record in directory.iterdir()
                        },
                        files,
                    )
        self.assertFalse((self.project / "order").exists())

    def test_rejects_ambiguous_repository_declarations(self):
        self.link("extra", self.other)
        self.link("same-root", self.other)
        self.link("primary", self.project)
        self.link("broken", self.root / "missing")
        self.link("escape", self.root)
        self.link("home-root", self.home)
        (self.home / "regular").touch()
        (self.project / "nested").mkdir()
        self.link("nested", self.project / "nested")
        old_registry = self.home / ".few-chat2agent-repos"
        old_registry.mkdir()
        (old_registry / "legacy").symlink_to(self.third)
        result = self.manual("project", "--repo-rw", "legacy")
        self.assertEqual(result.returncode, 2)
        self.assertIn("Missing repository under HOME: legacy", result.stderr)
        for options in (
            ("--repo", "extra"),
            ("--repo-ro", "../other"),
            ("--repo-ro", str(self.other)),
            ("--repo-ro", "project/nested"),
            ("--repo-ro", "nested"),
            ("--repo-ro", "escape"),
            ("--repo-ro", "home-root"),
            ("--repo-ro", "extra", "--repo-ro", "extra"),
            ("--repo-ro", "extra", "--repo-rw", "extra"),
            ("--repo-ro", "extra", "--repo-rw", "same-root"),
            ("--repo-rw", "extra", "--repo-rw", "same-root"),
            ("--repo-ro", "primary"),
            ("--repo-rw", "primary"),
            ("--repo-rw", "missing"),
            ("--repo-rw", "broken"),
            ("--repo-ro", "regular"),
        ):
            with self.subTest(options=options):
                self.assertEqual(self.manual("project", *options).returncode, 2)
        self.assertFalse((self.project / "order").exists())

    def test_direct_and_resumed_missions_select_explicit_modes(self):
        self.link("extra", self.other)
        for mode in ("ro", "rw"):
            result = self.manual("project", f"--repo-{mode}", "extra")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(
                json.loads((self.project / "scope").read_text()),
                {str(self.other): mode},
            )
        result = subprocess.run(
            [
                *public_command(self.root),
                "run",
                self.project,
                "--resume",
                "12345678-1234-1234-1234-123456789abc",
                "--repo-ro",
                "extra",
                "--repo-rw",
                "third",
                "--task",
                "--repo-ro",
            ],
            cwd=self.root,
            env=self.env,
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.project / "order").read_text().endswith("--repo-ro\n"))
        self.assertEqual(
            json.loads((self.project / "scope").read_text()),
            {str(self.other): "ro", str(self.third): "rw"},
        )

    def test_invalid_graphs_and_limits_are_rejected_before_publication(self):
        graphs = [
            [("a", "project", "x", ["a"])],
            [("a", "project", "x", ["b"]), ("b", "other", "x", ["a"])],
            [("a", "project", "x", ["missing"])],
            [("a", "project", "x", ["b", "b"]), ("b", "other", "x")],
            [("a", "project", "x"), ("a", "other", "x")],
        ]
        for graph in graphs:
            with self.subTest(graph=graph):
                self.assertEqual(self.batch("run", self.manifest(*graph)).returncode, 2)
        for cap in (0, True, 1.5):
            self.assertEqual(
                self.batch(
                    "run", self.manifest(("a", "project", "x"), parallel=cap)
                ).returncode,
                2,
            )
        self.assertFalse(self.store.exists())

    def test_scoped_union_and_internal_waits(self):
        self.configure("orchestration", host_max_parallel=3)
        child = self.start(
            (
                "parent",
                "project",
                dict(prompt="wait-parent", write_scopes=["/tree", "/tree/child"]),
            ),
            ("child", "alias", dict(prompt="child", write_scopes=["/tree/child"])),
            (
                "sibling",
                "project",
                dict(prompt="wait-sibling", write_scopes=["/treehouse"]),
            ),
            (
                "later",
                "project",
                dict(prompt="create-later", write_scopes=["/future/path"]),
                ["parent"],
            ),
        )
        self.wait_for(self.root / "wait-parent.supervisor")
        self.wait_for(self.root / "wait-sibling.supervisor")
        self.assertEqual(
            json.loads((self.root / "wait-parent.scopes").read_text()), ["/tree"]
        )
        self.assertFalse((self.root / "child.scopes").exists())
        for scope in ("/tree/child", "/future", "/"):
            refused = self.manual("alias", "--write-scope", scope)
            self.assertEqual(refused.returncode, 75, refused.stderr)
            self.assertIn("requested scope", refused.stderr)
            self.assertIn("reserved scope", refused.stderr)
        allowed = self.manual("alias", "--write-scope", "/independent")
        self.assertEqual(allowed.returncode, 0, allowed.stderr)
        (self.root / "wait-parent.release").touch()
        (self.root / "wait-sibling.release").touch()
        stdout, stderr = child.communicate(timeout=10)
        self.assertEqual(child.returncode, 0, (stdout, stderr))
        self.assertRegex(stderr, r"WAITING: batch .* task child on task parent")
        self.assertTrue((self.project / "future/path").is_dir())

    def test_scope_validation_rejects_files_links_and_invalid_declarations(self):
        (self.project / "file").touch()
        (self.project / "link").symlink_to(self.other)
        (self.project / "alias").symlink_to(self.project / "missing")
        for scopes in (
            None,
            [],
            "/tree",
            ["/../escape"],
            ["/./tree"],
            ["tree"],
            ["/file"],
            ["/link/future"],
            ["/alias"],
            ["/.git/objects"],
        ):
            with self.subTest(scopes=scopes):
                manifest = self.manifest(
                    ("a", "project", dict(prompt="never", write_scopes=scopes))
                )
                self.assertEqual(self.batch("run", manifest).returncode, 2)
        self.assertFalse(self.store.exists())
        for scope in ("/link", "/file", "/../outside"):
            self.assertEqual(
                self.manual("project", "--write-scope", scope).returncode, 2
            )

    def test_scoped_parent_crash_and_resume_after_materialization(self):
        child = self.start(
            ("a", "project", dict(prompt="wait-create", write_scopes=["/tree"])),
            (
                "b",
                "alias",
                dict(prompt="create-child", write_scopes=["/tree/child"]),
                ["a"],
            ),
        )
        self.wait_for(self.root / "wait-create.supervisor")
        (batch_id,) = os.listdir(self.store)
        self.kill_supervisor(child)
        child.wait(timeout=5)
        self.assertEqual(self.batch("resume", batch_id).returncode, 75)
        self.assertEqual(
            self.manual("project", "--write-scope", "/tree/child").returncode, 75
        )
        (self.project / "tree").mkdir()
        (self.root / "wait-create.release").touch()
        child.communicate(timeout=10)
        result = self.batch("resume", batch_id)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.project / "tree/child").is_dir())

    def test_scoped_resume_refuses_replaced_existing_ancestor(self):
        ancestor = self.project / "tree"
        ancestor.mkdir()
        child = self.start(
            ("a", "project", dict(prompt="wait-first", write_scopes=["/first"])),
            (
                "b",
                "project",
                dict(prompt="create-child", write_scopes=["/tree/child"]),
                ["a"],
            ),
        )
        self.wait_for(self.root / "wait-first.supervisor")
        (batch_id,) = os.listdir(self.store)
        self.kill_supervisor(child)
        child.wait(timeout=5)
        (self.root / "wait-first.release").touch()
        child.communicate(timeout=10)
        ancestor.rename(self.project / "original")
        ancestor.mkdir()
        result = self.batch("resume", batch_id)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertFalse((ancestor / "child").exists())

    def test_whole_project_external_read_conflicts_with_scoped_writer(self):
        self.configure("orchestration", host_max_parallel=3)
        child = self.start(
            ("writer", "project", dict(prompt="wait-writer", write_scopes=["/tree"])),
            ("reader", "other", dict(prompt="read", repositories_ro=["project"])),
        )
        self.wait_for(self.root / "wait-writer.supervisor")
        self.assertFalse((self.other / "order").exists())
        self.assertEqual(self.manual("third", "--repo-ro", "project").returncode, 75)
        self.assertEqual(
            self.manual("project", "--write-scope", "/sibling").returncode, 75
        )
        (self.root / "wait-writer.release").touch()
        stdout, stderr = child.communicate(timeout=10)
        self.assertEqual(child.returncode, 0, (stdout, stderr))
        self.assertIn("task reader on task writer", stderr)
        self.assertEqual((self.other / "order").read_text(), "read\n")

    def test_scoped_worker_crash_fences_covered_child(self):
        child = self.start(
            ("a", "project", dict(prompt="wait-child", write_scopes=["/tree/child"])),
            ("b", "project", dict(prompt="never", write_scopes=["/tree"]), ["a"]),
        )
        marker = self.root / "wait-child.supervisor"
        self.wait_for(marker)
        (batch_id,) = os.listdir(self.store)
        os.kill(int(marker.read_text()), signal.SIGKILL)
        child.wait(timeout=5)
        (self.root / "wait-child.release").touch()
        child.communicate(timeout=10)
        self.assertEqual(child.returncode, 76)
        self.assertEqual(self.batch("resume", batch_id).returncode, 76)
        for scope in ("/", "/tree", "/tree/child/grandchild"):
            self.assertEqual(
                self.manual("alias", "--write-scope", scope).returncode, 76
            )
        self.assertEqual(
            self.manual("alias", "--write-scope", "/tree/sibling").returncode, 0
        )

    def test_graph_priority_alias_and_skip_blocked_ready_task(self):
        child = self.start(
            ("dependent", "alias", "dependent", ["first", "independent"]),
            ("first", "project", "wait-first"),
            ("blocked", "alias", "blocked"),
            ("independent", "other", "wait-other"),
        )
        self.wait_for(self.project / "wait-first.supervisor")
        self.wait_for(self.other / "wait-other.supervisor")
        self.assertEqual((self.project / "order").read_text(), "wait-first\n")
        self.assertEqual(self.manual("alias").returncode, 75)
        (self.other / "wait-other.release").touch()
        (batch_id,) = os.listdir(self.store)
        self.wait_for(self.store / batch_id / f"{batch_id}-4.json")
        (self.project / "wait-first.release").touch()
        stdout, stderr = child.communicate(timeout=10)
        self.assertEqual(child.returncode, 0, stderr)
        self.assertEqual(
            (self.project / "order").read_text(), "wait-first\ndependent\nblocked\n"
        )
        self.assertEqual(stderr.count("START Codex"), 4)
        self.assertEqual(stdout.count("END Codex"), 4)
        batch_id = self.batch_id(stdout)
        self.assertEqual(self.batch("resume", batch_id).returncode, 0)
        rows = self.report(batch_id)["tasks"]
        self.assertEqual([row["status"] for row in rows], ["succeeded"] * 4)
        self.assertEqual(len({row["session_id"] for row in rows}), 4)

    def test_global_host_cap_and_continuous_reservation(self):
        self.configure("orchestration", host_max_parallel=1)
        first = self.start(("a", "project", "wait-first"))
        self.wait_for(self.project / "wait-first.supervisor")
        self.configure("orchestration", host_max_parallel=2)
        incompatible = self.batch("run", self.manifest(("x", "third", "never")))
        self.assertEqual(incompatible.returncode, 75, incompatible.stderr)
        self.assertIn("active=1, requested=2", incompatible.stderr)
        self.assertIn("conf.samples/few-chat2agent.jsonc", incompatible.stderr)
        direct = self.manual("third")
        self.assertEqual(direct.returncode, 75, direct.stderr)
        self.assertIn("active=1, requested=2", direct.stderr)
        self.configure("orchestration", host_max_parallel=1)
        second = self.start(("b", "other", "wait-second"), ("c", "third", "wait-third"))
        deadline = time.monotonic() + 5
        while len(list(self.store.iterdir())) < 2 and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertEqual(len(list(self.store.iterdir())), 2)
        self.assertEqual(self.manual("third").returncode, 75)
        self.assertFalse((self.other / "order").exists())
        (self.project / "wait-first.release").touch()
        first.communicate(timeout=10)
        self.wait_for(self.other / "wait-second.supervisor")
        self.assertFalse((self.third / "order").exists())
        self.release_waits()
        self.wait_for(self.third / "wait-third.supervisor")
        self.release_waits()
        stdout, stderr = second.communicate(timeout=10)
        self.assertEqual(second.returncode, 0, (stdout, stderr))

    def test_direct_resume_blocks_batch_and_excludes_manual_tracking(self):
        self.configure("orchestration", host_max_parallel=1)
        direct = self.manual(
            "project",
            "--resume",
            "12345678-1234-1234-1234-123456789abc",
            background=True,
            prompt="wait-direct",
        )
        self.addCleanup(self.release_waits)
        self.wait_for(self.project / "wait-direct.supervisor")
        batch = self.start(("a", "other", "wait-batch"), parallel=3)
        self.batch_id(batch.stdout.readline())
        blocked = self.manual("third")
        self.assertEqual(blocked.returncode, 75, blocked.stderr)
        self.assertIn("all 1 host slots occupied", blocked.stderr)
        tracked = subprocess.run(
            [
                *public_command(self.root),
                "manual",
                "start",
                str(self.third),
                "manual tracking",
            ],
            cwd=self.root,
            env=self.env,
            capture_output=True,
            text=True,
            timeout=5,
        )
        self.assertEqual(tracked.returncode, 0, tracked.stderr)
        self.assertFalse((self.other / "order").exists())
        self.release_waits()
        self.assertEqual(direct.communicate(timeout=8)[1].count("START Codex"), 1)
        self.assertEqual(direct.returncode, 0)
        self.wait_for(self.other / "wait-batch.supervisor")
        self.assertEqual(self.manual("third").returncode, 75)
        self.release_waits()
        _, stderr = batch.communicate(timeout=8)
        self.assertEqual(batch.returncode, 0, stderr)
        self.assertIn(
            "max_parallel=3 exceeds orchestration.host_max_parallel=1", stderr
        )
        self.assertIn("Effective batch limit=1", stderr)
        self.assertIn("conf.samples/few-chat2agent.jsonc", stderr)

    def test_direct_crash_leaves_codex_holding_slot_and_policy(self):
        self.configure("orchestration", host_max_parallel=1)
        direct = self.manual("project", background=True, prompt="wait-direct")
        self.addCleanup(self.release_waits)
        self.wait_for(self.project / "wait-direct.supervisor")
        self.kill_supervisor(direct)
        direct.wait(timeout=5)
        blocked = self.manual("other")
        self.assertEqual(blocked.returncode, 75, blocked.stderr)
        self.assertIn("all 1 host slots occupied", blocked.stderr)
        self.configure("orchestration", host_max_parallel=2)
        blocked = self.batch("run", self.manifest(("a", "other", "never")))
        self.assertEqual(blocked.returncode, 75, blocked.stderr)
        self.assertIn("active=1, requested=2", blocked.stderr)
        self.release_waits()
        direct.communicate(timeout=8)
        self.assertEqual(self.manual("other").returncode, 0)
        self.assertEqual(self.manual("project").returncode, 76)

    def test_capture_disabled_cannot_confirm_batch_success(self):
        self.configure("codex", capture_metadata=False)
        self.env["FEW_CHAT2AGENT_NOTIFY_METADATA"] = "1"
        result = self.batch(
            "run",
            self.manifest(("a", "project", "complete"), ("b", "other", "never", ["a"])),
        )
        self.assertNotEqual(result.returncode, 0)
        rows = self.report(self.batch_id(result.stdout))["tasks"]
        self.assertEqual([row["status"] for row in rows], ["failed", "blocked"])
        self.assertFalse((self.other / "order").exists())

    def test_quota_retry_keeps_frozen_model_after_config_change(self):
        gate = self.quota_fixture(0)
        self.configure(
            "codex",
            model="fixture-model",
            model_reasoning_effort="high",
            extra_args=["--skip-git-repo-check", "--fixture-native=one token"],
        )
        self.env["FIXTURE_EXPECT_MODEL"] = "fixture-model"
        self.env["FIXTURE_EXPECT_EXTRA_ARG"] = "--fixture-native=one token"
        child = self.start(("a", "project", "quota"), ("b", "other", "later", ["a"]))
        batch_id = self.batch_id(child.stdout.readline())
        waiting = child.stdout.readline()
        while waiting and "Waiting for Codex" not in waiting:
            waiting = child.stdout.readline()
        self.assertIn("Waiting for Codex", waiting)
        self.configure("codex", model="changed", extra_args=["--different=value"])
        self.configure("workflow", git=True)
        gate.touch()
        stdout, stderr = child.communicate(timeout=10)
        self.assertEqual(child.returncode, 0, (stdout, stderr))
        rows = self.report(batch_id)["tasks"]
        self.assertEqual([row["status"] for row in rows], ["succeeded", "succeeded"])
        for row in rows:
            self.assertEqual(
                row["result"]["model_settings"]["model"]["configured"], "fixture-model"
            )
        self.assertIsNone(rows[0]["result"]["model_settings"]["model"]["observed"])

    def test_default_cap_and_retired_configuration(self):
        self.configure("orchestration", host_max_parallel=8)
        self.env["FEW_CHAT2AGENT_BATCH_HOST_MAX_PARALLEL"] = "1"
        self.env["FEW_CHAT2AGENT_HOST_MAX_PARALLEL"] = "invalid"
        self.assertEqual(self.manual("project").returncode, 0)
        self.assertEqual(len(list(self.locks.glob("v2-cap-8"))), 1)
        self.assertEqual(
            self.batch("run", self.manifest(("a", "third", "complete"))).returncode, 0
        )

    def test_shared_external_and_writer_contention(self):
        repository = self.home / "z-external"
        repository.mkdir()
        self.link("first", repository)
        self.link("alias", repository)
        self.link("unrelated-broken", self.root / "missing")
        reader = dict(prompt="wait-reader", repositories_ro=["first"])
        child = self.start(("a", "project", reader))
        self.wait_for(self.project / "wait-reader.supervisor")
        self.assertEqual(
            json.loads((self.project / "scope").read_text()), {str(repository): "ro"}
        )
        self.assertEqual(self.manual("other", "--repo-ro", "alias").returncode, 0)
        self.assertEqual(self.manual("third").returncode, 0)
        self.assertEqual(json.loads((self.third / "scope").read_text()), {})
        self.assertEqual(self.manual(repository).returncode, 75)
        blocked = self.manual("third", "--repo-rw", "first")
        self.assertEqual(blocked.returncode, 75, blocked.stderr)
        self.assertIn(
            f"BUSY: already reserved or running: {repository}", blocked.stderr
        )
        contender = self.manifest(
            ("c", "third", dict(prompt="never", repositories_rw=["first"]))
        )
        blocked = self.batch("run", contender)
        self.assertEqual(blocked.returncode, 75, blocked.stderr)
        self.assertIn(
            f"BUSY: already reserved or running: {repository}", blocked.stderr
        )
        self.assertEqual(len(list(self.store.iterdir())), 1)
        self.assertEqual(self.manual("third").returncode, 0)
        self.release_waits()
        child.communicate(timeout=10)
        self.assertEqual(child.returncode, 0)

        writer = self.start(
            ("a", "project", dict(prompt="wait-writer", repositories_rw=["first"])),
            ("b", "other", "independent"),
            ("c", "project", dict(prompt="inspect", repositories_ro=["first"]), ["a"]),
        )
        self.wait_for(self.project / "wait-writer.supervisor")
        self.wait_for(self.other / "order", "independent")
        self.assertEqual(
            json.loads((self.project / "scope").read_text()), {str(repository): "rw"}
        )
        blocked = self.manual("third", "--repo-rw", "first")
        self.assertEqual(blocked.returncode, 75, blocked.stderr)
        self.assertIn(str(repository), blocked.stderr)
        blocked = self.manual("third", "--repo-ro", "alias")
        self.assertEqual(blocked.returncode, 75, blocked.stderr)
        self.assertIn(str(repository), blocked.stderr)
        self.release_waits()
        stdout, stderr = writer.communicate(timeout=10)
        self.assertEqual(writer.returncode, 0, (stdout, stderr))
        self.assertEqual(
            json.loads((self.project / "scope").read_text()), {str(repository): "ro"}
        )

    def test_nested_worktree_and_resource_drift(self):
        nested = self.project / "nested"
        nested.mkdir()
        rejected = self.batch(
            "run", self.manifest(("a", "project", "x"), ("b", "project/nested", "y"))
        )
        self.assertEqual(rejected.returncode, 2, rejected.stderr)
        (self.other / ".git").write_text("gitdir: /unavailable/worktree\n")
        rejected = self.batch("run", self.manifest(("a", "other", "x")))
        self.assertEqual(rejected.returncode, 2, rejected.stderr)
        (self.other / ".git").unlink()
        link = self.link("selected", self.third)
        child = self.start(
            ("a", "project", "wait-first"),
            ("b", "other", dict(prompt="never", repositories_ro=["selected"]), ["a"]),
        )
        self.wait_for(self.project / "wait-first.supervisor")
        blocked = self.manual(nested)
        self.assertEqual(blocked.returncode, 75)
        self.assertIn(str(self.project), blocked.stderr)
        link.unlink()
        link.symlink_to(self.root / "missing")
        self.release_waits()
        stdout, stderr = child.communicate(timeout=10)
        self.assertEqual(child.returncode, 2, stderr)
        rows = self.report(self.batch_id(stdout))["tasks"]
        self.assertEqual([row["status"] for row in rows], ["succeeded", "failed"])
        self.assertFalse((self.other / "order").exists())

    def test_failure_drains_without_admitting_dependants(self):
        child = self.start(
            ("a", "project", "wait-first"),
            ("b", "other", "fail"),
            ("c", "third", "never", ["b"]),
        )
        self.wait_for(self.project / "wait-first.supervisor")
        self.wait_for(self.other / "order", "fail")
        # Keep the first worker blocked until the scheduler reaps the failure.
        # The scheduler holds the second slot until it observes that worker exit.
        (batch_id,) = os.listdir(self.store)
        self.wait_for(self.store / batch_id / f"{batch_id}-2.json")
        lock_dir = self.locks
        with (lock_dir / "v2-slot-1").open("rb") as slot:
            deadline = time.monotonic() + 5
            while True:
                try:
                    fcntl.flock(slot, fcntl.LOCK_SH | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    self.assertLess(
                        time.monotonic(), deadline, "Failed worker still holds its slot"
                    )
                    time.sleep(0.02)
        self.assertIsNone(child.poll())
        report = self.report(batch_id)
        self.assertEqual(report["status"], "running")
        self.assertEqual(
            [row["status"] for row in report["tasks"]], ["running", "failed", "blocked"]
        )
        self.release_waits()
        stdout, stderr = child.communicate(timeout=10)
        self.assertEqual(child.returncode, 19, stderr)
        batch_id = self.batch_id(stdout)
        self.assertEqual(self.batch("resume", batch_id).returncode, 19)
        self.assertEqual(
            [row["status"] for row in self.report(batch_id)["tasks"]],
            ["succeeded", "failed", "blocked"],
        )
        self.assertFalse((self.third / "order").exists())

    def test_warning_releases_transitive_dependencies_and_is_preserved(self):
        manifest = self.manifest(
            ("warning", "project", "warning-functional"),
            ("child", "project", "child", ["warning"]),
            ("grandchild", "project", "grandchild", ["child"]),
            parallel=1,
        )
        result = self.batch("run", manifest)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("⚠️ WARN", result.stdout)
        batch_id = self.batch_id(result.stdout)
        report = self.report(batch_id)
        self.assertEqual(report["status"], "warning")
        self.assertEqual(
            [row["status"] for row in report["tasks"]],
            ["warning", "succeeded", "succeeded"],
        )
        self.assertEqual(report["tasks"][0]["result"]["exit_code"], 0)
        self.assertEqual(self.batch("resume", batch_id).returncode, 0)
        self.assertEqual(self.report(batch_id), report)
        self.assertEqual(
            (self.project / "order").read_text(),
            "warning-functional\nchild\ngrandchild\n",
        )

    def test_invalid_warning_evidence_cannot_release_dependencies(self):
        manifest = self.manifest(
            ("nonzero", "project", "warning-nonzero"),
            ("invalid", "project", "warning-invalid"),
            ("session", "project", "warning-session"),
            ("capture", "project", "warning-capture"),
            (
                "blocked",
                "project",
                "never",
                ["nonzero", "invalid", "session", "capture"],
            ),
            ("independent", "project", "independent"),
            parallel=1,
        )
        result = self.batch("run", manifest)
        self.assertNotEqual(result.returncode, 0)
        report = self.report(self.batch_id(result.stdout))
        self.assertEqual(
            [row["status"] for row in report["tasks"]],
            ["failed", "failed", "failed", "failed", "blocked", "succeeded"],
        )
        self.assertEqual(report["tasks"][0]["result"]["exit_code"], 19)
        self.assertTrue(
            all(row["result"]["functional"] is None for row in report["tasks"][:4])
        )
        self.assertNotIn("⚠️ WARN", result.stdout)
        self.assertEqual(result.stdout.count("❌ ERROR"), 4)
        self.assertIn("✅ END", result.stdout)

    def test_warning_survives_explicit_failure_recovery(self):
        self.enable_emergency_abort()
        manifest = self.manifest(
            ("warning", "project", "warning-functional"),
            ("failure", "project", "recover-auth", ["warning"]),
            ("dependent", "project", "after-recovery", ["failure"]),
            ("independent", "project", "independent"),
            parallel=1,
        )
        first = self.batch("run", manifest)
        self.assertNotEqual(first.returncode, 0)
        batch_id = self.batch_id(first.stdout)
        report = self.report(batch_id)
        self.assertEqual(report["status"], "failed")
        self.assertEqual(
            [row["status"] for row in report["tasks"]],
            ["warning", "failed", "blocked", "succeeded"],
        )
        warning = report["tasks"][0]
        self.assertEqual(self.batch("resume", batch_id).returncode, first.returncode)
        recovered = self.recovery(batch_id)
        self.assertEqual(recovered.returncode, 0, recovered.stderr)
        report = self.report(batch_id)
        self.assertEqual(report["status"], "warning")
        self.assertEqual(report["tasks"][0], warning)
        self.assertEqual(
            [row["status"] for row in report["tasks"]],
            ["warning", "succeeded", "succeeded", "succeeded"],
        )
        self.assertEqual(
            (self.project / "order").read_text().count("warning-functional\n"), 1
        )

    def test_public_batch_cli_keeps_independent_branch_after_insufficient_results(self):
        manifest = self.manifest(
            ("partial", "project", "partial-functional"),
            ("dependent", "project", "never-dependent", ["partial"]),
            ("transitive", "project", "never-transitive", ["dependent"]),
            ("missing", "other", "missing-functional"),
            ("missing_child", "other", "never-missing-child", ["missing"]),
            ("independent", "third", "independent"),
            parallel=1,
        )
        command = [*public_command(self.root), "batch"]
        result = subprocess.run(
            [*command, "run", str(manifest)],
            cwd=self.root,
            env=self.env,
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertNotEqual(result.returncode, 0, result.stdout)
        batch_id = self.batch_id(result.stdout)
        status = subprocess.run(
            [*command, "status", batch_id],
            cwd=self.root,
            env=self.env,
            capture_output=True,
            text=True,
            timeout=5,
        )
        self.assertEqual(status.returncode, 0, status.stderr)
        report = json.loads(status.stdout)
        self.assertEqual(report["status"], "failed")
        self.assertEqual(
            [row["status"] for row in report["tasks"]],
            ["partial", "blocked", "blocked", "failed", "blocked", "succeeded"],
        )
        for rank in (0, 3, 5):
            self.assertEqual(report["tasks"][rank]["result"]["process_exit"], 0)
        self.assertIn("⚠️ WARN", result.stdout)
        self.assertIn("outcome: PARTIAL", result.stdout)
        self.assertIn("❌ ERROR", result.stdout)
        self.assertIn("outcome: FAILED", result.stdout)
        self.assertEqual((self.project / "order").read_text(), "partial-functional\n")
        self.assertEqual((self.other / "order").read_text(), "missing-functional\n")
        self.assertEqual((self.third / "order").read_text(), "independent\n")

    def test_explicit_signal_reaches_all_supervisors(self):
        child = self.start(
            ("a", "project", "wait-first"),
            ("b", "other", "wait-second"),
            ("c", "third", "never", ["a"]),
        )
        self.wait_for(self.project / "wait-first.supervisor")
        self.wait_for(self.other / "wait-second.supervisor")
        (batch_id,) = os.listdir(self.store)
        self.assertEqual(self.batch("resume", batch_id).returncode, 75)
        child.send_signal(signal.SIGTERM)
        stdout, stderr = child.communicate(timeout=10)
        self.assertEqual(child.returncode, 143, (stdout, stderr))
        rows = self.report(batch_id)["tasks"]
        self.assertEqual(
            [row["status"] for row in rows], ["aborted", "aborted", "blocked"]
        )
        self.assertEqual([row["result"]["signal"] for row in rows[:2]], [15, 15])
        self.assertEqual(self.batch("resume", batch_id).returncode, 143)
        self.assertEqual(self.manual("project").returncode, 0)

    def test_parent_crash_keeps_worker_slot_and_reservation_then_resumes(self):
        child = self.start(
            ("a", "project", "wait-first"), ("b", "other", "later", ["a"])
        )
        self.wait_for(self.project / "wait-first.supervisor")
        (batch_id,) = os.listdir(self.store)
        report = self.report(batch_id)
        self.assertEqual(report["status"], "running")
        self.assertEqual(
            [row["status"] for row in report["tasks"]], ["running", "pending"]
        )
        self.kill_supervisor(child)
        child.wait(timeout=5)
        self.assertEqual(self.report(batch_id)["status"], "running")
        self.assertEqual(self.batch("resume", batch_id).returncode, 75)
        self.assertEqual(self.manual("other").returncode, 75)
        self.configure("orchestration", host_max_parallel=1)
        challenger = self.batch("run", self.manifest(("c", "third", "never")))
        self.assertEqual(challenger.returncode, 75, challenger.stderr)
        self.assertFalse((self.third / "order").exists())
        self.release_waits()
        child.communicate(timeout=10)
        self.assertEqual(
            [row["status"] for row in self.report(batch_id)["tasks"]],
            ["succeeded", "pending"],
        )
        rejected = self.batch("resume", batch_id)
        self.assertEqual(rejected.returncode, 2, rejected.stderr)
        self.assertIn("Frozen batch configuration has changed", rejected.stderr)
        self.assertFalse((self.other / "order").exists())
        self.configure("orchestration", host_max_parallel=2)
        result = self.batch("resume", batch_id)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.project / "order").read_text(), "wait-first\n")
        self.assertEqual((self.other / "order").read_text(), "later\n")

    def test_worker_crash_fences_reader_and_retains_session(self):
        self.configure("orchestration", host_max_parallel=1)
        external = self.home / "external"
        external.mkdir()
        link = self.link("selected", external)
        child = self.start(
            ("a", "project", dict(prompt="wait-first", repositories_ro=["selected"])),
            ("b", "other", "never", ["a"]),
        )
        marker = self.project / "wait-first.supervisor"
        self.wait_for(marker)
        (batch_id,) = os.listdir(self.store)
        self.wait_for(self.store / batch_id / f"{batch_id}-1.json.provisional")
        self.assertEqual(self.report(batch_id)["status"], "running")
        os.kill(int(marker.read_text()), signal.SIGKILL)
        child.wait(timeout=5)
        self.assertEqual(self.report(batch_id)["status"], "unknown")
        self.assertFalse((self.project / "wait-first.done").exists())
        blocked = self.manual("third")
        self.assertEqual(blocked.returncode, 75, blocked.stderr)
        self.assertIn("all 1 host slots occupied", blocked.stderr)
        self.release_waits()
        stdout, stderr = child.communicate(timeout=10)
        self.assertEqual(child.returncode, 76, (stdout, stderr))
        self.assertEqual(self.batch("resume", batch_id).returncode, 76)
        row = self.report(batch_id)["tasks"][0]
        self.assertEqual(row["status"], "unknown")
        self.assertIn("provisional_session_id", row)
        self.assertNotIn("session_id", row)
        self.assertEqual(self.manual("third").returncode, 0)
        self.assertEqual(self.manual("third", "--repo-ro", "selected").returncode, 76)
        link.unlink()
        self.assertEqual(self.manual(external).returncode, 76)
        self.assertFalse((self.other / "order").exists())

    def test_worker_record_requires_live_matching_identity(self):
        child = self.start(("a", "project", "wait-first"))
        marker = self.project / "wait-first.supervisor"
        self.wait_for(marker)
        (batch_id,) = os.listdir(self.store)
        path = self.store / batch_id / f"{batch_id}-1.json.worker"
        original = path.read_text()
        record = json.loads(original)
        self.assertEqual(record["pid"], int(marker.read_text()))
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.report(batch_id)["status"], "running")
        path.unlink()
        self.assertEqual(self.report(batch_id)["status"], "unknown")  # Legacy claim.
        path.symlink_to(path.with_suffix(".started"))
        self.assertEqual(self.report(batch_id)["status"], "unknown")
        path.unlink()
        path.touch(mode=0o600)
        with subprocess.Popen(["/bin/true"]) as zombie:
            os.waitid(os.P_PID, zombie.pid, os.WEXITED | os.WNOWAIT)
            columns = (
                Path(f"/proc/{zombie.pid}/stat").read_bytes().rsplit(b")", 1)[1].split()
            )
            self.assertEqual(columns[0], b"Z")
            for invalid in (
                dict(record, type="few-chat2agent.task-receipt"),
                dict(record, version=True),
                dict(record, version=2),
                {key: value for key, value in record.items() if key != "type"},
                dict(record, start_ticks=record["start_ticks"] + 1),  # PID reuse.
                dict(record, boot_id="00000000-0000-0000-0000-000000000000"),
                dict(record, pid=zombie.pid, start_ticks=int(columns[19])),
                dict(record, pid=True),
                dict(record, task_id="foreign"),
            ):
                with self.subTest(record=invalid):
                    path.write_text(json.dumps(invalid))
                    self.assertEqual(self.report(batch_id)["status"], "unknown")
        path.write_text(original)
        path.chmod(0o644)
        self.assertEqual(self.report(batch_id)["status"], "unknown")
        path.chmod(0o600)
        self.release_waits()
        child.communicate(timeout=10)
        self.assertEqual(child.returncode, 0)
        self.assertEqual(self.report(batch_id)["status"], "succeeded")
        path.unlink()
        self.assertEqual(self.report(batch_id)["status"], "succeeded")

    def test_receipt_published_during_worker_probe_takes_priority(self):
        self.fault("worker-probe")
        child = self.start(("a", "project", "wait-first"))
        self.wait_for(self.project / "wait-first.supervisor")
        (batch_id,) = os.listdir(self.store)
        report = self.report(batch_id)
        self.assertEqual(report["status"], "succeeded")
        self.assertEqual(report["tasks"][0]["result"]["exit_code"], 0)
        child.communicate(timeout=10)
        self.assertEqual(child.returncode, 0)

    def test_incomplete_receipt_is_unknown(self):
        result = self.batch("run", self.manifest(("a", "project", "first")))
        self.assertEqual(result.returncode, 0, result.stderr)
        batch_id = self.batch_id(result.stdout)
        receipt = self.store / batch_id / f"{batch_id}-1.json"
        record = json.loads(receipt.read_text())
        for invalid in (
            dict(record, version=2),
            dict(record, version=True),
            dict(record, type="few-chat2agent.attempt-claim"),
            {key: value for key, value in record.items() if key != "type"},
            dict(record, task_id="foreign"),
            dict(record, result={"kind": "codex", "exit_code": 0}),
            dict(record, result={"kind": "codex", "exit_code": 0, "process_exit": 0}),
        ):
            receipt.write_text(json.dumps(invalid))
            self.assertEqual(self.report(batch_id)["status"], "unknown")
            self.assertEqual(self.batch("resume", batch_id).returncode, 76)
        self.assertEqual((self.project / "order").read_text(), "first\n")
        (receipt.parent / "state.json").write_text("{")
        for command in ("status", "resume"):
            self.assertEqual(self.batch(command, batch_id).returncode, 2)

    def test_manifest_limit_applies_below_host_limit(self):
        child = self.start(
            ("a", "project", "wait-first"), ("b", "other", "wait-second"), parallel=1
        )
        self.wait_for(self.project / "wait-first.supervisor")
        self.assertFalse((self.other / "order").exists())
        self.release_waits()
        self.wait_for(self.other / "wait-second.supervisor")
        self.release_waits()
        stdout, stderr = child.communicate(timeout=10)
        self.assertEqual(child.returncode, 0, (stdout, stderr))

    def test_parent_crash_between_intention_and_supervisor(self):
        self.fault("before-spawn")
        child = self.start(("a", "project", "never"))
        batch_id = self.batch_id(child.stdout.readline())
        self.wait_for(self.store / batch_id / "before-spawn")
        self.kill_supervisor(child)
        child.communicate(timeout=5)
        report = self.report(batch_id)
        self.assertEqual(report["tasks"][0]["status"], "unknown")
        self.assertNotIn("result", report["tasks"][0])
        self.assertEqual(self.batch("resume", batch_id).returncode, 76)
        self.assertFalse((self.project / "order").exists())
        self.assertEqual(self.manual("project").returncode, 0)

    def recovery(self, batch_id, *options, projects=None, background=False):
        roots = projects if projects is not None else (self.project,)
        return self.batch(
            "resume",
            batch_id,
            "--retry-failed",
            *(arg for root in roots for arg in ("--project", root)),
            *options,
            background=background,
        )

    def test_explicit_recovery_frozen_inputs_and_dependencies(self):
        self.enable_emergency_abort()
        self.configure("codex", model="fixture-model", model_reasoning_effort="high")
        self.env["FIXTURE_EXPECT_MODEL"] = "fixture-model"
        prompt = self.root / "original.txt"
        prompt.write_text("recover-quota")
        manifest = self.manifest(
            ("success", "project", "success"),
            ("quota", "project", {"prompt_file": "original.txt"}, ["success"]),
            ("child", "project", "child", ["quota"]),
            ("grandchild", "project", "grandchild", ["child"]),
            ("auth", "other", "recover-auth"),
            ("independent", "third", "independent"),
            parallel=1,
        )
        first = self.batch("run", manifest)
        self.assertNotEqual(first.returncode, 0, first.stderr)
        batch_id = self.batch_id(first.stdout)
        directory = self.store / batch_id
        old = {p.name: p.read_bytes() for p in directory.glob("*.json*")}
        self.assertEqual(
            [r["status"] for r in self.report(batch_id)["tasks"]],
            ["succeeded", "failed", "blocked", "blocked", "failed", "succeeded"],
        )
        manifest.unlink()
        prompt.write_text("wrong changed prompt")
        self.assertNotEqual(self.batch("resume", batch_id).returncode, 0)
        command = [
            *public_command(self.root),
            "batch",
            "resume",
            batch_id,
            "--retry-failed",
        ]
        for project in (self.project, self.other, self.third):
            command.extend(("--project", str(project)))
        result = subprocess.run(
            command,
            cwd=self.root,
            env=self.env,
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = self.report(batch_id)["tasks"]
        self.assertEqual([r["status"] for r in rows], ["succeeded"] * 6)
        for rank in (1, 4):
            self.assertEqual(
                rows[rank]["result"]["model_settings"]["model"]["configured"],
                "fixture-model",
            )
            self.assertTrue(rows[rank]["attempt_id"].endswith("-r2"))
            self.assertEqual(rows[rank]["attempt_history"][0]["status"], "failed")
            self.assertNotEqual(
                rows[rank]["session_id"],
                rows[rank]["attempt_history"][0].get("session_id"),
            )
        self.assertEqual(
            (self.project / "order").read_text().splitlines(),
            ["success", "recover-quota", "recover-quota", "child", "grandchild"],
        )
        self.assertEqual((self.third / "order").read_text(), "independent\n")
        self.assertEqual(
            (self.other / "order").read_text(), "recover-auth\nrecover-auth\n"
        )
        self.assertEqual({name: (directory / name).read_bytes() for name in old}, old)
        self.assertNotEqual(
            self.recovery(
                batch_id, projects=(self.project, self.other, self.third)
            ).returncode,
            0,
        )

    def test_recovery_requires_partial_and_blocked_confirmations(self):
        self.enable_emergency_abort()
        first = self.batch(
            "run",
            self.manifest(
                ("partial", "project", "recover-partial"),
                ("blocked", "project", "recover-blocked"),
                ("dependent", "project", "dependent", ["blocked"]),
                ("failure", "project", "recover-auth"),
                parallel=1,
            ),
        )
        batch_id = self.batch_id(first.stdout)
        result = self.recovery(batch_id, "--accept-partial", "partial")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(
            [r["status"] for r in self.report(batch_id)["tasks"]],
            ["succeeded", "blocked", "blocked", "succeeded"],
        )
        self.assertNotEqual(self.recovery(batch_id).returncode, 0)
        result = self.recovery(batch_id, "--resolved-blocked", "blocked")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            [r["status"] for r in self.report(batch_id)["tasks"]], ["succeeded"] * 4
        )

    def test_recovery_refuses_scope_configuration_resource_and_cancellation(self):
        self.enable_emergency_abort()
        self.link("dependency", self.other)
        first = self.batch(
            "run",
            self.manifest(
                (
                    "failure",
                    "project",
                    dict(prompt="recover-auth", repositories_ro=["dependency"]),
                )
            ),
        )
        batch_id = self.batch_id(first.stdout)
        roots = (self.project, self.other)
        self.assertNotEqual(self.recovery(batch_id).returncode, 0)
        self.env["FEW_CHAT2AGENT_CONVERSATION"] = "b" * 32
        self.assertNotEqual(self.recovery(batch_id, projects=roots).returncode, 0)
        self.env["FEW_CHAT2AGENT_CONVERSATION"] = "a" * 32
        settings = self.root / "conf/few-chat2agent.jsonc"
        original_settings = settings.read_bytes()
        self.configure("codex", model="changed")
        self.assertNotEqual(self.recovery(batch_id, projects=roots).returncode, 0)
        settings.write_bytes(original_settings)
        self.configure("codex", extra_args=[])
        self.assertNotEqual(self.recovery(batch_id, projects=roots).returncode, 0)
        settings.write_bytes(original_settings)
        self.configure("workflow", git=True)
        self.assertNotEqual(self.recovery(batch_id, projects=roots).returncode, 0)
        settings.write_bytes(original_settings)
        alias = self.home / "dependency"
        alias.unlink()
        alias.symlink_to(self.third)
        self.assertNotEqual(self.recovery(batch_id, projects=roots).returncode, 0)
        alias.unlink()
        alias.symlink_to(self.other)
        state = self.store / batch_id / "state.json"
        original = state.read_bytes()
        legacy = json.loads(original)
        del legacy["recovery"]
        state.write_text(json.dumps(legacy))
        self.assertNotEqual(self.batch("status", batch_id).returncode, 0)
        self.assertNotEqual(self.recovery(batch_id, projects=roots).returncode, 0)
        state.write_bytes(original)
        self.configure("orchestration", host_max_parallel=1)
        self.assertNotEqual(self.recovery(batch_id, projects=roots).returncode, 0)
        self.configure("orchestration", host_max_parallel=2)
        self.configure("codex", capture_metadata=False)
        self.assertNotEqual(self.recovery(batch_id, projects=roots).returncode, 0)
        self.configure("codex", capture_metadata=True)
        self.assertNotEqual(self.recovery("f" * 32, projects=roots).returncode, 0)
        self.assertEqual(self.task_manager("abort", "batch", batch_id).returncode, 0)
        self.assertEqual(self.recovery(batch_id, projects=roots).returncode, 130)
        self.assertEqual((self.project / "order").read_text(), "recover-auth\n")

    def test_recovery_concurrent_and_crash_after_admission(self):
        self.enable_emergency_abort()
        first = self.batch("run", self.manifest(("failure", "project", "recover-auth")))
        batch_id = self.batch_id(first.stdout)
        self.fault("before-spawn")
        child = self.recovery(batch_id, background=True)
        directory = self.store / batch_id
        self.wait_for(directory / "before-spawn")
        self.assertEqual(self.recovery(batch_id).returncode, 75)
        self.kill_supervisor(child)
        child.communicate(timeout=5)
        self.env.pop("FIXTURE_FAULT")
        self.assertEqual(self.recovery(batch_id).returncode, 76)
        self.assertEqual(self.report(batch_id)["tasks"][0]["status"], "unknown")
        self.assertTrue((directory / f"{batch_id}-1-r2.json.started").is_file())
        self.assertTrue((directory / f"{batch_id}-1.json").is_file())
        self.assertEqual((self.project / "order").read_text(), "recover-auth\n")

    def test_recovery_allows_confirmed_validation_failure_but_refuses_active_worker(self):
        self.enable_emergency_abort()
        first = self.batch(
            "run",
            self.manifest(
                ("unknown", "project", "missing-functional"),
                ("failure", "project", "recover-auth"),
                parallel=1,
            ),
        )
        batch_id = self.batch_id(first.stdout)
        self.assertEqual(self.report(batch_id)["tasks"][0]["status"], "failed")
        self.assertEqual(self.recovery(batch_id).returncode, 0)
        child = self.start(("active", "other", "wait-first"))
        batch_id = self.batch_id(child.stdout.readline())
        self.wait_for(self.other / "wait-first.supervisor")
        self.assertEqual(self.recovery(batch_id, projects=(self.other,)).returncode, 75)
        self.release_waits()
        child.communicate(timeout=10)
        self.assertEqual(child.returncode, 0)

    def test_recovery_repeated_failures_keep_all_attempts(self):
        self.enable_emergency_abort()
        first = self.batch("run", self.manifest(("failure", "project", "recover-auth")))
        batch_id = self.batch_id(first.stdout)
        directory = self.store / batch_id
        self.env["FIXTURE_RETRY_FAIL"] = "1"
        self.assertEqual(self.recovery(batch_id).returncode, 18)
        self.assertEqual(
            (self.project / "order").read_text(), "recover-auth\nrecover-auth\n"
        )
        self.assertEqual(self.batch("resume", batch_id).returncode, 18)
        original = {p.name: p.read_bytes() for p in directory.glob("*.json*")}
        self.env.pop("FIXTURE_RETRY_FAIL")
        result = self.recovery(batch_id)
        self.assertEqual(result.returncode, 0, result.stderr)
        row = self.report(batch_id)["tasks"][0]
        self.assertEqual(row["attempt_id"], f"{batch_id}-1-r3")
        self.assertEqual(
            [r["attempt_id"] for r in row["attempt_history"]],
            [f"{batch_id}-1", f"{batch_id}-1-r2"],
        )
        self.assertEqual(
            {name: (directory / name).read_bytes() for name in original}, original
        )
        self.assertEqual((self.project / "order").read_text(), "recover-auth\n" * 3)

    def test_recovery_refuses_unconfirmed_descendants_and_fence(self):
        self.enable_emergency_abort()
        self.fault("unconfirmed-quiescence")
        first = self.batch("run", self.manifest(("failure", "project", "recover-auth")))
        batch_id = self.batch_id(first.stdout)
        self.assertEqual(first.returncode, 76, first.stderr)
        self.env.pop("FIXTURE_FAULT")
        self.assertEqual(self.recovery(batch_id).returncode, 76)
        self.assertEqual(self.manual("project").returncode, 76)
        self.assertEqual((self.project / "order").read_text(), "recover-auth\n")

    def test_recovery_cancelled_while_retry_running_is_terminal(self):
        self.enable_emergency_abort()
        first = self.batch("run", self.manifest(("failure", "project", "recover-auth")))
        batch_id = self.batch_id(first.stdout)
        self.env["FIXTURE_RETRY_WAIT"] = "1"
        child = self.recovery(batch_id, background=True)
        self.wait_for(self.project / "retry-ready")
        self.assertEqual(self.recovery(batch_id).returncode, 75)
        self.assertEqual(self.task_manager("abort", "batch", batch_id).returncode, 0)
        stdout, stderr = child.communicate(timeout=10)
        self.assertEqual(child.returncode, 130, (stdout, stderr))
        self.assertEqual(self.recovery(batch_id).returncode, 130)
        self.assertEqual(self.report(batch_id)["status"], "aborted")

    def test_recovery_worker_crash_after_effects_before_receipt(self):
        self.enable_emergency_abort()
        first = self.batch("run", self.manifest(("failure", "project", "recover-auth")))
        batch_id = self.batch_id(first.stdout)
        directory = self.store / batch_id
        old = (directory / f"{batch_id}-1.json").read_bytes()
        self.fault("before-receipt")
        child = self.recovery(batch_id, background=True)
        marker = directory / "before-receipt"
        self.wait_for(marker)
        os.kill(int(marker.read_text()), signal.SIGKILL)
        child.communicate(timeout=8)
        self.assertEqual(child.returncode, 76)
        self.env.pop("FIXTURE_FAULT")
        self.assertEqual(self.recovery(batch_id).returncode, 76)
        self.assertEqual((self.project / "order").read_text(), "recover-auth\n" * 2)
        self.assertEqual((directory / f"{batch_id}-1.json").read_bytes(), old)
        self.assertFalse((directory / f"{batch_id}-1-r2.json").exists())
