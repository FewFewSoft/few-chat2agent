"""Shared handoff configuration, JSONC parsing and local file checks."""

import json
import os
import stat
import sys
from dataclasses import dataclass

from few_chat2agent.shared import runtime as runtime_context
from few_chat2agent.shared.config.backends import DEFAULT, validate_backend
from few_chat2agent.shared.config.bridges import DESKTOP, validate_bridge

DEFAULTS = {
    "type": "few-chat2agent.config",
    "version": 2,
    "backend": DEFAULT,
    "bridge": DESKTOP,
    "workflow": {"git": False},
    "monitor": {
        "title": {"enabled": True, "completions": True, "working": True, "quota": True}
    },
    "orchestration": {
        "host_max_parallel": 8,
        "probe_timeout_seconds": 3,
        "live_inspect": True,
    },
    "history": {
        "retention_unreviewed_days": 30,
        "retention_reviewed_days": 7,
        "purge_interval_minutes": 60,
    },
    "notifications": {
        "bell": "none",
        "broadcast": {
            "enabled": False,
            "show_full_prompt": True,
            "show_quota": True,
        },
    },
    "cancellation": {"sigint_timeout_seconds": 10, "sigterm_timeout_seconds": 5},
    "desktop_commander": {"readiness_probe": None},
}


@dataclass(frozen=True)
class TitleSettings:
    enabled: bool = True
    completions: bool = True
    working: bool = True
    quota: bool = True


@dataclass(frozen=True)
class MonitorSettings:
    title: TitleSettings = TitleSettings()


@dataclass(frozen=True)
class OrchestrationSettings:
    host_max_parallel: int = DEFAULTS["orchestration"]["host_max_parallel"]
    probe_timeout_seconds: int = DEFAULTS["orchestration"]["probe_timeout_seconds"]
    live_inspect: bool = DEFAULTS["orchestration"]["live_inspect"]


@dataclass(frozen=True)
class HistorySettings:
    retention_unreviewed_days: int = DEFAULTS["history"]["retention_unreviewed_days"]
    retention_reviewed_days: int = DEFAULTS["history"]["retention_reviewed_days"]
    purge_interval_minutes: int = DEFAULTS["history"]["purge_interval_minutes"]


@dataclass(frozen=True)
class BroadcastSettings:
    enabled: bool = DEFAULTS["notifications"]["broadcast"]["enabled"]
    show_full_prompt: bool = True
    show_quota: bool = True


@dataclass(frozen=True)
class NotificationSettings:
    bell: str = DEFAULTS["notifications"]["bell"]
    broadcast: BroadcastSettings = BroadcastSettings()

    def rings_for_task(self, *, in_batch: bool = False) -> bool:
        return self.bell == "all" or (self.bell == "final" and not in_batch)


@dataclass(frozen=True)
class CancellationSettings:
    sigint_timeout_seconds: float = DEFAULTS["cancellation"]["sigint_timeout_seconds"]
    sigterm_timeout_seconds: float = DEFAULTS["cancellation"]["sigterm_timeout_seconds"]


@dataclass(frozen=True)
class DesktopCommanderSettings:
    readiness_probe: str | None = DEFAULTS["desktop_commander"]["readiness_probe"]


def unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate handoff setting")
        result[key] = value
    return result


def strip_comments(data):
    """Replace JSONC comments with whitespace while preserving string tokens."""
    result = []
    index = 0
    in_string = False
    while index < len(data):
        char = data[index]
        if in_string and char == "\\":
            result.append(data[index : index + 2])
            index += 2
            continue
        if char == '"':
            in_string = not in_string
        if not in_string and data.startswith("//", index):
            end = index + 2
            while end < len(data) and data[end] not in "\r\n":
                end += 1
            result.append(" " * (end - index))
            index = end
            continue
        if not in_string and data.startswith("/*", index):
            end = data.find("*/", index + 2)
            if end < 0:
                raise ValueError("Unterminated JSONC comment")
            end += 2
            result.append("".join(c if c in "\r\n" else " " for c in data[index:end]))
            index = end
            continue
        result.append(char)
        index += 1
    return "".join(result)


