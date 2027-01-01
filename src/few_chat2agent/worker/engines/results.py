"""Validate native evidence against the backend selected for the execution."""

from few_chat2agent.shared.config.backends import NULL
from few_chat2agent.shared.contracts.task_result import valid_result
from few_chat2agent.shared.session_reservation import session_id
from few_chat2agent.worker.engines.backends import Capability, get_backend


def valid_execution_result(result, backend):
    if not valid_result(result, backend):
        return False
    if backend == NULL and (result.capture_failed or result.functional is not None):
        return False
    if result.model_settings is None:
        return True
    return valid_model_evidence(result.model_settings, backend)


def valid_model_evidence(record, backend):
    engine = get_backend(backend)
    return (
        Capability.MODEL_CATALOG in engine.capabilities
        and engine.model_catalog.valid_model_record(record) is True
    )


def confirmed_identity(backend, provisional, confirmed):
    if backend == NULL:
        return provisional is None and confirmed is None
    return session_id(confirmed) is not None and provisional == confirmed
