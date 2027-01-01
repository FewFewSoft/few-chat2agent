"""Prepare the Desktop Commander toolchain from its packaged shell resource."""

from pathlib import Path

from few_chat2agent.shared.bundle import bundle_root, public_command, tool_directory
from few_chat2agent.shared.toolchain import load_environment


def load_toolchain():
    load_environment(Path(__file__).resolve().with_name("env.sh"))


def with_toolchain(bash, command):
    directory = tool_directory()
    executable = public_command()[0]
    # The fixed shell adapter forwards arguments verbatim.
    return [
        bash,
        "-e",
        "-o",
        "pipefail",
        "-c",
        'cwd=$PWD; source "$1" --; cd -- "$cwd"; '
        'export FEW_CHAT2AGENT_EXECUTABLE="$3" FEW_CHAT2AGENT_CHECKOUT="$4"; '
        'desktop_commander_tool_path "$2"; shift 4; exec "$@"',
        "bridge-environment",
        str(Path(__file__).resolve().with_name("env.sh")),
        str(directory),
        executable,
        str(bundle_root()),
        *command,
    ]
