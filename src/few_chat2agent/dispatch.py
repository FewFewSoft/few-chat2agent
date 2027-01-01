"""Public CLI dispatch within the prepared Python environment."""

import os
import shlex
import subprocess
import sys
from importlib import metadata
from pathlib import Path

from few_chat2agent.client.cli import entrypoints as client
from few_chat2agent.client.cli.help_text import help_rows
from few_chat2agent.shared import bundle
from few_chat2agent.shared import runtime as runtime_context


def deployment(command, args, description):
    from few_chat2agent.deployment import cli

    return cli.main(command, args, description)


def manual(command, args, description):
    from few_chat2agent.deployment import cli

    return cli.manual(command, args, description)


def serve(command, args, description):
    from few_chat2agent.server import cli

    return cli.main(command, args, description)


def bridge(command, args, description):
    from few_chat2agent.bridges import cli

    return cli.main(command, args, description)


REGISTRY = {
    "User commands": {
        "setup": ("Install worker integration components or upgrade them", deployment),
        "start": ("Start the installed null-only services", deployment),
        "stop": ("Stop the installed null-only services", deployment),
        "serve": ("Run the local control plane in the foreground", serve),
        "monitor": ("Open the interactive worker monitor", client.monitor),
        "cancel-quota-wait": ("Cancel pending quota retries", client.cancel_quota_wait),
        "uninstall": ("Remove worker integration components", deployment),
    },
    "Orchestrator commands": {
        "run": ("Run a coding agent task", client.run),
        "batch": ("Schedule and manage coordinated tasks", client.batch),
        "tasks": ("Inspect and abort tasks", client.tasks),
        "manual": ("Track manual tasks", manual),
    },
    "Internal commands": {
        "notify": ("Report agent task lifecycle events", client.notify),
        "agent": ("Inspect and validate agent results", client.agent),
        "banner": ("Display the worker preparation banner", client.banner),
        "requirements": ("Check worker prerequisites", deployment),
        "models": ("Inspect and refresh the model catalog", client.models),
        "bridge": ("Manage the configured bridge", bridge),
    },
}
COMMAND_GROUPS = {
    heading: {command: description for command, (description, _) in group.items()}
    for heading, group in REGISTRY.items()
}
HANDLERS = {
    command: handler
    for group in REGISTRY.values()
    for command, (_, handler) in group.items()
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
        bundle.public_command()
        if runtime_context.RUNTIME_ROOT in os.environ:
            runtime_context.instance_layout()
        return HANDLERS[command](command, args, COMMANDS[command])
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
        return getattr(error, "code", 2)
