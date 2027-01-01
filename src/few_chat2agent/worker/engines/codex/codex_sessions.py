"""Bounded access to Codex session metadata and event logs."""

import json
import os
import re
import stat
from datetime import UTC, datetime, timedelta
from pathlib import Path

from few_chat2agent.shared.json_records import read_json
from few_chat2agent.shared.session_reservation import session_id as session_id

MODEL_MAX_ENTRIES = 1024
MODEL_MAX_BYTES = 1024 * 1024


def events(stream):
    for line in stream:
        try:
            event = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if isinstance(event, dict):
            yield event


def notice_log_fd(path, flags):
    fd = os.open(path, flags | os.O_NONBLOCK | os.O_NOCTTY)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError("Notice logs must be regular files")
    except OSError:
        os.close(fd)
        raise
    return fd


def session_candidates(home, session, *, require_complete=False):
    remaining_entries = MODEL_MAX_ENTRIES
    suffix = f"-{session}.jsonl"

    def candidates(directory, depth):
        nonlocal remaining_entries
        try:
            with os.scandir(directory) as entries:
                while remaining_entries:
                    entry = next(entries, None)
                    if entry is None:
                        break
                    remaining_entries -= 1
                    if depth and entry.is_dir(follow_symlinks=False):
                        yield from candidates(entry.path, depth - 1)
                    elif (
                        not depth
                        and entry.name.startswith("rollout-")
                        and entry.name.endswith(suffix)
                    ):
                        yield entry.path
                if require_complete and not remaining_entries:
                    raise ValueError("Session search limit reached")
        except OSError:
            if require_complete:
                raise
            return

    yield from candidates(home / "sessions", 3)


def session_parameters(session, cwd=None, *, require_unique=True):
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").expanduser()
    if cwd is not None:
        home = cwd / home
    remaining_bytes = MODEL_MAX_BYTES
    candidates = session_candidates(home, session, require_complete=require_unique)
    if require_unique:
        candidates = list(candidates)
        if len(candidates) != 1:
            return {}
    for path in candidates:
        if not remaining_bytes:
            break
        try:
            stream = open(path, "rb", opener=notice_log_fd)
        except OSError:
            continue
        with stream:
            prefix = stream.read(remaining_bytes)
        remaining_bytes -= len(prefix)
        # Ignore an incomplete record at the byte limit or during an append.
        records = events(prefix.split(b"\n")[:-1])
        first = next(records, {})
        meta = first.get("payload")
        if (
            first.get("type") != "session_meta"
            or not isinstance(meta, dict)
            or meta.get("id", meta.get("session_id")) != session
        ):
            continue
        for record in records:
            payload = record.get("payload")
            if record.get("type") == "turn_context" and isinstance(payload, dict):
                model = payload.get("model")
                if isinstance(model, str) and re.fullmatch(
                    r"[A-Za-z0-9._:/-]{1,100}", model
                ):
                    effort = payload.get("effort")
                    return {
                        "model": model,
                        "model_reasoning_effort": effort
                        if isinstance(effort, str)
                        and re.fullmatch(r"[A-Za-z0-9_-]{1,32}", effort)
                        else None,
                    }
                if require_unique:
                    return {}
    return {}


def session_model(session, cwd=None):
    return session_parameters(session, cwd, require_unique=False).get("model")


def fresh_session_parameters(session, started, cwd=None):
    """Informational first-turn evidence within the launch date and adjacent UTC dates."""
    if not session_id(session):
        return {}
    try:
        day = datetime.fromtimestamp(started, UTC).date()
        home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").expanduser()
        root = (cwd / home if cwd is not None else home) / "sessions"
        if root.is_symlink():
            return {}
        remaining = MODEL_MAX_ENTRIES
        paths = []
        for offset in (-1, 0, 1):
            date = day + timedelta(days=offset)
            directory = root
            for part in (f"{date.year:04d}", f"{date.month:02d}", f"{date.day:02d}"):
                directory /= part
                if directory.is_symlink():
                    return {}
            try:
                entries = os.scandir(directory)
            except FileNotFoundError:
                continue
            with entries as scan:
                for entry in scan:
                    if not remaining:
                        return {}
                    remaining -= 1
                    if entry.name.startswith("rollout-") and entry.name.endswith(
                        f"-{session}.jsonl"
                    ):
                        if not entry.is_file(follow_symlinks=False):
                            return {}
                        paths.append(entry.path)
                        if len(paths) > 1:
                            return {}
        if len(paths) != 1:
            return {}
        with open(
            paths[0],
            "rb",
            opener=lambda path, flags: notice_log_fd(path, flags | os.O_NOFOLLOW),
        ) as stream:
            prefix = stream.read(MODEL_MAX_BYTES)
        records = iter(prefix.split(b"\n")[:-1])
        first = read_json(next(records, b""))
        if not isinstance(first, dict) or first.get("type") != "session_meta":
            return {}
        meta = first.get("payload")
        if (
            not isinstance(meta, dict)
            or meta.get("id", meta.get("session_id")) != session
        ):
            return {}
        if any(meta[key] != session for key in ("id", "session_id") if key in meta):
            return {}
        turn_started = False
        for line in records:
            record = read_json(line)
            if (
                not isinstance(record, dict)
                or not isinstance(record.get("type"), str)
                or not record["type"]
            ):
                return {}
            if record["type"] == "session_meta":
                return {}
            if record["type"] == "event_msg":
                event = record.get("payload")
                if (
                    not isinstance(event, dict)
                    or not isinstance(event.get("type"), str)
                    or not event["type"]
                ):
                    return {}
                if event.get("type") == "task_complete":
                    return {}
                if event.get("type") == "task_started":
                    if turn_started:
                        return {}
                    turn_started = True
            if record["type"] != "turn_context":
                continue
            payload = record.get("payload")
            if not isinstance(payload, dict):
                return {}
            model = payload.get("model")
            effort = payload.get("effort")
            if not isinstance(model, str) or not re.fullmatch(
                r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,99}", model
            ):
                return {}
            if effort is not None and (
                not isinstance(effort, str)
                or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,31}", effort)
            ):
                return {}
            return {"model": model, "model_reasoning_effort": effort}
    except (OSError, ValueError, OverflowError, TypeError, RuntimeError):
        pass
    return {}


def verify_resume(session, project):
    """Require one native rollout with an unambiguous session header."""
    identity = session_id(session.lower()) if isinstance(session, str) else None
    if not identity:
        raise ValueError("Invalid Codex resume identity")
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").expanduser()
    paths = list(session_candidates(project / home, identity, require_complete=True))
    if len(paths) != 1:
        raise ValueError("Cannot verify a unique Codex session")
    with open(
        paths[0],
        "rb",
        opener=lambda path, flags: notice_log_fd(path, flags | os.O_NOFOLLOW),
    ) as stream:
        line = stream.readline(MODEL_MAX_BYTES)
    record = read_json(line) if line.endswith(b"\n") else None
    if not isinstance(record, dict) or record.get("type") != "session_meta":
        raise ValueError("Invalid Codex session header")
    meta = record.get("payload")
    if (
        not isinstance(meta, dict)
        or not {"id", "session_id"} & meta.keys()
        or any(meta[key] != identity for key in ("id", "session_id") if key in meta)
    ):
        raise ValueError("Codex resume identity mismatch")
