"""Probe Codex capabilities and assemble execution arguments."""

import os
import re
import signal
import subprocess
import tempfile
import time

from few_chat2agent.shared import runtime as runtime_context
from few_chat2agent.shared.launch_gate import LaunchCancellation, launch_gate
from few_chat2agent.worker.engines import handoff_config
from few_chat2agent.worker.engines.codex import settings as codex_settings
from few_chat2agent.worker.handoff_process import (
    POLL_INTERVAL,
    SIGNAL_GRACE,
    send_group,
)


def probe(command, project, env, cancelled, timeout):
    if runtime_context.bind() is not None:
        raise ValueError("Private probes require a fake implementation")
    try:
        with tempfile.TemporaryFile(
            dir=getattr(cancelled, "directory", None)
            or runtime_context.coordination_path("tmp", write=True)
        ) as output:
            with launch_gate(cancelled) as admitted:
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
                if isinstance(cancelled, LaunchCancellation)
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
    for key, value in codex_settings.native(settings).options():
        if value is None:
            continue
        if key.startswith("model_"):
            prefix.extend(["-c", f'{key}="{value}"'])
        else:
            prefix.extend(["--" + key, value])
    prefix.extend(
        arg
        for arg in codex_settings.native(settings).extra_args
        if arg != "--skip-git-repo-check"
    )
    return prefix


def require_scope_settings(settings, scoped):
    if (
        scoped
        and "--skip-git-repo-check" not in codex_settings.native(settings).extra_args
    ):
        raise ValueError(
            "Restricted write scopes require --skip-git-repo-check in agents.codex.extra_args"
        )


def codex_command(
    executable, project, resume, env, cancelled, *, scoped=False, settings=None
):
    if settings is None:
        settings = handoff_config.load()
    require_scope_settings(settings, scoped)
    timeout = settings.orchestration.probe_timeout_seconds
    capture = False
    if codex_settings.capture_enabled(settings) and not cancelled():
        help_args = [executable, "exec", *(["resume"] if resume else []), "--help"]
        help_text = probe(help_args, project, env, cancelled, timeout) or b""
        capture = bool(re.search(rb"\s--json(?:\s|$)", help_text))
    return expected_command(executable, resume, capture, settings), capture


def expected_command(executable, resume, capture, settings):
    flags = []
    if "--skip-git-repo-check" in codex_settings.native(settings).extra_args:
        flags.append("--skip-git-repo-check")
    if capture:
        flags.append("--json")
    return _exec_args(_prefix(executable, settings), resume, flags)


def quota_resume_command(command, resume, session, settings):
    """Require the original captured command and retain its frozen options."""
    if (
        not isinstance(command, list)
        or not command
        or not isinstance(command[0], str)
        or not command[0]
        or session is None
        or not codex_settings.capture_enabled(settings)
    ):
        raise ValueError("Invalid quota continuation")
    if expected_command(command[0], resume, True, settings) != command:
        raise ValueError("Quota continuation differs from frozen Codex settings")
    return expected_command(command[0], session, True, settings)
