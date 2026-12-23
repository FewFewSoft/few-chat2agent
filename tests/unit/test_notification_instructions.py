"""Copyable notification and inspection instructions with process doubles."""

import io
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from few_chat2agent.orchestration.recovery import quota_recovery
from few_chat2agent.orchestration.tasks import live_inspection


class NotificationInstructionsTests(unittest.TestCase):
    def test_wait_contains_full_task_id_and_copyable_cancellation(self):
        token = "0123456789abcdef0123456789abcdef"
        messages = []
        clock = SimpleNamespace(time=lambda: 120, monotonic=lambda: 120)
        reset = quota_recovery.QuotaReset(((300, 60),))
        with (
            patch.object(
                quota_recovery,
                "public_command",
                side_effect=lambda *args: ["/fixture/few-chat2agent", *args],
            ),
            patch.object(quota_recovery.task_registry, "begin_quota_wait"),
            patch.object(
                quota_recovery.task_registry, "quota_wait", return_value="waiting"
            ),
        ):
            outcome = quota_recovery.wait(
                token,
                reset,
                lambda: 0,
                lambda message, phase, code: messages.append((message, phase, code)),
                lambda: None,
                clock=clock,
            )
        self.assertEqual(outcome, "waiting")
        self.assertEqual(len(messages), 1)
        message, phase, code = messages[0]
        self.assertEqual((phase, code), ("WAIT", 0))
        self.assertIn(
            f"cancel: /fixture/few-chat2agent cancel-quota-wait {token}", message
        )
        self.assertNotIn("--all", message)

    def test_inspection_prints_detach_guidance(self):
        output = io.StringIO()
        fixture = Path("/fixture/inspect")
        with (
            patch.object(live_inspection, "write_state"),
            patch.object(
                live_inspection.subprocess,
                "run",
                return_value=SimpleNamespace(returncode=0),
            ),
            patch.object(Path, "exists", lambda path: path == fixture / "status"),
            patch.object(Path, "is_file", return_value=False),
            patch.object(Path, "read_text", return_value="0"),
            patch.object(live_inspection.handoff_config, "serialize", return_value={}),
            redirect_stdout(output),
        ):
            result = live_inspection.inspect(
                "tmux",
                fixture,
                "fixture",
                "/fixture/project",
                [],
                False,
                {},
                lambda: 0,
                None,
                None,
                {},
                SimpleNamespace(explicit=()),
            )
        self.assertEqual(result, 0)
        self.assertIn(
            "tmux -S /fixture/inspect/socket attach -r -t fixture", output.getvalue()
        )
        self.assertIn(
            "Detach with Ctrl+B, then D; detaching does not stop the task.",
            output.getvalue(),
        )
