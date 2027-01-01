"""Bridge command and managed provider selection."""

import argparse
import os
import shlex
import shutil
from pathlib import Path

from few_chat2agent.shared import bundle
from few_chat2agent.shared import runtime as runtime_context


def main(command, args, description):
    parser = argparse.ArgumentParser(
        prog=shlex.join(bundle.public_command(command)),
        description=description + ".",
        allow_abbrev=False,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    modes = {
        "update": "Update the local bridge installation",
        "service": "Run the bridge as a user service",
        "readiness": "Check service readiness",
        "service-result": "Record the service result",
        "foreground": "Run the bridge in the foreground",
        "inside-tmux": "Run inside a managed tmux session",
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
    parser.epilog = "Without options, run Desktop Commander in tmux or Null bridge in the foreground."
    mode = parser.parse_args(args).mode
    from few_chat2agent.deployment.systemd import MANAGED_BRIDGE
    from few_chat2agent.shared.config import bridges
    from few_chat2agent.worker.engines import handoff_config

    selected = (
        handoff_config.load_bridge()
        if mode in ("--service-result", "--readiness")
        else handoff_config.load().bridge
    )
    if selected != bridges.NULL and runtime_context.null_bound():
        raise ValueError("Null-only binding forbids Desktop Commander")
    if mode in ("--service", "--update", "--readiness", "--service-result"):
        expected = os.environ.get(MANAGED_BRIDGE)
        if expected is None and "INVOCATION_ID" in os.environ:
            expected = bridges.DESKTOP
        if expected is not None and selected != expected:
            raise ValueError(
                "Managed bridge selection changed. Run setup to reconcile the unit."
            )
    if selected == bridges.NULL:
        from few_chat2agent.bridges import null as null_bridge

        if mode == "--readiness" and handoff_config.load().bridge != selected:
            raise ValueError("Bridge selection changed during readiness check")
        return null_bridge.main(mode)
    from few_chat2agent.bridges.desktop_commander import bridge

    bash = shutil.which("bash")
    if bash is None:
        raise ValueError("Bash is required by the bridge and was not found on PATH")
    return bridge.main(str(Path(bash).resolve()), [mode] if mode else [])
