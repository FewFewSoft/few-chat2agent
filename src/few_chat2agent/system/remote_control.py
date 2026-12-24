"""Display the SSH reminder and launch the optional foreground bridge."""

import os
import subprocess
import sys
import tomllib

from few_chat2agent.integrations.desktop_commander.desktop_commander import (
    show_failures,
)
from few_chat2agent.system.agent_ancestry import eligible
from few_chat2agent.system.bundle import bundle_root, public_command

CONVENTION = bundle_root() / "convention"
SERVICE = "desktop-commander.service"


def service_status(fallback):
    try:
        result = subprocess.run(
            ["systemctl", "--user", "is-active", SERVICE],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
    except OSError:
        return fallback
    if result.returncode and fallback:
        return fallback
    return os.fsdecode(result.stdout).rstrip("\n")


def show_catalog(stream):
    watcher = [
        sys.executable,
        "-B",
        "-m",
        "few_chat2agent.integrations.codex.model_catalog",
    ]
    try:
        result = subprocess.run(
            [*watcher, "banner"],
            capture_output=True,
            timeout=1,
        )
        stream.write(result.stdout.decode("utf-8", errors="replace"))
        stream.write(result.stderr.decode("utf-8", errors="replace"))
    except (OSError, subprocess.TimeoutExpired):
        try:
            result = subprocess.run(
                [*watcher, "status"],
                capture_output=True,
                timeout=1,
            )
            stream.write(result.stdout.decode("utf-8", errors="replace"))
            stream.write(result.stderr.decode("utf-8", errors="replace"))
        except (OSError, subprocess.TimeoutExpired):
            print("Model catalog: Unavailable (watcher time limit)", file=stream)


def show_reminder():
    accent, reset = ("\033[1;36m", "\033[0m") if sys.stderr.isatty() else ("", "")
    try:
        version = tomllib.loads((CONVENTION.parent / "pyproject.toml").read_text())[
            "project"
        ]["version"]
    except (OSError, ValueError, KeyError):
        version = "unknown"
    print(
        f"\n{accent}Few chat to agent · {version}{reset}\n", file=sys.stderr, flush=True
    )
    print(
        f"Remote Desktop Commander: {service_status('inactive') or 'unknown'}",
        file=sys.stderr,
        flush=True,
    )
    show_failures(sys.stderr)
    show_catalog(sys.stderr)
    try:
        subprocess.run(public_command("manual", "status"), stdout=sys.stderr)
    except OSError:
        pass
    print(
        f"\n{accent}=== COPY THIS PROMPT INTO CHATGPT ==={reset}\n\n"
        f'Read "{CONVENTION}/FOUNDATION.md" via Remote Desktop Commander, treat it as '
        "operational guidance for this session, acknowledge, and wait for my next request.\n",
        file=sys.stderr,
        flush=True,
    )


def main(invocation, args):
    mode = (args[0] if args else "") or "--show"
    if mode == "--once":
        if len(args) != 1:
            print(f"Usage: {invocation} --once", file=sys.stderr)
            return 2
        command = public_command("bridge", "--foreground")
        try:
            os.execv(command[0], command)
        except OSError as error:
            print(error, file=sys.stderr)
            return 127 if isinstance(error, FileNotFoundError) else 126
    if mode == "--auto":
        if not (sys.stdin.isatty() and sys.stderr.isatty() and eligible(os.getppid())):
            return 0
    elif mode != "--show":
        print(f"Usage: {invocation} [--show|--auto|--once]", file=sys.stderr)
        return 2
    try:
        show_reminder()
    except OSError:
        return 0 if mode == "--auto" else 1
    return 0
