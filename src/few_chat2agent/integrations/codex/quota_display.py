"""Collect local Codex metadata and quota snapshots for notifications."""

import json
import math
import os
import stat
import tempfile
import time
from datetime import datetime
from pathlib import Path

from few_chat2agent.integrations.codex.quota_windows import parse_windows
from few_chat2agent.notifications.duration import format_duration
from few_chat2agent.persistence.json_records import unique_object

QUOTA_LABELS = {300: "⏱️ Codex 5-hour", 10080: "📅 Codex weekly"}
QUOTA_CACHE_VERSION = 1
QUOTA_STALE_AFTER = 15 * 60
QUOTA_TAIL_BYTES = 256 * 1024
QUOTA_MAX_DIRECTORIES = 24
QUOTA_MAX_ENTRIES = 1024
QUOTA_MAX_FILES = 24
QUOTA_CACHE_BYTES = 4096
QUOTA_UNAVAILABLE = ("Codex usage: unavailable",)
DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
FILE_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK


def valid_plan(plan):
    return (
        plan is None
        or isinstance(plan, str)
        and bool(plan.strip())
        and plan == plan.strip()
    )


def valid_stamp(stamp, now):
    return type(stamp) in (int, float) and 0 < stamp <= now


def quota_snapshot(event, now):
    payload = event.get("payload")
    if (
        event.get("type") != "event_msg"
        or not isinstance(payload, dict)
        or payload.get("type") != "token_count"
    ):
        return None
    raw_timestamp = event.get("timestamp")
    limits = payload.get("rate_limits")
    if (
        not isinstance(raw_timestamp, str)
        or not isinstance(limits, dict)
        or limits.get("limit_id") not in (None, "codex")
    ):
        return None
    try:
        timestamp = datetime.fromisoformat(raw_timestamp.replace("Z", "+00:00"))
        if timestamp.tzinfo is None:
            return None
        stamp = timestamp.timestamp()
    except (ValueError, OverflowError, OSError):
        return None
    plan = limits.get("plan_type")
    if not valid_stamp(stamp, now) or not valid_plan(plan):
        return None
    windows = parse_windows(limits, stamp)
    # A plan observation remains relevant even without usable metrics.
    if windows or plan is not None:
        return stamp, plan, windows
    return None


def quota_tail(directory, name):
    with os.fdopen(os.open(name, FILE_FLAGS, dir_fd=directory), "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
            return []
        offset = max(0, info.st_size - QUOTA_TAIL_BYTES)
        starts_on_boundary = True
        if offset:
            stream.seek(offset - 1)
            starts_on_boundary = stream.read(1) == b"\n"
        lines = stream.read(QUOTA_TAIL_BYTES).split(b"\n")
        # Drop any partial record at the start and any unfinished append at EOF.
        return lines[0 if starts_on_boundary else 1 : -1]


def quota_observations(home, now, deadline):
    observations = []
    directories_left = QUOTA_MAX_DIRECTORIES
    entries_left = QUOTA_MAX_ENTRIES
    files_left = QUOTA_MAX_FILES

    def scan(parent, name):
        nonlocal directories_left, entries_left, files_left
        if not directories_left or not files_left or time.monotonic() >= deadline:
            return
        directories_left -= 1
        try:
            directory = os.open(name, DIRECTORY_FLAGS, dir_fd=parent)
        except OSError:
            return
        try:
            folders, files = [], []
            with os.scandir(directory) as entries:
                while entries_left and time.monotonic() < deadline:
                    entry = next(entries, None)
                    if entry is None:
                        break
                    entries_left -= 1
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            folders.append(entry.name)
                        elif entry.name.endswith(".jsonl") and entry.is_file(
                            follow_symlinks=False
                        ):
                            files.append(
                                (
                                    entry.stat(follow_symlinks=False).st_mtime_ns,
                                    entry.name,
                                )
                            )
                    except OSError:
                        continue
            for _, filename in sorted(files, reverse=True):
                if not files_left or time.monotonic() >= deadline:
                    return
                files_left -= 1
                try:
                    for line in reversed(quota_tail(directory, filename)):
                        if time.monotonic() >= deadline:
                            return
                        if b"token_count" not in line:
                            continue
                        try:
                            event = json.loads(line, object_pairs_hook=unique_object)
                        except (ValueError, RecursionError):
                            continue
                        if isinstance(event, dict):
                            snapshot = quota_snapshot(event, now)
                            if snapshot:
                                observations.append(snapshot)
                except OSError:
                    continue
            for folder in sorted(folders, reverse=True):
                if not entries_left or not directories_left or not files_left:
                    break
                scan(directory, folder)
        except OSError:
            return
        finally:
            os.close(directory)

    try:
        fd = os.open(home, DIRECTORY_FLAGS)
    except OSError:
        return []
    try:
        scan(fd, "sessions")
    finally:
        os.close(fd)
    return observations


def read_quota_cache(cache, home, now):
    try:
        with os.fdopen(os.open(cache, FILE_FLAGS), "rb") as stream:
            info = os.fstat(stream.fileno())
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.getuid()
                or info.st_mode & 0o077
                or info.st_size > QUOTA_CACHE_BYTES
            ):
                return None
            raw = stream.read(QUOTA_CACHE_BYTES + 1)
            if len(raw) > QUOTA_CACHE_BYTES:
                return None
            record = json.loads(raw, object_pairs_hook=unique_object)
        if (
            not isinstance(record, dict)
            or record.get("type") != "few-chat2agent.quota-cache"
            or type(record.get("version")) is not int
            or record["version"] != QUOTA_CACHE_VERSION
            or record.get("home") != str(home)
        ):
            return None
        stamp = record.get("stamp")
        if not valid_stamp(stamp, now):
            return None
        rows = record.get("windows")
        if not isinstance(rows, list) or len(rows) > 2:
            return None
        if (
            type(record.get("version")) is not int
            or record["version"] != QUOTA_CACHE_VERSION
            or set(record)
            != {
                "type",
                "version",
                "home",
                "stamp",
                "plan_type",
                "windows",
                "observed_at",
            }
        ):
            return None
        plan = record["plan_type"]
        observed_at = record["observed_at"]
        if (
            not valid_plan(plan)
            or not valid_stamp(observed_at, now)
            or observed_at < stamp
        ):
            return None
        if not rows:
            return stamp, plan, None, observed_at
        if any(not isinstance(row, list) or len(row) != 3 for row in rows):
            return None
        limits = {
            key: dict(zip(("window_minutes", "used_percent", "resets_at"), row))
            for key, row in zip(("primary", "secondary"), rows)
        }
        windows = parse_windows(limits, stamp)
        if windows:
            return stamp, plan, windows, observed_at
    except (OSError, ValueError, RecursionError, OverflowError):
        pass
    return None


