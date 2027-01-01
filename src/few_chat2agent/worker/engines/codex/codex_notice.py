"""Collect local Codex metadata and quota snapshots for notifications."""

import json
import sys

from few_chat2agent.shared.json_records import unique_object
from few_chat2agent.worker.engines.codex.codex_sessions import (
    notice_log_fd,
    session_id,
)
from few_chat2agent.worker.engines.codex.quota_evidence import (
    capture_row,
    valid_capture_row,
)


def token_total(input_tokens, output_tokens):
    counts = (input_tokens, output_tokens)
    if all(type(count) is int and 0 <= count < 10**15 for count in counts):
        return sum(counts)
    return None


def capture(path, expected=""):
    session = None
    thread_seen = False
    tokens = None
    consistent = True
    terminal = None
    turn = None
    turns = 0
    succeeded = False
    reported_error = None
    conflicting_errors = False
    failures = 0
    complete = True
    with open(path, "w", encoding="utf-8", buffering=1) as metadata:
        for line in sys.stdin.buffer:
            try:
                event = json.loads(line, object_pairs_hook=unique_object)
                if (
                    not line.endswith(b"\n")
                    or not isinstance(event, dict)
                    or not isinstance(event.get("type"), str)
                    or not event["type"]
                ):
                    raise ValueError("Incomplete event")
            except (ValueError, RecursionError):
                complete = False
                continue
            kind = event.get("type")
            item = event.get("item")
            cleanup = (
                kind == "item.completed"
                and isinstance(item, dict)
                and item.get("type") == "command_execution"
            )
            if terminal is not None and not cleanup:
                terminal = None
            if kind == "turn.started":
                turns += 1
                turn = None
            identity = event.get("turn_id")
            if identity is not None:
                if (
                    not isinstance(identity, str)
                    or not identity
                    or turn not in (None, identity)
                ):
                    consistent = False
                turn = identity
            if kind != "thread.started" and "thread_id" in event:
                if not session or session_id(event["thread_id"]) != session:
                    consistent = False
            if "session_id" in event:
                reference = (
                    event.get("thread_id") if kind == "thread.started" else session
                )
                if not reference or session_id(event["session_id"]) != reference:
                    consistent = False
            if kind == "thread.started":
                observed = session_id(event.get("thread_id"))
                if not observed or thread_seen and observed != session:
                    consistent = False
                thread_seen = True
                if session is not None:
                    continue
                session = observed
                if session is not None:
                    print(
                        json.dumps(capture_row(provisional=session)),
                        file=metadata,
                        flush=True,
                    )
            elif kind == "turn.completed":
                succeeded = True
                usage = event.get("usage")
                if isinstance(usage, dict):
                    total = token_total(
                        usage.get("input_tokens"), usage.get("output_tokens")
                    )
                    if total is not None:
                        tokens = total
            elif kind in ("item.started", "item.completed"):
                if not isinstance(item, dict):
                    continue
                if kind == "item.completed" and item.get("type") == "agent_message":
                    output = item.get("text")
                else:
                    continue
                if isinstance(output, str):
                    print(output, flush=True)
            elif kind in ("error", "turn.failed"):
                error = event if kind == "error" else event.get("error")
                if isinstance(error, dict) and isinstance(error.get("message"), str):
                    print(error["message"], file=sys.stderr, flush=True)
                if kind == "error":
                    if reported_error is not None and reported_error != error:
                        conflicting_errors = True
                    reported_error = error
                if kind == "turn.failed":
                    failures += 1
                    if (
                        reported_error is not None
                        and isinstance(error, dict)
                        and (
                            reported_error.get("message") != error.get("message")
                            or any(
                                reported_error.get(key) is not None
                                and reported_error[key] != error.get(key)
                                for key in (
                                    "codex_error_info",
                                    "codexErrorInfo",
                                    "rate_limits",
                                    "spend_control_reached",
                                    "individual_limit",
                                )
                            )
                        )
                    ):
                        conflicting_errors = True
                    if session and isinstance(error, dict):
                        terminal = {
                            key: error[key]
                            for key in (
                                "message",
                                "codex_error_info",
                                "codexErrorInfo",
                                "rate_limits",
                                "spend_control_reached",
                                "individual_limit",
                            )
                            if key in error
                        }
                        if turn is not None:
                            terminal["turn_id"] = turn
        # Keep the provisional identity first for the supervisor's bounded read.
        if tokens is not None:
            print(json.dumps(capture_row(tokens=tokens)), file=metadata, flush=True)
        if expected and session != expected.lower():
            consistent = False
        if complete and consistent and session:
            print(json.dumps(capture_row(session=session)), file=metadata, flush=True)
        if not complete or not consistent:
            print(
                json.dumps(capture_row(session_invalid=True)), file=metadata, flush=True
            )
        if (
            complete
            and consistent
            and session
            and failures == 1
            and terminal
            and turns <= 1
            and not succeeded
            and not conflicting_errors
        ):
            if len(json.dumps(terminal)) <= 8192:
                print(
                    json.dumps(capture_row(terminal=terminal)),
                    file=metadata,
                    flush=True,
                )
    if complete and consistent and session:
        marker = f"FEW_CHAT2AGENT_SESSION_ID={session}"
        print(marker, flush=True)


def notice_fields(path):
    """Collect captured fields; model observation requires confirmed fresh launch evidence."""
    session = None
    tokens = None
    try:
        with open(path, "rb", opener=notice_log_fd) as stream:
            for line in stream:
                event = json.loads(line, object_pairs_hook=unique_object)
                if not valid_capture_row(event):
                    session = tokens = None
                    break
                session = session_id(event.get("session")) or session
                total = event.get("tokens")
                if type(total) is int and 0 <= total < 2 * 10**15:
                    tokens = total
    except (OSError, ValueError, RecursionError):
        session = tokens = None
    fields = []
    if tokens is not None:
        fields.append(f"tokens: {tokens:,}")
    if session:
        fields.append(f"session: {session}")
    return fields


if __name__ == "__main__":
    capture(*sys.argv[1:])
