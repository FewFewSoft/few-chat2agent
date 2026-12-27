"""Strict, local handoff settings. No environment or working-directory discovery."""

import json
import os
import re
import stat
import sys
import tomllib
from dataclasses import asdict, dataclass
from typing import TypedDict

from few_chat2agent.system import runtime_context


class CodexDefaults(TypedDict):
    model: str
    model_reasoning_effort: str
    model_reasoning_summary: str
    model_verbosity: str
    color: str
    extra_args: list[str]
    model_catalog: dict[str, int]
    capture_metadata: bool


CODEX_DEFAULTS: CodexDefaults = {
    "model": "gpt-6.2-sol",
    "model_reasoning_effort": "medium",
    "model_reasoning_summary": "auto",
    "model_verbosity": "medium",
    "color": "never",
    "capture_metadata": True,
    "extra_args": ["--skip-git-repo-check"],
    "model_catalog": {"cache_hours": 24},
}
DEFAULTS = {
    "type": "few-chat2agent.config",
    "version": 2,
    "agents": {"codex": CODEX_DEFAULTS},
    "workflow": {"git": False},
    "orchestration": {
        "host_max_parallel": 8,
        "probe_timeout_seconds": 3,
        "live_inspect": True,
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
class CodexSettings:
    model: str | None = CODEX_DEFAULTS["model"]
    model_reasoning_effort: str | None = CODEX_DEFAULTS["model_reasoning_effort"]
    model_reasoning_summary: str = CODEX_DEFAULTS["model_reasoning_summary"]
    model_verbosity: str = CODEX_DEFAULTS["model_verbosity"]
    color: str = CODEX_DEFAULTS["color"]
    capture_metadata: bool = CODEX_DEFAULTS["capture_metadata"]
    extra_args: tuple[str, ...] = ("--skip-git-repo-check",)

    def options(self):
        values = asdict(self)
        del values["extra_args"]
        del values["capture_metadata"]
        return tuple(sorted(values.items()))


@dataclass(frozen=True)
class OrchestrationSettings:
    host_max_parallel: int = DEFAULTS["orchestration"]["host_max_parallel"]
    probe_timeout_seconds: int = DEFAULTS["orchestration"]["probe_timeout_seconds"]
    live_inspect: bool = DEFAULTS["orchestration"]["live_inspect"]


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
        return self.bell == "all" or (
            self.bell == "final" and not in_batch
        )


@dataclass(frozen=True)
class CancellationSettings:
    sigint_timeout_seconds: float = DEFAULTS["cancellation"]["sigint_timeout_seconds"]
    sigterm_timeout_seconds: float = DEFAULTS["cancellation"]["sigterm_timeout_seconds"]


@dataclass(frozen=True)
class CatalogSettings:
    cache_hours: int = CODEX_DEFAULTS["model_catalog"]["cache_hours"]


@dataclass(frozen=True)
class DesktopCommanderSettings:
    readiness_probe: str | None = DEFAULTS["desktop_commander"]["readiness_probe"]


@dataclass(frozen=True)
class Settings:
    codex: CodexSettings = CodexSettings()
    orchestration: OrchestrationSettings = OrchestrationSettings()
    notifications: NotificationSettings = NotificationSettings()
    cancellation: CancellationSettings = CancellationSettings()
    model_catalog: CatalogSettings = CatalogSettings()
    desktop_commander: DesktopCommanderSettings = DesktopCommanderSettings()
    explicit: tuple[str, ...] = ()
    git: bool = False


CHOICES = {
    "model_reasoning_effort": ("none", "minimal", "low", "medium", "high", "xhigh"),
    "model_reasoning_summary": ("auto", "concise", "detailed", "none"),
    "model_verbosity": ("low", "medium", "high"),
    "color": ("auto", "always", "never"),
}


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


def parse(data):
    try:
        return validate(
            json.loads(
                strip_comments(data),
                object_pairs_hook=unique,
                parse_constant=reject_constant,
            )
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


def native_config_key(argument):
    """Accept scalar native overrides whose target is unambiguous and unmanaged."""
    key, equal, raw = argument.partition("=")
    if not equal or not re.fullmatch(r"[a-z][a-z0-9_]*", key):
        raise ValueError(
            "Ambiguous nested or quoted Codex config override in agents.codex.extra_args"
        )
    if key not in ("sandbox_mode", "approval_policy") and (
        key in {"model", "color", "cwd", "json", "add_dir", "permissions", "filesystem"}
        or key.startswith(
            (
                "model_",
                "profile",
                "sandbox",
                "session",
                "resource",
                "project_",
                "capture",
                "output",
                "history",
                "codex_",
                "cli_",
                "working_",
                "prompt",
                "instruction",
                "agent",
                "developer_instructions",
                "experimental_instructions",
                "system_prompt",
            )
        )
    ):
        raise ValueError(
            "Reserved Codex config override in agents.codex.extra_args; use the typed settings"
        )
    try:
        parsed = tomllib.loads(argument)
    except tomllib.TOMLDecodeError:
        # Codex also accepts plain scalar strings. Exclude ambiguous TOML constructs.
        if not re.fullmatch(r"[a-zA-Z0-9._:/-]+", raw):
            raise ValueError(
                "Ambiguous Codex config value in agents.codex.extra_args"
            ) from None
    else:
        if parsed.keys() != {key} or type(parsed[key]) not in (str, int, float, bool):
            raise ValueError("Only single scalar Codex config overrides are accepted")
    return key


def validate_extra_args(args):
    if not isinstance(args, list) or any(
        not isinstance(arg, str) or not arg or "\0" in arg for arg in args
    ):
        raise ValueError(
            "agents.codex.extra_args must be a list of nonempty argv strings"
        )
    reserved = {
        "--model",
        "--color",
        "--json",
        "--cd",
        "--add-dir",
        "--last",
        "--all",
        "--output-last-message",
        "--output-schema",
        "--image",
        "--help",
        "--version",
        "--ephemeral",
        "--profile",
        "--oss",
        "--local-provider",
        "--cwd",
        "--workdir",
        "--target",
        "--workspace",
        "--prompt",
        "--stdin",
        "--instructions",
    }
    aliases = {"-s": "--sandbox", "-a": "--ask-for-approval", "-c": "--config"}
    values = {"--sandbox", "--ask-for-approval", "--enable", "--disable", "--config"}
    policies = {
        "--sandbox",
        "--ask-for-approval",
        "--full-auto",
        "--dangerously-bypass-approvals-and-sandbox",
    }
    switches = {
        "--skip-git-repo-check",
        "--full-auto",
        "--dangerously-bypass-approvals-and-sandbox",
        "--search",
    }
    seen = set()
    features = {}
    config_keys = set()
    index = 0
    while index < len(args):
        arg = args[index]
        flag, equal, value = arg.partition("=")
        flag = aliases.get(flag, flag)
        if (
            not re.fullmatch(r"--[a-z][a-z0-9-]*", flag)
            or flag in reserved
            or flag.startswith(
                ("--model-", "--session", "--resume", "--config-", "--output-")
            )
        ):
            raise ValueError(
                "agents.codex.extra_args contains a reserved or ambiguous option; use typed settings and explicit native long options"
            )
        if flag in policies or flag == "--skip-git-repo-check":
            if flag in seen:
                raise ValueError(
                    "Duplicate Codex policy option in agents.codex.extra_args"
                )
            seen.add(flag)
        if flag in values:
            if not equal:
                index += 1
                if index >= len(args) or args[index].startswith("-"):
                    raise ValueError("Missing Codex extra_args option value")
                value = args[index]
            if not value:
                raise ValueError("Empty Codex extra_args option value")
            if flag == "--config":
                key = native_config_key(value)
                if key in config_keys:
                    raise ValueError(
                        "Duplicate Codex config override in agents.codex.extra_args"
                    )
                config_keys.add(key)
                policy_flag = {
                    "sandbox_mode": "--sandbox",
                    "approval_policy": "--ask-for-approval",
                }.get(key)
                if policy_flag:
                    if policy_flag in seen:
                        raise ValueError(
                            "Conflicting Codex sandbox or approval options in agents.codex.extra_args"
                        )
                    seen.add(policy_flag)
            if flag in ("--enable", "--disable"):
                if value in features:
                    raise ValueError("Duplicate or conflicting Codex feature options")
                features[value] = flag
        elif flag in switches and equal:
            raise ValueError(
                "Codex switch does not take a value in agents.codex.extra_args"
            )
        elif flag not in switches and not equal:
            raise ValueError(
                "Ambiguous native option in agents.codex.extra_args; use --option=value for an unknown value-taking option"
            )
        index += 1
    if (
        seen & {"--full-auto", "--dangerously-bypass-approvals-and-sandbox"}
        and len(seen & policies) > 1
    ):
        raise ValueError(
            "Conflicting Codex sandbox or approval options in agents.codex.extra_args"
        )
    for arg in args:
        arg.encode("utf-8")
    return tuple(args)


def validate(obj):
    if (
        not isinstance(obj, dict)
        or obj.get("type") != DEFAULTS["type"]
        or type(obj.get("version")) is not int
        or obj["version"] != DEFAULTS["version"]
    ):
        raise ValueError("Invalid configuration type or version")
    effective = merge(DEFAULTS, obj)
    options = effective["agents"]["codex"]
    catalog = options.pop("model_catalog")
    capture_metadata = options.pop("capture_metadata")
    extra_args = validate_extra_args(options.pop("extra_args"))
    git = effective["workflow"]["git"]
    if type(git) is not bool:
        raise ValueError("workflow.git must be a boolean")
    for key, value in options.items():
        if key in ("model", "model_reasoning_effort") and value is None:
            continue
        if key == "model":
            if not isinstance(value, str) or not re.fullmatch(
                r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}", value
            ):
                raise ValueError("Invalid Codex model")
        elif not isinstance(value, str) or value not in CHOICES[key]:
            raise ValueError(f"Unsupported Codex setting: {key}")
    if options["model"] is None and options["model_reasoning_effort"] is not None:
        raise ValueError("Native model requires native reasoning effort")
    orch = effective["orchestration"]
    bell = effective["notifications"]["bell"]
    notice = effective["notifications"]["broadcast"]
    cancel = effective["cancellation"]
    hours = catalog["cache_hours"]
    probe = effective["desktop_commander"]["readiness_probe"]
    for value, maximum in (
        (orch["host_max_parallel"], 999999999),
        (orch["probe_timeout_seconds"], 30),
        (hours, 8760),
    ):
        if type(value) is not int or not 1 <= value <= maximum:
            raise ValueError("Invalid integer handoff setting")
    if any(
        type(value) is not bool
        for value in (
            orch["live_inspect"],
            notice["show_full_prompt"],
            capture_metadata,
            notice["show_quota"],
            notice["enabled"],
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
    if capture_metadata and options["color"] == "always":
        raise ValueError("Forced color conflicts with JSON capture")
    return Settings(
        CodexSettings(
            **options, extra_args=extra_args, capture_metadata=capture_metadata
        ),
        OrchestrationSettings(**orch),
        NotificationSettings(bell=bell, broadcast=BroadcastSettings(**notice)),
        CancellationSettings(**cancel),
        CatalogSettings(hours),
        DesktopCommanderSettings(probe),
        tuple(sorted(set(obj.get("agents", {}).get("codex", {})) & options.keys())),
        git,
    )


def load():
    private = runtime_context.bind()
    try:
        directory = os.open(
            runtime_context.coordination_path("conf"), os.O_DIRECTORY | os.O_NOFOLLOW
        )
    except FileNotFoundError:
        if private:
            raise
        return Settings()
    try:
        try:
            fd = os.open(
                "few-chat2agent.jsonc",
                os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                dir_fd=directory,
            )
        except FileNotFoundError:
            return Settings()
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ValueError(
                    "Expected a regular, single-link handoff configuration file"
                )
            data = stream.read(65537)
            if len(data) > 65536:
                raise ValueError("Handoff configuration too large")
            return parse(data.decode("utf-8"))
    finally:
        os.close(directory)


def model_lines(settings):
    for key, entry in model_record(settings).items():
        label = "Model" if key == "model" else "Reasoning effort"
        source = entry["source"]
        line = f"{label}: {entry['configured'] or 'Unknown'} ({source})"
        if entry["configured"] is None:
            line += ". WARNING: OpenAI defaults may change and affect quotas."
        yield line


def serialize(settings):
    result = asdict(settings)
    del result["explicit"]
    result["type"] = DEFAULTS["type"]
    result["version"] = DEFAULTS["version"]
    codex = result.pop("codex")
    codex["extra_args"] = list(settings.codex.extra_args)
    codex["model_catalog"] = result.pop("model_catalog")
    result["agents"] = {"codex": codex}
    result["workflow"] = {"git": result.pop("git")}
    return result


def model_record(settings, observed=None):
    options = dict(settings.codex.options())
    observed = observed or {}
    return {
        key: {
            "configured": options.get(key),
            "observed": observed.get(key),
            "source": (
                "native configuration unknown"
                if options.get(key) is None
                else "conf/few-chat2agent.jsonc"
                if key in settings.explicit
                else "application default"
            ),
            "observed_source": "session turn_context (first turn)"
            if observed.get(key)
            else None,
        }
        for key in ("model", "model_reasoning_effort")
    }


def valid_model_record(record):
    if not isinstance(record, dict) or record.keys() != {
        "model",
        "model_reasoning_effort",
    }:
        return False
    for key, entry in record.items():
        if not isinstance(entry, dict) or entry.keys() != {
            "configured",
            "observed",
            "source",
            "observed_source",
        }:
            return False
        if entry["source"] not in (
            ("conf/few-chat2agent.jsonc", "application default")
            if entry["configured"] is not None
            else ("native configuration unknown",)
        ):
            return False
        if (
            entry["source"] == "application default"
            and entry["configured"] != CODEX_DEFAULTS[key]
        ):
            return False
        if entry["observed_source"] != (
            "session turn_context (first turn)"
            if entry["observed"] is not None
            else None
        ):
            return False
        if (
            key == "model_reasoning_effort"
            and entry["configured"] is not None
            and entry["configured"] not in CHOICES[key]
        ):
            return False
        for field in ("configured", "observed"):
            value = entry[field]
            if value is not None and (
                not isinstance(value, str)
                or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}", value)
            ):
                return False
    return (
        record["model"]["configured"] is not None
        or record["model_reasoning_effort"]["configured"] is None
    )


def model_summary(record):
    model = record["model"]
    effort = record["model_reasoning_effort"]
    name = model["configured"] or model["observed"] or "native default"
    reasoning = effort["configured"] or effort["observed"]
    native = (model["configured"] is None and model["observed"] is not None) or (
        effort["configured"] is None and effort["observed"] is not None
    )
    details = [value for value in (reasoning, "native" if native else None) if value]
    summary = f"model: {name}"
    if details:
        summary += f" ({', '.join(details)})"
    if any(entry["configured"] is None for entry in record.values()):
        summary += " | WARNING: OpenAI defaults may change and affect quotas."
    return summary
