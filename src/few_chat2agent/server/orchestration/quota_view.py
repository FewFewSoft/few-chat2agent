from pathlib import Path

from few_chat2agent.shared.contracts.monitor import QuotaView, format_quota
from few_chat2agent.shared.contracts.quota import (
    Availability,
    cache_stem,
)
from few_chat2agent.worker.engines import handoff_config
from few_chat2agent.worker.engines.backends import Capability, get_backend


def quota_view(now, data: Path):
    """Read the atomically published cache only; never collect or take a lock."""
    engine = ""
    try:
        backend = get_backend(handoff_config.load().backend)
        engine = backend.identifier.upper()
        if Capability.QUOTA not in backend.capabilities:
            return QuotaView(
                (Availability.ABSENT.value,), engine=engine, status=Availability.ABSENT
            )
        observation = backend.quota.fetch(
            data / (cache_stem(backend.identifier) + ".json"), now
        )
    except (OSError, RuntimeError, ValueError):
        return QuotaView(("Unavailable",), engine=engine)
    return format_quota(observation, now, engine)
