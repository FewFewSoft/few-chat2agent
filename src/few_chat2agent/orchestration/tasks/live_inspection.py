"""Own the private tmux pane lifecycle and its completion evidence."""

import os
import shlex
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from few_chat2agent.config import handoff_config
from few_chat2agent.coordination import emergency_abort, project_lock
from few_chat2agent.coordination.resources import valid_snapshot_header
from few_chat2agent.integrations.codex.execution import CAPTURE_GRACE
from few_chat2agent.notifications.diagnostics import capture_error, quota_refusal
from few_chat2agent.persistence.json_records import read_json, read_text, write_state
from few_chat2agent.system.handoff_process import (
    DESCENDANT_GRACE,
    SIGNAL_GRACE,
    descendants_quiescent,
    enable_subreaper,
    handled_signals,
)


def abort_graces(settings=None):
    escalation = emergency_abort.Escalation(settings)
    return escalation.interrupt_grace, escalation.terminate_grace


def pane_worker(directory, execute_attempts):
    """Run inside tmux; the outer supervisor owns registry transitions."""
    launch = read_json(
        read_text(directory / "launch.json", limit=16 * 1024 * 1024, private=True)
    )
    if (
        not isinstance(launch, dict)
        or launch.keys() != {"type", "version", "args"}
        or launch["type"] != "few-chat2agent.pane-launch"
        or type(launch["version"]) is not int
        or launch["version"] != 1
    ):
        raise ValueError("Invalid pane launch record")
    command, project, capture, token, resume, snapshot, frozen, explicit = launch[
        "args"
    ]
    if not valid_snapshot_header(snapshot):
        raise ValueError("Invalid pane resource snapshot")
    settings = replace(handoff_config.validate(frozen), explicit=tuple(explicit))
    enable_subreaper()
    with handled_signals() as received:

        def cancellation_signal():
            if received():
                return received()
            try:
                return int((directory / "cancel").read_text())
            except (FileNotFoundError, ValueError):
                return 0

        cancelled: Callable[[], int] = cancellation_signal
        if token and emergency_abort.conversation():
            cancelled = emergency_abort.Cancellation(
                cancelled, token=token, settings=settings
            )

        def report_capture_error(reason):
            try:
                (directory / "capture-error").write_text(str(reason))
            except OSError:
                pass
            capture_error(reason)

        def report_quota_refusal(reason):
            try:
                (directory / "quota-refusal").write_text(reason)
            except OSError:
                pass
            quota_refusal(reason)

        quiescent = None
        try:
            # tmux closes inherited descriptors. The pane owns its host lease.
            with project_lock.host_execution(
                settings.orchestration.host_max_parallel
            ) as host_fds:
                try:
                    code = execute_attempts(
                        command,
                        Path(project),
                        os.environ,
                        directory / "task",
                        directory / "metadata" if capture else None,
                        cancelled,
                        directory / "session-id",
                        report_capture_error,
                        lock_fds=host_fds,
                        token=token,
                        resume=resume,
                        snapshot=snapshot,
                        report_quota_refusal=report_quota_refusal,
                        settings=settings,
                    ).exit_code
                finally:
                    quiescent = descendants_quiescent(cancelled)
        except project_lock.ProjectBusy as error:
            (directory / "admission-error").write_text(f"BUSY: {error}\n")
            code = project_lock.BUSY_EXIT
        except (OSError, ValueError) as error:
            print(f"Could not launch Codex: {error}", file=sys.stderr, flush=True)
            code = 127
        if quiescent is None:
            quiescent = descendants_quiescent(cancelled)
        if quiescent:
            (directory / "quiescent").touch()
        else:
            code = project_lock.UNKNOWN_EXIT
        result = directory / "status.tmp"
        result.write_text(f"{code}\n")
        result.replace(directory / "status")
    return code


def inspect(
    tmux,
    directory,
    name,
    project,
    command,
    capture,
    env,
    cancelled,
    token,
    resume,
    snapshot,
    settings,
):
    socket = directory / "socket"
    tmux = [tmux, "-S", str(socket)]
    stop_server = True
    write_state(
        directory / "launch.json",
        {
            "type": "few-chat2agent.pane-launch",
            "version": 1,
            "args": [
                command,
                str(project),
                capture,
                token,
                resume,
                snapshot,
                handoff_config.serialize(settings),
                settings.explicit,
            ],
        },
    )
    try:
        launched = subprocess.run(
            [
                *tmux,
                "-f",
                "/dev/null",
                "new-session",
                "-d",
                "-s",
                name,
                "-x",
                "120",
                "-y",
                "40",
                sys.executable,
                "-B",
                "-m",
                "few_chat2agent.orchestration.tasks.run_codex",
                "--tmux-worker",
                str(directory),
            ],
            env=env,
            timeout=4,
        )
        if launched.returncode:
            print("Could not start the tmux inspection session", file=sys.stderr)
            return 1
        print(f"FEW_CHAT2AGENT_TMUX_SESSION={name}", flush=True)
        print(f"Read-only inspection: {attachment(directory, name)}", flush=True)
        print(
            "Detach with Ctrl+B, then D; detaching does not stop the task.", flush=True
        )
        deadline = None
        while True:
            number = cancelled()
            if number and deadline is None:
                (directory / "cancel").write_text(str(number))
                grace = (
                    sum(abort_graces(settings))
                    if isinstance(cancelled, emergency_abort.Cancellation)
                    else 0
                )
                deadline = (
                    time.monotonic()
                    + grace
                    + SIGNAL_GRACE
                    + CAPTURE_GRACE
                    + DESCENDANT_GRACE
                    + 1
                )
            if deadline is not None and time.monotonic() >= deadline:
                if (
                    isinstance(cancelled, emergency_abort.Cancellation)
                    and cancelled.requested()
                ):
                    stop_server = False
                return 128 + number
            if (directory / "status").exists():
                admission_error = directory / "admission-error"
                if admission_error.is_file():
                    print(admission_error.read_text(), end="", file=sys.stderr)
                error = directory / "capture-error"
                if error.is_file():
                    capture_error(error.read_text())
                refusal = directory / "quota-refusal"
                if refusal.is_file():
                    quota_refusal(refusal.read_text())
                marker = directory / "session-id"
                if marker.is_file():
                    print(marker.read_text(), end="", flush=True)
                return (
                    128 + number if number else int((directory / "status").read_text())
                )
            active = subprocess.run(
                [*tmux, "has-session", "-t", f"={name}"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=2,
            )
            # Check again after has-session: a short mission may have just published.
            if active.returncode and not (directory / "status").exists():
                print(
                    "The tmux inspection session ended before reporting a Codex exit code",
                    file=sys.stderr,
                )
                return 128 + number if number else 1
            time.sleep(0.15)
    finally:
        try:
            if stop_server:
                subprocess.run(
                    [*tmux, "kill-server"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=2,
                )
        except (OSError, subprocess.TimeoutExpired):
            pass


def attachment(directory, name):
    return shlex.join(
        ["tmux", "-S", str(directory / "socket"), "attach", "-r", "-t", name]
    )
