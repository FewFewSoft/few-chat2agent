"""Coverage for duration formatting and the batch CLI diagnostic."""

import io
import unittest
from contextlib import redirect_stderr
from unittest.mock import patch

from isolated_tests import require_isolation

from few_chat2agent.cli import batch as batch_cli
from few_chat2agent.coordination import project_lock
from few_chat2agent.notifications.duration import format_duration
from few_chat2agent.orchestration.batch import batch


class DurationTests(unittest.TestCase):
    def setUp(self):
        require_isolation()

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
            patch.object(project_lock, "ADMISSION_TIMEOUT", 208),
            patch.object(batch, "read_text", return_value="{}"),
            patch.object(batch, "parse_manifest", return_value={}),
            patch.object(
                batch, "execute_batch", side_effect=project_lock.AdmissionTimeout()
            ),
            redirect_stderr(stderr),
        ):
            self.assertEqual(batch_cli.main(["run", "manifest.json"]), 75)
        self.assertEqual(
            stderr.getvalue(), "BUSY: resource admission timeout after 3m 28s\n"
        )
