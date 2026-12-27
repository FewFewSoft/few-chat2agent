"""Versioned functional result and process outcome contract."""

import json
from dataclasses import dataclass

from few_chat2agent.config import handoff_config

FUNCTIONAL_OUTCOMES = frozenset(
    (
        "SUCCEEDED",
        "WARNING",
        "PARTIAL",
        "BLOCKED",
        "FAILED",
        "ABORTED",
        "SKIPPED",
    )
)
FUNCTIONAL_PROMPT = (
    b"\n\nFor the batch receipt, end your final agent message with only a JSON object "
    b'of the form {"type":"few-chat2agent.functional-result","version":2,"outcome":"SUCCEEDED","summary":"..."}. '
    b"Allowed outcomes: SUCCEEDED, WARNING, PARTIAL, BLOCKED, FAILED, ABORTED, SKIPPED. "
    b"Use SUCCEEDED only if all mandatory acceptance criteria are met without material reservations. "
    b"Use WARNING only if all mandatory prerequisites and acceptance criteria are satisfied with nonblocking findings described in the summary. "
    b"Never use WARNING for unmet required work or checks. "
    b"Use PARTIAL or FAILED when acceptance cannot be confirmed. "
    b"Explain actual work, verification and outstanding limitations in the summary "
    b"(at most 1000 UTF-8 bytes). This is your self-reported result.\n"
)


def valid_functional(value):
    return (
        isinstance(value, dict)
        and value.keys() == {"type", "version", "outcome", "summary"}
        and value["type"] == "few-chat2agent.functional-result"
        and type(value["version"]) is int
        and value["version"] == 2
        and isinstance(value["outcome"], str)
        and value["outcome"] in FUNCTIONAL_OUTCOMES
        and isinstance(value["summary"], str)
        and bool(value["summary"].strip())
        and len(value["summary"].encode("utf-8", errors="surrogatepass")) <= 1000
        and not any(0xD800 <= ord(char) <= 0xDFFF for char in value["summary"])
        and len(json.dumps(value)) <= 2000
    )


@dataclass(frozen=True)
class RunResult:
    kind: str
    exit_code: int
    process_exit: int | None = None
    signal: int | None = None
    stage: str | None = None
    capture_failed: bool = False
    functional: dict | None = None
    model_settings: dict | None = None


def valid_result(result):
    if result.model_settings is not None and not handoff_config.valid_model_record(
        result.model_settings
    ):
        return False
    code, process, number = result.exit_code, result.process_exit, result.signal
    if (
        type(code) is not int
        or not 0 <= code <= 255
        or process is not None
        and (type(process) is not int or not -127 <= process <= 255)
        or type(result.capture_failed) is not bool
        or result.functional is not None
        and (
            not valid_functional(result.functional)
            or result.kind != "codex"
            or code != 0
            or result.capture_failed
        )
    ):
        return False
    if result.kind == "codex":
        return (
            process is not None
            and code == (128 - process if process < 0 else process)
            and number is None
            and result.stage is None
        )
    if result.kind == "cancelled":
        return (
            type(number) is int
            and number in (1, 2, 15)
            and code == 128 + number
            and result.stage is None
        )
    if result.kind == "busy":
        return (
            code == 75 and process is None and number is None and result.stage is None
        )
    if result.kind == "unknown":
        return (
            code == 76
            and result.stage in ("admission", "quiescence")
            and (number is None or type(number) is int and number in (1, 2, 15))
        )
    return (
        result.kind == "infrastructure_error"
        and code != 0
        and process is None
        and number is None
        and result.stage in ("launch", "prepare", "admission", "handoff")
    )
