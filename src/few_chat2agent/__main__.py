"""Direct users to the installed application entry point."""

import sys

if __name__ == "__main__":
    print(
        "Use few-chat2agent. Install it with uv tool install --editable . from the checkout.",
        file=sys.stderr,
    )
    sys.exit(2)
