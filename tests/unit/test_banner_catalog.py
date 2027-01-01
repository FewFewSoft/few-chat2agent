"""Exercise catalog output and fallback without launching a watcher."""

import io
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import call, patch

from few_chat2agent import dispatch as cli
from few_chat2agent.bridges.desktop_commander import desktop_commander
from few_chat2agent.client import agent_ancestry, banner
from few_chat2agent.deployment import setup as setup_bootstrap
from few_chat2agent.shared import runtime as runtime_context
from few_chat2agent.shared import runtime_storage
from few_chat2agent.worker.engines import handoff_config
from few_chat2agent.worker.engines.codex import model_catalog
from few_chat2agent.worker.engines.codex import settings as codex_settings


class BannerCommandTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(
            patch.object(handoff_config, "load", return_value=handoff_config.Settings())
        )

    def test_supervisor_ancestry_suppresses_automatic_reminder(self):
        argv = b"python3\0-I\0-B\0-m\0few_chat2agent.worker.supervisor\0"
        with (
            patch.object(os, "readlink", return_value="/usr/bin/python3"),
            patch.object(Path, "read_bytes", return_value=argv),
        ):
            self.assertTrue(agent_ancestry.is_agent(Path("/fixture")))

    def test_public_command_and_removed_aliases(self):
        with (
            patch.object(cli.runtime_context, "bind", return_value=None),
            patch.object(
                cli.bundle,
                "public_command",
                side_effect=lambda *args: ["fixture", *args],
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
    def setUp(self):
        self.enterContext(
            patch.object(banner.Client, "banner_catalog", return_value=None)
        )
        self.enterContext(patch.object(banner.Client, "__init__", return_value=None))
        self.enterContext(
            patch.object(handoff_config, "load", return_value=handoff_config.Settings())
        )

    def test_banner_captures_both_binary_streams(self):
        output = io.StringIO()
        with patch.object(subprocess, "Popen") as popen:
            process = popen.return_value.__enter__.return_value
            process.communicate.return_value = (
                b'{"client":"Catalog","models":{}}',
                b"Warning\xfe\n",
            )
            process.poll.return_value = 1
            banner.show_catalog(output)

        popen.assert_called_once_with(
            [
                sys.executable,
                "-I",
                "-B",
                "-m",
                "few_chat2agent.worker.engines.codex.model_catalog",
                "banner",
                "--data",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        process.communicate.assert_called_once_with(None, timeout=1)
        self.assertEqual(
            output.getvalue(),
            "Warning\ufffd\n📚 Model catalog · Catalog\n⚠️ Configured model gpt-6.2-sol is absent from the last visible catalog.\n🤖 Model: gpt-6.2-sol\n🧠 Reasoning effort: medium\n",
        )

    def test_fallback_preserves_output_and_timeout(self):
        watcher = [
            sys.executable,
            "-I",
            "-B",
            "-m",
            "few_chat2agent.worker.engines.codex.model_catalog",
        ]
        for error in (OSError("fixture"), subprocess.TimeoutExpired("fixture", 1)):
            with self.subTest(error=error):
                output = io.StringIO()
                cached = subprocess.CompletedProcess(
                    [*watcher, "status", "--compact", "--data"],
                    1,
                    b'{"client":"Cached","models":{}}',
                    b"Warning\xfe\n",
                )
                with patch.object(
                    subprocess, "run", side_effect=[error, cached]
                ) as run:
                    banner.show_catalog(output)
                self.assertEqual(
                    run.call_args_list,
                    [
                        call(
                            [*watcher, "banner", "--data"],
                            capture_output=True,
                            timeout=1,
                        ),
                        call(
                            [*watcher, "status", "--compact", "--data"],
                            capture_output=True,
                            timeout=1,
                        ),
                    ],
                )
                self.assertEqual(
                    output.getvalue(),
                    "Warning\ufffd\n📚 Model catalog · Cached\n⚠️ Configured model gpt-6.2-sol is absent from the last visible catalog.\n🤖 Model: gpt-6.2-sol\n🧠 Reasoning effort: medium\n",
                )

    def test_failed_fallback_reports_unavailable(self):
        output = io.StringIO()
        with patch.object(
            subprocess, "run", side_effect=subprocess.TimeoutExpired("fixture", 1)
        ) as run:
            banner.show_catalog(output)
        self.assertEqual(run.call_count, 2)
        self.assertIn(
            "Model catalog: Unavailable (watcher time limit)", output.getvalue()
        )

    def test_bad_watcher_output_is_unavailable(self):
        output = io.StringIO()
        with patch.object(
            subprocess,
            "run",
            return_value=subprocess.CompletedProcess(
                [], 1, b"\x1b]0;bad\x07", b"Warning\n"
            ),
        ):
            banner.show_catalog(output)
        self.assertIn("Warning", output.getvalue())
        self.assertIn("Unavailable", output.getvalue())
        self.assertNotIn("\x1b", output.getvalue())

    def test_service_errors_do_not_bypass_identity_or_hide_config(self):
        for error in (ValueError("unsafe"), banner.ClientError("timeout")):
            output = io.StringIO()
            with (
                patch.object(banner.Client, "banner_catalog", side_effect=error),
                patch.object(subprocess, "run") as watcher,
            ):
                banner.show_catalog(output)
            watcher.assert_not_called()
            self.assertIn("Unavailable", output.getvalue())
            self.assertIn("gpt-6.2-sol", output.getvalue())
            self.assertIn("medium", output.getvalue())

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

    def test_terminal_applies_color_to_captured_catalog_data(self):
        output = io.StringIO()
        with (
            patch.object(output, "isatty", return_value=True),
            patch.object(
                handoff_config,
                "load",
                return_value=handoff_config.validate(
                    {
                        "type": "few-chat2agent.config",
                        "version": 2,
                        "agents": {"codex": {"model": "selected"}},
                    }
                ),
            ),
            patch.dict(os.environ, {"TERM": "xterm-256color"}, clear=True),
            patch.object(
                subprocess,
                "run",
                return_value=subprocess.CompletedProcess(
                    [],
                    0,
                    b'{"models":{"selected":{"efforts":[],"default_effort":null}},"model":"selected"}',
                    b"",
                ),
            ) as run,
        ):
            banner.show_catalog(output)
        self.assertEqual(run.call_args.args[0][-2:], ["banner", "--data"])
        self.assertIn("\033[30;46m selected ", output.getvalue())

    def test_reminder_order_and_separation(self):
        output = io.StringIO()
        with (
            patch.object(sys, "stderr", output),
            patch("few_chat2agent.deployment.linger.linger_status", return_value=None),
            patch.object(
                banner,
                "show_catalog",
                side_effect=lambda stream: print("Catalog", file=stream),
            ),
            patch.object(
                banner,
                "show_service",
                side_effect=lambda stream: (
                    print("✅ Remote Desktop Commander", file=stream) or True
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
        self.enterContext(
            patch.object(banner.Client, "banner_catalog", return_value=None)
        )
        self.enterContext(patch.object(banner.Client, "__init__", return_value=None))
        self.now = datetime(2026, 12, 26, tzinfo=UTC)
        self.settings = handoff_config.Settings(
            agents={
                "codex": codex_settings.CodexSettings(
                    model="selected", model_reasoning_effort="medium"
                )
            }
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

    def test_watcher_data_round_trip(self):
        data = io.StringIO()
        with (
            patch.object(handoff_config, "load", return_value=self.settings),
            patch.object(model_catalog.runtime_context, "bind", return_value=None),
            patch.object(
                model_catalog.runtime_context,
                "coordination_path",
                return_value=Path("/fixture"),
            ),
            patch.object(model_catalog, "load_state", return_value=self.state),
            patch.object(model_catalog, "timestamp", return_value=datetime.now(UTC)),
            redirect_stdout(data),
        ):
            self.assertEqual(model_catalog.main(["banner", "--data"]), 0)
        output = io.StringIO()
        with (
            patch.object(handoff_config, "load", return_value=self.settings),
            patch.object(
                subprocess,
                "run",
                return_value=subprocess.CompletedProcess(
                    [], 0, data.getvalue().encode(), b""
                ),
            ),
        ):
            banner.show_catalog(output)
        self.assertEqual(output.getvalue(), self.render(False))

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
            agents={
                "codex": codex_settings.CodexSettings(
                    model=None, model_reasoning_effort=None
                )
            }
        )
        output = self.render(True)
        self.assertNotIn(";46m", output)
        self.assertIn("🧠 Reasoning effort: Unknown", output)
        self.assertIn("OpenAI defaults may change", output)


class ServiceBannerTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(
            patch.dict(os.environ, {runtime_context.RUNTIME_ROOT: str(root)})
        )
        (root / "conf").mkdir(mode=0o700)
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
                banner,
                "service_snapshot",
                side_effect=[("active", None), (state, active_since)],
            ),
            patch.object(
                desktop_commander, "state_directory", return_value=Path("/fixture")
            ),
            patch.object(desktop_commander, "read_text", side_effect=read),
        ):
            banner.show_service(output)
        return output.getvalue()

    def test_null_and_not_installed_rows(self):
        output = io.StringIO()
        with (
            patch.object(handoff_config, "load_bridge", return_value="null"),
            patch.object(
                banner,
                "service_snapshot",
                side_effect=[("not-found", None), ("active", None)],
            ),
            patch.object(banner, "show_failures") as failures,
        ):
            self.assertFalse(banner.show_service(output))
        failures.assert_not_called()
        self.assertEqual(
            output.getvalue(),
            "⚙️ Systemd user services\n"
            "  ⚠ Orchestration backend (Not installed)\n"
            "  ✅ Null bridge (local only)\n"
            "    few-chat2agent setup --dry-run\n",
        )

    def test_missing_ownership_keeps_both_stopped_unit_hints(self):
        output = io.StringIO()
        with (
            patch.object(banner, "service_snapshot", return_value=("inactive", None)),
            patch.object(
                desktop_commander,
                "state_directory",
                side_effect=runtime_storage.MissingOwnership,
            ),
        ):
            banner.show_service(output)
        self.assertIn("Bridge failure history: Unavailable", output.getvalue())
        for unit in (banner.BACKEND, banner.BRIDGE):
            self.assertIn(f"systemctl --user start {unit}", output.getvalue())

    def test_unsafe_failure_record_remains_an_error(self):
        with (
            patch.object(
                desktop_commander, "state_directory", return_value=Path("/fixture")
            ),
            patch.object(
                desktop_commander,
                "read_text",
                side_effect=ValueError("Unsafe private file"),
            ),
            self.assertRaisesRegex(ValueError, "Unsafe private file"),
        ):
            desktop_commander.show_failures(io.StringIO())

    def test_recovered_service_does_not_show_old_failure(self):
        output = self.render(
            "active", self.failure + timedelta(seconds=1), service_entry=self.entry
        )
        self.assertEqual(
            output,
            "⚙️ Systemd user services\n  ✅ Orchestration backend\n  ✅ Remote Desktop Commander\n",
        )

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
        self.assertIn("Remote Desktop Commander (Failed)", output)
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
                banner.service_snapshot(banner.BRIDGE),
                ("active", datetime.fromtimestamp(1798262920, UTC)),
            )

    def test_unknown_activation_timestamp_retains_service_state(self):
        response = subprocess.CompletedProcess(
            [], 0, "ActiveState=active\nActiveEnterTimestamp=unknown\n", ""
        )
        with patch.object(subprocess, "run", return_value=response):
            self.assertEqual(banner.service_snapshot(banner.BRIDGE), ("active", None))

    def test_independent_states_and_display_only_commands(self):
        for state, label, color, symbol in (
            ("active", "Active", 92, "✅"),
            ("activating", "Starting", 93, "⏳"),
            ("deactivating", "Stopping", 93, "⏳"),
            ("inactive", "Stopped", 91, "❌"),
            ("failed", "Failed", 91, "❌"),
            ("unexpected", "Unknown", 93, "⚠"),
        ):
            with self.subTest(state=state):
                output = io.StringIO()
                response = subprocess.CompletedProcess([], 0, f"ActiveState={state}\n")
                with (
                    patch.dict(
                        os.environ,
                        {
                            "TERM": "xterm",
                            runtime_context.RUNTIME_ROOT: os.environ[
                                runtime_context.RUNTIME_ROOT
                            ],
                        },
                        clear=True,
                    ),
                    patch.object(output, "isatty", return_value=True),
                    patch.object(banner, "show_failures", return_value=False),
                    patch.object(subprocess, "run", return_value=response) as run,
                ):
                    banner.show_service(output)
                units = ("few-chat2agent.service", "desktop-commander.service")
                self.assertEqual(len(run.call_args_list), 2)
                lines = output.getvalue().splitlines()
                self.assertEqual(lines.pop(0), "⚙️ Systemd user services")
                for query, unit in zip(run.call_args_list, units, strict=True):
                    self.assertEqual(
                        query.args[0][:4],
                        ["systemctl", "--user", "show", "--timestamp=unix"],
                    )
                    self.assertEqual(query.args[0][4], unit)
                    self.assertEqual(query.kwargs["timeout"], 1)
                    name = (
                        "Orchestration backend"
                        if unit == banner.BACKEND
                        else "Remote Desktop Commander"
                    )
                    suffix = (
                        "" if state == "active" else f"(\033[{color}m{label}\033[0m)"
                    )
                    self.assertEqual(
                        lines.pop(0),
                        f"  \033[{color}m{symbol}\033[0m {name} {suffix}".rstrip(),
                    )
                    if state in ("activating", "deactivating"):
                        self.assertEqual(
                            lines.pop(0), f"    journalctl --user -u {unit} -f"
                        )
                        self.assertEqual(
                            lines.pop(0), "    Press Ctrl+C to stop following logs."
                        )
                    elif state == "inactive":
                        self.assertEqual(
                            lines.pop(0), f"    systemctl --user start {unit}"
                        )
                    elif state != "active":
                        self.assertEqual(
                            lines.pop(0), f"    systemctl --user status {unit}"
                        )
                        self.assertEqual(
                            lines.pop(0),
                            f"    journalctl --user -u {unit} -n 100 --no-pager",
                        )
                self.assertEqual(lines, [])

    def test_unavailable_manager_does_not_hide_other_unit(self):
        for error in (
            OSError(),
            subprocess.TimeoutExpired("systemctl", 1),
            subprocess.CompletedProcess([], 1, ""),
        ):
            output = io.StringIO()
            with (
                patch.object(banner, "show_failures", return_value=False),
                patch.object(
                    subprocess,
                    "run",
                    side_effect=[error, subprocess.CompletedProcess([], 0, "")],
                ),
            ):
                banner.show_service(output)
            self.assertIn("Orchestration backend (Unavailable)", output.getvalue())
            self.assertIn("Remote Desktop Commander (Unknown)", output.getvalue())
            self.assertNotIn("\033", output.getvalue())

    def test_transition_preserves_failure_without_extra_commands(self):
        output = self.render("activating", None, service_entry=self.entry)
        self.assertIn("Last service failure:", output)
        self.assertNotIn("systemctl", output)
        self.assertNotIn("--no-pager", output)
