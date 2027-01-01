"""Best-effort terminal delivery after state publication."""

import os
import re
import stat

from few_chat2agent.shared import runtime as runtime_context


def deliver(
    message,
    phase,
    code,
    stream,
    full_prompt=None,
    reminder=(),
    inspect_command="",
    *,
    bell=False,
    broadcast=False,
):
    if (runtime := runtime_context.bind()) is not None:
        runtime.check()
        return runtime.notify(
            message,
            phase,
            code,
            full_prompt=full_prompt,
            reminder=reminder,
            inspect_command=inspect_command,
            bell=bell,
            broadcast=broadcast,
        )
    # Broken stdout or an inaccessible terminal must not roll back a committed END.
    try:
        print(message, file=stream, flush=True)
        if inspect_command:
            print("Read-only inspection: " + inspect_command, file=stream, flush=True)
    except (OSError, UnicodeError):
        pass
    if reminder:
        try:
            print("\n".join(reminder), file=stream, flush=True)
        except (OSError, UnicodeError):
            pass
    color = (
        "36"
        if phase == "START"
        else "33"
        if phase == "WARNING"
        else "31"
        if phase == "ERROR" or code != 0
        else "32"
    )
    prefix = "\a" if bell and phase in ("END", "WARNING", "ERROR") else ""
    if not broadcast:
        if prefix:
            write_terminals(prefix.encode())
        return
    payload = f"\r\n{prefix}\x1b[1;{color}m{message}\x1b[0m\r\n".encode()
    if full_prompt is not None:
        payload += full_prompt.encode(errors="surrogateescape")
        if not payload.endswith(b"\n"):
            payload += b"\r\n"
    if reminder:
        payload += ("\r\n".join(reminder) + "\r\n").encode()
    write_terminals(payload)


def ring_completion():
    """Deliver a batch completion bell without another notice or registry entry."""
    if runtime_context.bind() is None:
        try:
            write_terminals(b"\a")
        except OSError:
            pass


def write_terminals(payload):
    try:
        entries = os.listdir("/dev/pts")
    except OSError:
        return
    for entry in entries:
        if not re.fullmatch(r"\d+", entry):
            continue
        fd = None
        try:
            path = "/dev/pts/" + entry
            info = os.stat(path, follow_symlinks=False)
            if info.st_uid != os.getuid() or not stat.S_ISCHR(info.st_mode):
                continue
            fd = os.open(
                path, os.O_WRONLY | os.O_NONBLOCK | os.O_NOCTTY | os.O_NOFOLLOW
            )
            opened = os.fstat(fd)
            if (
                opened.st_uid == os.getuid()
                and stat.S_ISCHR(opened.st_mode)
                and opened.st_rdev == info.st_rdev
            ):
                os.write(fd, payload)
        except OSError:
            pass
        finally:
            if fd is not None:
                os.close(fd)
