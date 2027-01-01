"""Check read-only CLI information without operational preflights."""

import io
import unittest
from contextlib import redirect_stderr, redirect_stdout
from importlib import metadata
from unittest.mock import Mock, patch

from few_chat2agent import dispatch as cli
from few_chat2agent.bridges.desktop_commander import env as desktop_env
from few_chat2agent.worker.engines.codex import env as codex_env


class CliVersionTests(unittest.TestCase):
    def setUp(self):
        self.version = self.enterContext(patch.object(metadata, "version"))
        for module, name in (
            (cli.runtime_context, "bind"),
            (cli.bundle, "public_command"),
            (codex_env, "load_toolchain"),
            (desktop_env, "load_toolchain"),
            (cli.subprocess, "run"),
        ):
            preflight = self.enterContext(patch.object(module, name))
            self.addCleanup(preflight.assert_not_called)
        handler = Mock()
        self.enterContext(
            patch.dict(cli.HANDLERS, dict.fromkeys(cli.COMMANDS, handler))
        )
        self.addCleanup(handler.assert_not_called)
        self.stdout = self.enterContext(redirect_stdout(io.StringIO()))
        self.stderr = self.enterContext(redirect_stderr(io.StringIO()))

    def test_version_uses_installed_metadata(self):
        self.version.return_value = "2.3.4"
        self.assertEqual(cli.main(["--version"]), 0)
        self.version.assert_called_once_with("few-chat2agent")
        self.assertEqual(self.stdout.getvalue(), "few-chat2agent 2.3.4\n")
        self.assertEqual(self.stderr.getvalue(), "")

    def test_missing_distribution_reports_installation(self):
        self.version.side_effect = metadata.PackageNotFoundError("few-chat2agent")
        self.assertEqual(cli.main(["--version"]), 2)
        self.version.assert_called_once_with("few-chat2agent")
        self.assertEqual(self.stdout.getvalue(), "")
        self.assertIn("distribution metadata not found", self.stderr.getvalue())
        self.assertIn("uv tool install --editable .", self.stderr.getvalue())

    def test_version_rejects_extra_arguments(self):
        for args in (
            ["--version", "run"],
            ["--version", "--help"],
            ["--version", "--version"],
        ):
            with self.subTest(args=args):
                self.assertEqual(cli.main(args), 2)
        self.version.assert_not_called()
        self.assertEqual(self.stdout.getvalue(), "")

    def test_help_lists_version_without_release(self):
        self.assertEqual(cli.main(["--help"]), 0)
        self.assertIn("--version", self.stdout.getvalue())
        self.assertNotIn("release", self.stdout.getvalue())
        self.assertEqual(self.stderr.getvalue(), "")
        self.version.assert_not_called()

    def test_no_arguments_is_identical_to_help(self):
        self.assertEqual(cli.main(["--help"]), 0)
        expected = self.stdout.getvalue()
        self.assertIn("User commands:", expected)
        for args in ([], ["-h"]):
            with self.subTest(args=args):
                self.stdout.seek(0)
                self.stdout.truncate(0)
                self.assertEqual(cli.main(args), 0)
                self.assertEqual(self.stdout.getvalue(), expected)
        self.assertEqual(self.stderr.getvalue(), "")
        self.version.assert_not_called()

    def test_removed_release_command_is_rejected(self):
        self.assertEqual(cli.main(["release", "--help"]), 2)
        self.assertEqual(self.stdout.getvalue(), "")
        self.version.assert_not_called()
