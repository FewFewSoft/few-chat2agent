"""Reject old private worker invocations before touching any files."""

import sys

if __name__ == "__main__":
    print(
        "Private batch worker retired. Submit work through the control plane.",
        file=sys.stderr,
    )
    sys.exit(2)
