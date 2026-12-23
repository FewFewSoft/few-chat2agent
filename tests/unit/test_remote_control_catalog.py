"""Exercise catalog output and fallback without launching a watcher."""

import io
import subprocess
import sys
import unittest
from unittest.mock import call, patch

from few_chat2agent.system import remote_control


class RemoteControlCatalogTests(unittest.TestCase):
    def test_banner_captures_both_binary_streams(self):
        output = io.StringIO()
        with patch.object(subprocess, "Popen") as popen:
            process = popen.return_value.__enter__.return_value
            process.communicate.return_value = (b"Catalog\xff\n", b"Warning\xfe\n")
            process.poll.return_value = 1
            remote_control.show_catalog(output)

        popen.assert_called_once_with(
            [
                sys.executable,
                "-B",
                "-m",
                "few_chat2agent.integrations.codex.model_catalog",
                "banner",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        process.communicate.assert_called_once_with(None, timeout=1)
        self.assertEqual(output.getvalue(), "Catalog\ufffd\nWarning\ufffd\n")

    def test_fallback_preserves_output_and_timeout(self):
        watcher = [
            sys.executable,
            "-B",
            "-m",
            "few_chat2agent.integrations.codex.model_catalog",
        ]
        for error in (OSError("fixture"), subprocess.TimeoutExpired("fixture", 1)):
            with self.subTest(error=error):
                output = io.StringIO()
                cached = subprocess.CompletedProcess(
                    [*watcher, "status"], 1, b"Cached\xff\n", b"Warning\xfe\n"
                )
                with patch.object(
                    subprocess, "run", side_effect=[error, cached]
                ) as run:
                    remote_control.show_catalog(output)
                self.assertEqual(
                    run.call_args_list,
                    [
                        call([*watcher, "banner"], capture_output=True, timeout=1),
                        call([*watcher, "status"], capture_output=True, timeout=1),
                    ],
                )
                self.assertEqual(output.getvalue(), "Cached\ufffd\nWarning\ufffd\n")

    def test_failed_fallback_reports_unavailable(self):
        output = io.StringIO()
        with patch.object(
            subprocess, "run", side_effect=subprocess.TimeoutExpired("fixture", 1)
        ) as run:
            remote_control.show_catalog(output)
        self.assertEqual(run.call_count, 2)
        self.assertEqual(
            output.getvalue(), "Model catalog: Unavailable (watcher time limit)\n"
        )
