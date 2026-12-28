"""Exercise catalog output and fallback without launching a watcher."""

import io
import os
import subprocess
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import call, patch

from few_chat2agent import cli
from few_chat2agent.config import handoff_config
from few_chat2agent.integrations.codex import model_catalog
from few_chat2agent.integrations.desktop_commander import desktop_commander
from few_chat2agent.system import banner, setup_bootstrap


class BannerCommandTests(unittest.TestCase):
    def test_public_command_and_removed_aliases(self):
        with (
            patch.object(cli.runtime_context, "bind", return_value=None),
            patch.object(
                cli, "public_command", side_effect=lambda *args: ["fixture", *args]
            ),
            patch.object(banner, "main", return_value=0) as main,
            redirect_stdout(io.StringIO()) as stdout,
            redirect_stderr(io.StringIO()) as stderr,
        ):
            self.assertEqual(cli.main(["banner"]), 0)
            main.assert_called_once_with(hook=False)
            main.reset_mock()
            self.assertEqual(cli.main(["banner", "--hook"]), 0)
            main.assert_called_once_with(hook=True)
            main.reset_mock()
            with self.assertRaises(SystemExit) as exc:
                cli.main(["banner", "--help"])
            self.assertEqual(exc.exception.code, 0)
            self.assertIn("Display the worker preparation banner.", stdout.getvalue())
            self.assertIn("--hook", stdout.getvalue())
            self.assertEqual(cli.main(["remote-control"]), 2)
            for flag in ("--show", "--auto", "--once"):
                with self.subTest(flag=flag), self.assertRaises(SystemExit) as exc:
                    cli.main(["banner", flag])
                self.assertEqual(exc.exception.code, 2)
            self.assertIn("usage:", stderr.getvalue().lower())
            main.assert_not_called()

    def test_hook_only_displays_for_eligible_interactive_shell(self):
        for stdin, stderr, eligible, shown in (
            (False, True, True, False),
            (True, False, True, False),
            (True, True, False, False),
            (True, True, True, True),
        ):
            with (
                self.subTest(stdin=stdin, stderr=stderr, eligible=eligible),
                patch.object(sys.stdin, "isatty", return_value=stdin),
                patch.object(sys.stderr, "isatty", return_value=stderr),
                patch.object(banner, "eligible", return_value=eligible) as ancestry,
                patch.object(banner, "show_reminder") as show,
            ):
                self.assertEqual(banner.main(hook=True), 0)
                self.assertEqual(show.call_count, int(shown))
                self.assertEqual(ancestry.call_count, int(stdin and stderr))
        with (
            patch.object(sys.stdin, "isatty", return_value=False),
            patch.object(banner, "eligible") as ancestry,
            patch.object(banner, "show_reminder") as show,
        ):
            self.assertEqual(banner.main(), 0)
            show.assert_called_once_with()
            ancestry.assert_not_called()

    def test_hook_failure_is_silent_and_manual_failure_is_reported(self):
        with (
            patch.object(sys.stdin, "isatty", return_value=True),
            patch.object(sys.stderr, "isatty", return_value=True),
            patch.object(banner, "eligible", return_value=True),
            patch.object(banner, "show_reminder", side_effect=OSError),
        ):
            self.assertEqual(banner.main(hook=True), 0)
            self.assertEqual(banner.main(), 1)

    def test_managed_hook_uses_new_command(self):
        with patch.object(setup_bootstrap, "public_command", return_value=["/fixture"]):
            content = setup_bootstrap.hook_content(b"# existing\n")
        self.assertIn(b"/fixture banner --hook;", content)
        self.assertNotIn(b"remote-control", content)


