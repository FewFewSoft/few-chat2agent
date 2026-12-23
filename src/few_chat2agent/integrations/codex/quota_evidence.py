"""Validate attempt-local native Codex quota evidence."""

import json
import math
import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from few_chat2agent.integrations.codex.codex_sessions import (
    notice_log_fd,
    session_candidates,
    session_id,
)
from few_chat2agent.integrations.codex.quota_windows import parse_windows
from few_chat2agent.persistence.json_records import unique_object
from few_chat2agent.persistence.task_result import valid_functional

REFUSAL = "usageLimitExceeded"
ROLLOUT_REFUSAL = "usage_limit_exceeded"


ROLLOUT_IO_BYTES = 32 * 1024 * 1024
ROLLOUT_LINE_BYTES = 1024 * 1024
METADATA_BYTES = 64 * 1024


def other_limit(limits):
    return (
        limits.get("spend_control_reached") is not None
        and limits["spend_control_reached"] is not False
        or limits.get("individual_limit") is not None
    )


@dataclass(frozen=True)
class QuotaReset:
    exhausted: tuple  # (window_minutes, resets_at), ordered by duration

    @property
    def deadline(self):
        return max(reset for _, reset in self.exhausted)

    @property
    def label(self):
        labels = {300: "5-hour", 10080: "7-day"}
        return " and ".join(
            labels[minutes]
            for minutes, reset in self.exhausted
            if reset == self.deadline
        )


def quota_reset(limits, stamp):
    """Validate windows only after correlating a structured terminal refusal."""
    if (
        not isinstance(limits, dict)
        or limits.get("limit_id") != "codex"
        or limits.get("rate_limit_reached_type") not in (None, "rate_limit_reached")
        or other_limit(limits)
        or not {"primary", "secondary"}.issubset(limits)
    ):
        return None
    windows = parse_windows(limits, stamp)
    # A documented weekly-only snapshot is supported. A missing weekly
    # constraint in a five-hour snapshot still cannot establish eligibility.
    if (
        not windows
        or set(windows) not in ({10080}, {300, 10080})
        or any(type(reset) is not int for _, reset in windows.values())
    ):
        return None
    exhausted = tuple(
        sorted(
            (minutes, reset)
            for minutes, (used, reset) in windows.items()
            if used == 100
        )
    )
    return QuotaReset(exhausted) if exhausted else None


def rollout_reset(home, session, message, started, finished, turn=None):
    # Exec may omit structured error info. Require the exact message in the
    # matching session's terminal error before using its quota snapshot.
    paths = list(session_candidates(home, session, require_complete=True))
    if len(paths) != 1:
        return None
    if not (math.isfinite(started) and math.isfinite(finished) and started <= finished):
        return None
    if turn is not None and (not isinstance(turn, str) or not turn):
        return None
    with open(paths[0], "rb", buffering=0, opener=notice_log_fd) as stream:
        initial = os.fstat(stream.fileno())
        if initial.st_size > ROLLOUT_IO_BYTES:
            raise RolloutReadError("rollout I/O budget exceeded")
        records = rollout_records(stream, initial.st_size)
        header = next(records, {})
        if header["type"] != "session_meta" or header["payload"]["id"] != session:
            return None
        reset = validate_rollout(records, session, message, started, finished, turn)
        final = os.fstat(stream.fileno())
        if (initial.st_size, initial.st_mtime_ns, initial.st_ctime_ns) != (
            final.st_size,
            final.st_mtime_ns,
            final.st_ctime_ns,
        ):
            raise RolloutReadError("rollout changed during validation")
        return reset


class RolloutReadError(ValueError):
    """Safe diagnostic for bounded rollout reads (no captured content)."""


def invalid_json_constant(value):
    raise ValueError("Non-standard JSON constant in rollout")


def rollout_records(stream, size):
    # Bound physical reads, including when a writer appends concurrently.
    remaining = size
    pending = bytearray()
    line_limit = 64 * 1024  # Preserve the session header bound.
    while remaining:
        block = stream.read(min(remaining, 64 * 1024))
        if not block:
            raise RolloutReadError("rollout truncated during validation")
        remaining -= len(block)
        offset = 0
        while offset < len(block):
            end = block.find(b"\n", offset)
            stop = len(block) if end < 0 else end + 1
            if len(pending) + stop - offset > line_limit:
                raise RolloutReadError("rollout line size limit exceeded")
            pending.extend(block[offset:stop])
            offset = stop
            if end >= 0:
                yield json.loads(
                    pending,
                    object_pairs_hook=unique_object,
                    parse_constant=invalid_json_constant,
                )
                pending.clear()
                line_limit = ROLLOUT_LINE_BYTES
    if pending:
        raise RolloutReadError("incomplete rollout JSONL record")


