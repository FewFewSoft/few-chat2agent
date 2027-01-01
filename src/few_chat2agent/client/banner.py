"""Display the worker preparation banner."""

import os
import subprocess
import sys
import tomllib
from dataclasses import replace
from datetime import UTC, datetime

from few_chat2agent.bridges.desktop_commander.desktop_commander import (
    show_failures,
)
from few_chat2agent.client.agent_ancestry import eligible
from few_chat2agent.client.transport import Client, ClientError
from few_chat2agent.deployment.linger import show_linger_warning
from few_chat2agent.deployment.systemd import BACKEND, BRIDGE, NULL_DESCRIPTION
from few_chat2agent.shared.bundle import bundle_root, public_command
from few_chat2agent.shared.config import bridges
from few_chat2agent.shared.runtime_storage import MissingOwnership
from few_chat2agent.worker.engines import handoff_config

CONVENTION = bundle_root() / "convention"
SERVICE = BRIDGE
BUSY = {"active", "activating", "reloading", "deactivating", "refreshing"}
SERVICE_STATES = {
    "active": ("Active", "92", "✅"),
    "activating": ("Starting", "93", "⏳"),
    "deactivating": ("Stopping", "93", "⏳"),
    "inactive": ("Stopped", "91", "❌"),
    "not-found": ("Not installed", "93", "⚠"),
    "failed": ("Failed", "91", "❌"),
    "unknown": ("Unknown", "93", "⚠"),
    "unavailable": ("Unavailable", "93", "⚠"),
}


def use_color(stream):
    return (
        stream.isatty()
        and "NO_COLOR" not in os.environ
        and os.environ.get("TERM") != "dumb"
    )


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


def service_snapshot(unit, *, selected=bridges.DESKTOP):
    """Read the state and last successful activation from the same systemd query."""
    try:
        result = subprocess.run(
            [
                "systemctl",
                "--user",
                "show",
                "--timestamp=unix",
                unit,
                "-p",
                "ActiveState",
                "-p",
                "ActiveEnterTimestamp",
                "-p",
                "LoadState",
                "-p",
                "Description",
            ],
            capture_output=True,
            text=True,
            timeout=1,
        )
        if result.returncode:
            return "unavailable", None
        values = dict(
            line.split("=", 1) for line in result.stdout.splitlines() if "=" in line
        )
        if values.get("LoadState") == "not-found":
            return "not-found", None
        if unit == BRIDGE and selected is None:
            return "unknown", None
        if unit == BRIDGE and values.get("Description"):
            expected = (
                NULL_DESCRIPTION
                if selected == bridges.NULL
                else "Desktop Commander Remote"
            )
            if values["Description"] != expected:
                return "unknown", None
        state = values.get("ActiveState") or "unknown"
        if state not in SERVICE_STATES:
            return "unknown", None
        if state != "active":
            return state, None
    except (OSError, UnicodeError, subprocess.TimeoutExpired):
        return "unavailable", None

    try:
        stamp = values.get("ActiveEnterTimestamp", "")
        if stamp.startswith("@") and stamp[1:].isdigit():
            return state, datetime.fromtimestamp(int(stamp[1:]), UTC)
        return state, None
    except (OSError, ValueError, OverflowError):
        return state, None


