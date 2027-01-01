"""Fixed execution boundary. Fixtures can inject a backend at this lookup."""

from inspect import signature

from few_chat2agent.shared.config.backends import validate_backend
from few_chat2agent.shared.contracts.capabilities import Capability
from few_chat2agent.worker.engines import null
from few_chat2agent.worker.engines.codex import backend as codex

_BACKENDS = {codex.identifier: codex, null.identifier: null}
_CORE = {
    "prepare_environment": (0,),
    "require_scope_settings": (2,),
    "executable": (0,),
    "command": (5, "scoped", "settings"),
    "execute": (7,),
}
_HELPERS = {
    Capability.SESSION: {
        "verify_resume": (2,),
        "confirmed_session": (2,),
        "quota_resume_command": (4,),
    },
    Capability.EXECUTION_METADATA: {
        "capture_enabled": (1,),
        "verify_command": (4,),
        "without_capture": (1,),
        "notice_fields": (1,),
    },
    Capability.MODEL_CATALOG: {
        "catalog": (1,),
        "catalog_view": (3,),
        "native_snapshot": (2,),
        "validate_state": (1,),
        "updated_state": (3,),
        "render_service": (3,),
        "banner": (0,),
        "valid_model_record": (1,),
        "model_record": (2,),
        "compatible_models": (2,),
        "model_summary": (1,),
        "fresh_observation": (3, "resume"),
    },
    Capability.QUOTA: {
        "fetch": (2, "collect", "cwd"),
        "recovery": (6, "diagnose"),
    },
}


def _require(owner, name, count, *keywords):
    operation = getattr(owner, name, None)
    try:
        if not callable(operation):
            raise TypeError
        signature(operation).bind(*([None] * count), **dict.fromkeys(keywords))
    except (TypeError, ValueError) as error:
        raise ValueError(
            f"Missing or incompatible backend operation: {name}"
        ) from error


def get_backend(identifier):
    validate_backend(identifier)
    backend = _BACKENDS.get(identifier)
    if backend is None or getattr(backend, "identifier", None) != identifier:
        raise ValueError("Execution backend unavailable")
    declared = getattr(backend, "capabilities", None)
    if (
        not isinstance(declared, list)
        or any(not isinstance(item, Capability) for item in declared)
        or len(set(declared)) != len(declared)
    ):
        raise ValueError("Invalid execution backend capabilities")
    for name, shape in _CORE.items():
        _require(backend, name, *shape)
    for capability in declared:
        helper = getattr(backend, capability.value, None)
        for name, shape in _HELPERS[capability].items():
            _require(helper, name, *shape)
    if Capability.EXECUTION_METADATA in declared:
        _require(backend, "execute", 7, "on_provisional", "expected_session")
    return backend


def capabilities(identifier):
    return list(get_backend(identifier).capabilities)


def catalog(identifier, path):
    backend = get_backend(identifier)
    if Capability.MODEL_CATALOG not in backend.capabilities:
        return {"backend": identifier, "available": False, "snapshot": None}
    return backend.model_catalog.catalog(path)
