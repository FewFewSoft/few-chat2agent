"""Native Codex configuration and model provenance."""

import re
import tomllib
from dataclasses import asdict, dataclass
from typing import TypedDict

from few_chat2agent.shared.config.backends import CODEX
from few_chat2agent.shared.notifications.catalog import Selection, summary

identifier = CODEX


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


@dataclass(frozen=True)
class CatalogSettings:
    cache_hours: int = CODEX_DEFAULTS["model_catalog"]["cache_hours"]


@dataclass(frozen=True)
class CodexSettings:
    model: str | None = CODEX_DEFAULTS["model"]
    model_reasoning_effort: str | None = CODEX_DEFAULTS["model_reasoning_effort"]
    model_reasoning_summary: str = CODEX_DEFAULTS["model_reasoning_summary"]
    model_verbosity: str = CODEX_DEFAULTS["model_verbosity"]
    color: str = CODEX_DEFAULTS["color"]
    capture_metadata: bool = CODEX_DEFAULTS["capture_metadata"]
    extra_args: tuple[str, ...] = ("--skip-git-repo-check",)
    model_catalog: CatalogSettings = CatalogSettings()

    def options(self):
        values = asdict(self)
        del values["extra_args"]
        del values["capture_metadata"], values["model_catalog"]
        return tuple(sorted(values.items()))


CHOICES = {
    "model_reasoning_effort": ("none", "minimal", "low", "medium", "high", "xhigh"),
    "model_reasoning_summary": ("auto", "concise", "detailed", "none"),
    "model_verbosity": ("low", "medium", "high"),
    "color": ("auto", "always", "never"),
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


def validate_options(options):
    catalog = options.pop("model_catalog")
    capture_metadata = options.pop("capture_metadata")
    extra_args = validate_extra_args(options.pop("extra_args"))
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
    hours = catalog["cache_hours"]
    if type(hours) is not int or not 1 <= hours <= 8760:
        raise ValueError("Invalid integer handoff setting")
    if type(capture_metadata) is not bool:
        raise ValueError("Invalid boolean handoff setting")
    if capture_metadata and options["color"] == "always":
        raise ValueError("Forced color conflicts with JSON capture")
    return CodexSettings(
        **options,
        extra_args=extra_args,
        capture_metadata=capture_metadata,
        model_catalog=CatalogSettings(hours),
    )


def native(settings) -> CodexSettings:
    options = settings.agents.get(identifier)
    if not isinstance(options, CodexSettings):
        raise ValueError("Invalid native Codex settings")
    return options


def explicit_keys(options, supplied):
    return tuple(sorted(supplied.keys() & dict(options.options()).keys()))


def serialize_options(settings):
    options = asdict(native(settings))
    options["extra_args"] = list(options["extra_args"])
    return options


def model_lines(settings):
    for key, entry in model_record(settings).items():
        label = "Model" if key == "model" else "Reasoning effort"
        source = entry["source"]
        line = f"{label}: {entry['configured'] or 'Unknown'} ({source})"
        if entry["configured"] is None:
            line += ". WARNING: OpenAI defaults may change and affect quotas."
        yield line


def valid_explicit(settings, explicit):
    options = dict(native(settings).options())
    return (
        isinstance(explicit, list)
        and all(isinstance(key, str) and key in options for key in explicit)
        and explicit == sorted(set(explicit))
        and all(
            key in explicit or value == CODEX_DEFAULTS[key]
            for key, value in options.items()
        )
    )


def model_record(settings, observed=None):
    options = dict(native(settings).options())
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


def model_selection(record):
    model = record["model"]
    effort = record["model_reasoning_effort"]
    name = model["configured"] or model["observed"] or "native default"
    reasoning = effort["configured"] or effort["observed"]
    native = (model["configured"] is None and model["observed"] is not None) or (
        effort["configured"] is None and effort["observed"] is not None
    )
    warning = (
        "OpenAI defaults may change and affect quotas."
        if any(entry["configured"] is None for entry in record.values())
        else None
    )
    return Selection(name, reasoning, native, warning)


def model_summary(record):
    return summary(model_selection(record))


def capture_enabled(settings):
    return native(settings).capture_metadata