def show_service(stream):
    try:
        selected = handoff_config.load_bridge()
    except (OSError, ValueError):
        selected = None
    names = {
        bridges.DESKTOP: "Remote Desktop Commander",
        bridges.NULL: NULL_DESCRIPTION,
    }
    print("⚙️ Systemd user services", file=stream)
    missing_unit = False
    for unit, name in (
        (BACKEND, "Orchestration backend"),
        (BRIDGE, names.get(selected, "Bridge configuration unavailable")),
    ):
        state, active_since = service_snapshot(unit, selected=selected)
        label, color, symbol = SERVICE_STATES[state]
        if use_color(stream):
            symbol = f"\033[{color}m{symbol}\033[0m"
            label = f"\033[{color}m{label}\033[0m"
        suffix = "" if state == "active" else f" ({label})"
        print(f"  {symbol} {name}{suffix}", file=stream)
        failures = False
        if unit == BRIDGE and selected == bridges.DESKTOP:
            try:
                failures = show_failures(stream, active_since=active_since)
            except MissingOwnership:
                print(
                    "   Bridge failure history: Unavailable (missing runtime ownership)",
                    file=stream,
                )
        if state == "not-found":
            missing_unit = True
            continue
        if state in ("activating", "deactivating"):
            print(f"    journalctl --user -u {unit} -f", file=stream)
            print("    Press Ctrl+C to stop following logs.", file=stream)
            continue
        if state == "inactive":
            print(f"    systemctl --user start {unit}", file=stream)
        if state not in ("active", "inactive") or failures:
            print(f"    systemctl --user status {unit}", file=stream)
            print(f"    journalctl --user -u {unit} -n 100 --no-pager", file=stream)
    if missing_unit:
        print("    few-chat2agent setup --dry-run", file=stream)
    return selected == bridges.DESKTOP


def connection_catalog(backend, settings):
    helper = backend.model_catalog
    configured = helper.catalog_view(dict(current=None), settings, datetime.now(UTC))
    try:
        try:
            response = Client().banner_catalog(backend.identifier)
        except MissingOwnership:
            response = None
        if response is not None:
            return replace(
                configured,
                **response.model_dump(exclude={"type", "version", "backend"}),
            )
        offline = helper.banner()
        if offline is None:
            return configured
        return replace(
            offline,
            model=configured.model,
            effort=configured.effort,
            warning=configured.warning,
        )
    except ClientError:
        return replace(
            configured, unavailable_reason="service unavailable or invalid response"
        )
    except (OSError, ValueError):
        return replace(
            configured,
            unavailable_reason="check runtime ownership and service identity",
        )


def engine_banner(backend, *, stream=None, record=None, settings=None):
    """Use the same capability boundary for connection and execution."""
    from few_chat2agent.shared.contracts.capabilities import Capability
    from few_chat2agent.shared.notifications.catalog import display_banner, summary

    if Capability.MODEL_CATALOG not in backend.capabilities:
        label = "Model catalog: Not implemented"
    elif stream is None:
        selection = backend.model_catalog.model_summary(record)
        return (
            summary(selection)
            if selection is not None
            else "Model catalog: Unavailable"
        )
    else:
        view = connection_catalog(backend, settings)
        display_banner(view, stream, color=use_color(stream))
        return ""
    if stream is not None:
        print(label, file=stream)
    return label


def show_catalog(stream):
    from few_chat2agent.worker.engines.backends import get_backend

    try:
        settings = handoff_config.load()
        backend = get_backend(settings.backend)
    except (OSError, ValueError):
        print("Model catalog: Unavailable", file=stream)
        return
    engine_banner(backend, stream=stream, settings=settings)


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


def show_reminder(*, advise_linger=True):
    color = use_color(sys.stderr)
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
    remote = show_service(sys.stderr)
    if advise_linger:
        show_linger_warning(sys.stderr, compact=True)
    try:
        subprocess.run(public_command("manual", "status"), stdout=sys.stderr)
    except OSError:
        pass
    print(
        f"\n📊 Monitor tasks: {accent}few-chat2agent monitor{reset}",
        file=sys.stderr,
        flush=True,
    )
    if not remote:
        return
    print(
        f"\n{accent}=== COPY THIS PROMPT INTO CHATGPT ==={reset}\n\n"
        f"{initialization_prompt()}\n",
        file=sys.stderr,
        flush=True,
    )


def main(*, hook=False):
    if hook and not (
        sys.stdin.isatty() and sys.stderr.isatty() and eligible(os.getppid())
    ):
        return 0
    try:
        show_reminder()
    except OSError:
        return 0 if hook else 1
    return 0
