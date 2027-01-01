"""Supervise one admitted child and its optional native output parser."""

import os
import select
import signal
import subprocess
import sys
import time

from few_chat2agent.shared.contracts.task_result import (
    RunResult,
    cancelled_result,
)
from few_chat2agent.shared.launch_gate import LaunchCancellation, launch_gate
from few_chat2agent.shared.notifications.diagnostics import capture_error
from few_chat2agent.worker.handoff_process import (
    CAPTURE_GRACE,
    POLL_INTERVAL,
    SIGNAL_GRACE,
    send_group,
)


def run_child(
    identifier,
    command,
    project,
    env,
    stdin,
    cancelled,
    *,
    parser_command=None,
    observe=None,
    report_capture_error=capture_error,
):
    parser = None
    escalation = (
        cancelled.escalation if isinstance(cancelled, LaunchCancellation) else None
    )
    with stdin:
        try:
            with launch_gate(cancelled) as admitted:
                if not admitted:
                    child = None
                else:
                    child = subprocess.Popen(
                        command,
                        cwd=project,
                        env=env,
                        stdin=stdin,
                        stdout=subprocess.PIPE if parser_command else None,
                        start_new_session=True,
                    )
            if child is None:
                return cancelled_result(cancelled())
        except OSError as error:
            print(
                f"Could not launch {identifier}: {error}", file=sys.stderr, flush=True
            )
            return RunResult(
                "infrastructure_error",
                127 if isinstance(error, FileNotFoundError) else 126,
                stage="launch",
            )
    exit_deadline = None
    cancel_deadline = None
    cancel_complete = False
    drained = False
    capture_failed = False
    try:
        stdout = child.stdout
        if parser_command:
            if stdout is None:
                raise RuntimeError("Missing child capture pipe")
            reader = select.poll()
            reader.register(stdout, select.POLLIN)
            parser_args = parser_command()
            try:
                parser = subprocess.Popen(
                    parser_args, cwd=project, env=env, stdin=child.stdout
                )
            except OSError as error:
                report_capture_error(error)
                capture_failed = True
        while True:
            now = time.monotonic()
            # Keep the session leader unreaped until all group signals are sent.
            # Its PID cannot be reused while it is still our waitable child.
            exited = (
                os.waitid(os.P_PID, child.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
                is not None
            )
            emergency = escalation is not None and cancelled.requested()
            number = (
                signal.SIGINT
                if emergency
                else (cancelled.base() if escalation else cancelled())
            )
            if emergency:
                excluded = (parser.pid,) if parser and parser.returncode is None else ()
                live = escalation.step(now, exclude=excluded)
                cancel_complete = exited and not live
                if not cancel_complete and escalation.expired(now, SIGNAL_GRACE):
                    raise subprocess.TimeoutExpired(command, now - escalation.started)
            elif number and cancel_deadline is None:
                cancel_deadline = now + SIGNAL_GRACE
                cancel_complete = not send_group(child.pid, number)
            if not emergency and cancel_deadline is not None and not cancel_complete:
                if now >= cancel_deadline:
                    send_group(child.pid, signal.SIGKILL)
                    cancel_complete = True
            if not emergency and cancel_complete and not exited:
                if cancel_deadline is None:
                    raise RuntimeError("Missing child cancellation deadline")
                if now >= cancel_deadline + SIGNAL_GRACE:
                    raise subprocess.TimeoutExpired(command, 2 * SIGNAL_GRACE)
            if exited and exit_deadline is None:
                exit_deadline = now + CAPTURE_GRACE

            parser_code = parser.poll() if parser else None
            if observe:
                observe()
            if parser_code:
                if not capture_failed:
                    report_capture_error(f"parser exited with status {parser_code}")
                capture_failed = True
            readable = False
            if (
                (capture_failed or parser_code is not None)
                and not drained
                and reader.poll(0)
            ):
                # Keep a reader on child stdout if the parser stops early.
                readable = True
                if stdout is None:
                    raise RuntimeError("Missing child capture pipe")
                drained = not os.read(stdout.fileno(), 65536)
                if not drained and not capture_failed:
                    report_capture_error("parser exited before consuming child output")
                    capture_failed = True
            capture_done = not parser_command or drained
            if exited and (
                (not emergency and cancel_deadline is None) or cancel_complete
            ):
                if capture_done:
                    break
                if exit_deadline is None:
                    raise RuntimeError("Missing child exit deadline")
                if now >= exit_deadline:
                    if not capture_failed:
                        report_capture_error("output did not close after child exited")
                    capture_failed = True
                    break
            if not readable:
                time.sleep(POLL_INTERVAL)
        code = child.wait()
        if number:
            return cancelled_result(number, code, capture_failed=capture_failed)
        return RunResult(
            identifier,
            128 - code if code < 0 else code,
            process_exit=code,
            capture_failed=capture_failed,
        )
    finally:
        if child.returncode is None:
            send_group(child.pid, signal.SIGKILL)
            try:
                child.wait(timeout=SIGNAL_GRACE)
            except subprocess.TimeoutExpired:
                # The final quiescence check retains the fence.
                pass
        if child.stdout is not None:
            child.stdout.close()
        if parser is not None:
            if parser.poll() is None:
                parser.kill()
            try:
                parser.wait(timeout=SIGNAL_GRACE)
            except subprocess.TimeoutExpired:
                # The final tree check will retain the fence.
                pass
