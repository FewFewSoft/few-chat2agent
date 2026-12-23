"""Bounded access to Codex session metadata and event logs."""

import json
import os
import re
import stat
from pathlib import Path

MODEL_MAX_ENTRIES = 1024
MODEL_MAX_BYTES = 1024 * 1024


def session_id(value):
    if isinstance(value, str) and re.fullmatch(
        r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", value
    ):
        return value
    return None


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