def reject_constant(value):
    raise ValueError(f"Invalid JSON constant: {value}")


def decode(data):
    try:
        return json.loads(
            strip_comments(data),
            object_pairs_hook=unique,
            parse_constant=reject_constant,
        )
    except (RecursionError, OverflowError) as error:
        raise ValueError("Invalid handoff configuration") from error


def merge(defaults, supplied):
    if not isinstance(supplied, dict) or supplied.keys() - defaults.keys():
        raise ValueError("Unknown configuration field or invalid section")
    return {
        key: (
            merge(value, supplied.get(key, {}))
            if isinstance(value, dict)
            else supplied.get(key, value)
        )
        for key, value in defaults.items()
    }


def read_document():
    empty = {"type": DEFAULTS["type"], "version": DEFAULTS["version"]}
    private = runtime_context.bind()
    try:
        directory = os.open(
            runtime_context.coordination_path("conf"), os.O_DIRECTORY | os.O_NOFOLLOW
        )
    except FileNotFoundError:
        if private:
            raise
        return empty
    try:
        try:
            fd = os.open(
                "few-chat2agent.jsonc",
                os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                dir_fd=directory,
            )
        except FileNotFoundError:
            return empty
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ValueError(
                    "Expected a regular, single-link handoff configuration file"
                )
            data = stream.read(65537)
            if len(data) > 65536:
                raise ValueError("Handoff configuration too large")
            return decode(data.decode("utf-8"))
    finally:
        os.close(directory)


def batch_backend(settings, identifiers):
    selected = set(identifiers or ()) or {settings.backend}
    if len(selected) != 1:
        raise ValueError("Mixed backends require isolated worker environments")
    backend = validate_backend(selected.pop())
    if settings.null_only and backend != "null":
        raise ValueError("Null-only binding forbids real execution overrides")
    return backend


def validate_common(effective):
    git = effective["workflow"]["git"]
    if type(git) is not bool:
        raise ValueError("workflow.git must be a boolean")
    history = effective["history"]
    for name, value in history.items():
        if type(value) is not int or value <= 0:
            raise ValueError(f"history.{name} must be a positive integer")
    orch = effective["orchestration"]
    bell = effective["notifications"]["bell"]
    notice = effective["notifications"]["broadcast"]
    title = effective["monitor"]["title"]
    cancel = effective["cancellation"]
    probe = effective["desktop_commander"]["readiness_probe"]
    for value, maximum in (
        (orch["host_max_parallel"], 999999999),
        (orch["probe_timeout_seconds"], 30),
    ):
        if type(value) is not int or not 1 <= value <= maximum:
            raise ValueError("Invalid integer handoff setting")
    if any(
        type(value) is not bool
        for value in (
            orch["live_inspect"],
            notice["show_full_prompt"],
            notice["show_quota"],
            notice["enabled"],
            *title.values(),
        )
    ):
        raise ValueError("Invalid boolean handoff setting")
    if bell not in ("all", "final", "none"):
        raise ValueError("notifications.bell must be all, final or none")
    if (
        any(
            type(value) not in (int, float) or not 0 <= value <= sys.float_info.max
            for value in cancel.values()
        )
        or sum(cancel.values()) > sys.float_info.max
    ):
        raise ValueError("Invalid cancellation timeout")
    if probe is not None and (
        not isinstance(probe, str) or not os.path.isabs(probe) or "\0" in probe
    ):
        raise ValueError("Invalid readiness probe path")
    if probe is not None:
        probe.encode("utf-8")
    return dict(
        monitor=MonitorSettings(TitleSettings(**title)),
        orchestration=OrchestrationSettings(**orch),
        notifications=NotificationSettings(
            bell=bell, broadcast=BroadcastSettings(**notice)
        ),
        cancellation=CancellationSettings(**cancel),
        desktop_commander=DesktopCommanderSettings(probe),
        git=git,
        backend=validate_backend(effective["backend"]),
        history=HistorySettings(**history),
        bridge=validate_bridge(effective["bridge"]),
    )
