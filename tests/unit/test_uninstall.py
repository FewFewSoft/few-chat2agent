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

from few_chat2agent import dispatch as cli
from few_chat2agent.deployment import setup, uninstall
from few_chat2agent.deployment import systemd as setup_files
from few_chat2agent.deployment.systemd import BRIDGE
from few_chat2agent.shared.file_operations import locked_directory

HUMAN_TERMINAL = uninstall.human_terminal


class UninstallTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.home = Path(
            self.stack.enter_context(tempfile.TemporaryDirectory())
        ).resolve()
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
        self.stack.enter_context(
            patch.object(
                setup_files,
                "public_command",
                return_value=["/fixture/bin/few-chat2agent"],
            )
        )
        self.stack.enter_context(redirect_stdout(io.StringIO()))
        self.hook = self.home / ".bashrc"
        self.unit = self.home / ".config/systemd/user" / BRIDGE
        self.link = self.unit.parent / "default.target.wants" / BRIDGE
        self.events = []
        self.backend = self.unit.with_name(uninstall.BACKEND)
        self.backend_link = self.link.with_name(uninstall.BACKEND)
        self.backend_active = self.backend_enabled = False
        self.actions = []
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
            unit = self.unit.with_name(command[-1])
            exists = unit.exists()
            active = (
                self.active if unit == self.unit else self.backend_active
            ) and exists
            enabled = (
                self.enabled if unit == self.unit else self.backend_enabled
            ) and exists
            fields = dict(
                FragmentPath=str(unit) if exists else "",
                LoadState="loaded" if exists else "not-found",
                UnitFileState=("enabled" if enabled else "disabled") if exists else "",
                DropInPaths="",
                Names=unit.name,
                NeedDaemonReload="no",
                ActiveState="active" if active else "inactive",
                MainPID="123" if active else "0",
                ConsistsOf="",
                BoundBy="",
                RequiredBy="",
                RequisiteOf="",
                PropagatesStopTo="",
                TriggeredBy="",
                Job="0",
            )
            if unit == self.unit:
                fields.update(self.overrides)
            return SimpleNamespace(
                returncode=0,
                stdout="\n".join(f"{k}={v}" for k, v in fields.items()),
                stderr="",
            )
        self.events.append(action)
        self.actions.append((action, command[-1]))
        if action == self.failed_action or (action, command[-1]) == self.failed_action:
            return SimpleNamespace(returncode=1, stdout="", stderr="fixture failure")
        if action == "start":
            if command[-1] == uninstall.BACKEND:
                self.backend_active = True
            else:
                self.active = True
        elif command[-1] == uninstall.BACKEND:
            if action == "stop":
                self.backend_active = False
            elif action == "disable":
                self.backend_link.unlink()
                self.backend_enabled = False
        elif action == "stop":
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

    def install_both(self, *, active=True):
        from few_chat2agent.server.persistence.control_plane import Store
        from few_chat2agent.shared import endpoint

        self.install()
        self.backend.write_text(setup.render_unit(self.home, service=uninstall.BACKEND))
        self.backend_link.symlink_to(self.backend)
        self.backend_enabled = True
        self.backend_active = active
        data = self.home / "data"
        data.mkdir(mode=0o700)
        (data / "execution").mkdir(mode=0o700)
        self.database = data / endpoint.DATABASE
        Store(self.database)
        self.database.chmod(0o600)
        self.stack.enter_context(
            patch.object(setup.runtime_context, "installed_data", return_value=data)
        )
        self.idle = self.stack.enter_context(
            patch("few_chat2agent.client.transport.Client.quiescent", return_value=True)
        )

    def test_maintenance_quiescence_live_and_busy(self):
        self.install_both()
        with redirect_stdout(io.StringIO()) as output:
            uninstall.maintenance_quiescence()
        self.assertEqual(output.getvalue(), "IDLE\n")
        self.idle.assert_called_once_with(123)
        self.idle.return_value = False
        with self.assertRaisesRegex(ValueError, "active or unresolved"):
            uninstall.maintenance_quiescence()
        self.assertEqual(self.events, [])

    def test_maintenance_quiescence_offline_marker_and_sidecar(self):
        self.install_both(active=False)
        marker = self.database.parent / "SELFCARE"
        marker.write_text("fixture marker")
        marker.chmod(0o600)
        before = self.database.read_bytes()
        uninstall.maintenance_quiescence()
        self.assertEqual(marker.read_text(), "fixture marker")
        self.assertEqual(self.database.read_bytes(), before)
        sidecar = self.database.with_name(self.database.name + "-wal")
        sidecar.touch(mode=0o600)
        with self.assertRaisesRegex(ValueError, "Unverified offline"):
            uninstall.maintenance_quiescence()
        self.assertEqual(self.events, [])
        self.idle.assert_not_called()

    def upgrade_fixture(self, *, active=True, changed=False):
        from few_chat2agent.shared.contracts.wire import SetupStatus

        self.install_both(active=active)
        self.enterContext(
            patch.object(
                setup.runtime_context,
                "commission_setup",
                return_value=self.database.parent,
            )
        )
        self.enterContext(
            patch.object(
                setup.process_identity, "worker_identity", return_value={"pid": 123}
            )
        )
        from few_chat2agent.server.persistence import migrations

        self.status = SetupStatus(
            type="few-chat2agent.quiescence",
            version=1,
            idle=True,
            revision=migrations.current_head(),
            fingerprint=setup.application_fingerprint(),
        )
        self.verified = self.enterContext(
            patch(
                "few_chat2agent.client.transport.Client.setup_status",
                return_value=self.status,
            )
        )
        self.confirm = self.enterContext(
            patch.object(setup, "confirm_restart", return_value=True)
        )
        self.enterContext(
            patch(
                "few_chat2agent.bridges.desktop_commander.shell_config.configure_default_shell",
                return_value=changed,
            )
        )

    def test_null_bridge_switch_and_uninstall(self):
        self.upgrade_fixture()
        original = self.unit.read_bytes()
        settings = setup.handoff_config.Settings(bridge="null")
        with (
            patch.object(setup.handoff_config, "load", return_value=settings),
            patch(
                "few_chat2agent.bridges.desktop_commander.shell_config.configure_default_shell"
            ) as native,
        ):
            setup.install_service(
                self.unit.parent, self.home, settings=settings, dry_run=True
            )
            self.confirm.assert_not_called()
            self.assertEqual(self.unit.read_bytes(), original)
            self.confirm.return_value = False
            with self.assertRaisesRegex(setup.SetupError, "confirmation"):
                setup.install_service(self.unit.parent, self.home, settings=settings)
            self.assertEqual(self.events, [])
            self.confirm.return_value = True
            setup.install_service(self.unit.parent, self.home, settings=settings)
            self.confirm.assert_called_with([BRIDGE], switch="null")
            self.assertEqual(self.events, ["stop", "daemon-reload", "start"])
            self.assertEqual(
                self.unit.with_suffix(".service.backup").read_bytes(), original
            )
            self.assertIn(b"Type=notify", self.unit.read_bytes())
            setup.install_service(self.unit.parent, self.home, settings=settings)
            self.assertEqual(len(self.events), 3)
            self.assertEqual(uninstall.main(), 0)
            self.assertFalse(self.unit.exists())
            self.assertTrue(self.database.exists())
            native.assert_not_called()

    def test_inactive_null_bridge_requires_confirmation_before_remote_activation(self):
        self.upgrade_fixture()
        self.active = False
        self.unit.write_text(setup.render_unit(self.home, bridge="null"))
        self.confirm.return_value = False
        with self.assertRaisesRegex(setup.SetupError, "confirmation"):
            setup.install_service(self.unit.parent, self.home)
        self.confirm.assert_called_once_with([], switch="desktop-commander")
        self.assertEqual(self.events, [])
        self.assertIn(b"Null bridge", self.unit.read_bytes())

    def test_active_update_preserves_backup_and_orders_restart(self):
        self.upgrade_fixture(changed=True)
        original = self.unit.read_bytes()
        previous = self.status.model_copy(update={"fingerprint": "0" * 64})
        self.verified.side_effect = lambda pid: (
            previous if not self.events or self.events == ["stop"] else self.status
        )
        setup.install_service(self.unit.parent, self.home)
        self.confirm.assert_called_once_with([BRIDGE, uninstall.BACKEND])
        self.assertEqual(
            self.events, ["stop", "stop", "daemon-reload", "start", "start"]
        )
        self.assertEqual(
            [name for verb, name in self.actions if verb != "daemon-reload"],
            [BRIDGE, uninstall.BACKEND, uninstall.BACKEND, BRIDGE],
        )
        self.assertEqual(
            self.unit.with_suffix(".service.backup").read_bytes(), original
        )
        self.assertIn(b'Environment="SHELL=/bin/sh"', self.unit.read_bytes())
        self.assertNotIn(b'Environment="SHELL=/bin/sh"', self.backend.read_bytes())
        setup.install_service(self.unit.parent, self.home)
        self.assertEqual(len(self.events), 5)
        self.confirm.assert_called_once()

    def test_upgrade_refusals_leave_units_untouched(self):
        self.upgrade_fixture(changed=True)
        before = self.unit.read_bytes()
        self.confirm.return_value = False
        with self.assertRaisesRegex(setup.SetupError, "confirmation"):
            setup.install_service(self.unit.parent, self.home)
        self.confirm.return_value = True
        self.status.idle = False
        with self.assertRaisesRegex(setup.SetupError, "unresolved"):
            setup.install_service(self.unit.parent, self.home)
        self.status.idle = True
        with (
            locked_directory(self.database.parent / "execution"),
            self.assertRaises(BlockingIOError),
        ):
            setup.install_service(self.unit.parent, self.home)
        self.assertEqual(self.events, [])
        self.assertEqual(self.unit.read_bytes(), before)
        self.assertFalse(self.unit.with_suffix(".service.backup").exists())

    def test_upgrade_rechecks_identity_after_consent(self):
        self.upgrade_fixture(changed=True)

        def change(names):
            self.overrides["MainPID"] = "456"
            return True

        self.confirm.side_effect = change
        with self.assertRaisesRegex(setup.SetupError, "identity changed"):
            setup.install_service(self.unit.parent, self.home)
        self.assertEqual(self.events, [])

    def test_upgrade_only_restarts_changed_bridge(self):
        self.upgrade_fixture(changed=True)
        setup.install_service(self.unit.parent, self.home)
        self.confirm.assert_called_once_with([BRIDGE])
        self.assertEqual(self.events, ["stop", "daemon-reload", "start"])
        self.assertTrue(self.backend_active)

    def test_exact_v1_unit_upgrade_and_older_backend(self):
        from few_chat2agent.shared.contracts.wire import Quiescence

        self.upgrade_fixture()
        self.backend.write_text(
            setup.render_unit(self.home, service=uninstall.BACKEND, legacy_backend=True)
        )
        before = self.backend.read_bytes()
        older = Quiescence(type="few-chat2agent.quiescence", version=1, idle=True)
        self.verified.side_effect = lambda pid: (
            self.status if "start" in self.events else older
        )
        with redirect_stdout(io.StringIO()) as preview:
            setup.install_service(self.unit.parent, self.home, dry_run=True)
        self.assertIn("upgrade managed backend v1 to v2", preview.getvalue())
        self.assertEqual(self.events, [])
        self.confirm.assert_not_called()
        setup.install_service(self.unit.parent, self.home)
        self.confirm.assert_called_once_with([uninstall.BACKEND])
        self.assertEqual(self.events, ["stop", "daemon-reload", "start"])
        self.assertEqual(
            self.backend.with_suffix(".service.backup").read_bytes(), before
        )
        self.assertIn(b"RestartPreventExitStatus=78", self.backend.read_bytes())
        setup.install_service(self.unit.parent, self.home)
        self.assertEqual(len(self.events), 3)

    def test_upgrade_refuses_customized_v1_and_unknown_status(self):
        self.upgrade_fixture()
        old = setup.render_unit(
            self.home, service=uninstall.BACKEND, legacy_backend=True
        )
        self.backend.write_text(old + "# customized\n")
        with self.assertRaisesRegex(setup.SetupError, "customized"):
            setup.install_service(self.unit.parent, self.home)
        self.backend.write_text(old)
        self.status.revision = "unknown"
        with self.assertRaisesRegex(setup.SetupError, "Unsupported live"):
            setup.install_service(self.unit.parent, self.home)
        self.assertEqual(self.events, [])
        self.confirm.assert_not_called()

    def test_inactive_backend_starts_without_bridge_restart(self):
        self.upgrade_fixture(active=False)
        setup.install_service(self.unit.parent, self.home)
        self.assertEqual(self.actions, [("start", uninstall.BACKEND)])
        self.confirm.assert_not_called()

    def test_predecessor_upgrade_preview_failure_and_recovery(self):
        import sqlite3
        from contextlib import closing

        from test_schema_migration import add_future_revision

        from few_chat2agent.server.persistence import migrations
        from few_chat2agent.server.persistence.control_plane import Store

        self.upgrade_fixture(active=False)
        add_future_revision(self, self.home)
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute("INSERT INTO retired_batches VALUES ('history')")
        before = self.database.read_bytes()
        backups = self.database.parent / "backups"
        with redirect_stdout(io.StringIO()) as out:
            setup.install_service(self.unit.parent, self.home, dry_run=True)
        self.assertIn(
            f"Back up and upgrade Alembic revision {self.status.revision} to first.",
            out.getvalue(),
        )
        self.assertEqual(self.database.read_bytes(), before)
        self.assertFalse(backups.exists())
        self.assertEqual(self.events, [])

        def start(command, **kwargs):
            if command[2] == "start":
                try:
                    Store(self.database)
                    self.status.revision = migrations.current_head()
                except RuntimeError:
                    return SimpleNamespace(
                        returncode=1, stdout="", stderr="migration failed"
                    )
            return self.systemctl(command, **kwargs)

        with patch.object(uninstall.subprocess, "run", side_effect=start):
            with patch.object(
                migrations.command, "upgrade", side_effect=RuntimeError("failed")
            ):
                with self.assertRaisesRegex(setup.SetupError, "migration failed"):
                    setup.install_service(self.unit.parent, self.home)
            self.assertFalse(self.backend_active)
            self.assertEqual(self.database.read_bytes(), before)
            (first,) = backups.iterdir()
            first_bytes = first.read_bytes()
            setup.install_service(self.unit.parent, self.home)
            setup.install_service(self.unit.parent, self.home)
        self.assertEqual(self.events, ["start"])
        self.assertEqual(first.read_bytes(), first_bytes)
        self.assertEqual(len(list(backups.iterdir())), 2)
        with closing(sqlite3.connect(self.database)) as db:
            migrations.verify_current(db)
            self.assertEqual(
                db.execute("SELECT id FROM retired_batches").fetchall(), [("history",)]
            )

    def test_setup_refuses_unversioned_database(self):
        import sqlite3
        from contextlib import closing

        self.upgrade_fixture(active=False)
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute("DROP TABLE alembic_version")
            db.execute("PRAGMA user_version=7")
        before = self.database.read_bytes()
        for dry in (True, False):
            with self.assertRaisesRegex(ValueError, "Unsupported unversioned"):
                setup.install_service(self.unit.parent, self.home, dry_run=dry)
        self.assertEqual(self.database.read_bytes(), before)
        self.assertFalse((self.database.parent / "backups").exists())
        self.assertEqual(self.events, [])

    def test_upgrade_refuses_legacy_files_and_pending_work(self):
        import sqlite3
        from contextlib import closing

        self.upgrade_fixture(active=False)
        registry = self.database.parent / "registry.json"
        registry.write_bytes(b"unknown evidence")
        for dry in (True, False):
            with self.assertRaisesRegex(ValueError, "legacy runtime"):
                setup.install_service(self.unit.parent, self.home, dry_run=dry)
        self.assertEqual(registry.read_bytes(), b"unknown evidence")
        registry.unlink()
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute(
                "INSERT INTO submissions(id,snapshot,settings) VALUES ('pending','{}','{}')"
            )
        before = self.database.read_bytes()
        with self.assertRaisesRegex(setup.SetupError, "unresolved"):
            setup.install_service(self.unit.parent, self.home)
        self.assertEqual(self.database.read_bytes(), before)
        self.assertEqual(self.events, [])

    def test_unconfirmed_stop_prevents_disable_and_removal(self):
        self.install_both()

        def manager(command, **kwargs):
            result = self.systemctl(command, **kwargs)
            if command[2] == "stop":
                self.active = True
            return result

        with patch.object(uninstall.subprocess, "run", side_effect=manager):
            with self.assertRaisesRegex(setup.SetupError, "Unconfirmed stop"):
                uninstall.main()
        self.assertEqual(self.events, ["stop"])
        self.assertTrue(self.backend.exists() and self.unit.exists())

    def test_offline_sidecars_and_live_namespace_refused(self):
        self.install_both(active=False)
        sidecar = self.database.with_name(self.database.name + "-wal")
        sidecar.touch(mode=0o600)
        with self.assertRaisesRegex(setup.SetupError, "Unverified offline"):
            uninstall.main()
        sidecar.unlink()
        with locked_directory(self.database.parent):
            with self.assertRaisesRegex(setup.SetupError, "already running"):
                uninstall.main()
        self.assertEqual(self.events, [])

    def test_both_services_stop_before_disable_and_preserve_data(self):
        self.install_both()
        log = self.database.parent / "execution/log"
        log.write_bytes(b"history")
        before = self.database.read_bytes()
        self.assertEqual(uninstall.main(), 0)
        self.idle.assert_called_once_with(123)
        self.assertEqual(
            self.actions,
            [
                ("stop", BRIDGE),
                ("stop", uninstall.BACKEND),
                ("disable", BRIDGE),
                ("disable", uninstall.BACKEND),
                ("daemon-reload", "daemon-reload"),
            ],
        )
        self.assertFalse(self.unit.exists())
        self.assertFalse(self.backend.exists())
        self.assertEqual(self.database.read_bytes(), before)
        self.assertEqual(log.read_bytes(), b"history")
        self.assertEqual(uninstall.main(), 0)

    def test_backend_stop_failure_preserves_both_files_and_hook(self):
        self.install_both()
        self.failed_action = ("stop", uninstall.BACKEND)
        with self.assertRaisesRegex(
            setup.SetupError, "desktop-commander.service service stopped"
        ):
            uninstall.main()
        self.assertEqual(self.events, ["stop", "stop"])
        self.assertTrue(self.unit.exists() and self.backend.exists())
        self.assertTrue(self.link.is_symlink() and self.backend_link.is_symlink())
        self.assertIn(setup.BEGIN, self.hook.read_bytes())

    def test_busy_or_unverified_backend_prevents_both_stops(self):
        self.install_both()
        self.idle.return_value = False
        with self.assertRaisesRegex(setup.SetupError, "active or unresolved"):
            uninstall.main()
        with locked_directory(self.database.parent / "execution"):
            with self.assertRaises(setup.SetupError):
                uninstall.main()
        self.backend.write_text(self.backend.read_text() + "# customized\n")
        with self.assertRaisesRegex(setup.SetupError, "customized"):
            uninstall.main()
        self.assertEqual(self.events, [])
        self.assertTrue(self.unit.exists())

    def test_offline_database_requires_quiescence_and_preserves_history(self):
        from few_chat2agent.server.persistence.control_plane import Store

        self.install_both(active=False)
        with Store(self.database).transaction() as db:
            db.execute(
                "INSERT INTO submissions(id,snapshot,settings) VALUES ('id','{}','{}')"
            )
        with self.assertRaisesRegex(setup.SetupError, "active or unresolved"):
            uninstall.main()
        self.assertEqual(self.events, [])
        with Store(self.database).transaction() as db:
            db.execute("UPDATE submissions SET state='succeeded',completed_at=1")
        before = self.database.read_bytes()
        self.assertEqual(uninstall.main(), 0)
        self.assertEqual(self.database.read_bytes(), before)
        self.idle.assert_not_called()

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

    def test_offline_purge_preserves_control_plane_evidence_and_components(self):
        checkout, data, _, _ = self.fixture_data()
        self.install()
        with (
            patch.object(setup, "bundle_root", return_value=checkout),
            patch("builtins.input", return_value="PURGE"),
        ):
            for name in (
                "control.sqlite3",
                "control.sqlite3-wal",
                "execution",
                "control.sock",
                ".control.sock.identity",
            ):
                with self.subTest(name=name):
                    evidence = data / name
                    evidence.write_bytes(b"unverified")
                    with self.assertRaisesRegex(ValueError, "offline quiescence"):
                        uninstall.main(purge=True)
                    self.assertEqual(evidence.read_bytes(), b"unverified")
                    self.assertTrue(self.unit.exists())
                    self.assertIn(setup.BEGIN, self.hook.read_bytes())
                    self.assertEqual(self.events, [])
                    evidence.unlink()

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
        from few_chat2agent.deployment import purge_data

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
        (other / BRIDGE).symlink_to(self.unit)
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

        with locked_directory(self.home):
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
        from few_chat2agent.shared import runtime_storage

        self.install()
        with (
            patch.object(cli.bundle, "public_command", return_value=["fixture"]),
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
            patch.object(cli.bundle, "public_command", return_value=["fixture"]),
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
