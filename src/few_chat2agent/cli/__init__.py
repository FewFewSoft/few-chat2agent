"""Public CLI dispatch within the prepared Python environment."""

import shlex
import shutil
import subprocess
import sys
from importlib import metadata
from pathlib import Path

from few_chat2agent.cli.help_text import help_rows
from few_chat2agent.integrations.codex.env import load_toolchain as load_codex_toolchain
from few_chat2agent.integrations.desktop_commander.env import (
    load_toolchain as load_desktop_toolchain,
)
from few_chat2agent.system import runtime_context
from few_chat2agent.system.bundle import public_command

COMMAND_GROUPS = {
    "User commands": {
        "setup": "Install worker integration components",
        "monitor": "Open the interactive worker monitor",
        "cancel-quota-wait": "Cancel pending quota retries",
        "uninstall": "Remove worker integration components",
    },
    "Orchestrator commands": {
        "run": "Run a coding agent task",
        "batch": "Schedule and manage coordinated tasks",
        "tasks": "Inspect and abort tasks",
        "manual": "Track manual tasks",
    },
    "Internal commands": {
        "notify": "Report agent task lifecycle events",
        "banner": "Display the worker preparation banner",
        "requirements": "Check worker prerequisites",
        "models": "Inspect and refresh the model catalog",
        "bridge": "Manage the Desktop Commander bridge",
    },
}
COMMANDS = {
    command: description
    for group in COMMAND_GROUPS.values()
    for command, description in group.items()
}


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if args == ["--version"]:
        try:
            version = metadata.version("few-chat2agent")
        except metadata.PackageNotFoundError:
            print(
                "few-chat2agent: Installed distribution metadata not found. "
                "Run uv tool install --editable . from the intended checkout.",
                file=sys.stderr,
            )
            return 2
        print(f"few-chat2agent {version}")
        return 0
    if not args:
        args = ["--help"]
    if args[0] not in COMMANDS:
        help_requested = args in (["-h"], ["--help"])
        executable = shlex.quote(str(Path(sys.prefix) / "bin/few-chat2agent"))
        print(
            "Usage: " + executable + " {" + ",".join(COMMANDS) + "} [ARGS ...]\n"
            "       " + executable + " --version",
            file=sys.stdout if help_requested else sys.stderr,
        )
        if help_requested:
            print("\nCoordinate coding agents and worker integration.\n")
            sections = []
            width = max(map(len, COMMANDS))
            for heading, group in COMMAND_GROUPS.items():
                entries = tuple(group.items())
                if heading == "User commands":
                    entries += (
                        ("-h, --help", "Show this help message and exit"),
                        ("--version", "Show the application version"),
                    )
                sections.append(help_rows(heading, entries, width=width))
            print("\n\n".join(sections))
        return 0 if help_requested else 2
    command, *args = args
    try:
        if runtime_context.bind() is not None:
            raise ValueError("Public CLI execution is disabled in the private runtime")
        public_command()
        if command in (
            "setup",
            "uninstall",
            "requirements",
            "banner",
            "bridge",
        ):
            return bootstrap_command(command, args)
        help_requested = args in (["-h"], ["--help"]) or (
            command == "batch"
            and args[:1] in (["run"], ["status"], ["resume"])
            and args[1:] in (["-h"], ["--help"])
        )
        if command in ("run", "batch") and not help_requested:
            load_codex_toolchain()
        if command == "run":
            from few_chat2agent.cli import run

            return run.main(args)
        if command == "batch":
            from few_chat2agent.cli import batch

            return batch.main(args)
        if command == "tasks":
            from few_chat2agent.cli import tasks

            return tasks.main(args)
        if command == "monitor":
            from few_chat2agent.cli import monitor

            return monitor.main(args)
        if command == "models":
            from few_chat2agent.integrations.codex import model_catalog

            if args not in (["status"], ["refresh"], ["-h"], ["--help"]):
                print(
                    "Usage: "
                    + shlex.join(public_command("models"))
                    + " {status,refresh}",
                    file=sys.stderr,
                )
                return 2
            if args in (["-h"], ["--help"]):
                print(
                    "Usage: "
                    + shlex.join(public_command("models"))
                    + " {status,refresh}\n\n"
                    + COMMANDS["models"]
                    + ".\n\n"
                    + help_rows(
                        "Commands",
                        (
                            ("status", "Display the local model catalog"),
                            (
                                "refresh",
                                "Refresh the catalog from the native local cache",
                            ),
                        ),
                    )
                    + "\n\n"
                    + help_rows(
                        "Options",
                        (("-h, --help", "Show this help message and exit"),),
                    )
                )
                return 0
            return model_catalog.main(args)
        from few_chat2agent.cli import task_registry_cli

        return task_registry_cli.main(
            args, manual=command == "manual", cancel=command == "cancel-quota-wait"
        )
    except KeyboardInterrupt:
        return 130
    except (
        OSError,
        ValueError,
        RuntimeError,
        TypeError,
        KeyError,
        subprocess.SubprocessError,
    ) as error:
        print(f"few-chat2agent: {error}", file=sys.stderr)
        return 2


