"""Standalone lifecycle notifications never confer managed execution authority."""

import json
import sys
import threading
import time
import uuid

from few_chat2agent.server.orchestration import intake
from few_chat2agent.shared import process_identity
from few_chat2agent.shared.contracts.quota import cache_stem, conclude, rows
from few_chat2agent.shared.notifications import terminal
from few_chat2agent.shared.notifications.duration import format_duration
from few_chat2agent.shared.notifications.labels import clean, task_label
from few_chat2agent.shared.session_reservation import session_id
from few_chat2agent.worker.engines import handoff_config
from few_chat2agent.worker.engines.backends import Capability, get_backend

_delivery = threading.Lock()


def refresh_usage(data, backend, project):
    if Capability.QUOTA not in backend.capabilities:
        return ()
    try:
        with _delivery:
            result = backend.quota.fetch(
                data / (cache_stem(backend.identifier) + ".json"),
                time.time(),
                collect=True,
                cwd=project,
            )
            now = time.time()
            return rows(conclude(result, now), now)
    except (OSError, ValueError, TypeError, RuntimeError):
        return ("Usage unavailable",)


def managed(store, attempt, phase):
    """Emit best-effort notices from committed state, outside the write transaction."""
    with store.snapshot() as db:
        row = db.execute(
            """SELECT a.state,t.project,t.backend,s.settings,s.direct,s.completed_at,
            s.snapshot,a.submission_id,t.id
            FROM attempts a JOIN submissions s ON s.id=a.submission_id
            JOIN tasks t ON t.submission_id=a.submission_id AND t.id=a.task_id WHERE a.id=?""",
            (attempt,),
        ).fetchone()
        state, project, backend, settings, direct, finished, manifest, batch, key = row
        active = count(db, time.time())
    settings = handoff_config.validate(json.loads(settings)).notifications
    mode = backend.capitalize()
    marker = "🚀 START"
    code = 0
    bell = False
    reminder = ()
    label = ""
    if phase == "START":
        task = next(task for task in json.loads(manifest)["tasks"] if task["id"] == key)
        label = " " + task_label(task["prompt"])
    elif state == "unknown":
        marker = "⚠ UNKNOWN"
        phase = "UNKNOWN"
    else:
        if state in ("warning", "partial"):
            marker = "⚠️ WARN"
            phase = "WARNING"
        elif state == "succeeded":
            marker = "✅ END"
        else:
            marker = "❌ ERROR"
            code = 1
        bell = settings.rings_for_task(in_batch=not direct)
        usage = refresh_usage(store.path.parent, get_backend(backend), project)
        if settings.broadcast.show_quota:
            reminder = usage
    identifier = batch if direct else attempt
    message = f"[{time.strftime('%H:%M:%S')}] 🤖 {active} {marker} {mode} [{clean(project, 80)}]{label} | task: {identifier}"
    terminal.deliver(
        message,
        phase,
        code,
        sys.stderr,
        bell=bell,
        reminder=reminder,
        broadcast=settings.broadcast.enabled,
    )
    if finished and not direct and settings.bell == "final":
        terminal.ring_completion()


def count(db, now):
    return (
        db.execute(
            """SELECT count(*) FROM notices WHERE finished IS NULL AND (manual=0 OR started>?)
    """,
            (now - 86400,),
        ).fetchone()[0]
        + db.execute(
            "SELECT count(*) FROM attempts WHERE state IN ('intent','running','unknown')"
        ).fetchone()[0]
    )


def start(store, request, load_settings):
    if not request.project.strip() or not request.label.strip():
        raise ValueError("Expected project and label")
    if request.manual and (request.pid is not None or request.session is not None):
        raise ValueError("Manual tasks cannot specify a runner")
    if (
        request.pid is not None
        and request.pid <= 0
        or request.session
        and not session_id(request.session)
    ):
        raise ValueError("Invalid process or session")
    if request.session and (
        not request.pid
        or Capability.SESSION not in get_backend(load_settings().backend).capabilities
    ):
        raise ValueError("Backend does not support session resume")
    identity = (
        process_identity.worker_identity(request.pid)
        if request.pid
        else {"boot_id": process_identity.boot_id().decode("ascii").strip()}
    )
    token = uuid.uuid4().hex
    project = clean(request.project, 80)
    label = task_label(request.label)
    with store.transaction() as db:
        db.execute(
            "INSERT INTO notices VALUES (?,?,?,?,?,NULL,NULL,NULL,?,?,?,?)",
            (
                token,
                request.manual,
                project,
                label,
                time.time(),
                request.pid,
                identity.get("start_ticks"),
                identity.get("boot_id"),
                request.session,
            ),
        )
        active = count(db, time.time())
    mode = "Manual" if request.manual else "Codex"
    message = f"[{time.strftime('%H:%M:%S')}] 🤖 {active} 🚀 START {mode} [{project}] — {label}"
    if not request.manual:
        message += f" | task: {token[:12]}"
        if request.session:
            message += f" | resume: {request.session}"
    return dict(type="few-chat2agent.notice", version=1, id=token, message=message)


def end(store, token, request, load_settings):
    if request.warning and not request.manual or request.manual and request.metadata:
        raise ValueError("Invalid completion options")
    fields = []
    settings = load_settings() if not request.manual else None
    if request.metadata and settings:
        backend = get_backend(settings.backend)
        if Capability.EXECUTION_METADATA not in backend.capabilities:
            raise ValueError("Unexpected notification metadata")
        fields = backend.execution_metadata.notice_fields(request.metadata)
    with store.transaction() as db:
        row = db.execute(
            "SELECT project,started FROM notices WHERE id=? AND manual=? AND finished IS NULL",
            (token, request.manual),
        ).fetchone()
        if not row:
            raise intake.Conflict("Unknown or closed token for this mode")
        now = time.time()
        outcome = (
            "warning"
            if request.warning
            else "failed"
            if request.exit_code
            else "succeeded"
        )
        db.execute(
            "UPDATE notices SET finished=?,exit_code=?,outcome=? WHERE id=?",
            (now, request.exit_code, outcome, token),
        )
        active = count(db, now)
    marker = {"warning": "⚠️ WARN", "failed": "❌ ERROR", "succeeded": "✅ END"}[outcome]
    mode = "Manual" if request.manual else "Codex"
    message = f"[{time.strftime('%H:%M:%S')}] 🤖 {active} {marker} {mode} [{row[0]}] duration: {format_duration(now - row[1])}"
    if not request.manual:
        message += f" | task: {token[:12]}"
    if fields:
        message += " | " + " | ".join(fields)
    if settings:
        reminder = refresh_usage(store.path.parent, get_backend(settings.backend), None)
        if settings.notifications.broadcast.show_quota:
            message += "\n" + "\n".join(reminder)
    return dict(type="few-chat2agent.notice", version=1, id=token, message=message)
