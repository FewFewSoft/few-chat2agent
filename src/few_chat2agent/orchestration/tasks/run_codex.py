"""Supervise a Codex handoff and optionally display it in an isolated tmux pane."""

import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path

from few_chat2agent.config import handoff_config
from few_chat2agent.coordination import emergency_abort, project_lock, task_registry
from few_chat2agent.coordination.session_reservation import SessionReservation
from few_chat2agent.integrations.codex.codex_adapter import (
    codex_command,
    command_model_settings,
    quota_resume_command,
    require_scope_settings,
)
from few_chat2agent.integrations.codex.execution import (
    cancelled_result,
    capture_error,
    confirmed_session,
    execute,
    preserve_session,
)
from few_chat2agent.integrations.codex.execution import (
    captured_functional as captured_functional,
)
from few_chat2agent.notifications.diagnostics import quota_refusal
from few_chat2agent.orchestration.recovery import quota_recovery
from few_chat2agent.orchestration.tasks.live_inspection import (
    abort_graces,
    attachment,
    inspect,
    pane_worker,
)
from few_chat2agent.orchestration.tasks.task_input import (
    task_from_prompt as task_from_prompt,
)
from few_chat2agent.persistence.json_records import read_text
from few_chat2agent.persistence.task_result import (
    FUNCTIONAL_PROMPT,
    RunResult,
    valid_result,
)
from few_chat2agent.system import runtime_context
from few_chat2agent.system.handoff_process import (
    child_snapshot,
    descendants_quiescent,
    enable_subreaper,
    handled_signals,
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
    scopes = project_lock.scopes_for(project, snapshot)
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
    current = project_lock.task_snapshot(
        project, repositories, write_scopes=project_lock.scopes_for(project, snapshot)
    )
    if not project_lock.verify_snapshot(snapshot, current):
        raise ValueError(message)


def execute_with_quota_recovery(
    command,
    project,
    env,
    task_file,
    metadata,
    cancelled,
    session_file=None,
    report_capture_error=capture_error,
    lock_fds=(),
    *,
    session_record=None,
    token=None,
    resume=None,
    snapshot=None,
    report_quota_refusal=quota_refusal,
    settings=None,
):
    reservation = SessionReservation()
    try:
        if resume is not None:
            if not metadata:
                report_capture_error("Session resume requires JSON capture")
                return RunResult("infrastructure_error", 2, stage="prepare")
            reservation.reserve(resume)
        result = _run_attempts(
            command,
            project,
            env,
            task_file,
            metadata,
            cancelled,
            session_file,
            report_capture_error,
            lock_fds,
            session_record,
            token,
            resume,
            snapshot,
            reservation,
            report_quota_refusal,
            settings,
        )
    except project_lock.ProjectBusy as error:
        print(f"BUSY: {error}", file=sys.stderr)
        return RunResult("busy", project_lock.BUSY_EXIT)
    except project_lock.ProjectUnknown:
        print("UNKNOWN: Session still fenced", file=sys.stderr)
        return RunResult("unknown", project_lock.UNKNOWN_EXIT, stage="admission")
    finally:
        quiet = False
        try:
            if reservation.identity:
                quiet = descendants_quiescent(cancelled)
        finally:
            reservation.close(quiet)
    if reservation.identity and not quiet:
        print("UNKNOWN: Session process tree not confirmed clear", file=sys.stderr)
        return RunResult(
            "unknown",
            project_lock.UNKNOWN_EXIT,
            process_exit=result.process_exit,
            signal=result.signal,
            stage="quiescence",
            capture_failed=result.capture_failed,
        )
    return result


def _run_attempts(
    command,
    project,
    env,
    task_file,
    metadata,
    cancelled,
    session_file,
    report_capture_error,
    lock_fds,
    session_record,
    token,
    resume,
    snapshot,
    reservation,
    diagnose,
    settings,
):
    if snapshot is not None:
        try:
            verify_snapshot(
                project, snapshot, "Repository resources changed before launch"
            )
        except (OSError, ValueError) as error:
            print(f"Few chat to agent: {error}", file=sys.stderr)
            return RunResult("infrastructure_error", 2, stage="launch")
    started = time.time()
    if metadata and not resume:
        # The tmux pane also reaches this point after host admission. Keep the
        # launch time available to its outer supervisor for observation only.
        try:
            with os.fdopen(
                os.open(
                    metadata.with_name("model-launch"),
                    os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                    0o600,
                ),
                "w",
                encoding="ascii",
            ) as stream:
                stream.write(str(started))
        except OSError:
            pass
    original = execute(
        command,
        project,
        env,
        task_file,
        metadata,
        cancelled,
        session_file,
        report_capture_error,
        lock_fds,
        session_record=session_record,
        reservation=reservation,
    )

    if session_record:
        confirmed = (
            reservation.identity
            and original.kind == "codex"
            and not original.capture_failed
            and confirmed_session(metadata, reservation.identity)
            and preserve_session(session_record, reservation.identity, ".session")
        )
        if not confirmed and original.functional is not None:
            original = replace(original, functional=None)

    if (
        resume
        and original.kind == "codex"
        and original.process_exit == 0
        and (original.capture_failed or not confirmed_session(metadata, resume))
    ):
        report_capture_error("Could not confirm the requested session")
        return RunResult(
            "infrastructure_error", 2, stage="handoff", capture_failed=True
        )

    if original.kind != "codex" or cancelled() or original.process_exit == 0:
        return original
    if not token or not metadata:
        diagnose("missing task registration or JSON capture")
        return original
    if original.capture_failed:
        diagnose("Codex JSON capture did not complete")
        return original
    if original.process_exit is None or original.process_exit < 0:
        diagnose("Codex did not return a positive exit status")
        return original
    evidence = quota_recovery.recovery(
        metadata, resume, project, env, started, time.time(), diagnose=diagnose
    )
    if not evidence:
        return original
    if not descendants_quiescent():
        diagnose("Codex descendants did not quiesce")
        return original
    if cancelled():
        return original
    session, reset = evidence
    reservation.reserve(session)
    continuation = task_file.with_name("continuation")
    retry_metadata = metadata.with_name("resume-metadata")
    retry_command = quota_resume_command(command, resume, session, settings)

    def prepare():
        if snapshot is not None:
            message = "Repository resources changed before quota recovery"
            try:
                verify_snapshot(project, snapshot, message)
            except (OSError, ValueError):
                diagnose(message)
                raise
        with os.fdopen(
            os.open(continuation, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb"
        ) as stream:
            stream.write(quota_recovery.CONTINUATION)
            if session_record:
                stream.write(FUNCTIONAL_PROMPT)
            if snapshot is not None:
                stream.write(repository_scope(project, snapshot) + b"\n")
            if settings is not None:
                stream.write(workflow_policy(settings))
        retry_metadata.touch(mode=0o600, exist_ok=False)

    record = (
        handoff_config.model_record(settings)
        if settings is not None
        else command_model_settings(command)
    )

    observation = fresh_observation(metadata, project, started, resume=resume)
    wait_record = (
        handoff_config.model_record(settings, observation)
        if settings is not None
        else command_model_settings(command, observation)
    )

    def notify(message, phase, code):
        task_registry.deliver(
            message
            + " | "
            + handoff_config.model_summary(wait_record if phase == "WAIT" else record),
            phase,
            code,
            sys.stdout,
            broadcast=(
                settings.notifications.broadcast.enabled
                if settings is not None
                else handoff_config.BroadcastSettings().enabled
            ),
        )

    try:
        state = quota_recovery.wait(token, reset, cancelled, notify, prepare)
    except (OSError, ValueError):
        diagnose("could not register the wait or prepare the continuation")
        return original
    if cancelled() or state == "cancelled":
        return cancelled_result(cancelled() or signal.SIGTERM, original.process_exit)
    if state != "waiting":
        diagnose("quota wait was not claimed for launch")
        return original
    notify(
        f"Resuming Codex session {session} after {reset.label} quota reset | task: {token}",
        "RESUME",
        0,
    )
    result = execute(
        retry_command,
        project,
        env,
        continuation,
        retry_metadata,
        cancelled,
        session_file,
        report_capture_error,
        lock_fds,
        reservation=reservation,
    )
    if result.kind == "cancelled":
        return result
    if (
        result.kind != "codex"
        or result.capture_failed
        or not confirmed_session(retry_metadata, session)
    ):
        report_capture_error("Could not confirm continuation of the original session")
        return original
    if session_record and not preserve_session(session_record, session, ".session"):
        result = replace(result, functional=None)
    return result


def fresh_observation(metadata, project, started, *, resume=None):
    """Use confirmed capture to identify a fresh session's first turn."""
    if resume:
        return {}
    from few_chat2agent.integrations.codex.codex_sessions import (
        fresh_session_parameters,
    )

    try:
        session, _ = quota_recovery.capture_evidence(metadata)
        if session:
            return fresh_session_parameters(session, started, project)
    except (OSError, ValueError, RecursionError):
        pass
    return {}


def completed_observation(metadata, project, resume, capture_failed):
    """Reject first-turn evidence after a resume or incomplete capture."""
    if not metadata or resume or capture_failed:
        return {}
    try:
        if any(
            metadata.with_name(name).exists()
            for name in ("resume-metadata", "capture-error")
        ):
            return {}
        started = float(
            read_text(metadata.with_name("model-launch"), limit=64, private=True)
        )
        return fresh_observation(metadata, project, started)
    except (OSError, ValueError):
        return {}


def supervise(
    project,
    resume,
    body,
    label,
    full,
    executable,
    tmux,
    cancelled,
    lock_fds,
    *,
    snapshot,
    session_record=None,
    batch=None,
    settings=None,
):
    if settings is None:
        settings = handoff_config.load()
    model_settings = handoff_config.model_record(settings)
    scope_id = emergency_abort.conversation()
    if scope_id:
        abort_graces(settings)
    scope = [scope_id, str(project)] if scope_id else None
    env = dict(os.environ)
    env["PATH"] = (
        str(Path(executable).parent) + os.pathsep + env.get("PATH", os.defpath)
    )
    registered_token = None
    result = RunResult("infrastructure_error", 1, stage="prepare")
    metadata = None
    capture_setup_failed = False
    fences = project_lock.ExecutionFences()
    fenced = False
    tmux_started = False

    def notify(message, phase, code, *, token=None, **details):
        nonlocal registered_token
        if token is not None:
            registered_token = token
        if phase == "START":
            message += " | " + handoff_config.model_summary(model_settings)
        task_registry.deliver(
            message,
            phase,
            code,
            sys.stderr if phase == "START" else sys.stdout,
            bell=settings.notifications.rings_for_task(in_batch=batch is not None),
            broadcast=settings.notifications.broadcast.enabled,
            **details,
        )

    prefix = "few-chat2agent-inspect." if tmux else "few-chat2agent."
    with tempfile.TemporaryDirectory(
        prefix=prefix, dir=runtime_context.coordination_path("tmp", write=True)
    ) as workdir:
        directory = Path(workdir)
        name = directory.name.replace(".", "-", 1)
        try:
            task_file = directory / "task"
            with os.fdopen(
                os.open(task_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb"
            ) as stream:
                stream.write(body)
                stream.write(repository_scope(project, snapshot))
                stream.write(workflow_policy(settings))
                stream.write(b"\n")
            if cancelled():
                result = cancelled_result(cancelled())
                return result
            try:
                task_registry.start(
                    project.name or "/",
                    label,
                    pid=os.getpid(),
                    resume=resume.lower() if resume else None,
                    show_full_prompt=full,
                    inspect_command=attachment(directory, name) if tmux else "",
                    notify=notify,
                    scope=scope,
                    batch_id=batch.name if batch else None,
                    supervised=True,
                )
                if scope:
                    cancelled = emergency_abort.Cancellation(
                        cancelled,
                        token=registered_token,
                        batch=batch,
                        settings=settings,
                    )
            except (OSError, ValueError, TypeError, KeyError) as error:
                print(f"Task registry: {error}", file=sys.stderr)
                if isinstance(error, task_registry.IncompatibleRegistry):
                    result = RunResult("infrastructure_error", 2, stage="admission")
                    return result
                if scope:
                    return result
            if not cancelled():
                fenced = True
                fences.arm(project_lock.execution_resources(snapshot["roots"]))
                command, capture = codex_command(
                    executable,
                    project,
                    resume,
                    env,
                    cancelled,
                    scoped=project_lock.scopes_for(project, snapshot) != ["/"],
                    settings=settings,
                )
                metadata = directory / "metadata" if capture else None
                if metadata:
                    try:
                        metadata.touch(mode=0o600, exist_ok=False)
                    except OSError as error:
                        capture_error(error)
                        command.remove("--json")
                        metadata = None
                        capture = False
                        capture_setup_failed = True
                if not cancelled():
                    if tmux:
                        tmux_started = True
                        code = inspect(
                            tmux,
                            directory,
                            name,
                            project,
                            command,
                            capture,
                            env,
                            cancelled,
                            registered_token,
                            resume,
                            snapshot,
                            settings,
                        )
                        result = RunResult("tmux", code)
                    else:
                        result = execute_with_quota_recovery(
                            command,
                            project,
                            env,
                            task_file,
                            metadata,
                            cancelled,
                            lock_fds=lock_fds,
                            session_record=session_record,
                            token=registered_token,
                            resume=resume,
                            snapshot=snapshot,
                            settings=settings,
                        )
            if result.kind != "unknown":
                number = cancelled()
                if number:
                    result = cancelled_result(
                        number,
                        result.process_exit,
                        capture_failed=result.capture_failed,
                    )
        except (OSError, ValueError, subprocess.TimeoutExpired) as error:
            print(f"Few chat to agent: {error}", file=sys.stderr)
            if result.kind != "unknown":
                try:
                    number = cancelled()
                except (OSError, ValueError):
                    number = 0
                result = (
                    cancelled_result(number)
                    if number
                    else RunResult(
                        "infrastructure_error",
                        2 if isinstance(error, ValueError) else 1,
                        stage="handoff",
                    )
                )
        finally:
            if fenced:
                try:
                    if descendants_quiescent(None if tmux else cancelled) and (
                        not tmux_started or (directory / "quiescent").is_file()
                    ):
                        fences.clear()
                    else:
                        raise project_lock.ProjectUnknown
                except (OSError, ValueError, project_lock.ProjectUnknown):
                    print(
                        "UNKNOWN: Codex process tree not confirmed clear; project fenced.",
                        file=sys.stderr,
                        flush=True,
                    )
                    observed = child_snapshot()
                    if observed:
                        print(
                            "Observed children: " + ", ".join(observed),
                            file=sys.stderr,
                            flush=True,
                        )
                    result = RunResult(
                        "unknown",
                        project_lock.UNKNOWN_EXIT,
                        process_exit=result.process_exit,
                        signal=int(result.signal) if result.signal else None,
                        stage="quiescence",
                        capture_failed=result.capture_failed,
                    )
                finally:
                    fences.close()
            model_settings = handoff_config.model_record(
                settings,
                completed_observation(metadata, project, resume, result.capture_failed),
            )
            if capture_setup_failed:
                result = replace(result, capture_failed=True, functional=None)
            if registered_token:
                try:
                    end_code = task_registry.end(
                        registered_token,
                        result.exit_code,
                        metadata=metadata,
                        notify=notify,
                        show_quota=settings.notifications.broadcast.show_quota,
                        codex_cwd=project,
                        model_record=model_settings,
                        cancelled=result.kind == "cancelled",
                        uncertain=result.kind == "unknown",
                        batch_result=(
                            result.functional["outcome"]
                            if valid_result(result) and result.functional is not None
                            else "FAILED"
                        )
                        if batch is not None
                        else None,
                    )
                    if end_code == 130 and result.exit_code != end_code:
                        result = cancelled_result(
                            signal.SIGINT,
                            result.process_exit,
                            capture_failed=result.capture_failed,
                        )
                except (OSError, ValueError, TypeError, KeyError) as error:
                    print(f"Task registry: {error}", file=sys.stderr)
            print(f"FEW_CHAT2AGENT_EXIT_CODE={result.exit_code}", flush=True)
    result = replace(result, model_settings=model_settings)
    return result


def run_task(
    task,
    reservation_fd,
    live,
    cancelled,
    *,
    batch_host_fds=None,
    repositories=None,
    snapshot=None,
    resource_fds=None,
    reserved_modes=None,
    session_record=None,
    write_scopes=None,
    batch=None,
    settings=None,
):
    if settings is None:
        settings = handoff_config.load()
    if cancelled():
        return cancelled_result(cancelled())
    if batch_host_fds is not None and (
        (reservation_fd is None and resource_fds is None) or live
    ):
        raise ValueError("Cooperative batch requires a direct project reservation")
    if reservation_fd is not None and batch_host_fds is None:
        try:
            project_lock.require_verified_execution_profile()
        except ValueError as error:
            print(error, file=sys.stderr)
            return RunResult("infrastructure_error", 2, stage="admission")
    if (runtime := runtime_context.bind()) is not None:
        runtime.project(task[0])
        if live or repositories or batch_host_fds is not None:
            raise ValueError("Unsupported private execution mode")
        return runtime.run(task, cancelled)
    executable = shutil.which("codex")
    if not executable:
        print("Codex not found in PATH", file=sys.stderr)
        return RunResult("infrastructure_error", 127, stage="launch")
    tmux = None
    if live:
        tmux = shutil.which("tmux")
        if not tmux:
            print("orchestration.live_inspect requires tmux in PATH", file=sys.stderr)
            return RunResult("infrastructure_error", 127, stage="launch")
    try:
        if snapshot is not None:
            write_scopes = project_lock.scopes_for(task[0], snapshot)
        require_scope_settings(settings, write_scopes not in (None, ["/"]))
        current = project_lock.task_snapshot(
            task[0], repositories, write_scopes=write_scopes
        )
        if snapshot is not None and not project_lock.verify_snapshot(snapshot, current):
            raise ValueError("Repository resources changed since the batch snapshot")
        snapshot = current
        cap = (
            settings.orchestration.host_max_parallel if batch_host_fds is None else None
        )
        with ExitStack() as held:
            lock_fds = held.enter_context(
                project_lock.project_execution(
                    task[0],
                    reservation_fd,
                    resources=project_lock.execution_resources(snapshot["roots"]),
                    resource_fds=resource_fds,
                    reserved_modes=reserved_modes,
                )
            )
            if batch_host_fds is not None:
                lock_fds = batch_host_fds
            elif not live:
                lock_fds += held.enter_context(project_lock.host_execution(cap))
            try:
                verify_snapshot(
                    task[0], snapshot, "Repository resources changed during admission"
                )
                enable_subreaper()
                return supervise(
                    *task,
                    os.path.abspath(executable),
                    tmux,
                    cancelled,
                    lock_fds,
                    snapshot=snapshot,
                    session_record=session_record,
                    batch=batch,
                    settings=settings,
                )
            except (OSError, ValueError) as error:
                print(f"Few chat to agent: {error}", file=sys.stderr)
                return RunResult("infrastructure_error", 2, stage="handoff")
    except project_lock.AdmissionTimeout as error:
        print(f"BUSY: {error}", file=sys.stderr)
        return RunResult("busy", project_lock.BUSY_EXIT)
    except project_lock.ProjectBusy as error:
        print(f"BUSY: already reserved or running: {error}", file=sys.stderr)
        return RunResult("busy", project_lock.BUSY_EXIT)
    except project_lock.ProjectUnknown as error:
        print(
            f"UNKNOWN: project fenced after unconfirmed execution: {error or task[0]}",
            file=sys.stderr,
        )
        return RunResult("unknown", project_lock.UNKNOWN_EXIT, stage="admission")
    except (OSError, ValueError) as error:
        print(f"Project lock: {error}", file=sys.stderr)
        return RunResult("infrastructure_error", 2, stage="admission")


def run_direct(task, repositories, write_scopes, settings):
    """Use the same task service as the batch worker under a direct supervisor."""
    with handled_signals() as cancelled:
        result = run_task(
            task,
            None,
            settings.orchestration.live_inspect,
            cancelled,
            repositories=repositories,
            write_scopes=write_scopes,
            settings=settings,
        )
    return result.exit_code


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--tmux-worker":
        sys.exit(pane_worker(Path(sys.argv[2]), execute_with_quota_recovery))
    print("Private tmux worker invocation required", file=sys.stderr)
    sys.exit(2)
