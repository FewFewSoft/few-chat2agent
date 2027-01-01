"""Coverage for duration formatting and the batch CLI diagnostic."""

import io
import unittest
from contextlib import redirect_stderr
from unittest.mock import patch

from few_chat2agent.client.cli import batch as batch_cli
from few_chat2agent.client.transport import ClientError
from few_chat2agent.shared.notifications.duration import format_duration


class DurationTests(unittest.TestCase):
    def test_formats_whole_seconds_without_zero_units(self):
        for seconds, expected in (
            (0, "0s"),
            (59, "59s"),
            (60, "1m"),
            (61, "1m 1s"),
            (208, "3m 28s"),
            (3599, "59m 59s"),
            (3600, "1h"),
            (3605, "1h 5s"),
            (3660, "1h 1m"),
            (3661, "1h 1m"),
            (86399, "23h 59m"),
            (86400, "1d"),
            (86401, "1d 1s"),
            (86461, "1d 1m"),
            (90061, "1d 1h"),
            (172800, "2d"),
            (604799, "6d 23h"),
            (604800, "7d"),
        ):
            with self.subTest(seconds=seconds):
                self.assertEqual(format_duration(seconds), expected)

    def test_batch_admission_timeout_formats_seconds_and_preserves_exit_code(self):
        stderr = io.StringIO()
        with (
            patch.object(batch_cli.runtime_context, "bind", return_value=None),
            patch.object(
                batch_cli.runtime_context, "coordination_path", return_value=None
            ),
            patch.object(
                batch_cli, "public_command", return_value=["fixture", "batch"]
            ),
            patch.object(
                batch_cli.Client,
                "lookup",
                side_effect=ClientError("Database busy after 15s", 75),
            ),
            redirect_stderr(stderr),
        ):
            self.assertEqual(batch_cli.main(["lookup", "a" * 32]), 75)
        self.assertEqual(stderr.getvalue(), "BUSY: Database busy after 15s\n")
