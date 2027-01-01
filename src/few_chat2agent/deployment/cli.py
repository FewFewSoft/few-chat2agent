"""Lifecycle, prerequisite and verified maintenance commands."""

import argparse
import shlex
import subprocess
import sys

from few_chat2agent.client.cli.help_text import help_rows
from few_chat2agent.shared import bundle


def manual(command, args, description):
    if args == ["quiescence"]:
        from few_chat2agent.deployment.uninstall import maintenance_quiescence

        bundle.public_command()
        maintenance_quiescence()
        return 0
    from few_chat2agent.client.cli import task_registry_cli

    return task_registry_cli.main(args, manual=True)


def main(command, args, description):
    parser = argparse.ArgumentParser(
        prog=shlex.join(bundle.public_command(command)),
        description=description + ".",
        allow_abbrev=False,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    if command == "requirements":
        return requirements(parser, args)
    from few_chat2agent.deployment import setup as setup_bootstrap
    from few_chat2agent.deployment import uninstall

    options_group = (
        parser.add_mutually_exclusive_group() if command == "uninstall" else parser
    )
    options_group.add_argument(
        "--null-only",
        action="store_true",
        required=command in ("start", "stop"),
        help="Authorize noninteractive lifecycle only for verified null providers",
    )
    if command in ("start", "stop"):
        parser.parse_args(args)
        try:
            if command == "start":
                return setup_bootstrap.main(
                    "--install-service", null_only=True, start_only=True
                )
            return uninstall.main(null_only=True, stop_only=True)
        except setup_bootstrap.SetupError as error:
            print(error, file=sys.stderr)
            return error.code
    if command == "uninstall":
        parser.epilog = "Use a human terminal for ordinary uninstall. Do not invoke through the bridge."
        options_group.add_argument(
            "--purge",
            action="store_true",
            help="Also permanently delete all application data",
        )
        options = parser.parse_args(args)
        try:
            return uninstall.main(purge=options.purge, null_only=options.null_only)
        except setup_bootstrap.SetupError as error:
            print(error, file=sys.stderr)
            return error.code
    modes = {
        "dry-run": "Show the full setup plan without changes",
        "install-hook": "Install only the shell banner",
        "install-service": "Install and activate both user services only",
    }
    group = parser.add_mutually_exclusive_group()
    for mode, description in modes.items():
        group.add_argument(
            "--" + mode,
            dest="mode",
            action="store_const",
            const="--" + mode,
            help=description,
        )
    parser.epilog = (
        "Without options, install or upgrade the hook and activate both user services."
    )
    options = parser.parse_args(args)
    try:
        return setup_bootstrap.main(
            options.mode or "--install-all", null_only=options.null_only
        )
    except setup_bootstrap.SetupError as error:
        print(error, file=sys.stderr)
        return error.code


def requirements(parser, args):
    from few_chat2agent.deployment import requirements as check_requirements

    parser.add_argument(
        "profile",
        choices=("hook", "service", "tools", "all"),
        nargs="?",
        default="all",
        help="Select the requirements profile",
    )
    parser.epilog = help_rows(
        "Profiles",
        (
            ("hook", "Check shell reminder requirements"),
            ("service", "Check user service requirements"),
            ("tools", "Check coding agent requirements"),
            ("all", "Check all requirements (default)"),
        ),
    )
    profile = parser.parse_args(args).profile
    codex = True
    desktop = True
    if profile != "hook":
        from few_chat2agent.shared.config import bridges
        from few_chat2agent.shared.config.backends import CODEX
        from few_chat2agent.worker.engines import handoff_config

        settings = handoff_config.load()
        codex = settings.backend == CODEX
        desktop = settings.bridge == bridges.DESKTOP
    toolchain_ok = True
    try:
        if profile in ("service", "all") and desktop:
            from few_chat2agent.bridges.desktop_commander.env import (
                load_toolchain as load_desktop_toolchain,
            )

            load_desktop_toolchain()
        elif profile in ("tools", "all") and codex:
            from few_chat2agent.worker.engines.codex.env import (
                load_toolchain as load_codex_toolchain,
            )

            load_codex_toolchain()
    except subprocess.CalledProcessError:
        toolchain_ok = False
    return check_requirements.main(
        profile, toolchain_ok=toolchain_ok, codex=codex, desktop=desktop
    )
