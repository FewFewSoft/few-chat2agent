"""Exercise the optional boot advisory with simulated accounts and managers."""

import io
import subprocess
import unittest
from contextlib import redirect_stderr, redirect_stdout
from types import SimpleNamespace
from unittest.mock import patch

from few_chat2agent.client import banner
from few_chat2agent.deployment import linger
from few_chat2agent.deployment import requirements as check_requirements
from few_chat2agent.deployment import setup as setup_bootstrap
from few_chat2agent.worker.engines import handoff_config


class LingerTests(unittest.TestCase):
    def test_read_only_probe(self):
        with (
            patch.object(linger.os, "geteuid", return_value=1234),
            patch.object(
                linger.pwd, "getpwuid", return_value=SimpleNamespace(pw_name="operator")
            ) as account,
            patch.object(subprocess, "run") as run,
        ):
            for output, expected in (
                (b"no\n", ("operator", False)),
                (b"yes\n", ("operator", True)),
                (b"", None),
                (b"unknown", None),
                (b"no\nyes", None),
                (b"no\xff", None),
            ):
                run.return_value = SimpleNamespace(returncode=0, stdout=output)
                self.assertEqual(linger.linger_status(), expected)
            account.assert_called_with(1234)
            run.assert_called_with(
                [
                    "loginctl",
                    "--no-ask-password",
                    "--no-pager",
                    "show-user",
                    "operator",
                    "-p",
                    "Linger",
                    "--value",
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                timeout=0.2,
            )
            run.return_value = SimpleNamespace(returncode=1, stdout=b"no")
            self.assertIsNone(linger.linger_status())
            for error in (
                FileNotFoundError(),
                subprocess.TimeoutExpired("loginctl", 0.2),
            ):
                run.side_effect = error
                self.assertIsNone(linger.linger_status())
            account.side_effect = KeyError
            run.reset_mock()
            self.assertIsNone(linger.linger_status())
            run.assert_not_called()

    def test_advice_once_per_surface(self):
        command = "sudo loginctl enable-linger operator"
        for status in (("operator", False), ("operator", True), None):
            count = int(status == ("operator", False))
            with (
                self.subTest(status=status),
                patch.object(linger, "linger_status", return_value=status) as probe,
                patch.object(
                    check_requirements, "manager_reachable", return_value=True
                ),
                patch.object(
                    check_requirements.shutil, "which", return_value="fixture"
                ),
                patch(
                    "few_chat2agent.shared.bundle.tool_directory",
                    return_value="fixture",
                ),
                patch.object(
                    handoff_config, "load", return_value=handoff_config.Settings()
                ),
                patch.object(setup_bootstrap, "hook_preflight"),
                patch.object(setup_bootstrap, "install_service"),
                patch.object(banner, "show_service", return_value=True),
                patch.object(banner, "show_catalog"),
                patch.object(
                    subprocess, "run", return_value=SimpleNamespace(returncode=0)
                ),
                patch.object(setup_bootstrap.sys.stdin, "isatty", return_value=True),
                patch.dict(
                    setup_bootstrap.os.environ, {"HOME": "/fixture/home"}, clear=True
                ),
                redirect_stdout(io.StringIO()) as output,
                redirect_stderr(output),
                patch.object(output, "isatty", return_value=True),
            ):
                self.assertEqual(check_requirements.main("all"), 0)
                self.assertEqual(output.getvalue().count(command), count)
                output.seek(0)
                output.truncate()
                self.assertEqual(banner.main(), 0)
                self.assertEqual(output.getvalue().count(command), count)
                output.seek(0)
                output.truncate()
                self.assertEqual(setup_bootstrap.main("--install-all"), 0)
                self.assertEqual(output.getvalue().count(command), count)
                self.assertEqual(
                    output.getvalue().count("Automatic startup at boot is disabled."),
                    count,
                )
                self.assertEqual(probe.call_count, 3)
                self.assertEqual(setup_bootstrap.main("--dry-run"), 0)
                self.assertEqual(probe.call_count, 3)
