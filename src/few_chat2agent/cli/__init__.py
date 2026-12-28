"""Public CLI dispatch within the prepared Python environment."""

import shlex
import shutil
import subprocess
import sys
from importlib import metadata
from pathlib import Path

from few_chat2agent.integrations.codex.env import load_toolchain as load_codex_toolchain
from few_chat2agent.integrations.desktop_commander.env import (
    load_toolchain as load_desktop_toolchain,
)
from few_chat2agent.system import runtime_context
from few_chat2agent.system.bundle import public_command

COMMANDS = (
    "run",
    "batch",
    "tasks",
    "monitor",
    "manual",
    "notify",
    "cancel-quota-wait",
    "models",
    "setup",
    "uninstall",
    "requirements",
    "banner",
    "bridge",
)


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
        args = ["requirements", "all"]
    if args[0] not in COMMANDS:
        help_requested = args in (["-h"], ["--help"])
        executable = shlex.quote(str(Path(sys.prefix) / "bin/few-chat2agent"))
        print(
            "Usage: " + executable + " {" + ",".join(COMMANDS) + "} [ARGS ...]\n"
            "       " + executable + " --version",
            file=sys.stdout if help_requested else sys.stderr,
        )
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
        if command in ("run", "batch") and args not in (["-h"], ["--help"]):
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
                    + " {status,refresh}"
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

    parser = argparse.ArgumentParser(prog=shlex.join(public_command(command)))
    if command == "uninstall":
        from few_chat2agent.system import setup_bootstrap, uninstall

        parser.description = (
            "Remove the managed Bash reminder and user service from a human terminal."
        )
        parser.add_argument(
            "--purge", action="store_true", help="also permanently empty checkout data/"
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

        parser.description = "Display the worker preparation banner."
        parser.add_argument(
            "--hook",
            action="store_true",
            help="display only in an eligible interactive shell",
        )
        return banner.main(hook=parser.parse_args(args).hook)
    modes = {
        "setup": ("preview", "install-hook", "install-service"),
        "bridge": (
            "update",
            "service",
            "readiness",
            "service-result",
            "foreground",
            "inside-tmux",
        ),
    }
    group = parser.add_mutually_exclusive_group()
    for mode in modes[command]:
        group.add_argument(
            "--" + mode, dest="mode", action="store_const", const="--" + mode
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
