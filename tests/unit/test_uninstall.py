"""Uninstall exercises fixture files and simulated systemctl only."""

import io
import os
import tempfile
import unittest
from contextlib import ExitStack, contextmanager, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from few_chat2agent import cli
from few_chat2agent.orchestration import quiescence
from few_chat2agent.system import setup_bootstrap as setup
from few_chat2agent.system import uninstall

HUMAN_TERMINAL = uninstall.human_terminal

ROOT = Path(__file__).resolve().parents[2]


class UninstallTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.home = Path(
            self.stack.enter_context(tempfile.TemporaryDirectory(dir=ROOT))
        )
        self.assertEqual(self.home.resolve(), self.home)
        self.assertEqual(self.home.stat().st_mode & 0o777, 0o700)
        self.stack.enter_context(
            patch.dict(os.environ, {"HOME": str(self.home)}, clear=True)
        )
        self.stack.enter_context(patch.object(uninstall, "human_terminal"))
        self.stack.enter_context(
            patch.object(
                uninstall.pwd,
                "getpwuid",
                return_value=SimpleNamespace(pw_dir=str(self.home)),
            )
        )
        self.stack.enter_context(
            patch.object(
                setup, "public_command", return_value=["/fixture/bin/few-chat2agent"]
            )
        )
        self.stack.enter_context(redirect_stdout(io.StringIO()))
        self.hook = self.home / ".bashrc"
        self.unit = self.home / ".config/systemd/user" / uninstall.SERVICE
        self.link = self.unit.parent / "default.target.wants" / uninstall.SERVICE
        self.events = []
        self.held = False
        self.active = False
        self.enabled = False
        self.failed_action = None
        self.overrides = {}
        self.stack.enter_context(
            patch.object(uninstall.subprocess, "run", side_effect=self.systemctl)
        )

    @contextmanager
    def gate(self):
        self.held = True
        try:
            yield
        finally:
            self.held = False

    def systemctl(self, command, **kwargs):
        self.assertEqual(command[:2], ["systemctl", "--user"])
        action = command[2]
        if action == "show":
            exists = self.unit.exists()
            fields = dict(
                FragmentPath=str(self.unit) if exists else "",
                LoadState="loaded" if exists else "not-found",
                UnitFileState=("enabled" if self.enabled else "disabled")
                if exists
                else "",
                DropInPaths="",
                Names=uninstall.SERVICE,
                NeedDaemonReload="no",
                ActiveState="active" if self.active else "inactive",
                ConsistsOf="",
                BoundBy="",
                RequiredBy="",
                RequisiteOf="",
                PropagatesStopTo="",
                TriggeredBy="",
                Job="0",
            )
            fields.update(self.overrides)
            return SimpleNamespace(
                returncode=0,
                stdout="\n".join(f"{k}={v}" for k, v in fields.items()),
                stderr="",
            )
        self.assertTrue(self.held)
        self.events.append(action)
        if action == self.failed_action:
            return SimpleNamespace(returncode=1, stdout="", stderr="fixture failure")
        if action == "stop":
            self.active = False
        elif action == "disable":
            self.link.unlink()
            self.enabled = False
        elif action != "daemon-reload":
            self.fail(f"Unexpected command {command}")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    def install(self, *, enabled=True):
        self.hook.write_bytes(setup.hook_content(b"# keep\n") + b"# also keep\n")
        self.hook.chmod(0o640)
        self.unit.parent.mkdir(parents=True, mode=0o700)
        for parent in (self.unit.parent.parent, self.unit.parent.parent.parent):
            parent.chmod(0o700)
        self.unit.write_text(setup.render_unit(self.home))
        self.unit.chmod(0o600)
        self.active = self.enabled = enabled
        if enabled:
            self.link.parent.mkdir()
            self.link.symlink_to(self.unit)

    def test_absence_and_idempotence(self):
        self.assertEqual(uninstall.main(self.gate), 0)
        self.install()
        backup = self.unit.with_suffix(".service.backup")
        backup.write_bytes(b"backup")
        self.assertEqual(uninstall.main(self.gate), 0)
        self.assertEqual(self.events, ["stop", "disable", "daemon-reload"])
        self.assertEqual(self.hook.read_bytes(), b"# keep\n# also keep\n")
        self.assertEqual(self.hook.stat().st_mode & 0o777, 0o640)
        self.assertEqual(backup.read_bytes(), b"backup")
        self.assertFalse(self.unit.exists())
        self.assertEqual(uninstall.main(self.gate), 0)
        self.assertEqual(len(self.events), 3)

    def test_managed_initial_shell_variant_can_be_uninstalled(self):
        self.install()
        self.unit.write_text(setup.render_unit(self.home, recommended_shell=True))
        self.assertEqual(uninstall.main(self.gate), 0)
        self.assertFalse(self.unit.exists())
        self.assertEqual(self.events, ["stop", "disable", "daemon-reload"])

    def test_preflight_refuses_malformed_hook_and_foreign_unit(self):
        self.install()
        original = self.hook.read_bytes()
        for hook, unit in (
            (original + setup.BEGIN, self.unit.read_bytes()),
            (original, b"foreign"),
            (original, b"# few-chat2agent managed unit v2\ncustom"),
        ):
            self.hook.write_bytes(hook)
            self.unit.write_bytes(unit)
            with self.assertRaises(setup.SetupError):
                uninstall.main(self.gate)
            self.assertEqual(self.hook.read_bytes(), hook)
            self.assertEqual(self.unit.read_bytes(), unit)
        self.assertEqual(self.events, [])

    def test_refuses_wrong_fragment_and_custom_link(self):
        self.install()
        self.overrides["FragmentPath"] = "/foreign/desktop-commander.service"
        with self.assertRaises(setup.SetupError):
            uninstall.main(self.gate)
        self.overrides.clear()
        self.link.unlink()
        other = self.unit.parent / "other.target.wants"
        other.mkdir()
        (other / uninstall.SERVICE).symlink_to(self.unit)
        with self.assertRaises(setup.SetupError):
            uninstall.main(self.gate)
        self.assertEqual(self.events, [])

    def test_refuses_symlink_and_quiescence_failure(self):
        self.install()
        fixture = self.home / "original"
        self.hook.rename(fixture)
        self.hook.symlink_to(fixture)
        with self.assertRaises(setup.SetupError):
            uninstall.main(self.gate)
        self.hook.unlink()
        fixture.rename(self.hook)

        @contextmanager
        def busy():
            raise ValueError("unresolved activity")
            yield

        with self.assertRaises(ValueError):
            uninstall.main(busy)
        self.assertEqual(self.events, [])
        self.assertTrue(self.unit.exists())

    def test_pending_reload_and_unit_symlink_refused(self):
        self.install()
        pending = self.unit.with_name(f".{self.unit.name}.reload-pending")
        pending.touch()
        with self.assertRaisesRegex(setup.SetupError, "Pending service reload"):
            uninstall.main(self.gate)
        pending.unlink()
        fixture = self.home / "unit-copy"
        self.unit.rename(fixture)
        self.unit.symlink_to(fixture)
        with self.assertRaises(setup.SetupError):
            uninstall.main(self.gate)
        self.assertEqual(self.events, [])

    def test_reload_failure_reports_removed_unit_and_retains_hook(self):
        self.install()
        self.failed_action = "daemon-reload"
        with self.assertRaisesRegex(setup.SetupError, "unit removed"):
            uninstall.main(self.gate)
        self.assertFalse(self.unit.exists())
        self.assertIn(setup.BEGIN, self.hook.read_bytes())
        self.assertEqual(self.events, ["stop", "disable", "daemon-reload"])

    def test_partial_failure(self):
        self.install()
        self.failed_action = "disable"
        with self.assertRaisesRegex(setup.SetupError, "service stopped"):
            uninstall.main(self.gate)
        self.assertTrue(self.unit.exists())
        self.assertIn(setup.BEGIN, self.hook.read_bytes())
        self.assertEqual(self.events, ["stop", "disable"])
        self.failed_action = None
        self.assertEqual(uninstall.main(self.gate), 0)

    def test_help_and_known_bridge(self):
        with (
            patch.object(cli, "public_command", return_value=["fixture"]),
            patch.object(cli.runtime_context, "bind", return_value=None),
            patch.object(uninstall, "main") as main,
        ):
            with self.assertRaises(SystemExit) as result:
                cli.main(["uninstall", "--help"])
            self.assertEqual(result.exception.code, 0)
            main.assert_not_called()
        with patch.dict(os.environ, {"FEW_CHAT2AGENT_CHECKOUT": "/fixture"}):
            with self.assertRaisesRegex(setup.SetupError, "human.*terminal"):
                HUMAN_TERMINAL()
        self.assertEqual(self.events, [])


