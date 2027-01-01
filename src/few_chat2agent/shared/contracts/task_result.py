"""Versioned functional result and process outcome contract."""

import json
from dataclasses import dataclass
from typing import Literal, get_args

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

from few_chat2agent.shared.config.backends import DEFAULT, validate_backend
from few_chat2agent.shared.json_records import read_json

FunctionalOutcome = Literal[
    "SUCCEEDED", "WARNING", "PARTIAL", "BLOCKED", "FAILED", "ABORTED", "SKIPPED"
]
FUNCTIONAL_OUTCOMES = frozenset(get_args(FunctionalOutcome))


class FunctionalResult(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    type: Literal["few-chat2agent.functional-result"]
    version: Literal[2]
    outcome: FunctionalOutcome
    summary: str = Field(
        min_length=1,
        max_length=1000,
        description="Nonblank, at most 1000 UTF-8 bytes. Total JSON length with ASCII escaping must not exceed 2000.",
    )

    @field_validator("version", mode="before")
    @classmethod
    def strict_version(cls, value):
        if type(value) is not int:
            raise ValueError("Expected an integer version")
        return value

    @field_validator("summary")
    @classmethod
    def check_summary(cls, value: str) -> str:
        if not value.strip() or len(value.encode("utf-8")) > 1000:
            raise ValueError("Expected a nonblank summary of at most 1000 UTF-8 bytes")
        return value

    @model_validator(mode="after")
    def check_size(self):
        if len(json.dumps(self.model_dump())) > 2000:
            raise ValueError("Serialized result exceeds 2000 characters")
        return self

    @classmethod
    def parse_document(cls, raw: str):
        return cls.model_validate(read_json(raw))


def valid_functional(value):
    if not isinstance(value, dict):
        return False
    try:
        FunctionalResult.model_validate(value)
    except ValidationError:
        return False
    return True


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


def cancelled_result(number, process_exit=None, *, capture_failed=False):
    return RunResult(
        "cancelled",
        128 + number,
        process_exit=process_exit,
        signal=int(number),
        capture_failed=capture_failed,
    )


def valid_result(result, backend=DEFAULT):
    validate_backend(backend)
    if result.model_settings is not None and not isinstance(
        result.model_settings, dict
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
            or result.kind != backend
            or code != 0
            or result.capture_failed
        )
    ):
        return False
    if result.kind == backend:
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
