"""Uninstall exercises fixture files and simulated systemctl only."""

import fcntl
import io
import os
import tempfile
import unittest
from contextlib import ExitStack, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from few_chat2agent import cli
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
        self.stack.enter_context(patch("builtins.input", return_value="y"))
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
        self.active = False
        self.enabled = False
        self.failed_action = None
        self.overrides = {}
        self.stack.enter_context(
            patch.object(uninstall.subprocess, "run", side_effect=self.systemctl)
        )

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

    def test_uninstall_decline_leaves_everything_unchanged(self):
        self.install()
        for answer in ("", "n", "no", "invalid"):
            with patch("builtins.input", return_value=answer):
                self.assertEqual(uninstall.main(), 0)
        with patch("builtins.input", side_effect=EOFError):
            self.assertEqual(uninstall.main(), 0)
        with patch("builtins.input", side_effect=KeyboardInterrupt):
            self.assertEqual(uninstall.main(), 0)
        self.assertEqual(self.events, [])
        self.assertTrue(self.unit.exists())
        self.assertIn(setup.BEGIN, self.hook.read_bytes())

    def fixture_data(self):
        checkout = self.home / "checkout"
        checkout.mkdir(mode=0o700)
        data = checkout / "data"
        data.mkdir(mode=0o700)
        (data / "batches").mkdir(mode=0o700)
        (data / "batches" / "old").write_text("obsolete")
        (data / "locks").mkdir(mode=0o700)
        (data / "locks" / "fixture.lock").touch(mode=0o600)
        outside = checkout / "keep"
        outside.write_text("outside")
        (data / "outside-link").symlink_to(outside)
        binding = self.home / ".few-chat2agent-owner"
        binding.write_text("preserve")
        return checkout, data, outside, binding

    def test_purge_requires_exact_confirmation_and_preserves_directory_and_binding(
        self,
    ):
        checkout, data, outside, binding = self.fixture_data()
        self.install()
        inode = data.stat().st_ino
        with patch.object(setup, "bundle_root", return_value=checkout):
            with patch("builtins.input", return_value="y"):
                self.assertEqual(uninstall.main(purge=True), 0)
            self.assertTrue(self.unit.exists())
            self.assertTrue((data / "batches" / "old").exists())
            with patch("builtins.input", return_value="PURGE"):
                self.assertEqual(uninstall.main(purge=True), 0)
        self.assertFalse(self.unit.exists())
        self.assertEqual(self.events, ["stop", "disable", "daemon-reload"])
        self.assertEqual(list(data.iterdir()), [])
        self.assertEqual(data.stat().st_ino, inode)
        self.assertEqual(outside.read_text(), "outside")
        self.assertEqual(binding.read_text(), "preserve")

    def test_purge_without_managed_components_and_active_lease_refusal(self):
        checkout, data, outside, binding = self.fixture_data()
        lease = data / "locks" / "fixture.lock"
        with (
            patch.object(setup, "bundle_root", return_value=checkout),
            patch("builtins.input", return_value="PURGE"),
        ):
            with lease.open("rb") as stream:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                with self.assertRaisesRegex(ValueError, "Active data lease"):
                    uninstall.main(purge=True)
                self.assertTrue(lease.exists())
            self.assertEqual(uninstall.main(purge=True), 0)
        self.assertEqual(list(data.iterdir()), [])
        self.assertEqual(self.events, [])
        self.assertEqual(outside.read_text(), "outside")
        self.assertEqual(binding.read_text(), "preserve")

    def test_purge_refuses_data_root_symlink(self):
        checkout, data, outside, _ = self.fixture_data()
        moved = checkout / "original-data"
        data.rename(moved)
        data.symlink_to(moved, target_is_directory=True)
        with (
            patch.object(setup, "bundle_root", return_value=checkout),
            patch("builtins.input", return_value="PURGE"),
        ):
            with self.assertRaises((ValueError, OSError)):
                uninstall.main(purge=True)
        self.assertTrue((moved / "batches" / "old").exists())
        self.assertEqual(outside.read_text(), "outside")

    def test_purge_refuses_confirmed_active_maintenance(self):
        from few_chat2agent.system import purge_data

        checkout, data, _, _ = self.fixture_data()
        marker = data / "SELFCARE"
        marker.write_text("fixture")

        def manager(command, **kwargs):
            if command[-1] == "status":
                return SimpleNamespace(returncode=1)
            return self.systemctl(command, **kwargs)

        with (
            patch.object(setup, "bundle_root", return_value=checkout),
            patch("builtins.input", return_value="PURGE"),
            patch.object(purge_data.subprocess, "run", side_effect=manager),
        ):
            with self.assertRaisesRegex(ValueError, "active maintenance"):
                uninstall.main(purge=True)
        self.assertTrue(marker.exists())

    def test_plain_uninstall_keeps_data(self):
        checkout, data, _, _ = self.fixture_data()
        self.install()
        with patch.object(setup, "bundle_root", return_value=checkout):
            self.assertEqual(uninstall.main(), 0)
        self.assertTrue((data / "batches" / "old").exists())

    def test_absence_and_idempotence(self):
        self.assertEqual(uninstall.main(), 0)
        self.install()
        backup = self.unit.with_suffix(".service.backup")
        backup.write_bytes(b"backup")
        self.assertEqual(uninstall.main(), 0)
        self.assertEqual(self.events, ["stop", "disable", "daemon-reload"])
        self.assertEqual(self.hook.read_bytes(), b"# keep\n# also keep\n")
        self.assertEqual(self.hook.stat().st_mode & 0o777, 0o640)
        self.assertEqual(backup.read_bytes(), b"backup")
        self.assertFalse(self.unit.exists())
        self.assertEqual(uninstall.main(), 0)
        self.assertEqual(len(self.events), 3)

    def test_managed_initial_shell_variant_can_be_uninstalled(self):
        self.install()
        self.unit.write_text(setup.render_unit(self.home, recommended_shell=True))
        self.assertEqual(uninstall.main(), 0)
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
                uninstall.main()
            self.assertEqual(self.hook.read_bytes(), hook)
            self.assertEqual(self.unit.read_bytes(), unit)
        self.assertEqual(self.events, [])

    def test_refuses_wrong_fragment_and_custom_link(self):
        self.install()
        self.overrides["FragmentPath"] = "/foreign/desktop-commander.service"
        with self.assertRaises(setup.SetupError):
            uninstall.main()
        self.overrides.clear()
        self.link.unlink()
        other = self.unit.parent / "other.target.wants"
        other.mkdir()
        (other / uninstall.SERVICE).symlink_to(self.unit)
        with self.assertRaises(setup.SetupError):
            uninstall.main()
        self.assertEqual(self.events, [])

    def test_refuses_symlink_and_component_lock_conflict(self):
        self.install()
        fixture = self.home / "original"
        self.hook.rename(fixture)
        self.hook.symlink_to(fixture)
        with self.assertRaises(setup.SetupError):
            uninstall.main()
        self.hook.unlink()
        fixture.rename(self.hook)

        with setup.locked_directory(self.home):
            with self.assertRaises(BlockingIOError):
                uninstall.main()
        self.assertEqual(self.events, [])
        self.assertTrue(self.unit.exists())

    def test_pending_reload_and_unit_symlink_refused(self):
        self.install()
        pending = self.unit.with_name(f".{self.unit.name}.reload-pending")
        pending.touch()
        with self.assertRaisesRegex(setup.SetupError, "Pending service reload"):
            uninstall.main()
        pending.unlink()
        fixture = self.home / "unit-copy"
        self.unit.rename(fixture)
        self.unit.symlink_to(fixture)
        with self.assertRaises(setup.SetupError):
            uninstall.main()
        self.assertEqual(self.events, [])

    def test_reload_failure_reports_removed_unit_and_retains_hook(self):
        self.install()
        self.failed_action = "daemon-reload"
        with self.assertRaisesRegex(setup.SetupError, "unit removed"):
            uninstall.main()
        self.assertFalse(self.unit.exists())
        self.assertIn(setup.BEGIN, self.hook.read_bytes())
        self.assertEqual(self.events, ["stop", "disable", "daemon-reload"])

    def test_own_state_changes_do_not_require_full_systemd_revalidation(self):
        self.install()

        def manager(command, **kwargs):
            result = self.systemctl(command, **kwargs)
            if command[2] == "disable":
                self.overrides["NeedDaemonReload"] = "yes"
                self.overrides["UnitFileState"] = "enabled"
            return result

        with patch.object(uninstall.subprocess, "run", side_effect=manager):
            self.assertEqual(uninstall.main(), 0)
        self.assertEqual(self.events, ["stop", "disable", "daemon-reload"])
        self.assertFalse(self.unit.exists())

    def test_unit_replacement_during_stop_is_refused(self):
        self.install()

        def manager(command, **kwargs):
            result = self.systemctl(command, **kwargs)
            if command[2] == "stop":
                self.unit.write_text("changed unit")
            return result

        with patch.object(uninstall.subprocess, "run", side_effect=manager):
            with self.assertRaisesRegex(setup.SetupError, "Managed unit changed"):
                uninstall.main()
        self.assertEqual(self.events, ["stop"])
        self.assertEqual(self.unit.read_text(), "changed unit")
        self.assertIn(setup.BEGIN, self.hook.read_bytes())

    def test_partial_failure(self):
        self.install()
        self.failed_action = "disable"
        with self.assertRaisesRegex(setup.SetupError, "service stopped"):
            uninstall.main()
        self.assertTrue(self.unit.exists())
        self.assertIn(setup.BEGIN, self.hook.read_bytes())
        self.assertEqual(self.events, ["stop", "disable"])
        self.failed_action = None
        self.assertEqual(uninstall.main(), 0)

    def test_cli_uninstall_does_not_consult_runtime_storage(self):
        from few_chat2agent.system import runtime_storage

        self.install()
        with (
            patch.object(cli, "public_command", return_value=["fixture"]),
            patch.object(cli.runtime_context, "bind", return_value=None),
            patch.object(
                cli.runtime_context,
                "coordination_path",
                side_effect=AssertionError("unexpected orchestration access"),
            ),
            patch.object(
                runtime_storage,
                "data_root",
                side_effect=AssertionError("unexpected runtime storage access"),
            ),
        ):
            self.assertEqual(cli.main(["uninstall"]), 0)
        self.assertFalse(self.unit.exists())
        self.assertEqual(self.events, ["stop", "disable", "daemon-reload"])
        self.assertEqual(self.hook.read_bytes(), b"# keep\n# also keep\n")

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