class BannerCatalogTests(unittest.TestCase):
    def test_banner_captures_both_binary_streams(self):
        output = io.StringIO()
        with patch.object(subprocess, "Popen") as popen:
            process = popen.return_value.__enter__.return_value
            process.communicate.return_value = (b"Catalog\xff\n", b"Warning\xfe\n")
            process.poll.return_value = 1
            banner.show_catalog(output)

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
                    [*watcher, "status", "--compact"],
                    1,
                    b"Cached\xff\n",
                    b"Warning\xfe\n",
                )
                with patch.object(
                    subprocess, "run", side_effect=[error, cached]
                ) as run:
                    banner.show_catalog(output)
                self.assertEqual(
                    run.call_args_list,
                    [
                        call([*watcher, "banner"], capture_output=True, timeout=1),
                        call(
                            [*watcher, "status", "--compact"],
                            capture_output=True,
                            timeout=1,
                        ),
                    ],
                )
                self.assertEqual(output.getvalue(), "Cached\ufffd\nWarning\ufffd\n")

    def test_failed_fallback_reports_unavailable(self):
        output = io.StringIO()
        with patch.object(
            subprocess, "run", side_effect=subprocess.TimeoutExpired("fixture", 1)
        ) as run:
            banner.show_catalog(output)
        self.assertEqual(run.call_count, 2)
        self.assertEqual(
            output.getvalue(), "Model catalog: Unavailable (watcher time limit)\n"
        )

    def test_foreground_bridge_guard_keeps_systemctl_state(self):
        for state, code in (("active", 0), ("activating", 3), ("inactive", 3)):
            with (
                self.subTest(state=state),
                patch.object(
                    subprocess,
                    "run",
                    return_value=subprocess.CompletedProcess(
                        [], code, (state + "\n").encode()
                    ),
                ),
            ):
                self.assertEqual(banner.service_status(""), state)
        with patch.object(subprocess, "run", side_effect=OSError):
            self.assertEqual(banner.service_status("unknown"), "unknown")

    def test_terminal_forwards_color_even_with_captured_child_output(self):
        output = io.StringIO()
        with (
            patch.object(output, "isatty", return_value=True),
            patch.dict(os.environ, {"TERM": "xterm-256color"}, clear=True),
            patch.object(
                subprocess,
                "run",
                return_value=subprocess.CompletedProcess([], 0, b"", b""),
            ) as run,
        ):
            banner.show_catalog(output)
        self.assertEqual(run.call_args.args[0][-2:], ["banner", "--color"])

    def test_reminder_order_and_separation(self):
        output = io.StringIO()
        with (
            patch.object(sys, "stderr", output),
            patch.object(
                banner,
                "show_catalog",
                side_effect=lambda stream: print("Catalog", file=stream),
            ),
            patch.object(
                banner,
                "show_service",
                side_effect=lambda stream: print(
                    "✅ Remote Desktop Commander", file=stream
                ),
            ),
            patch.object(
                subprocess,
                "run",
                side_effect=lambda *args, **kwargs: print(
                    "🤖 0 active tasks", file=kwargs["stdout"]
                ),
            ),
        ):
            banner.show_reminder()
        self.assertIn(
            "Catalog\n\n✅ Remote Desktop Commander\n🤖 0 active tasks\n\n📊 Monitor tasks: few-chat2agent monitor\n\n=== COPY THIS PROMPT INTO CHATGPT ===",
            output.getvalue(),
        )


class CatalogBannerTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 26, tzinfo=UTC)
        self.settings = handoff_config.Settings(
            codex=handoff_config.CodexSettings(
                model="selected", model_reasoning_effort="medium"
            )
        )
        model = {
            "efforts": ["high", "medium", "low", "max", "xhigh"],
            "default_effort": "low",
        }
        selected = dict(model, default_effort="medium")
        self.state = {
            "previous": {"models": {"selected": selected, "removed": model}},
            "current": {
                "models": {"selected": selected, "new": model},
                "fetched_at": self.now.isoformat(),
                "client_version": "1.2.3",
            },
        }

    def render(self, color):
        result = io.StringIO()
        model_catalog.display_banner(
            self.state, self.settings, self.now, result, color=color
        )
        return result.getvalue()

    def test_color_selection_default_and_diff(self):
        output = self.render(True)
        self.assertIn("\033[32m+\033[0m", output)
        self.assertIn("\033[31m- removed\033[0m", output)
        self.assertIn("\033[30;46m selected \033[0m", output)
        self.assertIn("\033[1;30;46m medium \033[0m", output)
        self.assertIn("\033[1m low \033[0m", output)
        self.assertNotIn("Upstream default", output)
        self.assertNotIn("Catalog additions", output)
        self.assertNotIn("Reasoning effort:", output)

    def test_plain_output_keeps_selection_and_defaults_readable(self):
        output = self.render(False)
        self.assertNotIn("\033[", output)
        self.assertIn("🤖 Model: selected", output)
        self.assertIn("🧠 Reasoning effort: medium", output)
        self.assertIn("(default: medium)", output)
        self.assertIn("low  medium  high  xhigh  max", output)

    def test_first_snapshot_has_no_additions(self):
        self.state["previous"] = None
        self.assertNotIn("\033[32m+", self.render(True))

    def test_unknown_selection_is_not_inferred(self):
        self.settings = handoff_config.Settings(
            codex=handoff_config.CodexSettings(model=None, model_reasoning_effort=None)
        )
        output = self.render(True)
        self.assertNotIn(";46m", output)
        self.assertIn("🧠 Reasoning effort: Unknown", output)
        self.assertIn("OpenAI defaults may change", output)


class ServiceBannerTests(unittest.TestCase):
    def setUp(self):
        self.failure = datetime(2026, 12, 25, 18, 31, 8, 350590, tzinfo=UTC)
        self.entry = (
            self.failure.isoformat()
            + " exit-code (exited 1). See the user service journal."
        )

    def render(
        self, state, active_since, *, service_entry=None, maintenance_entry=None
    ):
        output = io.StringIO()
        entries = {
            "service-failure": service_entry,
            "maintenance-failure": maintenance_entry,
        }

        def read(path, **kwargs):
            entry = entries[path.name]
            if entry is None:
                raise FileNotFoundError(path)
            return entry

        with (
            patch.object(
                banner, "service_snapshot", return_value=(state, active_since)
            ),
            patch.object(
                desktop_commander, "state_directory", return_value=Path("/fixture")
            ),
            patch.object(desktop_commander, "read_text", side_effect=read),
        ):
            banner.show_service(output)
        return output.getvalue()

    def test_recovered_service_does_not_show_old_failure(self):
        output = self.render(
            "active", self.failure + timedelta(seconds=1), service_entry=self.entry
        )
        self.assertEqual(output, "✅ Remote Desktop Commander\n")

    def test_current_or_unverified_failure_remains_actionable(self):
        for active_since in (None, self.failure, self.failure - timedelta(seconds=1)):
            with self.subTest(active_since=active_since):
                output = self.render("active", active_since, service_entry=self.entry)
                self.assertIn("Last service failure:", output)
                self.assertIn("2026-12-25 18:31:08 UTC", output)
                self.assertIn(
                    "journalctl --user -u desktop-commander.service -n 100 --no-pager",
                    output,
                )
                self.assertNotIn("See the user service journal", output)

    def test_inactive_without_record_still_has_diagnostics(self):
        output = self.render("failed", None)
        self.assertIn("❌ Remote Desktop Commander (failed)", output)
        self.assertIn("systemctl --user status desktop-commander.service", output)

    def test_maintenance_failure_not_hidden_by_service_activation(self):
        output = self.render(
            "active", self.failure + timedelta(seconds=1), maintenance_entry=self.entry
        )
        self.assertIn("Last maintenance failure:", output)

    def test_systemd_timestamp_is_timezone_independent(self):
        response = subprocess.CompletedProcess(
            [], 0, "ActiveState=active\nActiveEnterTimestamp=@1798262920\n", ""
        )
        with patch.object(subprocess, "run", return_value=response):
            self.assertEqual(
                banner.service_snapshot(),
                ("active", datetime.fromtimestamp(1798262920, UTC)),
            )

    def test_unknown_activation_timestamp_retains_service_state(self):
        response = subprocess.CompletedProcess(
            [], 0, "ActiveState=active\nActiveEnterTimestamp=unknown\n", ""
        )
        with patch.object(subprocess, "run", return_value=response):
            self.assertEqual(banner.service_snapshot(), ("active", None))