def write_quota_cache(cache, home, snapshot):
    # The caller holds the registry lock. Atomic replacement also protects readers
    # from partial writes if an END process is interrupted.
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", dir=cache.parent, prefix=".quota-", delete=False, encoding="utf-8"
        ) as stream:
            temporary = Path(stream.name)
            try:
                os.fchmod(stream.fileno(), 0o600)
                stamp, plan, windows, observed_at = snapshot
                rows = [
                    [minutes, used, reset]
                    for minutes, (used, reset) in sorted((windows or {}).items())
                ]
                record = dict(
                    type="few-chat2agent.quota-cache",
                    version=QUOTA_CACHE_VERSION,
                    home=str(home),
                    stamp=stamp,
                    plan_type=plan,
                    windows=rows,
                    observed_at=observed_at,
                )
                json.dump(record, stream, allow_nan=False)
                stream.close()
                temporary.replace(cache)
            finally:
                temporary.unlink(missing_ok=True)
    except OSError:
        pass


def quota_reminder(home, cache):
    now = time.time()
    cached = read_quota_cache(cache, home, now)
    observations = quota_observations(home, now, time.monotonic() + 1)
    now = time.time()
    # Process evidence in event-time order, including plan changes without metrics.
    # A cached invalidation is retained even after the corresponding log disappears.
    snapshot = None
    observed_at = None
    if cached and valid_stamp(cached[3], now):
        snapshot = cached[:3]
        observed_at = cached[3]
        if observed_at > cached[0]:
            observations.append((observed_at, cached[1], None))
    for found in sorted(observations, key=lambda item: item[0]):
        if not valid_stamp(found[0], now):
            continue
        stamp, plan, windows = found
        if snapshot and stamp < snapshot[0]:
            continue
        observed_at = stamp if observed_at is None else max(stamp, observed_at)
        if snapshot and stamp == snapshot[0]:
            if found != snapshot:
                if windows and windows == snapshot[2] and None in (plan, snapshot[1]):
                    snapshot = stamp, plan or snapshot[1], windows
                else:
                    snapshot = stamp, None, None
            continue
        if windows or snapshot is None or not snapshot[2] or plan != snapshot[1]:
            snapshot = found
    if snapshot is not None and (*snapshot, observed_at) != cached:
        write_quota_cache(cache, home, (*snapshot, observed_at))
    if snapshot is None or not snapshot[2]:
        return QUOTA_UNAVAILABLE
    return format_quota_snapshot(snapshot, time.time())


def remaining_percent(used):
    return f"{100 - used:.2f}".rstrip("0").rstrip(".")


def format_quota_snapshot(
    snapshot,
    now,
    *,
    include_timestamp=False,
    include_historical=False,
    include_freshness=True,
):
    """Format validated quota evidence without collecting or writing anything."""
    if snapshot is None or not snapshot[2]:
        return QUOTA_UNAVAILABLE
    stamp, _, windows = snapshot
    if stamp > now:
        return QUOTA_UNAVAILABLE
    age = now - stamp
    heading = f"Usage snapshot: {format_duration(int(age))} ago"
    timestamp = (
        " · " + time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(stamp))
        if include_timestamp
        else ""
    )
    freshness = (
        " (expired)"
        if any(reset <= now for _, reset in windows.values())
        else " (stale)"
        if age >= QUOTA_STALE_AFTER
        else ""
    )
    heading += (freshness if include_freshness else "") + timestamp
    if freshness and not include_historical:
        return (heading,)
    if freshness and include_freshness:
        heading += " · last known"
    lines = [heading]
    for minutes, (used, reset) in sorted(windows.items()):
        label = QUOTA_LABELS.get(minutes, f"Codex {minutes}-minute")
        reset_label = (
            f"resets in {format_duration(math.ceil(reset - now))}"
            if reset > now
            else "reset elapsed"
        )
        remaining = remaining_percent(used)
        lines.append(f"{label}: {remaining}% remaining · {reset_label}")
    return tuple(lines)
