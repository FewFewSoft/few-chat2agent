"""Identity of a live Linux process, with a private test dependency."""

import uuid
from pathlib import Path

from few_chat2agent.shared import runtime as runtime_context


def identity(pid):
    if (runtime := runtime_context.bind()) is not None:
        return runtime.identity(pid)
    try:
        data = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
        if data[0] == "Z":
            return None
        return [Path("/proc/sys/kernel/random/boot_id").read_text().strip(), data[19]]
    except (OSError, IndexError):
        return None


def boot_id():
    raw = Path("/proc/sys/kernel/random/boot_id").read_bytes()
    if not valid_boot_id(raw):
        raise ValueError("Invalid Linux boot ID")
    return raw


def valid_boot_id(raw):
    try:
        return raw == (str(uuid.UUID(raw.decode("ascii").strip())) + "\n").encode(
            "ascii"
        )
    except ValueError:
        return False


def worker_identity(pid):
    boot = boot_id().decode("ascii").strip()
    # comm can contain spaces, parentheses and non-UTF-8 bytes.
    prefix, _, suffix = Path(f"/proc/{pid}/stat").read_bytes().rpartition(b")")
    columns = suffix.split()
    if (
        not prefix.startswith(f"{pid} (".encode("ascii"))
        or len(columns) < 20
        or columns[0] not in (b"R", b"S", b"D", b"T", b"t", b"W", b"I", b"P", b"K")
        or not columns[19].isdigit()
    ):
        raise ValueError("Unverifiable Linux worker identity")
    return dict(pid=pid, start_ticks=int(columns[19]), boot_id=boot)
