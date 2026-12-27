"""Per-user task registry. Publish committed snapshots outside the mutation lock."""

import fcntl
import os
import re
import secrets
import shlex
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path

from few_chat2agent.notifications.duration import format_duration
from few_chat2agent.notifications.labels import LABEL_LIMIT as LABEL_LIMIT
from few_chat2agent.notifications.labels import clean, task_label
from few_chat2agent.notifications.terminal import deliver as deliver
from few_chat2agent.persistence.registry_store import (
    IncompatibleRegistry as IncompatibleRegistry,
)
from few_chat2agent.persistence.registry_store import (
    checked_open,
    locked_registry,
    notification_turn,
    registry_directory,
    registry_root,
    save,
)
from few_chat2agent.system import runtime_context
from few_chat2agent.system.process_identity import identity

# The bound checkout shares counts across remote sessions.

TTL = 24 * 60 * 60


def stale(task):
    if "finished" in task:
        return time.time() - task["finished"] >= TTL
    if task["mode"] == "Codex":
        return identity(task["pid"]) != task["identity"]
    return time.time() - task["started"] >= TTL


def managed_unfinished(task):
    return (
        task["mode"] == "Codex"
        and "finished" not in task
        and bool(task.get("supervised") or task.get("scope"))
    )


def unresolved(task):
    return bool(task.get("uncertain") or (managed_unfinished(task) and stale(task)))


def retained(task):
    # A supervisor can disappear between two identity probes. Retention of
    # unfinished supervised records must not depend on process liveness.
    return bool(task.get("uncertain") or managed_unfinished(task) or not stale(task))


class UnknownTask(ValueError):
    """END was requested for a token absent from the registry."""


@contextmanager
def transition(notify, delivery):
    previous = None
    try:
        with locked_registry(write=True) as (directory, state):
            if notify is not None:
                previous = delivery.enter_context(notification_turn(directory))
            yield directory, state
    finally:
        # Even a rejected transition must not let later messages overtake it.
        if previous is not None:
            fcntl.flock(previous, fcntl.LOCK_SH)


def start(
    project,
    label,
    *,
    pid=None,
    resume=None,
    show_full_prompt=False,
    inspect_command="",
    notify=None,
    scope=None,
    batch_id=None,
    supervised=False,
):
    """Return a token, calling notify after releasing the lock."""
    task = dict(
        started=time.time(),
        project=clean(project, 80),
        label=(display_label := task_label(label)),
        mode="Manual",
    )
    if pid is not None:
        if type(pid) is not int or pid <= 0:
            raise ValueError("Cannot identify Codex runner")
        stamp = identity(pid)
        if stamp is None:
            raise ValueError("Cannot identify Codex runner")
        task.update(mode="Codex", pid=pid, identity=stamp)
    if scope is not None:
        task.update(scope=scope, batch_id=batch_id)
    elif batch_id is not None:
        task["batch_id"] = batch_id
    if supervised:
        if pid is None:
            raise ValueError("A supervised task requires a runner identity")
        task["supervised"] = True
    if resume is not None:
        from few_chat2agent.integrations.codex.codex_sessions import session_id

        resume = session_id(resume)
        if resume is None:
            raise ValueError("Invalid resume session ID")
    full_prompt = label if show_full_prompt else None
    if inspect_command:
        args = shlex.split(inspect_command)
        if len(args) != 7:
            raise ValueError("Invalid inspection command")
        socket = Path(args[2])
        if (
            args[:2] != ["tmux", "-S"]
            or args[3:6] != ["attach", "-r", "-t"]
            or socket.parent.parent != runtime_context.coordination_path("tmp")
            or socket.name != "socket"
            or not re.fullmatch(
                r"few-chat2agent-inspect\.[A-Za-z0-9_]{8}", socket.parent.name
            )
            or args[-1] != socket.parent.name.replace(".", "-", 1)
            or inspect_command != shlex.join(args)
        ):
            raise ValueError("Invalid inspection command")
        full_prompt = (
            "Read-only inspection: " + inspect_command + "\n\n" + (full_prompt or "")
        )

    with ExitStack() as delivery:
        with transition(notify, delivery) as (directory, state):
            state = {key: value for key, value in state.items() if retained(value)}
            token = secrets.token_hex(16)
            while token in state:
                token = secrets.token_hex(16)
            state[token] = task
            save(directory, state)
        if notify is not None:
            suffix = ""
            if full_prompt is None:
                prefix = " — " if task["mode"] == "Manual" else " "
                suffix = prefix + display_label
            if task["mode"] == "Codex":
                display_id = token if task.get("scope") else token[:12]
                suffix += f" | task: {display_id}"
                if resume:
                    suffix += f" | resume: {resume}"
            notify(
                summary(state, "🚀 START", task) + suffix,
                "START",
                0,
                full_prompt=full_prompt,
                inspect_command=inspect_command,
                token=token,
            )
    return token


