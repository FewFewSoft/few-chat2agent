"""Optional startup advice for systemd user services."""

import os
import pwd
import shlex
import subprocess
from typing import TextIO


def linger_status() -> tuple[str, bool] | None:
    """Return the effective account and verified setting, or unknown."""
    try:
        username = pwd.getpwuid(os.geteuid()).pw_name
        if not username or username.startswith("-") or not username.isprintable():
            return None
        result = subprocess.run(
            [
                "loginctl",
                "--no-ask-password",
                "--no-pager",
                "show-user",
                username,
                "-p",
                "Linger",
                "--value",
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=0.2,
        )
    except (KeyError, OSError, ValueError, subprocess.SubprocessError):
        return None
    if result.returncode == 0:
        value = result.stdout.strip()
        if value in (b"yes", b"no"):
            return username, value == b"yes"
    return None


def show_linger_warning(stream: TextIO, *, compact: bool = False) -> None:
    status = linger_status()
    if status is None or status[1]:
        return
    command = f"sudo loginctl enable-linger {shlex.quote(status[0])}"
    if compact:
        print(f"⚠ Boot without a user session is disabled. Run {command}", file=stream)
    else:
        print("⚠ Automatic startup at boot is disabled.", file=stream)
        print("To enable startup without an active user session, run:", file=stream)
        print(command, file=stream)
