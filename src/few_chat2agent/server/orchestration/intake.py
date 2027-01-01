"""Atomic batch admission. Pending rows remain reserved across service restarts."""

import hashlib
import json
from dataclasses import replace
from pathlib import Path

from few_chat2agent.server.persistence.control_plane import Store
from few_chat2agent.shared import resources
from few_chat2agent.shared.config.backends import NULL
from few_chat2agent.shared.config.common import batch_backend
from few_chat2agent.shared.contracts.intent import encode
from few_chat2agent.shared.contracts.manifest import (
    MAX_STATE,
    normalize_manifest,
    resolved_backends,
    union_resources,
)
from few_chat2agent.shared.session_reservation import session_id
from few_chat2agent.worker.engines import handoff_config
from few_chat2agent.worker.engines.backends import Capability, get_backend
from few_chat2agent.worker.engines.recovery_policy import recovery_snapshot


class Conflict(ValueError):
    pass


class Busy(ValueError):
    pass


class Uncertain(ValueError):
    pass


def reserve(db, identifier, requested):
    for path, mode, raw, barrier in db.execute(
        "SELECT scope, mode, identity, barrier_boot FROM claims"
    ):
        chain = json.loads(raw)
        if not resources.valid_identity(chain) or len(chain) != len(Path(path).parts):
            raise Uncertain("Unverified reservation")
        for name, record in requested.items():
            if resources.overlaps(Path(name), record["identity"], Path(path), chain):
                if barrier is not None:
                    raise Uncertain("Resource fenced")
                if mode == "rw" or record["mode"] == "rw":
                    raise Busy("Resource already reserved")
    for path, record in requested.items():
        chain = record["identity"]
        root = record.get("project", path)
        device, inode = chain[len(Path(path).parts) - len(Path(root).parts)]
        db.execute(
            "INSERT INTO claims VALUES (?, ?, ?, ?, ?, ?, ?, NULL)",
            (identifier, root, path, record["mode"], device, inode, json.dumps(chain)),
        )


def submission_digest(snapshot, conversation, direct, requested_session):
    return hashlib.sha256(
        encode([snapshot, conversation, direct, requested_session])
    ).hexdigest()


def submit(
    store: Store,
    identifier,
    manifest,
    conversation,
    load_settings,
    direct=False,
    requested_session=None,
):
    snapshot = normalize_manifest(manifest, None, snapshot=True)
    if (
        direct
        and len(snapshot["tasks"]) != 1
        or requested_session is not None
        and (not direct or not session_id(requested_session))
    ):
        raise ValueError("Invalid direct task")
    digest = submission_digest(snapshot, conversation, direct, requested_session)
    with store.transaction() as db:
        existing = db.execute(
            """SELECT request_digest, state, max_parallel FROM submissions
               JOIN batches USING(id) WHERE id = ?""",
            (identifier,),
        ).fetchone()
        if existing:
            if existing[0] != digest:
                raise Conflict("Submission ID already bound to different input")
            return existing[1:]
        if db.execute(
            "SELECT 1 FROM retired_batches WHERE id=?", (identifier,)
        ).fetchone():
            raise Conflict("Submission ID retired. Choose a new ID.")
        if db.execute(
            "SELECT 1 FROM attempts WHERE state='unknown' LIMIT 1"
        ).fetchone():
            raise Uncertain("Attempt reconciliation required")
        settings = load_settings()
        cap = settings.orchestration.host_max_parallel
        for (raw,) in db.execute(
            "SELECT recovery FROM submissions WHERE completed_at IS NULL"
        ):
            if not raw:
                raise Uncertain("Missing recovery policy")
            if json.loads(raw)["host_cap"] != cap:
                raise Busy("Active host capacity differs")
        backends = resolved_backends(settings, snapshot)
        selected = batch_backend(settings, backends.values())
        backend = get_backend(selected)
        if Capability.SESSION not in backend.capabilities and (
            selected != NULL or requested_session is not None
        ):
            raise ValueError("Backend lacks session support")
        recovery = recovery_snapshot(settings, cap, backends)
        if selected != NULL and not recovery["capture_metadata"]:
            raise ValueError("Batch capture required")
        frozen = handoff_config.serialize_execution(settings)
        groups = {}
        for task in snapshot["tasks"]:
            scopes = task.get("write_scopes")
            if (
                backend.require_scope_settings(
                    replace(settings, backend=selected), scopes not in (None, ["/"])
                )
                is not None
            ):
                raise ValueError("Invalid scope verification")
            repos = resources.repository_selection(
                task["repositories_ro"], task["repositories_rw"]
            )
            group = resources.task_snapshot(task["project"], repos, write_scopes=scopes)
            if task["project"] not in group["roots"]:
                raise ValueError("Project must be canonical")
            groups[task["id"]] = group
        if len(encode([snapshot, frozen, groups, recovery, backends])) > MAX_STATE:
            raise ValueError("Batch snapshot too large")
        requested = union_resources(groups)
        for group in groups.values():
            for root in map(Path, group["roots"]):
                if (
                    root == store.path.parent
                    or root in store.path.parents
                    or store.path.parent in root.parents
                ):
                    raise ValueError("Resource overlaps service storage")
        store.insert_batch(
            db,
            identifier,
            snapshot,
            frozen,
            digest=digest,
            conversation=conversation,
            resources=groups,
            recovery=recovery,
        )
        if (
            requested_session
            and db.execute(
                """SELECT 1 FROM submissions WHERE requested_session=? AND completed_at IS NULL
            UNION ALL SELECT 1 FROM session_leases WHERE session_id=?""",
                (requested_session, requested_session),
            ).fetchone()
        ):
            raise Busy("Session already reserved")
        db.execute(
            "UPDATE submissions SET direct=?,requested_session=? WHERE id=?",
            (direct, requested_session, identifier),
        )
        reserve(db, identifier, requested)
        return "pending", min(snapshot["max_parallel"], cap)