def completion_outcome(code, cancelled, manual_warning, batch_result):
    if cancelled:
        return "cancelled"
    if manual_warning:
        return "warning"
    if code != 0:
        return "failed"
    if batch_result is not None:
        return batch_result.lower()
    return "succeeded"


def end(
    token,
    code,
    *,
    metadata=None,
    quota_enabled=False,
    notify=None,
    codex_cwd=None,
    cancelled=False,
    uncertain=False,
    model_record=None,
    manual=False,
    manual_warning=False,
    batch_result=None,
):
    """Record confirmed termination or durable uncertainty before notification."""
    if not re.fullmatch("[0-9a-f]{32}", token) or type(code) is not int or code < 0:
        raise ValueError("Invalid token or exit code")
    if code > 255:
        raise ValueError("Exit code must be 0..255")
    fields = []
    quota_home = None
    if notify is not None:
        if metadata:
            from few_chat2agent.integrations.codex.codex_notice import notice_fields

            fields = notice_fields(metadata)
        if model_record is not None:
            from few_chat2agent.config.handoff_config import model_summary

            fields.insert(0, model_summary(model_record))
        if quota_enabled:
            try:
                quota_home = Path(
                    os.environ.get("CODEX_HOME") or Path.home() / ".codex"
                ).expanduser()
                if codex_cwd is not None:
                    quota_home = codex_cwd / quota_home
                quota_home = quota_home.absolute()
            except (OSError, RuntimeError, ValueError):
                pass

    with ExitStack() as delivery:
        with transition(notify, delivery) as (directory, state):
            if token not in state or "finished" in state[token]:
                raise UnknownTask("Unknown or expired token")
            if manual_warning or manual:
                target = state[token]
                if (
                    target["mode"] != "Manual"
                    or any(
                        target.get(key)
                        for key in (
                            "scope",
                            "supervised",
                            "cancelled",
                            "uncertain",
                            "abort",
                        )
                    )
                    or cancelled
                    or uncertain
                ):
                    raise ValueError("Manual END requires an unmanaged manual task")
            if state[token].get("uncertain"):
                raise UnknownTask("Task termination remains unconfirmed")
            # Preserve the END target long enough to finish it, even if stale.
            task = state.pop(token)
            state = {key: value for key, value in state.items() if retained(value)}
            if task.get("scope") or task.get("supervised") or uncertain:
                if task.get("pid") != os.getpid() or stale(task):
                    raise ValueError(
                        "Only the registered supervisor can finish a managed task"
                    )
                if task.get("abort") and not uncertain:
                    code = 130
                    cancelled = True
            task.update(exit_code=code, cancelled=cancelled, uncertain=uncertain)
            if uncertain:
                mark_quota_wait_cancelled(task)
            else:
                task.pop("quota_wait", None)
                task["finished"] = time.time()
                task["outcome"] = completion_outcome(
                    code, cancelled, manual_warning, batch_result
                )
            state[token] = task
            elapsed = max(0, int(time.time() - task["started"]))
            save(directory, state)
        if notify is not None:
            duration = format_duration(elapsed)
            phase = "UNKNOWN" if uncertain else "END"
            if not uncertain and not cancelled:
                if manual_warning or (
                    code == 0 and batch_result in ("WARNING", "PARTIAL")
                ):
                    phase = "WARNING"
                elif (
                    code == 0
                    and batch_result is not None
                    and batch_result != "SUCCEEDED"
                ):
                    phase = "ERROR"
            marker = (
                "⚠ UNKNOWN"
                if phase == "UNKNOWN"
                else "⚠️ WARN"
                if phase == "WARNING"
                else "❌ ERROR"
                if phase == "ERROR" or code != 0
                else "✅ END"
            )
            if task["mode"] == "Codex":
                display_id = token if task.get("scope") else token[:12]
                suffix = " " + " | ".join(
                    [f"duration: {duration}", f"task: {display_id}", *fields]
                )
            else:
                suffix = f" ({duration})"
            if not uncertain and not cancelled and code == 0 and batch_result not in (
                None, "SUCCEEDED"
            ):
                suffix += f" | outcome: {batch_result}"
            reminder = ()
            if quota_enabled and task["mode"] == "Codex" and not uncertain:
                reminder = ("Codex usage: unavailable",)
                if quota_home is not None:
                    try:
                        from few_chat2agent.integrations.codex.quota_display import (
                            quota_reminder,
                        )

                        with registry_directory(write=True) as cache_dir:
                            cache_lock = checked_open(
                                cache_dir, "quota.lock", os.O_RDWR, create=True
                            )
                            try:
                                fcntl.flock(cache_lock, fcntl.LOCK_EX)
                                cache = Path(f"/proc/self/fd/{cache_dir}/quota.json")
                                reminder = quota_reminder(quota_home, cache)
                            finally:
                                os.close(cache_lock)
                    except Exception:
                        # Optional session data must never prevent END delivery.
                        pass
            notify(
                summary(state, marker, task) + suffix,
                phase,
                code,
                reminder=reminder,
            )
    return code


