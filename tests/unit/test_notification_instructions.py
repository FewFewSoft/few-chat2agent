"""Copyable quota cancellation instructions with process doubles."""

import io
import unittest
from contextlib import redirect_stdout
from unittest.mock import Mock, patch

from few_chat2agent.shared.contracts.task_result import RunResult
from few_chat2agent.worker import quota_recovery
from few_chat2agent.worker.engines.codex.quota_evidence import QuotaReset


class NotificationInstructionsTests(unittest.TestCase):
    def test_unusable_deadlines_cannot_enter_recovery(self):
        for deadline in (None, True, 0, -1, float("nan"), float("inf"), 10**100):
            with self.subTest(deadline=deadline):
                self.assertFalse(quota_recovery.valid_deadline(deadline))

    def test_wait_contains_full_task_id_and_copyable_cancellation(self):
        from few_chat2agent.worker import supervisor

        worker = Mock(return_value=0)
        worker.attempt = "0123456789abcdef0123456789abcdef"
        worker.report.side_effect = ["waiting", "cancelled", "cancelled"]
        with (
            patch.object(
                supervisor,
                "public_command",
                side_effect=lambda *args: ["/fixture/few-chat2agent", *args],
            ),
            patch.object(supervisor.time, "time", return_value=120),
            redirect_stdout(io.StringIO()) as output,
        ):
            result, session = supervisor.Supervisor.resume(
                worker,
                [],
                {},
                RunResult("codex", 1, process_exit=1),
                QuotaReset(((300, 180),)),
            )
        self.assertIsNone(session)
        self.assertEqual(result.exit_code, 143)
        self.assertIn(
            f"Cancel with /fixture/few-chat2agent cancel-quota-wait {worker.attempt}",
            output.getvalue(),
        )
        worker.execute.assert_not_called()

    def test_broadcast_cadence(self):
        for remaining, interval in (
            (86401, 43200),
            (86400, 10800),
            (21600, 3600),
            (7200, 1800),
            (3600, 600),
            (1800, 300),
        ):
            self.assertEqual(quota_recovery.broadcast_interval(remaining), interval)