class QuiescenceTests(unittest.TestCase):
    def test_admission_and_registry_gates(self):
        events = []

        @contextmanager
        def gate(name, value):
            events.append(name)
            try:
                yield value
            finally:
                events.append("release " + name)

        with (
            patch.object(
                quiescence.project_lock,
                "lock_directory",
                side_effect=lambda: gate("directory", 1),
            ),
            patch.object(quiescence.project_lock, "names_in", return_value=[]),
            patch.object(quiescence.project_lock, "registered_roots", return_value=[]),
            patch.object(
                quiescence.project_lock,
                "resource_admission",
                side_effect=lambda _: gate("admission", 2),
            ),
            patch.object(
                quiescence.batch, "state_root", return_value=Path("/fixture/batches")
            ),
            patch.object(
                quiescence.task_registry,
                "registry_root",
                return_value=Path("/fixture/registry"),
            ),
            patch.object(quiescence.os.path, "lexists", return_value=False),
            patch.object(
                quiescence.task_registry,
                "locked_registry",
                side_effect=lambda **_: gate("registry", (3, {})),
            ),
        ):
            with quiescence.quiescence():
                self.assertEqual(events, ["directory", "admission", "registry"])
            self.assertEqual(
                events[-3:],
                ["release registry", "release admission", "release directory"],
            )
            for task in (
                {"mode": "Manual"},
                {"mode": "Codex"},
                {"mode": "Codex", "quota_wait": "waiting"},
                {"mode": "Codex", "uncertain": True},
            ):
                with patch.object(
                    quiescence.task_registry,
                    "locked_registry",
                    side_effect=lambda **_: gate("registry", (3, {"task": task})),
                ):
                    with self.assertRaisesRegex(ValueError, "active or unresolved"):
                        with quiescence.quiescence():
                            self.fail("admitted active task")
            with patch.object(
                quiescence.project_lock,
                "names_in",
                return_value=["resource-admission", "unknown-protection"],
            ):
                with self.assertRaisesRegex(
                    ValueError, "Unresolved coordination protection"
                ):
                    with quiescence.quiescence():
                        self.fail("admitted unknown protection")
            with patch.object(
                quiescence.project_lock,
                "resource_admission",
                side_effect=quiescence.project_lock.ProjectBusy("fixture"),
            ):
                with self.assertRaisesRegex(ValueError, "quiescence"):
                    with quiescence.quiescence():
                        self.fail("admitted concurrent task")

    def test_batch_supervisor_and_unknown_attempt_refused(self):
        root = Path("/fixture/batches")
        batch_path = root / ("a" * 32)
        attempt = SimpleNamespace(
            receipt=batch_path / "attempt.json",
            claim_path=batch_path / "attempt.json.started",
            worker_path=batch_path / "attempt.json.worker",
            session_path=batch_path / "attempt.json.session",
            provisional_path=batch_path / "attempt.json.provisional",
        )

        @contextmanager
        def gate(value):
            yield value

        with (
            patch.object(
                quiescence.project_lock, "lock_directory", side_effect=lambda: gate(1)
            ),
            patch.object(quiescence.project_lock, "names_in", return_value=[]),
            patch.object(quiescence.project_lock, "registered_roots", return_value=[]),
            patch.object(
                quiescence.project_lock,
                "resource_admission",
                side_effect=lambda _: gate(2),
            ),
            patch.object(quiescence.batch, "state_root", return_value=root),
            patch.object(quiescence.batch, "private_directory"),
            patch.object(quiescence.batch, "batch_directory", return_value=batch_path),
            patch.object(quiescence.os.path, "lexists", return_value=True),
            patch.object(
                Path, "iterdir", lambda path: iter([batch_path] if path == root else [])
            ),
            patch.object(
                quiescence.emergency_abort, "batch_abort_requested", return_value=False
            ),
            patch.object(
                quiescence.batch,
                "load_batch",
                return_value={"manifest": {"tasks": [{}]}},
            ),
            patch.object(
                quiescence.batch_scheduler, "attempt_history", return_value=[attempt]
            ),
            patch.object(
                quiescence.batch_scheduler,
                "rows_for",
                return_value=[{"status": "unknown"}],
            ),
            patch.object(
                quiescence.batch, "batch_supervisor", side_effect=lambda _: gate(3)
            ),
        ):
            with self.assertRaisesRegex(ValueError, "Batch activity or protection"):
                with quiescence.quiescence():
                    self.fail("admitted uncertain batch")
            with patch.object(
                quiescence.batch,
                "batch_supervisor",
                side_effect=quiescence.project_lock.ProjectBusy("fixture"),
            ):
                with self.assertRaisesRegex(ValueError, "quiescence"):
                    with quiescence.quiescence():
                        self.fail("admitted active batch")
