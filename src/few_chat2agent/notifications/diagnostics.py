"""Best-effort, bounded diagnostic presentation."""

import sys


def capture_error(reason):
    try:
        print(f"Codex output capture failed: {reason}", file=sys.stderr, flush=True)
    except OSError:
        pass


def quota_refusal(reason):
    try:
        print(f"Codex quota recovery refused: {reason}", file=sys.stderr, flush=True)
    except OSError:
        pass
