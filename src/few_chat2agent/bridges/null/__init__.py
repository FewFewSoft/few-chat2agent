"""Local foreground lifecycle only. No transport or native bridge state."""

import os
import signal
from pathlib import Path

from few_chat2agent.client import banner
from few_chat2agent.deployment.systemd import BRIDGE, render_unit, unit_preflight
from few_chat2agent.shared import endpoint, process_identity
from few_chat2agent.shared import runtime as runtime_context
from few_chat2agent.shared.bundle import public_command
from few_chat2agent.shared.config import bridges
from few_chat2agent.shared.file_operations import locked_directory
from few_chat2agent.worker.engines import handoff_config


def ready():
    home = Path(os.environ["HOME"])
    directory = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config")
    path = directory / "systemd/user" / BRIDGE
    content, _, state = unit_preflight(path, home)
    if (
        content != os.fsencode(render_unit(home, bridge=bridges.NULL))
        or state["ActiveState"] != "active"
    ):
        return False
    pid = int(state["MainPID"])
    identity = process_identity.worker_identity(pid)
    proc = Path(f"/proc/{pid}")
    command = (proc / "cmdline").read_bytes().split(b"\0")
    expected = [os.fsencode(arg) for arg in public_command("bridge", "--service")]
    return (
        proc.stat().st_uid == os.getuid()
        and command[-4:] == [*expected, b""]
        and process_identity.worker_identity(pid) == identity
        and unit_preflight(path, home)[2] == state
    )


def main(mode):
    if mode in ("--update", "--service-result"):
        print("Null bridge (local only). No native maintenance required.")
        return 0
    if mode == "--readiness":
        if not ready():
            raise ValueError("Null bridge local service readiness unconfirmed")
        print("Null bridge ready (local service only).")
        return 0
    if mode not in (None, "--foreground", "--service"):
        raise ValueError("Null bridge supports foreground operation only")
    runtime_context.coordination_path("data", write=True)
    with locked_directory(banner.CONVENTION, nonblocking=True):
        if handoff_config.load().bridge != bridges.NULL:
            raise ValueError("Bridge selection changed during launch")
        if mode != "--service":
            if banner.service_status("") in banner.BUSY:
                raise ValueError(f"Stop {BRIDGE} before starting a one-shot bridge.")
            banner.show_reminder()
        termination = {signal.SIGTERM, signal.SIGINT, signal.SIGHUP}
        previous = signal.pthread_sigmask(signal.SIG_BLOCK, termination)
        try:
            if mode == "--service":
                endpoint.notify_ready()
            print("Null bridge ready (local only, no remote access).", flush=True)
            signal.sigwait(termination)
        finally:
            signal.pthread_sigmask(signal.SIG_SETMASK, previous)
    return 0