def validate_rollout(records, session, message, started, finished, turn):
    snapshot = None
    reset = None
    terminal = None
    turn_started = False
    previous = None
    for record in records:
        stamp = datetime.fromisoformat(record["timestamp"].replace("Z", "+00:00"))
        if stamp.tzinfo is None:
            return None
        stamp = stamp.timestamp()
        if previous is not None and stamp < previous or stamp > finished:
            return None
        previous = stamp
        kind = record["type"]
        payload = record["payload"]
        if (
            not isinstance(kind, str)
            or not kind
            or kind == "session_meta"
            or not isinstance(payload, dict)
        ):
            return None
        for key in ("session_id", "thread_id"):
            if payload.get(key) is not None and payload[key] != session:
                return None
        if kind == "event_msg" and (
            not isinstance(payload.get("type"), str) or not payload["type"]
        ):
            return None
        if stamp < started:
            continue
        for key in ("turn_id", "root_turn_id"):
            if payload.get(key) is not None:
                identity = payload[key]
                if (
                    not isinstance(identity, str)
                    or not identity
                    or turn not in (None, identity)
                ):
                    return None
                turn = identity
        if terminal:
            item = payload.get("item")
            if (
                terminal == "task_complete"
                and kind == "event_msg"
                and payload.get("type") == "item_completed"
                and isinstance(item, dict)
                and item.get("type") in ("CommandExecution", "command_execution")
            ):
                continue
            return None
        if kind != "event_msg":
            continue
        event = payload["type"]
        if event == "task_started":
            if turn_started or snapshot is not None:
                return None
            turn_started = True
        elif event in ("error", "task_complete"):
            error = payload if event == "error" else payload.get("error")
            if (
                not isinstance(error, dict)
                or error.get("codex_error_info") != ROLLOUT_REFUSAL
                or "codexErrorInfo" in error
                or error.get("message") != message
                or other_limit(error)
                or snapshot is None
                or not 0 <= stamp - snapshot[0] <= 5
            ):
                return None
            reset = quota_reset(snapshot[1], snapshot[0])
            if (
                "rate_limits" in error
                and quota_reset(error["rate_limits"], stamp) != reset
            ):
                return None
            terminal = event
        elif event == "turn_aborted":
            return None
        elif event == "token_count":
            limits = payload.get("rate_limits")
            if limits is None and snapshot is None:
                continue
            if not isinstance(limits, dict) or other_limit(limits):
                return None
            if limits.get("limit_id") == "codex":
                if limits.get("rate_limit_reached_type") not in (
                    None,
                    "rate_limit_reached",
                ):
                    return None
                snapshot = stamp, limits
            elif (
                limits.get("limit_id") != "premium"
                or "primary" not in limits
                or "secondary" not in limits
                or limits["primary"] is not None
                or limits["secondary"] is not None
                or limits.get("rate_limit_reached_type") is not None
            ):
                return None
    return reset


CAPTURE_TYPE = "few-chat2agent.capture-evidence"


def capture_row(**payload):
    return dict(type=CAPTURE_TYPE, version=1, **payload)


def valid_capture_row(row):
    return (
        isinstance(row, dict)
        and row.get("type") == CAPTURE_TYPE
        and type(row.get("version")) is int
        and row["version"] == 1
        and row.keys() - {"type", "version"}
        in (
            {"provisional"},
            {"session"},
            {"tokens"},
            {"functional"},
            {"session_invalid"},
            {"terminal"},
        )
        and ("functional" not in row or valid_functional(row["functional"]))
    )


def capture_evidence(metadata):
    session = provisional = None
    terminal = {}
    with open(metadata, "rb", opener=notice_log_fd) as stream:
        remaining = METADATA_BYTES
        while line := stream.readline(remaining + 1):
            remaining -= len(line)
            if remaining < 0 or not line.endswith(b"\n") or terminal:
                return None, {}
            row = json.loads(line, object_pairs_hook=unique_object)
            if not valid_capture_row(row) or "session_invalid" in row:
                return None, {}
            if "provisional" in row:
                if (
                    session
                    or provisional
                    or not (provisional := session_id(row["provisional"]))
                ):
                    return None, {}
            if "session" in row:
                if (
                    session
                    or not (session := session_id(row["session"]))
                    or provisional
                    and provisional != session
                ):
                    return None, {}
            if "terminal" in row:
                terminal = row["terminal"]
                if not session or not isinstance(terminal, dict) or not terminal:
                    return None, {}
    return session, terminal


def recovery(
    metadata, expected, cwd, env, started, finished, *, diagnose=lambda reason: None
):
    reason = "invalid capture metadata or rollout"
    try:
        session, error = capture_evidence(metadata)
        if not session or expected and session != expected.lower():
            reason = "missing, invalid or mismatched captured session"
        elif not error:
            reason = "no consistent terminal failure in JSON capture"
        elif other_limit(error):
            reason = "captured terminal error indicates another quota constraint"
        elif "codexErrorInfo" in error and "codex_error_info" in error:
            reason = "ambiguous captured error classification"
        else:
            if "codexErrorInfo" in error:
                info, refusal = error["codexErrorInfo"], REFUSAL
            else:
                info, refusal = error.get("codex_error_info"), ROLLOUT_REFUSAL
            reset = None
            if info == refusal and "rate_limits" in error:
                reset = quota_reset(error["rate_limits"], finished)
                reason = "invalid embedded quota snapshot"
            elif (
                info in (None, refusal)
                and "rate_limits" not in error
                and isinstance(error.get("message"), str)
                and error["message"]
            ):
                home = (
                    cwd
                    / Path(env.get("CODEX_HOME") or Path.home() / ".codex").expanduser()
                )
                reset = rollout_reset(
                    home,
                    session,
                    error["message"],
                    started,
                    finished,
                    error.get("turn_id"),
                )
                reason = "no matching terminal rollout with valid quota evidence"
            else:
                reason = (
                    "captured terminal error does not support a usage-limit refusal"
                )
            if reset is not None:
                return session, reset
    except RolloutReadError as error:
        reason = str(error)
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        AttributeError,
        OverflowError,
        RuntimeError,
    ):
        pass
    diagnose(reason)
    return None
