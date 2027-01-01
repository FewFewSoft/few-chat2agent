"""Best-effort, bounded diagnostic presentation."""

import sys

from few_chat2agent.shared.config.backends import DEFAULT


def capture_error(reason, *, backend_name=DEFAULT.capitalize()):
    try:
        print(
            f"{backend_name} output capture failed: {reason}",
            file=sys.stderr,
            flush=True,
        )
    except OSError:
        pass


def quota_refusal(reason, *, backend_name=DEFAULT.capitalize()):
    try:
        print(
            f"{backend_name} quota recovery refused: {reason}",
            file=sys.stderr,
            flush=True,
        )
    except OSError:
        pass
