"""Codex execution operations and informational capabilities."""

import os
import shutil
from types import SimpleNamespace

from few_chat2agent.shared.contracts.capabilities import Capability
from few_chat2agent.shared.contracts.quota import RecoveryReset
from few_chat2agent.worker.engines.codex import (
    codex_adapter,
    codex_notice,
    env,
    quota_display,
    quota_evidence,
)
from few_chat2agent.worker.engines.codex import model_catalog as catalog_store
from few_chat2agent.worker.engines.codex import settings as codex_settings
from few_chat2agent.worker.engines.codex.codex_adapter import (
    require_scope_settings as require_scope_settings,
)
from few_chat2agent.worker.engines.codex.codex_sessions import (
    verify_resume as verify_resume,
)
from few_chat2agent.worker.engines.codex.execution import (
    confirmed_session as confirmed_session,
)
from few_chat2agent.worker.engines.codex.execution import execute as execute

command = codex_adapter.codex_command
identifier = codex_settings.identifier
capabilities = list(Capability)


def prepare_environment():
    env.load_toolchain(quiet=True)


def without_capture(command):
    command.remove("--json")


def compatible_models(record, settings):
    if not codex_settings.valid_model_record(record):
        return False
    expected = codex_settings.model_record(settings)
    return all(
        entry["configured"] == expected[key]["configured"]
        and entry["source"] == expected[key]["source"]
        and (
            entry["configured"] is None
            or entry["observed"] in (None, entry["configured"])
        )
        for key, entry in record.items()
    )


def executable():
    path = shutil.which(identifier)
    return os.path.abspath(path) if path else None


def verify_command(argv, resume, capture, settings):
    if settings.backend != identifier:
        raise ValueError("Execution backend identity mismatch")
    if not isinstance(argv, list) or not argv or not isinstance(argv[0], str):
        raise ValueError("Invalid pane command")
    if (
        type(capture) is not bool
        or capture
        and not codex_settings.capture_enabled(settings)
    ):
        raise ValueError("Invalid execution capture settings")
    if resume is not None and not capture:
        raise ValueError("Session resume requires JSON capture")
    expected = codex_adapter.expected_command(argv[0], resume, capture, settings)
    if argv != expected or executable() != argv[0]:
        raise ValueError("Execution command differs from frozen Codex settings")


def fresh_observation(metadata, project, started, *, resume=None):
    """Use confirmed capture to identify a fresh session's first turn."""
    if resume:
        return {}
    from few_chat2agent.worker.engines.codex.codex_sessions import (
        fresh_session_parameters,
    )

    try:
        session, _ = quota_evidence.capture_evidence(metadata)
        if session:
            return fresh_session_parameters(session, started, project)
    except (OSError, ValueError, RecursionError):
        pass
    return {}


def catalog(path):
    current = catalog_store.load_state(path)["current"]
    return {
        "backend": identifier,
        "available": current is not None,
        "snapshot": current,
    }


session = SimpleNamespace(
    verify_resume=verify_resume,
    confirmed_session=confirmed_session,
    quota_resume_command=codex_adapter.quota_resume_command,
)
execution_metadata = SimpleNamespace(
    capture_enabled=codex_settings.capture_enabled,
    verify_command=verify_command,
    without_capture=without_capture,
    notice_fields=codex_notice.notice_fields,
)
model_catalog = SimpleNamespace(
    catalog_view=catalog_store.catalog_view,
    native_snapshot=catalog_store.native_snapshot,
    validate_state=catalog_store.validate_state,
    updated_state=catalog_store.updated_state,
    render_service=catalog_store.render_service,
    catalog=catalog,
    banner=catalog_store.banner,
    valid_model_record=codex_settings.valid_model_record,
    model_record=codex_settings.model_record,
    model_summary=codex_settings.model_selection,
    compatible_models=compatible_models,
    fresh_observation=fresh_observation,
)


def recovery(metadata, expected, cwd, env, started, finished, *, diagnose):
    evidence = quota_evidence.recovery(
        metadata, expected, cwd, env, started, finished, diagnose=diagnose
    )
    if evidence is None:
        return None
    session_id, reset = evidence
    return session_id, RecoveryReset(reset.deadline, reset.label)


quota = SimpleNamespace(fetch=quota_display.fetch, recovery=recovery)
