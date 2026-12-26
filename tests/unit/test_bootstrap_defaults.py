"""Check CLI defaults without a real tool, configuration, or service manager."""

import io
import unittest
from contextlib import redirect_stderr, redirect_stdout
from types import SimpleNamespace
from unittest.mock import patch

from few_chat2agent import cli
from few_chat2agent.config import handoff_config
from few_chat2agent.system import check_requirements, setup_bootstrap


class BootstrapDefaultsTests(unittest.TestCase):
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

    def test_service_preflight_checks_only_necessary_commands(self):
        from few_chat2agent.integrations.desktop_commander import env

        with (
            patch.object(
                check_requirements.shutil, "which", return_value="fixture"
            ) as which,
            patch.object(env, "tool_directory", return_value="fixture"),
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
        self.assertNotIn("dirname", stdout.getvalue())
        self.assertNotIn("/usr/bin/bash", stdout.getvalue())
        self.assertIn("systemctl --user (persistent only)", stdout.getvalue())

    def test_bridge_resolves_bash_and_reports_missing_command(self):
        from few_chat2agent.integrations.desktop_commander import bridge

        with (
            patch.object(cli, "public_command", return_value=["fixture"]),
            patch.object(cli.runtime_context, "bind", return_value=None),
            patch.object(cli.shutil, "which", return_value="/fixture/bin/bash"),
            patch.object(bridge, "main", return_value=0) as launch,
        ):
            self.assertEqual(cli.main(["bridge", "--foreground"]), 0)
            launch.assert_called_once_with("/fixture/bin/bash", ["--foreground"])
        with (
            patch.object(cli, "public_command", return_value=["fixture"]),
            patch.object(cli.runtime_context, "bind", return_value=None),
            patch.object(cli.shutil, "which", return_value=None),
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

    def test_setup_preview_renders_when_requirements_fail(self):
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
            self.assertEqual(setup_bootstrap.main("--preview"), 1)
            run.assert_called_once_with(["fixture", "requirements", "service"])
            commission.assert_not_called()
            hook.assert_not_called()
            service.assert_not_called()
        self.assertIn("[Service]", stdout.getvalue())

    def test_requirements_default_and_help(self):
        with (
            patch.object(cli, "public_command", return_value=["fixture"]) as identity,
            patch.object(cli.runtime_context, "bind", return_value=None),
            patch.object(cli, "load_desktop_toolchain") as toolchain,
            patch.object(check_requirements, "main", return_value=1) as requirements,
            redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(cli.main([]), 1)
            self.assertEqual(cli.main(["requirements", "all"]), 1)
            self.assertEqual(requirements.call_count, 2)
            requirements.assert_called_with("all")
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
                    side_effect=lambda *_: events.append("service-write") or 7,
                ),
                redirect_stdout(io.StringIO()),
                redirect_stderr(io.StringIO()) as stderr,
            ):
                code = setup_bootstrap.main("--install-all")
                if any(checks):
                    self.assertEqual(code, 1)
                    self.assertEqual(events, ["hook", "service"])
                else:
                    self.assertEqual(code, 7)
                    self.assertEqual(
                        events,
                        [
                            "hook",
                            "service",
                            "commission",
                            "hook-write",
                            "service-write",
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
                setup_bootstrap.main("--install-all")
            hook.assert_not_called()
            service.assert_not_called()

    def test_setup_shell_preference_only_on_service_install(self):
        from few_chat2agent.integrations.desktop_commander import shell_config

        for mode in (
            "--install-service",
            "--install-all",
            "--install-hook",
            "--preview",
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
                patch.object(setup_bootstrap, "install_hook"),
                patch.object(
                    setup_bootstrap, "install_service", return_value=0
                ) as service,
                patch.object(
                    shell_config, "configure_default_shell", return_value=True
                ) as configure,
                redirect_stdout(io.StringIO()),
            ):
                self.assertEqual(setup_bootstrap.main(mode), 0)
                if mode in ("--install-service", "--install-all"):
                    configure.assert_called_once()
                    self.assertIn(
                        b'Environment="SHELL=/bin/sh"', service.call_args.args[1]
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
