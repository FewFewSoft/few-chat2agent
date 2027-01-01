"""Shared supervisor prompt and execution checks."""

import json

from few_chat2agent.shared import resources
from few_chat2agent.shared.contracts.task_result import RunResult
from few_chat2agent.worker.engines.backends import Capability
from few_chat2agent.worker.engines.results import valid_execution_result


def supports_resume(backend):
    return (
        Capability.SESSION in backend.capabilities
        and Capability.EXECUTION_METADATA in backend.capabilities
    )


def workflow_policy(settings):
    if settings.git:
        return (
            b"\nWorkflow policy: perform Git operations only within the authorized scope "
            b"and with the necessary human authorization. More restrictive task instructions prevail.\n"
        )
    return (
        b"\nWorkflow policy: do not perform Git operations or inspect Git metadata.\n"
    )


def repository_scope(project, snapshot):
    external = {
        path: record["mode"]
        for path, record in snapshot["roots"].items()
        if path != str(project)
    }
    scopes = resources.scopes_for(project, snapshot)
    scoped = ""
    if scopes != ["/"]:
        scoped = (
            "\nPrimary project write scopes: "
            + json.dumps(scopes)
            + ". Read context is the whole primary project. Write only within the "
            "declared directories. Create missing ancestor directories only as "
            "needed to reach a declared directory, accepting directories already "
            "created by another task. Root file edits, other ancestor changes, and "
            "shared Git metadata require a whole-project reservation. Do not run "
            "Git commands or discovery, or write through aliases outside the "
            "declared directories."
        )
    return (
        "\n\nRepository access for this mission (canonical paths and modes): "
        + json.dumps(external, sort_keys=True)
        + "\nSelected HOME repository names (name to canonical path): "
        + json.dumps(snapshot["bindings"], sort_keys=True)
        + "\nUse only the primary project and the listed external repositories. "
        "RO permits inspection only. RW permits edits within the task scope. "
        "For nested handoffs, "
        "choose a primary project within the current writable scope and pass each "
        "external dependency by its worker HOME directory name with --repo-ro or --repo-rw "
        "(batch: repositories_ro or repositories_rw). Stay within the current access "
        "scope and report missing repositories. "
        "This scope also applies when continuing earlier work." + scoped
    ).encode("utf-8")


def verify_snapshot(project, snapshot, message):
    repositories = {
        name: snapshot["roots"][path]["mode"]
        for name, path in snapshot["bindings"].items()
    }
    current = resources.task_snapshot(
        project, repositories, write_scopes=resources.scopes_for(project, snapshot)
    )
    if not resources.verify_snapshot(snapshot, current):
        raise ValueError(message)


def checked_execution(backend, *args, **kwargs):
    result = backend.execute(*args, **kwargs)
    if not isinstance(result, RunResult) or not valid_execution_result(
        result, backend.identifier
    ):
        raise ValueError("Invalid execution result or backend identity mismatch")
    if result.functional is not None and not supports_resume(backend):
        raise ValueError("Unexpected receipt without session capture")
    return result
