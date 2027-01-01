"""Public help wording and operationally inert argument handling."""

import io
import re
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

from few_chat2agent import dispatch as cli
from few_chat2agent.bridges.desktop_commander import bridge
from few_chat2agent.bridges.desktop_commander import env as desktop_env
from few_chat2agent.client import banner
from few_chat2agent.client.cli import batch, monitor, run, task_registry_cli, tasks
from few_chat2agent.deployment import requirements as check_requirements
from few_chat2agent.deployment import setup as setup_bootstrap
from few_chat2agent.deployment import uninstall
from few_chat2agent.worker.engines.codex import env as codex_env
from few_chat2agent.worker.engines.codex import model_catalog


class CliHelpTests(unittest.TestCase):
    def setUp(self):
        for module in (cli.bundle, batch, monitor, run, task_registry_cli, tasks):
            self.enterContext(
                patch.object(
                    module, "public_command", side_effect=lambda *a: ["fixture", *a]
                )
            )
        self.enterContext(patch.object(cli.runtime_context, "bind", return_value=None))
        for module, name in (
            (codex_env, "load_toolchain"),
            (desktop_env, "load_toolchain"),
            (setup_bootstrap, "main"),
            (uninstall, "main"),
            (banner, "main"),
            (bridge, "main"),
            (model_catalog, "main"),
            (check_requirements, "main"),
            (monitor.curses, "wrapper"),
            (batch.Client, "action"),
            (batch.Client, "read"),
            (batch.Client, "submit"),
            (batch.Client, "lookup"),
            (batch.Client, "cancel_wait"),
        ):
            action = self.enterContext(patch.object(module, name))
            self.addCleanup(action.assert_not_called)

    def help_output(self, args):
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            try:
                code = cli.main([*args, "--help"])
            except SystemExit as error:
                code = error.code
        self.assertEqual(code, 0)
        self.assertEqual(stderr.getvalue(), "")
        self.assertIn("usage:", stdout.getvalue().lower())
        self.assertIn("--help", stdout.getvalue())
        return stdout.getvalue()

    def assert_help(self, args, brief, rows):
        output = " ".join(self.help_output(args).split())
        self.assertIn(brief, output)
        for label, description in rows:
            with self.subTest(label=label):
                self.assertRegex(
                    output,
                    re.escape(label)
                    + r"(?: [A-Z][A-Z0-9_-]*)? "
                    + re.escape(description),
                )

    def test_root_help(self):
        output = self.help_output([])
        brief = "Coordinate coding agents and worker integration."
        self.assertIn(brief, output)
        expected = (
            (
                "User commands",
                (
                    ("setup", "Install worker integration components or upgrade them"),
                    ("start", "Start the installed null-only services"),
                    ("stop", "Stop the installed null-only services"),
                    ("serve", "Run the local control plane in the foreground"),
                    ("monitor", "Open the interactive worker monitor"),
                    ("cancel-quota-wait", "Cancel pending quota retries"),
                    ("uninstall", "Remove worker integration components"),
                    ("-h, --help", "Show this help message and exit"),
                    ("--version", "Show the application version"),
                ),
            ),
            (
                "Orchestrator commands",
                (
                    ("run", "Run a coding agent task"),
                    ("batch", "Schedule and manage coordinated tasks"),
                    ("tasks", "Inspect and abort tasks"),
                    ("manual", "Track manual tasks"),
                ),
            ),
            (
                "Internal commands",
                (
                    ("notify", "Report agent task lifecycle events"),
                    ("agent", "Inspect and validate agent results"),
                    ("banner", "Display the worker preparation banner"),
                    ("requirements", "Check worker prerequisites"),
                    ("models", "Inspect and refresh the model catalog"),
                    ("bridge", "Manage the configured bridge"),
                ),
            ),
        )
        sections = [
            "\n".join(
                [heading + ":"] + [f"  {command:<17}  {text}" for command, text in rows]
            )
            for heading, rows in expected
        ]
        self.assertEqual(
            output.split(brief + "\n\n", 1)[1], "\n\n".join(sections) + "\n"
        )

    def test_null_lifecycle_help(self):
        for command in ("setup", "start", "stop", "uninstall"):
            self.assert_help(
                [command],
                cli.COMMANDS[command],
                (
                    (
                        "--null-only",
                        "Authorize noninteractive lifecycle only for verified null providers",
                    ),
                ),
            )

    def test_setup_help(self):
        self.assert_help(
            ["setup"],
            "Install worker integration components or upgrade them.",
            (
                ("--dry-run", "Show the full setup plan without changes"),
                ("--install-hook", "Install only the shell banner"),
                ("--install-service", "Install and activate both user services only"),
            ),
        )
        self.assertIn(
            "Without options, install or upgrade the hook and activate both user services.",
            self.help_output(["setup"]),
        )

    def test_uninstall_help(self):
        self.assert_help(
            ["uninstall"],
            "Remove worker integration components.",
            (("--purge", "Also permanently delete all application data"),),
        )

    def test_banner_help(self):
        self.assertIn("both user service states", self.help_output(["banner"]))
        self.assert_help(
            ["banner"],
            "Display the worker preparation banner.",
            (("--hook", "Display only in eligible interactive shells"),),
        )

    def test_bridge_help(self):
        self.assert_help(
            ["bridge"],
            "Manage the configured bridge.",
            (
                ("--update", "Update the local bridge installation"),
                ("--foreground", "Run the bridge in the foreground"),
                ("--service", "Run the bridge as a user service"),
                ("--readiness", "Check service readiness"),
                ("--service-result", "Record the service result"),
                ("--inside-tmux", "Run inside a managed tmux session"),
            ),
        )

    def test_requirements_help(self):
        self.assert_help(
            ["requirements"],
            "Check worker prerequisites.",
            (
                ("hook", "Check shell reminder requirements"),
                ("service", "Check user service requirements"),
                ("tools", "Check coding agent requirements"),
                ("all", "Check all requirements (default)"),
            ),
        )

    def test_run_help(self):
        self.assert_help(
            ["run"],
            "Run a coding agent task.",
            (
                ("PROJECT_DIR", "Target project directory"),
                ("--task", "Provide task instructions inline"),
                ("--task-file", "Read task instructions from a file"),
                (
                    "--backend",
                    "Select the execution backend (codex, null for synthetic execution)",
                ),
                ("--resume", "Resume an existing agent session"),
                ("--repo-ro", "Authorize read-only repository access"),
                ("--repo-rw", "Authorize read-write repository access"),
                ("--write-scope", "Restrict writes to a given directory"),
            ),
        )

    def test_batch_help(self):
        self.assert_help(
            ["batch"],
            "Schedule and manage coordinated tasks.",
            (
                ("run", "Execute a batch manifest"),
                ("status", "Display batch status"),
                ("review", "Acknowledge a completed batch"),
                ("resume", "Resume an existing batch"),
            ),
        )

    def test_batch_subcommand_help(self):
        self.assert_help(
            ["batch", "run"],
            "Execute a batch manifest.",
            (("manifest", "Path to the batch manifest"),),
        )
        self.assert_help(
            ["batch", "status"],
            "Display batch status.",
            (("id", "Full batch identifier"),),
        )
        self.assert_help(
            ["batch", "review"],
            "Acknowledge a completed batch.",
            (("id", "Full batch identifier"),),
        )
        self.assert_help(
            ["batch", "resume"],
            "Resume an existing batch.",
            (
                ("id", "Full batch identifier"),
                ("--retry-failed", "Authorize recovery of confirmed failures"),
                ("--project", "Specify an originally authorized project (repeat)"),
                ("--accept-partial", "Accept a partial task outcome"),
                ("--resolved-blocked", "Confirm a blocked task has been resolved"),
            ),
        )

    def test_tasks_help(self):
        self.assert_help(
            ["tasks"],
            "Inspect and abort tasks.",
            (
                ("project", "Target project"),
                ("list", "List tasks within the current scope"),
                ("status", "Inspect a task or batch"),
                ("abort", "Abort a task or batch"),
                ("task", "Target an individual task"),
                ("batch", "Target an entire batch"),
                ("id", "Full task or batch identifier"),
                (
                    "--batch-project",
                    "Include an additional authorized batch project (repeat)",
                ),
            ),
        )

    def test_registry_help(self):
        common = (
            ("start", "Register a new task"),
            ("end", "Report task completion"),
            ("status", "Display active task count"),
            ("PROJECT", "Target project"),
            ("LABEL", "Short task description"),
            ("TOKEN", "Task token returned by start"),
            ("EXIT_CODE", "Actual task exit status"),
        )
        self.assert_help(
            ["manual"],
            "Track manual tasks.",
            common + (("--outcome warning", "Report completion with a warning"),),
        )
        self.assert_help(
            ["notify"],
            "Report agent task lifecycle events.",
            common
            + (
                ("CODEX_PID", "Coding agent process ID"),
                ("RESUME_ID", "Existing engine session ID"),
                ("METADATA_FILE", "Path to captured execution metadata"),
            ),
        )
        self.assertNotIn("--outcome", self.help_output(["notify"]))
        self.assertNotIn("METADATA_FILE", self.help_output(["manual"]))

    def test_models_help(self):
        self.assert_help(
            ["models"],
            "Inspect and refresh the model catalog.",
            (
                ("status", "Display the local model catalog"),
                ("refresh", "Refresh the catalog from the native local cache"),
            ),
        )

    def test_cancel_quota_wait_help(self):
        self.assert_help(
            ["cancel-quota-wait"],
            "Cancel a pending automatic quota retry by full task ID, or all pending retries.",
            (
                ("TASK_ID", "Cancel the retry for a specific task"),
                ("--all", "Cancel all pending automatic quota retries"),
            ),
        )

    def test_monitor_help(self):
        self.assert_help(["monitor"], "Open the interactive worker monitor.", ())