def bootstrap_command(command, args):
    import argparse

    parser = argparse.ArgumentParser(
        prog=shlex.join(public_command(command)),
        description=COMMANDS[command] + ".",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    if command == "uninstall":
        from few_chat2agent.system import setup_bootstrap, uninstall

        parser.epilog = "Run from a human terminal. Do not invoke through the bridge."
        parser.add_argument(
            "--purge",
            action="store_true",
            help="Also permanently delete all application data",
        )
        options = parser.parse_args(args)
        try:
            return uninstall.main(purge=options.purge)
        except setup_bootstrap.SetupError as error:
            print(error, file=sys.stderr)
            return error.code
    if command == "requirements":
        from few_chat2agent.system import check_requirements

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
                ("service", "Check bridge service requirements"),
                ("tools", "Check coding agent requirements"),
                ("all", "Check all requirements (default)"),
            ),
        )
        profile = parser.parse_args(args).profile
        if profile in ("service", "tools", "all"):
            try:
                if profile == "tools":
                    load_codex_toolchain()
                else:
                    load_desktop_toolchain()
            except subprocess.CalledProcessError:
                # Report the unmet prerequisites without hiding the other rows.
                return check_requirements.main(profile, toolchain_ok=False)
        return check_requirements.main(profile)
    if command == "banner":
        from few_chat2agent.system import banner

        parser.add_argument(
            "--hook",
            action="store_true",
            help="Display only in eligible interactive shells",
        )
        return banner.main(hook=parser.parse_args(args).hook)
    modes = {
        "setup": {
            "preview": "Preview the service configuration",
            "install-hook": "Install only the shell banner",
            "install-service": "Install only the user service",
        },
        "bridge": {
            "update": "Update the local bridge installation",
            "service": "Run the bridge as a user service",
            "readiness": "Check service readiness",
            "service-result": "Record the service result",
            "foreground": "Run the bridge in the foreground",
            "inside-tmux": "Run inside a managed tmux session",
        },
    }
    group = parser.add_mutually_exclusive_group()
    for mode, description in modes[command].items():
        group.add_argument(
            "--" + mode,
            dest="mode",
            action="store_const",
            const="--" + mode,
            help=description,
        )
    parser.epilog = (
        "Without options, install both components."
        if command == "setup"
        else "Without options, run the bridge in a detached tmux session."
    )
    mode = parser.parse_args(args).mode
    if command == "setup":
        from few_chat2agent.system import setup_bootstrap

        try:
            return setup_bootstrap.main(mode or "--install-all")
        except setup_bootstrap.SetupError as error:
            print(error, file=sys.stderr)
            return error.code
    from few_chat2agent.integrations.desktop_commander import bridge

    bash = shutil.which("bash")
    if bash is None:
        raise ValueError("Bash is required by the bridge and was not found on PATH")
    return bridge.main(str(Path(bash).resolve()), [mode] if mode else [])
