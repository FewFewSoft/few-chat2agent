"""Display the SSH reminder and launch the optional foreground bridge."""

import os
import subprocess
import sys
import tomllib
from datetime import UTC, datetime

from few_chat2agent.integrations.desktop_commander.desktop_commander import (
    show_failures,
)
from few_chat2agent.system.agent_ancestry import eligible
from few_chat2agent.system.bundle import bundle_root, public_command

CONVENTION = bundle_root() / "convention"
SERVICE = "desktop-commander.service"


def service_status(fallback):
    """Keep the original service guard used by the foreground bridge."""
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


def service_snapshot():
    """Read the state and last successful activation from the same systemd query."""
    try:
        result = subprocess.run(
            [
                "systemctl",
                "--user",
                "show",
                "--timestamp=unix",
                SERVICE,
                "-p",
                "ActiveState",
                "-p",
                "ActiveEnterTimestamp",
            ],
            capture_output=True,
            text=True,
            timeout=1,
        )
        if result.returncode:
            return "unknown", None
        values = dict(
            line.split("=", 1) for line in result.stdout.splitlines() if "=" in line
        )
        state = values.get("ActiveState") or "unknown"
        if state != "active":
            return state, None
        stamp = values.get("ActiveEnterTimestamp", "")
        if stamp.startswith("@") and stamp[1:].isdigit():
            return state, datetime.fromtimestamp(int(stamp[1:]), UTC)
        return state, None
    except (OSError, ValueError, OverflowError, subprocess.TimeoutExpired):
        return "unknown", None


def show_service(stream):
    state, active_since = service_snapshot()
    if state == "active":
        print("✅ Remote Desktop Commander", file=stream)
    else:
        print(f"❌ Remote Desktop Commander ({state})", file=stream)
    failures = show_failures(stream, active_since=active_since)
    if state != "active" or failures:
        print(f"   🔍 systemctl --user status {SERVICE}", file=stream)
        print(f"   🔍 journalctl --user -u {SERVICE} -n 100 --no-pager", file=stream)


def show_catalog(stream):
    watcher = [
        sys.executable,
        "-B",
        "-m",
        "few_chat2agent.integrations.codex.model_catalog",
    ]
    color = (
        ["--color"]
        if stream.isatty()
        and "NO_COLOR" not in os.environ
        and os.environ.get("TERM") != "dumb"
        else []
    )
    try:
        result = subprocess.run(
            [*watcher, "banner", *color],
            capture_output=True,
            timeout=1,
        )
        stream.write(result.stdout.decode("utf-8", errors="replace"))
        stream.write(result.stderr.decode("utf-8", errors="replace"))
    except (OSError, subprocess.TimeoutExpired):
        try:
            result = subprocess.run(
                [*watcher, "status", "--compact", *color],
                capture_output=True,
                timeout=1,
            )
            stream.write(result.stdout.decode("utf-8", errors="replace"))
            stream.write(result.stderr.decode("utf-8", errors="replace"))
        except (OSError, subprocess.TimeoutExpired):
            print("Model catalog: Unavailable (watcher time limit)", file=stream)


def initialization_prompt():
    """Return the common, copyable SSH and monitor initialization prompt."""
    return (
        f'Read "{CONVENTION}/FOUNDATION.md" via Remote Desktop Commander, treat it as '
        "operational guidance for this session, acknowledge, and wait for my next request."
    )


def refresh_prompt():
    """Mirror the standalone SELFCARE completion prompt."""
    return (
        f'Read "{CONVENTION}/FOUNDATION.md" via the worker access tool, '
        "refresh the currently active opt-ins, acknowledge, and wait for my next request."
    )


def show_reminder():
    color = (
        sys.stderr.isatty()
        and "NO_COLOR" not in os.environ
        and os.environ.get("TERM") != "dumb"
    )
    accent, reset = ("\033[1;36m", "\033[0m") if color else ("", "")
    try:
        version = tomllib.loads((CONVENTION.parent / "pyproject.toml").read_text())[
            "project"
        ]["version"]
    except (OSError, ValueError, KeyError):
        version = "unknown"
    print(
        f"\n{accent}Few chat to agent · {version}{reset}\n", file=sys.stderr, flush=True
    )
    show_catalog(sys.stderr)
    print(file=sys.stderr)
    show_service(sys.stderr)
    try:
        subprocess.run(public_command("manual", "status"), stdout=sys.stderr)
    except OSError:
        pass
    print(
        f"\n📊 Monitor tasks: {accent}few-chat2agent monitor{reset}\n"
        f"\n{accent}=== COPY THIS PROMPT INTO CHATGPT ==={reset}\n\n"
        f"{initialization_prompt()}\n",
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
