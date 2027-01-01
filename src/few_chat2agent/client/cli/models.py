"""Inspect or refresh the service-owned model catalog."""

import shlex
import sys

from few_chat2agent.client.cli.help_text import help_rows
from few_chat2agent.client.transport import Client
from few_chat2agent.shared.bundle import public_command
from few_chat2agent.shared.contracts.wire import WireDocument


def main(args, description):
    if args not in (["status"], ["refresh"], ["-h"], ["--help"]):
        print(
            "Usage: " + shlex.join(public_command("models")) + " {status,refresh}",
            file=sys.stderr,
        )
        return 2
    if args in (["-h"], ["--help"]):
        print(
            "Usage: "
            + shlex.join(public_command("models"))
            + " {status,refresh}\n\n"
            + description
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
    client = Client()
    result = (
        client.read("/v1/models/status")
        if args[0] == "status"
        else client.action("/v1/models/refresh", WireDocument())
    )
    print(result.model_dump()["output"], end="")
    return 0
