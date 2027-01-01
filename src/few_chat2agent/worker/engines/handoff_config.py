"""Combine shared handoff settings with the engine-specific configuration."""

from collections.abc import Mapping
from dataclasses import asdict, dataclass, field, replace
from types import MappingProxyType

from few_chat2agent.shared.config import common
from few_chat2agent.shared.config.backends import DEFAULT
from few_chat2agent.shared.config.bridges import DESKTOP, validate_bridge
from few_chat2agent.shared.config.common import (
    CancellationSettings,
    DesktopCommanderSettings,
    HistorySettings,
    MonitorSettings,
    NotificationSettings,
    OrchestrationSettings,
    read_document,
)
from few_chat2agent.worker.engines.codex import settings as codex_settings

AGENT_DEFAULTS = {codex_settings.identifier: codex_settings.CODEX_DEFAULTS}
DEFAULTS = {**common.DEFAULTS, "agents": AGENT_DEFAULTS}


@dataclass(frozen=True)
class Settings:
    agents: Mapping[str, object] = field(
        default_factory=lambda: {
            codex_settings.identifier: codex_settings.CodexSettings()
        }
    )
    orchestration: OrchestrationSettings = OrchestrationSettings()
    notifications: NotificationSettings = NotificationSettings()
    cancellation: CancellationSettings = CancellationSettings()
    desktop_commander: DesktopCommanderSettings = DesktopCommanderSettings()
    explicit: tuple[str, ...] = ()
    git: bool = False
    backend: str = DEFAULT
    history: HistorySettings = HistorySettings()
    bridge: str = DESKTOP
    null_only: bool = False
    monitor: MonitorSettings = MonitorSettings()

    def __post_init__(self):
        validate_bridge(self.bridge)
        object.__setattr__(self, "agents", MappingProxyType(dict(self.agents)))


def parse(data):
    return validate(common.decode(data))


def envelope(obj):
    if (
        not isinstance(obj, dict)
        or obj.get("type") != DEFAULTS["type"]
        or type(obj.get("version")) is not int
        or obj["version"] != DEFAULTS["version"]
    ):
        raise ValueError("Invalid configuration type or version")
    return common.merge(DEFAULTS, obj)


def validate(obj):
    effective = envelope(obj)
    identifier = codex_settings.identifier
    options = codex_settings.validate_options(effective["agents"][identifier])
    policy = common.validate_common(effective)
    return Settings(
        agents={identifier: options},
        explicit=codex_settings.explicit_keys(
            options, obj.get("agents", {}).get(identifier, {})
        ),
        **policy,
    )


def load():
    return validate(read_document())


def load_null_only():
    settings = load()
    if settings.backend != "null" or settings.bridge != "null":
        raise ValueError("Null-only lifecycle requires both null providers")
    return replace(settings, null_only=True)


def load_bridge():
    """Keep service diagnostics available when a native option is invalid."""
    return validate_bridge(envelope(read_document())["bridge"])


def serialize_execution(settings):
    """Keep the original frozen job envelope independent of bridge upgrades."""
    if settings.agents.keys() != AGENT_DEFAULTS.keys():
        raise ValueError("Invalid settings sections")
    return {
        "type": DEFAULTS["type"],
        "version": DEFAULTS["version"],
        "backend": settings.backend,
        "agents": {
            codex_settings.identifier: codex_settings.serialize_options(settings)
        },
        "history": asdict(settings.history),
        "orchestration": asdict(settings.orchestration),
        "notifications": asdict(settings.notifications),
        "cancellation": asdict(settings.cancellation),
        "desktop_commander": asdict(settings.desktop_commander),
        "workflow": {"git": settings.git},
    }


def serialize(settings):
    return {
        **serialize_execution(settings),
        "bridge": settings.bridge,
        "monitor": asdict(settings.monitor),
    }


def valid_explicit(settings, explicit):
    return codex_settings.valid_explicit(settings, explicit)
