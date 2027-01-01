"""Check CLI defaults without a real tool, configuration, or service manager."""

import io
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import call, patch

from few_chat2agent import dispatch as cli
from few_chat2agent.bridges.desktop_commander import env as desktop_env
from few_chat2agent.deployment import requirements as check_requirements
from few_chat2agent.deployment import setup as setup_bootstrap
from few_chat2agent.worker.engines import handoff_config
from few_chat2agent.worker.engines.codex import env as codex_env


class BootstrapDefaultsTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(
            patch("few_chat2agent.deployment.linger.linger_status", return_value=None)
        )

    def test_restart_requires_explicit_human_confirmation(self):
        with (
            patch.object(setup_bootstrap, "human_terminal") as terminal,
            patch.dict(setup_bootstrap.os.environ, {"HOME": "/fixture/home"}),
            patch.object(
                setup_bootstrap.pwd,
                "getpwuid",
                return_value=SimpleNamespace(pw_dir="/fixture/home"),
            ),
        ):
            for answer in ("", "yes", "RESTART"):
                with patch("builtins.input", return_value=answer) as prompt:
                    self.assertEqual(
                        setup_bootstrap.confirm_restart([setup_bootstrap.BACKEND]),
                        answer == "RESTART",
                    )
                    self.assertIn(setup_bootstrap.BACKEND, prompt.call_args.args[0])
            self.assertEqual(terminal.call_count, 3)
            for error in (EOFError, KeyboardInterrupt):
                with patch("builtins.input", side_effect=error):
                    self.assertFalse(
                        setup_bootstrap.confirm_restart([setup_bootstrap.BRIDGE])
                    )

    def test_interactive_banner_follows_summary(self):
        from few_chat2agent.client import banner as banner_module

        stream = io.StringIO()
        with (
            redirect_stdout(stream),
            redirect_stderr(stream),
            patch.object(stream, "isatty", return_value=True),
            patch.object(setup_bootstrap.sys.stdin, "isatty", return_value=True),
            patch.object(
                banner_module,
                "show_reminder",
                side_effect=lambda **kwargs: print("BANNER"),
            ),
        ):
            setup_bootstrap.setup_next_steps("--install-all")
        output = stream.getvalue()
        self.assertLess(output.index("Setup complete."), output.index("BANNER"))
        self.assertNotIn("systemctl", output)

    def test_setup_errors_color_only_terminal_stderr(self):
        for tty in (False, True):
            with (
                self.subTest(tty=tty),
                redirect_stderr(io.StringIO()) as stderr,
                patch.object(stderr, "isatty", return_value=tty),
            ):
                setup_bootstrap.setup_error("Failure")
            self.assertIn("Failure", stderr.getvalue())
            self.assertEqual("\033[91m" in stderr.getvalue(), tty)

    def test_null_bridge_keeps_codex_requirements(self):
        with (
            patch.object(cli.bundle, "public_command", return_value=["fixture"]),
            patch.object(cli.runtime_context, "bind", return_value=None),
            patch.object(
                handoff_config,
                "load",
                return_value=handoff_config.Settings(bridge="null"),
            ),
            patch.object(codex_env, "load_toolchain") as codex,
            patch.object(desktop_env, "load_toolchain") as desktop,
            patch.object(
                check_requirements.shutil, "which", return_value="fixture"
            ) as which,
            patch.object(check_requirements, "manager_reachable", return_value=True),
            patch(
                "few_chat2agent.shared.bundle.tool_directory",
                return_value="fixture",
            ),
            redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(cli.main(["requirements", "all"]), 0)
            codex.assert_called_once()
            desktop.assert_not_called()
            self.assertIn(call("codex"), which.call_args_list)
            self.assertNotIn(call("node"), which.call_args_list)
            self.assertNotIn(call("npm"), which.call_args_list)

    def test_null_requirements_keep_bridge_independent(self):
        with (
            patch.object(cli.bundle, "public_command", return_value=["fixture"]),
            patch.object(cli.runtime_context, "bind", return_value=None),
            patch.object(
                handoff_config,
                "load",
                return_value=handoff_config.Settings(backend="null"),
            ),
            patch.object(codex_env, "load_toolchain") as codex,
            patch.object(desktop_env, "load_toolchain") as bridge,
            patch.object(
                check_requirements.shutil,
                "which",
                side_effect=lambda name: None if name == "codex" else "fixture",
            ) as which,
            patch.object(check_requirements, "manager_reachable", return_value=True),
            patch(
                "few_chat2agent.shared.bundle.tool_directory",
                return_value="fixture",
            ),
            redirect_stdout(io.StringIO()) as out,
        ):
            self.assertEqual(cli.main(["requirements", "tools"]), 0)
            bridge.assert_not_called()
            self.assertEqual(cli.main(["requirements", "all"]), 0)
            bridge.assert_called_once()
            codex.assert_not_called()
            self.assertNotIn(call("codex"), which.call_args_list)
            self.assertIn("npm", out.getvalue())
            self.assertIn("git", out.getvalue())

    def test_requirements_retains_python_version_check(self):
        with (
            patch.object(check_requirements.sys, "version_info", (3, 10)),
            patch.object(check_requirements.shutil, "which", return_value="fixture"),
            patch.object(check_requirements.os, "access", return_value=True),
            patch.object(check_requirements, "Path") as path,
            redirect_stdout(io.StringIO()) as stdout,
        ):
            path.return_value.is_file.return_value = True
            self.assertEqual(check_requirements.main("hook"), 1)
        self.assertIn("Python 3.11 or newer is required", stdout.getvalue())
        self.assertIn("Summary:", stdout.getvalue())

    def test_service_preflight_checks_only_necessary_commands(self):
        from few_chat2agent.shared import bundle

        with (
            patch.object(
                check_requirements.shutil, "which", return_value="fixture"
            ) as which,
            patch.object(bundle, "tool_directory", return_value="fixture"),
            patch.object(
                check_requirements, "manager_reachable", return_value=True
            ) as manager,
            redirect_stdout(io.StringIO()) as stdout,
        ):
            self.assertEqual(check_requirements.main("service"), 0)
        self.assertEqual(
            [call.args[0] for call in which.call_args_list],
            ["bash", "uv", "node", "npm"],
        )
        manager.assert_called_once_with()
        self.assertNotIn("Summary:", stdout.getvalue())
        self.assertNotIn("dirname", stdout.getvalue())
        self.assertNotIn("/usr/bin/bash", stdout.getvalue())
        self.assertIn("systemctl --user (persistent only)", stdout.getvalue())

    def test_bridge_resolves_bash_and_reports_missing_command(self):
        from few_chat2agent.bridges.desktop_commander import bridge

        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        (root / "conf").mkdir(mode=0o700)
        self.enterContext(
            patch.dict(os.environ, {cli.runtime_context.RUNTIME_ROOT: str(root)})
        )

        with (
            patch.object(cli.bundle, "public_command", return_value=["fixture"]),
            patch.object(cli.runtime_context, "bind", return_value=None),
            patch.object(shutil, "which", return_value="/fixture/bin/bash"),
            patch.object(bridge, "main", return_value=0) as launch,
        ):
            self.assertEqual(cli.main(["bridge", "--foreground"]), 0)
            launch.assert_called_once_with("/fixture/bin/bash", ["--foreground"])
        with (
            patch.object(cli.bundle, "public_command", return_value=["fixture"]),
            patch.object(cli.runtime_context, "bind", return_value=None),
            patch.object(shutil, "which", return_value=None),
            patch.object(bridge, "main") as launch,
            redirect_stderr(io.StringIO()) as stderr,
        ):
            self.assertEqual(cli.main(["bridge", "--foreground"]), 2)
            launch.assert_not_called()
        self.assertIn("Bash is required", stderr.getvalue())

    def test_setup_requires_home_before_configuration_or_mutation(self):
        with (
            patch.dict(setup_bootstrap.os.environ, {}, clear=True),
            patch.object(handoff_config, "load") as load,
            patch.object(setup_bootstrap.subprocess, "run") as run,
            patch.object(
                setup_bootstrap.runtime_context, "commission_setup"
            ) as commission,
            patch.object(setup_bootstrap, "install_hook") as hook,
            patch.object(setup_bootstrap, "install_service") as service,
        ):
            with self.assertRaisesRegex(setup_bootstrap.SetupError, "HOME"):
                setup_bootstrap.main("--install-all")
            load.assert_not_called()
            run.assert_not_called()
            commission.assert_not_called()
            hook.assert_not_called()
            service.assert_not_called()

    def test_setup_dry_run_renders_when_requirements_fail(self):
        with (
            patch.dict(
                setup_bootstrap.os.environ, {"HOME": "/fixture/home"}, clear=True
            ),
            patch.object(
                handoff_config, "load", return_value=handoff_config.Settings()
            ),
            patch.object(
                setup_bootstrap,
                "public_command",
                side_effect=lambda *args: ["fixture", *args],
            ),
            patch.object(
                setup_bootstrap.subprocess,
                "run",
                return_value=SimpleNamespace(returncode=1),
            ) as run,
            patch.object(
                setup_bootstrap.runtime_context, "commission_setup"
            ) as commission,
            patch.object(setup_bootstrap, "install_hook") as hook,
            patch.object(setup_bootstrap, "install_service") as service,
            redirect_stdout(io.StringIO()) as stdout,
        ):
            self.assertEqual(setup_bootstrap.main("--dry-run"), 1)
            run.assert_has_calls(
                [
                    call(["fixture", "requirements", profile])
                    for profile in ("hook", "service")
                ]
            )
            commission.assert_not_called()
            hook.assert_not_called()
            service.assert_called_once_with(
                setup_bootstrap.Path("/fixture/home/.config/systemd/user"),
                setup_bootstrap.Path("/fixture/home"),
                dry_run=True,
                hook=False,
                settings=handoff_config.Settings(),
            )
        self.assertIn("[Service]", stdout.getvalue())
        self.assertNotIn("Setup complete.", stdout.getvalue())
        self.assertNotIn("ACTION REQUIRED", stdout.getvalue())

    def test_requirements_default_and_help(self):
        with (
            patch.object(
                cli.bundle, "public_command", return_value=["fixture"]
            ) as identity,
            patch.object(cli.runtime_context, "bind", return_value=None),
            patch.object(desktop_env, "load_toolchain") as toolchain,
            patch.object(
                handoff_config, "load", return_value=handoff_config.Settings()
            ),
            patch.object(check_requirements, "main", return_value=1) as requirements,
            redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(cli.main(["requirements"]), 1)
            self.assertEqual(cli.main(["requirements", "all"]), 1)
            self.assertEqual(requirements.call_count, 2)
            requirements.assert_called_with(
                "all", toolchain_ok=True, codex=True, desktop=True
            )
            toolchain.assert_called()
            identity.reset_mock()
            requirements.reset_mock()
            toolchain.reset_mock()
            self.assertEqual(cli.main(["--help"]), 0)
            identity.assert_not_called()
            requirements.assert_not_called()
            toolchain.assert_not_called()

    def test_setup_checks_both_profiles_before_mutation(self):
        events = []
        for checks in ((1, 0), (0, 1), (0, 0)):
            events.clear()
            outcomes = iter(checks)

            def requirements(command):
                events.append(command[-1])
                return SimpleNamespace(returncode=next(outcomes))

            with (
                patch.dict(
                    setup_bootstrap.os.environ, {"HOME": "/fixture/home"}, clear=True
                ),
                patch.object(
                    handoff_config, "load", return_value=handoff_config.Settings()
                ),
                patch.object(
                    setup_bootstrap,
                    "public_command",
                    side_effect=lambda *args: ["fixture", *args],
                ),
                patch.object(
                    setup_bootstrap.subprocess, "run", side_effect=requirements
                ),
                patch.object(
                    setup_bootstrap.runtime_context,
                    "commission_setup",
                    side_effect=lambda *_: events.append("commission"),
                ),
                patch.object(
                    setup_bootstrap,
                    "install_hook",
                    side_effect=lambda *_: events.append("hook-write"),
                ),
                patch.object(
                    setup_bootstrap,
                    "install_service",
                    side_effect=setup_bootstrap.SetupError("fixture failure", 7),
                ) as service,
                redirect_stdout(io.StringIO()) as stdout,
                redirect_stderr(io.StringIO()) as stderr,
            ):
                if any(checks):
                    code = setup_bootstrap.main("--install-all")
                else:
                    with self.assertRaises(setup_bootstrap.SetupError) as error:
                        setup_bootstrap.main("--install-all")
                    code = error.exception.code

                self.assertNotIn("Setup complete.", stdout.getvalue())
                self.assertNotIn("ACTION REQUIRED", stdout.getvalue())
                if any(checks):
                    self.assertEqual(code, 1)
                    self.assertEqual(events, ["hook", "service"])
                else:
                    self.assertEqual(code, 7)
                    service.assert_called_once()
                    self.assertEqual(
                        events,
                        [
                            "hook",
                            "service",
                        ],
                    )
                    self.assertIn("Partial setup", stderr.getvalue())

    def test_setup_refuses_conflicting_ownership_before_installation(self):
        with (
            patch.dict(
                setup_bootstrap.os.environ, {"HOME": "/fixture/home"}, clear=True
            ),
            patch.object(
                handoff_config, "load", return_value=handoff_config.Settings()
            ),
            patch.object(
                setup_bootstrap,
                "public_command",
                side_effect=lambda *a: ["fixture", *a],
            ),
            patch.object(
                setup_bootstrap.subprocess,
                "run",
                return_value=SimpleNamespace(returncode=0),
            ),
            patch.object(
                setup_bootstrap.runtime_context,
                "commission_setup",
                side_effect=ValueError("Conflicting ownership"),
            ),
            patch.object(setup_bootstrap, "install_hook") as hook,
            patch.object(setup_bootstrap, "install_service") as service,
            redirect_stdout(io.StringIO()),
        ):
            with self.assertRaisesRegex(
                setup_bootstrap.SetupError, "Conflicting ownership"
            ):
                setup_bootstrap.main("--install-hook")
            hook.assert_not_called()
            service.assert_not_called()

    def test_setup_modes_select_components_and_banner(self):
        from few_chat2agent.bridges.desktop_commander import shell_config
        from few_chat2agent.client import banner as banner_module

        for mode in (
            "--install-service",
            "--install-all",
            "--install-hook",
            "--dry-run",
        ):
            with (
                self.subTest(mode=mode),
                patch.dict(
                    setup_bootstrap.os.environ, {"HOME": "/fixture/home"}, clear=True
                ),
                patch.object(
                    handoff_config, "load", return_value=handoff_config.Settings()
                ),
                patch.object(
                    setup_bootstrap,
                    "public_command",
                    side_effect=lambda *a: ["fixture", *a],
                ),
                patch.object(
                    setup_bootstrap.subprocess,
                    "run",
                    return_value=SimpleNamespace(returncode=0),
                ),
                patch.object(setup_bootstrap.runtime_context, "commission_setup"),
                patch.object(setup_bootstrap, "install_hook") as hook,
                patch.object(
                    setup_bootstrap, "install_service", return_value=[]
                ) as service,
                patch.object(
                    shell_config, "configure_default_shell", return_value=True
                ) as configure,
                patch.object(setup_bootstrap.sys.stdin, "isatty", return_value=True),
                patch.object(setup_bootstrap.sys.stderr, "isatty", return_value=True),
                patch.object(banner_module, "show_reminder") as banner,
                redirect_stdout(io.StringIO()),
            ):
                self.assertEqual(setup_bootstrap.main(mode), 0)
                self.assertEqual(
                    banner.call_count, int(mode in ("--install-hook", "--install-all"))
                )
                self.assertEqual(hook.call_count, int(mode == "--install-hook"))
                if mode != "--install-hook":
                    service.assert_called_once()
                    self.assertEqual(
                        service.call_args.kwargs,
                        dict(
                            dry_run=mode == "--dry-run",
                            hook=mode == "--install-all",
                            settings=handoff_config.Settings(),
                        ),
                    )
                else:
                    configure.assert_not_called()
                    service.assert_not_called()

    def test_setup_first_commission_requires_interactive_consent(self):
        with patch.object(setup_bootstrap.sys.stdin, "isatty", return_value=False):
            self.assertFalse(setup_bootstrap.confirm_runtime_ownership())
        for answer, expected in (("NO", False), ("YES", True)):
            with (
                patch.object(setup_bootstrap.sys.stdin, "isatty", return_value=True),
                patch("builtins.input", return_value=answer),
                redirect_stderr(io.StringIO()),
            ):
                self.assertEqual(setup_bootstrap.confirm_runtime_ownership(), expected)