def status():
    """Return active and unresolved tasks, plus the excluded stale count."""
    if not registry_root().exists() and not registry_root().is_symlink():
        return None
    with locked_registry(write=False) as (_, state):
        unfinished = [task for task in state.values() if "finished" not in task]
        active = [task for task in unfinished if retained(task)]
        return active, len(unfinished) - len(active)


def summary(state, marker, task):
    mode = "ChatGPT" if task["mode"] == "Manual" else task["mode"]
    return (
        f"[{time.strftime('%H:%M:%S')}] 🤖 {sum('finished' not in entry for entry in state.values())} {marker} "
        f"{mode} [{task['project']}]"
    )


def begin_quota_wait(token):
    with locked_registry(write=True) as (directory, state):
        task = state.get(token)
        if (
            not task
            or task["mode"] != "Codex"
            or stale(task)
            or "quota_wait" in task
            or task.get("abort")
            or task.get("uncertain")
            or "finished" in task
        ):
            raise UnknownTask("Task cannot enter quota wait")
        task["quota_wait"] = "waiting"
        save(directory, state)


def quota_wait(token, *, claim=False, cancel=False):
    if not re.fullmatch("[0-9a-f]{32}", token):
        raise ValueError("Invalid task ID")
    with locked_registry(write=claim or cancel) as (directory, state):
        task = state.get(token)
        if not task or task["mode"] != "Codex" or stale(task):
            return None
        if "finished" in task:
            return None
        if task.get("abort") or task.get("uncertain"):
            return "cancelled"
        phase = task.get("quota_wait")
        if cancel and mark_quota_wait_cancelled(task):
            save(directory, state)
        elif claim and phase in ("waiting", "cancelled"):
            del task["quota_wait"]
            save(directory, state)
        return phase


def mark_quota_wait_cancelled(task):
    if task.get("quota_wait") != "waiting":
        return False
    task["quota_wait"] = "cancelled"
    return True


def cancel_all_quota_waits():
    """Mark live pending waits under the same lock used to claim a retry."""
    with locked_registry(write=True) as (directory, state):
        count = 0
        for task in state.values():
            if (
                task.get("quota_wait") == "waiting"
                and task["mode"] == "Codex"
                and not stale(task)
                and mark_quota_wait_cancelled(task)
            ):
                count += 1
        if count:
            save(directory, state)
        return count
