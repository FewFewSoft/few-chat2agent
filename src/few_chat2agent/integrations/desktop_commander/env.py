"""Prepare the Desktop Commander toolchain from its packaged shell resource."""

import os
import sys
import tomllib
from pathlib import Path

from few_chat2agent.system.bundle import bundle_root, public_command
from few_chat2agent.system.toolchain import load_environment


def tool_directory():
    executable = Path(public_command()[0])
    receipt = Path(sys.prefix) / "uv-receipt.toml"
    try:
        tool = tomllib.loads(receipt.read_text())["tool"]
        entry = next(
            item for item in tool["entrypoints"] if item["name"] == executable.name
        )
        installed = Path(entry["install-path"])
        if not any(
            item["name"] == "few-chat2agent"
            and Path(item.get("editable", "")).resolve() == bundle_root()
            for item in tool["requirements"]
        ):
            raise ValueError("Tool receipt does not identify this editable checkout")
        directory = Path(os.environ.get("UV_TOOL_BIN_DIR") or installed.parent)
        if (
            not directory.is_absolute()
            or ":" in str(directory)
            or directory / executable.name != installed
            or installed.resolve(strict=True) != executable
            or not os.access(installed, os.X_OK)
        ):
            raise ValueError(
                "Tool command is missing or belongs to a different environment"
            )
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
        RuntimeError,
        StopIteration,
    ) as error:
        raise ValueError(
            f"Desktop Commander: invalid uv tool installation ({error}). "
            f"Run uv tool install --editable . explicitly in {bundle_root()}"
        ) from error
    return directory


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
