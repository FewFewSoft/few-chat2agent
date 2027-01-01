"""Verify the frozen capture policy against the selected backend."""

from dataclasses import replace

from few_chat2agent.shared.config.backends import NULL
from few_chat2agent.shared.config.common import batch_backend
from few_chat2agent.worker.engines import handoff_config
from few_chat2agent.worker.engines.backends import Capability, get_backend


def recovery_snapshot(settings, cap, backends=None):
    backend = get_backend(
        batch_backend(settings, backends.values() if backends else None)
    )
    if backend.identifier == NULL:
        capture = False
    elif Capability.EXECUTION_METADATA not in backend.capabilities:
        raise ValueError("Backend does not support batch capture")
    else:
        capture = backend.execution_metadata.capture_enabled(
            replace(settings, backend=backend.identifier)
        )
    if type(capture) is not bool:
        raise ValueError("Invalid backend capture policy")
    return dict(
        type="few-chat2agent.batch-recovery-settings",
        version=1,
        host_cap=cap,
        capture_metadata=capture,
        model_explicit=list(settings.explicit),
    )


def valid_recovery(settings, recovery, backends):
    if (
        not isinstance(recovery, dict)
        or type(recovery.get("version")) is not int
        or type(recovery.get("host_cap")) is not int
        or type(recovery.get("capture_metadata")) is not bool
        or not handoff_config.valid_explicit(settings, recovery.get("model_explicit"))
    ):
        return False
    frozen = replace(settings, explicit=tuple(recovery["model_explicit"]))
    return recovery == recovery_snapshot(
        frozen, settings.orchestration.host_max_parallel, backends
    )
