import fcntl
import os
import runpy
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import Mock, patch

SCRIPT = Path(__file__).resolve().parents[2] / "convention/opt-ins/selfcare.py"


class SelfcareTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.data = self.root / "data"
        self.data.mkdir(mode=0o700)
        self.executable = self.root / "few-chat2agent"
        self.executable.touch(mode=0o700)
        self.environment = patch.dict(
            os.environ,
            {
                "FEW_CHAT2AGENT_CHECKOUT": str(self.root),
                "FEW_CHAT2AGENT_EXECUTABLE": str(self.executable),
            },
        )
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.marker = self.data / "SELFCARE"
        self.owner = "a" * 32
        self.call = runpy.run_path(str(SCRIPT))["transition"]
        self.messages = []
        self.env = self.call.__globals__
        self.env["shutil"] = Mock()
        self.env["shutil"].which.return_value = str(self.executable)
        self.env["subprocess"] = Mock()
        self.probe = self.env["subprocess"].run
        self.probe.return_value = Mock(returncode=0, stdout="IDLE\n", stderr="")
        self.env["broadcast"] = lambda msg: self.messages.append(
            (self.marker.exists(), msg)
        )

    def begin(self):
        self.call(self.root, "begin", self.owner)

    def test_verified_probe_only(self):
        self.begin()
        self.call(self.root, "check", self.owner)
        self.call(self.root, "end", self.owner)
        self.assertEqual(self.probe.call_count, 4)
        self.assertEqual(
            self.probe.call_args.args[0], ["few-chat2agent", "manual", "quiescence"]
        )
        self.assertEqual([present for present, _ in self.messages], [True, False])

    def test_data_directory_lock_is_not_marker_lock(self):
        fd = os.open(self.data, os.O_DIRECTORY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.begin()
            self.call(self.root, "end", self.owner)
        finally:
            os.close(fd)

    def test_global_window(self):
        self.begin()
        self.call(self.root, "check", self.owner)
        with self.assertRaises(ValueError):
            self.begin()
        with self.assertRaises(ValueError):
            self.call(self.root, "end", "b" * 32)
        self.call(self.root, "end", self.owner)
        self.assertEqual([present for present, _ in self.messages], [True, False])
        self.assertRegex(
            self.messages[0][1],
            r"^\x1b\[1;33m\[\d\d:\d\d:\d\d\] 🚧 SELFCARE START\n\n",
        )
        message = self.messages[1][1]
        self.assertRegex(
            message, r"\[\d\d:\d\d:\d\d\] ✅ SELFCARE END \| duration: \d+s"
        )
        self.assertIn(
            "=== COPY THIS PROMPT INTO YOUR ACTIVE CONVERSATIONS ===", message
        )
        self.assertIn(f"{self.root}/convention/FOUNDATION.md", message.splitlines()[-1])
        self.assertIn("via the worker access tool", message.splitlines()[-1])
        self.assertIn("refresh the currently active opt-ins", message.splitlines()[-1])

    def test_busy_or_uncertain(self):
        for code, output in [(1, ""), (0, "unknown\n"), (0, "IDLE\nextra")]:
            self.probe.return_value = Mock(
                returncode=code, stdout=output, stderr="busy"
            )
            with self.assertRaises(ValueError):
                self.begin()
        self.assertFalse(self.marker.exists())
        self.assertFalse(self.messages)

    def test_marker_transition_lock(self):
        fd = os.open(self.root, os.O_DIRECTORY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaises(OSError):
                self.begin()
        finally:
            os.close(fd)
        self.assertFalse(self.messages)

    def test_race(self):
        self.env["quiet"] = Mock(side_effect=[None, ValueError("busy")])
        with self.assertRaises(ValueError):
            self.begin()
        self.assertFalse(self.marker.exists())
        self.assertFalse(self.messages)

    def test_stale(self):
        with patch.dict(
            self.env, boot_id=lambda: "0" * 8 + "-0000-0000-0000-000000000000"
        ):
            self.begin()
        self.call(self.root, "begin", "b" * 32)
        self.assertIn("owner=" + "b" * 32, self.marker.read_text())

    def test_invalid(self):
        self.marker.write_text("invalid")
        with self.assertRaises(ValueError):
            self.begin()
        self.assertEqual(self.marker.read_text(), "invalid")
        self.marker.unlink()
        self.marker.symlink_to(self.executable)
        with self.assertRaises(OSError):
            self.begin()
        self.assertTrue(self.marker.is_symlink())

    def test_failure(self):
        for no_edits in [True, False]:
            self.begin()
            self.call(self.root, "fail", self.owner, no_edits)
            self.assertEqual(self.marker.exists(), not no_edits)
            self.assertIn("❌", self.messages[-1][1])

    def test_changed_marker(self):
        self.begin()
        self.env["quiet"] = lambda _: self.marker.write_text("changed")
        with self.assertRaises(ValueError):
            self.call(self.root, "end", self.owner)
        self.assertEqual(self.marker.read_text(), "changed")
        self.assertEqual(len(self.messages), 1)

    def test_cli_identity_mismatch(self):
        self.env["shutil"].which.return_value = None
        with self.assertRaises(ValueError):
            self.begin()
        self.probe.assert_not_called()
        self.assertFalse(self.marker.exists())

    def test_terminal_filter_and_partial_write(self):
        send = runpy.run_path(str(SCRIPT))["broadcast"]
        device = Mock(st_uid=42, st_mode=0o020600, st_rdev=2, st_dev=1, st_ino=5)
        foreign = Mock(st_uid=43)
        fake = Mock(path=os.path)
        fake.getuid.return_value = 42
        fake.open.return_value = 11
        fake.fstat.return_value = device
        fake.write.return_value = 1
        for flag in ("O_WRONLY", "O_NONBLOCK", "O_NOCTTY", "O_NOFOLLOW"):
            setattr(fake, flag, getattr(os, flag))
        paths = [
            [Path("/dev/pts/2"), Path("/dev/pts/3")],
            [Path("/dev/tty0"), Path("/dev/tty1")],
        ]
        with (
            patch.dict(send.__globals__, os=fake),
            patch.object(Path, "iterdir", side_effect=paths),
            patch.object(Path, "lstat", side_effect=[foreign, device, device]),
            patch("builtins.print") as report,
        ):
            send("test")
        self.assertEqual(fake.open.call_count, 2)
        self.assertEqual(fake.close.call_count, 2)
        fake.write.assert_called_with(11, b"\r\ntest\r\n")
        report.assert_called_once_with("TTY delivered=0 partial=2 failed=0")

    def assert_status(self, label, code):
        with patch("builtins.print") as output:
            self.assertEqual(self.env["status"](self.root), code)
        output.assert_called_once()
        self.assertIn(label, output.call_args.args[0])

    def test_status_without_marker(self):
        with patch.dict(self.env, boot_id=Mock(side_effect=AssertionError)):
            self.assert_status("READY", 0)
        self.assertFalse(self.marker.exists())

    def test_status_boot_and_ownership(self):
        self.begin()
        before = self.marker.read_bytes()
        self.assert_status("BLOCKED", 1)
        with patch.dict(
            self.env, boot_id=lambda: "00000000-0000-0000-0000-000000000000"
        ):
            self.assert_status("READY", 0)
        with patch.dict(
            self.env, boot_id=Mock(side_effect=PermissionError(13, "Denied"))
        ):
            self.assert_status("WARNING", 0)
        self.assertEqual(self.marker.read_bytes(), before)
        self.assertEqual(len(self.messages), 1)

    def test_status_warns_but_check_stays_strict(self):
        self.marker.write_bytes(b"invalid")
        self.assert_status("WARNING", 0)
        with self.assertRaises(ValueError):
            self.call(self.root, "check", self.owner)
        with patch.dict(
            self.env, snapshot=Mock(side_effect=PermissionError(13, "Denied"))
        ):
            self.assert_status("WARNING", 0)
        self.assertEqual(self.marker.read_bytes(), b"invalid")
        self.assertFalse(self.messages)

    def test_timed_notifications(self):
        started = datetime(2026, 12, 26, 11, 34, 17, tzinfo=UTC)
        ended = started + timedelta(seconds=205)
        clock = Mock(wraps=datetime)
        with patch.dict(self.env, datetime=clock):
            for action, label in [("end", "END"), ("fail", "ERROR")]:
                clock.now.return_value = started
                self.begin()
                local = started.astimezone().strftime("%H:%M:%S")
                self.assertIn(f"[{local}] 🚧 SELFCARE START", self.messages[-1][1])
                clock.now.return_value = ended
                self.assert_status(f"since {local} (3m 25s)", 1)
                self.call(self.root, action, self.owner)
                message = self.messages[-1][1]
                self.assertIn(f"[{ended.astimezone():%H:%M:%S}]", message)
                self.assertIn(f"SELFCARE {label} | duration: 3m 25s", message)
            clock.now.return_value = started
            self.assertEqual(self.env["timing"](ended)[1], "0s")

    def test_duration_matches_tasks(self):
        source = (
            SCRIPT.parents[2] / "src/few_chat2agent/shared/notifications/duration.py"
        )
        reference = runpy.run_path(str(source))["format_duration"]
        for seconds in (0, 1, 60, 205, 3601, 3661, 90061):
            self.assertEqual(self.env["format_duration"](seconds), reference(seconds))
