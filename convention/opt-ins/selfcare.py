"""Standalone worker maintenance helper. See convention/opt-ins/SELFCARE.md."""

import argparse
import fcntl
import json
import math
import os
import re
import stat
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID


def quiet(data):
    # A fresh or purged runtime has not created coordination records yet.
    # Do not interpret missing state as idle if any other evidence exists.
    if not os.path.lexists(data / "tasks") and not os.path.lexists(data / "locks"):
        entries = set(os.listdir(data))
        if entries <= {"model-catalog.json", "manifests", "SELFCARE"}:
            for name in entries:
                info = (data / name).lstat()
                expected = stat.S_ISDIR if name == "manifests" else stat.S_ISREG
                if not expected(info.st_mode) or info.st_uid != os.getuid():
                    raise ValueError(f"Unsafe initial runtime entry: {name}")
            return
    registry = json.loads((data / "tasks/tasks.json").read_text())
    tasks = registry["tasks"]
    if (
        registry["type"] != "few-chat2agent.task-registry"
        or registry["version"] != 1
        or not isinstance(tasks, dict)
    ):
        raise ValueError("Unknown task registry")
    for key, task in tasks.items():
        finished = task.get("finished")
        if (
            type(finished) not in (int, float)
            or not math.isfinite(finished)
            or finished <= 0
            or task.get("uncertain") is not False
        ):
            raise ValueError(f"Unresolved task {key}")
        if task.get("supervised"):
            proc = Path("/proc") / str(int(task["pid"])) / "stat"
            try:
                start = proc.read_text().rsplit(")", 1)[1].split()[19]
            except FileNotFoundError:
                continue
            if task["identity"] == [boot_id(), start]:
                raise ValueError(f"Live supervisor {key}")
    locks = data / "locks"
    if not locks.is_dir():
        raise ValueError("Missing reservations directory")
    files = set()
    for path in [*locks.rglob("*"), data / "tasks/lock"]:
        info = path.stat()
        dev = info.st_dev
        files.add((os.major(dev), os.minor(dev), info.st_ino))
    for line in Path("/proc/locks").read_text().splitlines():
        major, minor, inode = line.replace("-> ", "").split()[5].split(":")
        if (int(major, 16), int(minor, 16), int(inode)) in files:
            raise ValueError("Active reservation or task lock")


def boot_id():
    return str(UUID(Path("/proc/sys/kernel/random/boot_id").read_text().strip()))


def broadcast(message):
    payload = ("\n" + message + "\n").replace("\n", "\r\n").encode()
    sent = partial = failed = 0
    for directory, prefix in [(Path("/dev/pts"), ""), (Path("/dev"), "tty")]:
        try:
            paths = list(directory.iterdir())
        except OSError:
            failed += 1
            continue
        for path in paths:
            if not re.fullmatch(prefix + r"[0-9]+", path.name) or path.name == "tty0":
                continue
            try:
                before = path.lstat()
                if before.st_uid != os.getuid() or not stat.S_ISCHR(before.st_mode):
                    continue
                fd = os.open(
                    path, os.O_WRONLY | os.O_NONBLOCK | os.O_NOCTTY | os.O_NOFOLLOW
                )
                try:
                    after = os.fstat(fd)
                    if (
                        not os.path.samestat(before, after)
                        or before.st_rdev != after.st_rdev
                        or after.st_uid != os.getuid()
                        or not stat.S_ISCHR(after.st_mode)
                    ):
                        failed += 1
                    elif os.write(fd, payload) == len(payload):
                        sent += 1
                    else:
                        partial += 1
                finally:
                    os.close(fd)
            except OSError:
                failed += 1
    print(f"TTY delivered={sent} partial={partial} failed={failed}")


START = r"""[{clock}] 🚧 SELFCARE START

         \  |  /                                     __
      ---  !!!  ---                 /\_/\           /  \
         .-----.      \ \ \ \ \    ( o.o )         /    |
        /       \     ~ ~ ~ ~ ~    /   \__________/    /
       |         |    / / / / /   |                   /
       |  90 dB  |                |                  /
     __|_________|__              |   __________    /
    |_______________|             |__|          |__|

few-chat2agent is currently being reworked.

START NEW TASKS AT YOUR OWN RISK."""


# Mirror notifications/duration.py without importing the active application.
def format_duration(seconds: int) -> str:
    """Show at most the two largest nonzero units without rounding."""
    parts = []
    for size, unit in ((86400, "d"), (3600, "h"), (60, "m"), (1, "s")):
        amount, seconds = divmod(seconds, size)
        if amount:
            parts.append(f"{amount}{unit}")
            if len(parts) == 2:
                break
    return " ".join(parts) or "0s"


def timing(started):
    now = datetime.now(timezone.utc)
    elapsed = max(0, int((now - started).total_seconds()))
    return now.astimezone().strftime("%H:%M:%S"), format_duration(elapsed)


