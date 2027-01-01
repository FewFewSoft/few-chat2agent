"""Offline session, quota cache and terminal tests."""

import io
import itertools
import json
import os
import pty
import tempfile
import tty
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from isolated_tests import require_isolation


class TaskTests(unittest.TestCase):
    def setUp(self):
        require_isolation()
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        fixture = Path(self.temp.name)
        self.root = fixture / "project"
        self.root.mkdir(mode=0o700)

    def test_session_model_search_has_entry_and_byte_limits(self):
        from few_chat2agent.worker.engines.codex import codex_sessions as notice

        session = "01234567-89ab-4def-8123-0123456789ab"
        home = self.root / "model-home"
        date = home / "sessions/2026/11/17"
        date.mkdir(parents=True)
        rollout = date / f"rollout-test-{session}.jsonl"
        header = json.dumps({"type": "session_meta", "payload": {"id": session}}) + "\n"
        turn = (
            json.dumps({"type": "turn_context", "payload": {"model": "test-model"}})
            + "\n"
        )
        rollout.write_text(header + "\n" * 512 + turn)
        with patch.dict(os.environ, CODEX_HOME=str(home)):
            self.assertEqual(notice.session_model(session), "test-model")
            with patch.object(notice, "MODEL_MAX_BYTES", len(header) + 256):
                self.assertIsNone(notice.session_model(session))
            with patch.object(notice, "MODEL_MAX_ENTRIES", 3):
                self.assertIsNone(notice.session_model(session))

    def quota_event(self, stamp, used=25):
        return {
            "type": "event_msg",
            "timestamp": stamp.isoformat().replace("+00:00", "Z"),
            "payload": {
                "type": "token_count",
                "rate_limits": {
                    "primary": {
                        "used_percent": used,
                        "window_minutes": 300,
                        "resets_at": stamp.timestamp() + 3600,
                    },
                    "secondary": {
                        "used_percent": 50,
                        "window_minutes": 10080,
                        "resets_at": stamp.timestamp() + 172800,
                    },
                },
            },
        }

    def write_quota_session(self, name, events):
        home = self.root / ".codex"
        path = home / "sessions" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("malformed JSON\n" + "\n".join(map(json.dumps, events)) + "\n")
        return path

    def quota_module(self):
        from few_chat2agent.worker.engines.codex import quota_display

        return quota_display

    def test_quota_snapshot_ages_and_expires_across_cache_reads(self):
        module = self.quota_module()
        stamp = datetime(2026, 11, 21, tzinfo=UTC)
        epoch = stamp.timestamp()
        path = self.write_quota_session(
            "2026/11/21/rollout.jsonl", [self.quota_event(stamp)]
        )
        cache = self.root / "quota.json"
        home = self.root / ".codex"

        def reminder(offset):
            with patch.object(module.time, "time", return_value=epoch + offset):
                return module.quota_reminder(home, cache)

        self.assertIn("50% remaining · resets in 2d", reminder(0)[2])
        fresh = reminder(120)
        self.assertEqual(fresh[0], "Usage snapshot: 2m ago")
        self.assertIn("75% remaining · resets in 58m", fresh[1])
        precise = reminder(208)
        self.assertEqual(precise[0], "Usage snapshot: 3m 28s ago")
        self.assertIn("75% remaining · resets in 56m 32s", precise[1])
        self.assertIn("50% remaining · resets in 1d 23h", precise[2])
        self.assertEqual(cache.stat().st_mode & 0o777, 0o600)
        path.unlink()
        self.write_quota_session(
            "2026/11/21/older.jsonl",
            [self.quota_event(stamp - timedelta(seconds=30), 90)],
        )
        self.assertEqual(reminder(120), fresh)
        with patch.object(
            module.time, "monotonic", side_effect=itertools.count(step=2)
        ):
            self.assertEqual(reminder(120), fresh)
        self.assertEqual(reminder(900), ("Usage snapshot: 15m ago (stale)",))
        self.assertEqual(reminder(3600), ("Usage snapshot: 1h ago (expired)",))
        self.assertEqual(reminder(-31), ("Codex usage: unavailable",))
        (path.parent / "older.jsonl").unlink()
        cache.write_text("{" + "x" * 4096)
        self.assertEqual(reminder(120), ("Codex usage: unavailable",))

    def test_quota_lookup_reads_complete_records_in_bounded_tails(self):
        module = self.quota_module()
        now = datetime.now(UTC)
        path = self.write_quota_session(
            "2026/11/21/rollout.jsonl",
            [self.quota_event(now - timedelta(seconds=30), 90)],
        )
        with path.open("a") as stream:
            stream.write("x" * (256 * 1024) + "\n")
            stream.write(
                json.dumps(self.quota_event(now - timedelta(seconds=10), 25)) + "\n"
            )
            stream.write(json.dumps(self.quota_event(now - timedelta(seconds=5), 50)))
        cache = self.root / "quota.json"
        target = self.root / "outside"
        target.write_text("untouched")
        cache.symlink_to(target)
        reminder = module.quota_reminder(self.root / ".codex", cache)
        self.assertIn("75% remaining", reminder[1])
        self.assertEqual(target.read_text(), "untouched")
        self.assertFalse(cache.is_symlink())

    def test_terminal_payload_owner_and_bell(self):
        from few_chat2agent.shared.notifications import terminal as module

        master, slave = pty.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)
        tty.setraw(slave)
        entry = Path(os.ttyname(slave)).name
        output = io.StringIO()
        with patch.object(module.os, "listdir", return_value=[entry]):
            module.deliver(
                "🤖 0 ✅ END Codex [p] duration: 2s",
                "END",
                0,
                output,
                bell=True,
                broadcast=True,
            )
        self.assertNotIn("\x1b", output.getvalue())
        payload = os.read(master, 4096)
        self.assertIn(b"\a", payload)
        self.assertIn(b"\x1b[1;32m", payload)
        with (
            patch.object(module.os, "listdir", return_value=[entry]),
            patch.object(module.os, "getuid", return_value=-1),
            patch.object(module.os, "open") as opened,
        ):
            module.deliver("notice", "START", 0, output, broadcast=True)
            opened.assert_not_called()
        real_open = os.open
        with (
            patch.object(module.os, "listdir", return_value=[entry]),
            patch.object(module.os, "open", wraps=real_open) as opened,
        ):
            module.deliver("start notice", "START", 0, output, broadcast=True)
            flags = opened.call_args.args[1]
            self.assertTrue(flags & os.O_NOFOLLOW)
            self.assertTrue(flags & os.O_NONBLOCK)
        payload = os.read(master, 4096)
        self.assertNotIn(b"\a", payload)
        self.assertIn(b"\x1b[1;36m", payload)
        with (
            patch.object(module.os, "listdir", return_value=[entry]),
            patch.object(module.os, "write") as write,
        ):
            module.deliver(
                "start notice", "START", 0, output, "raw\n\\prompt", broadcast=True
            )
            write.assert_called_once()
            self.assertEqual(
                write.call_args.args[1],
                b"\r\n\x1b[1;36mstart notice\x1b[0m\r\nraw\n\\prompt\r\n",
            )
        # Recheck ownership after open, guarding a path change between stat/open.
        wrong_owner = os.stat_result(
            (os.fstat(slave).st_mode, 0, 0, 1, -1, 0, 0, 0, 0, 0)
        )
        with (
            patch.object(module.os, "listdir", return_value=[entry]),
            patch.object(module.os, "fstat", return_value=wrong_owner),
            patch.object(module.os, "write") as write,
        ):
            module.deliver("end notice", "END", 1, output, bell=True, broadcast=True)
            write.assert_not_called()


if __name__ == "__main__":
    unittest.main()
