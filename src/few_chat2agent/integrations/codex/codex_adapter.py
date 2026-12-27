"""Probe Codex capabilities and assemble execution arguments."""

import os
import re
import signal
import subprocess
import tempfile
import time

from few_chat2agent.config import handoff_config
from few_chat2agent.coordination import emergency_abort
from few_chat2agent.system import runtime_context
from few_chat2agent.system.handoff_process import (
    POLL_INTERVAL,
    SIGNAL_GRACE,
    send_group,
)


def probe(command, project, env, cancelled, timeout):
    if runtime_context.bind() is not None:
        raise ValueError("Private probes require a fake implementation")
    try:
        with tempfile.TemporaryFile(
            dir=runtime_context.coordination_path("tmp", write=True)
        ) as output:
            with emergency_abort.launch_gate(cancelled) as admitted:
                if not admitted:
                    return None
                child = subprocess.Popen(
                    command,
                    cwd=project,
                    env=env,
                    stdout=output,
                    stdin=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
            deadline = time.monotonic() + timeout
            escalation = (
                cancelled.escalation
                if isinstance(cancelled, emergency_abort.Cancellation)
                else None
            )
            while True:
                now = time.monotonic()
                exited = (
                    os.waitid(os.P_PID, child.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
                    is not None
                )
                if escalation and cancelled.requested():
                    live = escalation.step(now)
                    if exited and not live:
                        child.wait()
                        return None
                    if escalation.expired(now, SIGNAL_GRACE):
                        return None
                elif exited:
                    child.wait()
                    break
                elif cancelled() or now >= deadline:
                    send_group(child.pid, signal.SIGKILL)
                    child.wait(timeout=SIGNAL_GRACE)
                    return None
                time.sleep(POLL_INTERVAL)
            if child.returncode == 0:
                output.seek(0)
                return output.read(128 * 1024)
    except OSError:
        return None


def _exec_args(prefix, resume, flags):
    if resume is not None:
        if not isinstance(resume, str) or not re.fullmatch(
            r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", resume
        ):
            raise ValueError("Expected a resume session UUID")
        return [*prefix, "resume", *flags, resume, "-"]
    return [*prefix, *flags, "-"]


def _prefix(executable, settings):
    prefix = [executable, "exec"]
    # Parent-only options must precede the resume subcommand.
    for key, value in settings.codex.options():
        if value is None:
            continue
        if key.startswith("model_"):
            prefix.extend(["-c", f'{key}="{value}"'])
        else:
            prefix.extend(["--" + key, value])
    prefix.extend(
        arg for arg in settings.codex.extra_args if arg != "--skip-git-repo-check"
    )
    return prefix


def require_scope_settings(settings, scoped):
    if scoped and "--skip-git-repo-check" not in settings.codex.extra_args:
        raise ValueError(
            "Restricted write scopes require --skip-git-repo-check in agents.codex.extra_args"
        )


def codex_command(
    executable, project, resume, env, cancelled, *, scoped=False, settings=None
):
    if settings is None:
        settings = handoff_config.load()
    prefix = _prefix(executable, settings)
    flags = []
    timeout = settings.orchestration.probe_timeout_seconds
    skip_git = "--skip-git-repo-check" in settings.codex.extra_args
    require_scope_settings(settings, scoped)
    if skip_git:
        flags.append("--skip-git-repo-check")
    capture = False
    if settings.codex.capture_metadata and not cancelled():
        help_args = [executable, "exec", *(["resume"] if resume else []), "--help"]
        help_text = probe(help_args, project, env, cancelled, timeout) or b""
        capture = bool(re.search(rb"\s--json(?:\s|$)", help_text))
    if capture:
        flags.append("--json")
    return _exec_args(prefix, resume, flags), capture


def quota_resume_command(command, resume, session, settings=None):
    # Keep the original settings across quota waits and tmux serialization.
    end = len(command) - (2 if resume else 1)
    start = end
    while start > 2 and command[start - 1] in ("--json", "--skip-git-repo-check"):
        start -= 1
    prefix = command[: start - int(bool(resume))]
    flags = command[start:end]
    if session is None or len(prefix) < 2 or "--json" not in flags:
        raise ValueError("Invalid quota continuation")
    if settings is None:
        options = _command_options(prefix)
        options["extra_args"] = [flag for flag in flags if flag != "--json"]
        settings = handoff_config.validate(
            {
                "type": "few-chat2agent.config",
                "version": handoff_config.DEFAULTS["version"],
                "agents": {"codex": options},
            }
        )
    expected_flags = (
        ["--skip-git-repo-check"]
        if "--skip-git-repo-check" in settings.codex.extra_args
        else []
    )
    expected_flags.append("--json")
    expected_prefix = _prefix(prefix[0], settings)
    if _exec_args(expected_prefix, resume, expected_flags) != command:
        raise ValueError("Quota continuation differs from frozen Codex settings")
    return _exec_args(expected_prefix, session, expected_flags)


def _command_options(command):
    options = {"model": None, "model_reasoning_effort": None}
    for flag, value in zip(command[2::2], command[3::2]):
        if flag in ("--model", "--color"):
            options[flag[2:]] = value
        elif flag == "-c":
            key, _, raw = value.partition("=")
            if key in handoff_config.CHOICES:
                options[key] = raw.strip('"')
    return options


def command_model_settings(command, observed=None):
    return handoff_config.model_record(
        handoff_config.validate(
            {
                "type": "few-chat2agent.config",
                "version": handoff_config.DEFAULTS["version"],
                "agents": {"codex": _command_options(command)},
            }
        ),
        observed,
    )