def snapshot(path):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    except FileNotFoundError:
        return None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > 512:
            raise ValueError("Invalid marker file")
        raw = os.read(fd, 513).decode("ascii")
    finally:
        os.close(fd)
    match = re.fullmatch(
        r"owner=([a-f0-9]{32})\nstarted_at=([^\n]+)\nboot_id=([a-f0-9-]+)\n", raw
    )
    if not match:
        raise ValueError("Malformed marker")
    owner, stamp, boot = match.groups()
    started = datetime.fromisoformat(stamp)
    if (
        started.utcoffset() != timezone.utc.utcoffset(None)
        or str(UUID(boot)) != boot
    ):
        raise ValueError("Invalid timestamp or boot ID")
    return info.st_dev, info.st_ino, raw, started, owner, boot


def status(root):
    """Read-only launch gate, independent of maintenance ownership."""
    data = root / "data"
    try:
        if not stat.S_ISDIR(data.lstat().st_mode):
            raise ValueError("Invalid data directory")
        current = snapshot(data / "SELFCARE")
    except (OSError, ValueError) as error:
        reason = error.strerror if isinstance(error, OSError) else "Invalid marker"
        print(f"🟠 WARNING — data/SELFCARE: {reason}.")
        return 0
    if current is not None:
        try:
            boot = boot_id()
        except (OSError, ValueError) as error:
            reason = error.strerror if isinstance(error, OSError) else "Invalid boot ID"
            print(f"🟠 WARNING — /proc/sys/kernel/random/boot_id: {reason}.")
            return 0
        if current[-1] == boot:
            started = current[-3]
            _, duration = timing(started)
            print(
                "🔴 BLOCKED — SELFCARE maintenance in progress "
                f"since {started.astimezone():%H:%M:%S} ({duration})."
            )
            return 1
    print("🟢 READY — No active maintenance.")
    return 0


def release(path, expected):
    if expected is None or snapshot(path) != expected:
        raise ValueError("Marker changed")
    path.unlink()
    if os.path.lexists(path):
        raise ValueError("Release not verified")


def transition(root, action, owner, no_edits=False):
    if not re.fullmatch("[a-f0-9]{32}", owner):
        raise ValueError("Set FEW_CHAT2AGENT_CONVERSATION to the conversation ID")
    if action not in ("begin", "check", "end", "fail") or (
        no_edits and action != "fail"
    ):
        raise ValueError("Invalid action or --no-edits")
    data = root / "data"
    fd = os.open(data, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        path = data / "SELFCARE"
        current = snapshot(path)
        boot = boot_id()
        if action == "begin":
            quiet(data)
            if current:
                if current[-1] == boot:
                    raise ValueError("Maintenance already open")
                release(path, current)
            started = datetime.now(timezone.utc)
            stamp = started.isoformat()
            raw = f"owner={owner}\nstarted_at={stamp}\nboot_id={boot}\n"
            with path.open("x", encoding="ascii") as output:
                info = os.fstat(output.fileno())
                output.write(raw)
            created = info.st_dev, info.st_ino, raw, started, owner, boot
            try:
                quiet(data)
                if snapshot(path) != created:
                    raise ValueError("Marker replaced")
            except Exception:
                release(path, created)
                raise
            clock = started.astimezone().strftime("%H:%M:%S")
            broadcast(f"\033[1;33m{START.format(clock=clock)}\033[0m")
            return
        if not current or current[-2:] != (owner, boot):
            raise ValueError("No matching current-boot marker")
        if action == "fail":
            if no_edits:
                release(path, current)
            state = "released" if no_edits else "retained"
            clock, duration = timing(current[-3])
            print(f"Marker {state}")
            broadcast(
                f"\033[1;31m[{clock}] ❌ SELFCARE ERROR | duration: {duration}\nMarker {state}.\033[0m"
            )
            return
        quiet(data)
        if snapshot(path) != current:
            raise ValueError("Marker changed")
        if action == "check":
            print("Owned marker, worker idle")
            return
        release(path, current)
        clock, duration = timing(current[-3])
        broadcast(
            f"\033[1;32m[{clock}] ✅ SELFCARE END | duration: {duration}\033[0m\n\n"
            "\033[1;36m=== COPY THIS PROMPT INTO YOUR ACTIVE CONVERSATIONS ===\033[0m\n\n"
            f'Read "{root}/convention/FOUNDATION.md" via the worker access tool, '
            "refresh the currently active opt-ins, acknowledge, and wait for my next request."
        )
    finally:
        os.close(fd)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["status", "begin", "check", "end", "fail"])
    parser.add_argument(
        "--no-edits", action="store_true", help="release on failure before edits"
    )
    args = parser.parse_args()
    if args.action == "status":
        if args.no_edits:
            parser.error("--no-edits requires fail")
        parser.exit(status(Path(__file__).resolve().parents[2]))
    try:
        transition(
            Path(__file__).resolve().parents[2],
            args.action,
            os.environ.get("FEW_CHAT2AGENT_CONVERSATION", ""),
            args.no_edits,
        )
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        parser.exit(1, f"SELFCARE blocked: {error}\n")
