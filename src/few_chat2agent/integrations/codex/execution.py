"""Execute a native Codex command and independently supervise JSON capture."""

import json
import os
import select
import signal
import subprocess
import sys
import time

from few_chat2agent.coordination import emergency_abort
from few_chat2agent.integrations.codex import quota_evidence
from few_chat2agent.integrations.codex.codex_sessions import notice_log_fd, session_id
from few_chat2agent.notifications.diagnostics import capture_error
from few_chat2agent.persistence.json_records import (
    read_text,
    sync_directory,
    unique_object,
    write_state,
)
from few_chat2agent.persistence.task_result import RunResult, valid_functional
from few_chat2agent.system.handoff_process import (
    POLL_INTERVAL,
    SIGNAL_GRACE,
    send_group,
)

CAPTURE_GRACE = 2


def cancelled_result(number, process_exit=None, *, capture_failed=False):
    return RunResult(
        "cancelled",
        128 + number,
        process_exit=process_exit,
        signal=int(number),
        capture_failed=capture_failed,
    )


def preserve_session(claim, identity, suffix):
    try:
        record = json.loads(
            read_text(claim, limit=4096, private=True), object_pairs_hook=unique_object
        )
        evidence_type = {
            ".session": "few-chat2agent.attempt-session",
            ".provisional": "few-chat2agent.attempt-provisional",
        }.get(suffix)
        if (
            not isinstance(record, dict)
            or record.keys() != {"type", "version", "attempt_id", "project", "task_id"}
            or record["type"] != "few-chat2agent.attempt-claim"
            or type(record["version"]) is not int
            or record["version"] != 1
            or evidence_type is None
            or not isinstance(identity, str)
            or session_id(identity) != identity
        ):
            raise ValueError("Invalid attempt claim or session evidence type")
        path = claim.with_suffix(suffix)
        evidence = dict(record, type=evidence_type, session_id=identity)
        if suffix == ".session":
            try:
                provisional = json.loads(
                    read_text(
                        claim.with_suffix(".provisional"), limit=4096, private=True
                    ),
                    object_pairs_hook=unique_object,
                )
            except FileNotFoundError:
                pass
            else:
                if (
                    provisional
                    != dict(evidence, type="few-chat2agent.attempt-provisional")
                    or type(provisional.get("version")) is not int
                ):
                    raise ValueError("Conflicting provisional session evidence")
        try:
            write_state(path, evidence)
        except FileExistsError:
            existing = json.loads(
                read_text(path, limit=4096, private=True),
                object_pairs_hook=unique_object,
            )
            if existing != evidence or type(existing.get("version")) is not int:
                raise ValueError("Conflicting persisted session evidence")
            sync_directory(path.parent)
        return True
    except (OSError, ValueError, RecursionError) as error:
        print(f"Could not preserve session metadata: {error}", file=sys.stderr)
        return False


def execute(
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
    reservation=None,
):
    """Run the mission, preserving Codex's status independently of JSON capture."""
    parser = None
    escalation = (
        cancelled.escalation
        if isinstance(cancelled, emergency_abort.Cancellation)
        else None
    )
    with task_file.open("rb") as stdin:
        try:
            with emergency_abort.launch_gate(cancelled) as admitted:
                if not admitted:
                    child = None
                else:
                    child = subprocess.Popen(
                        command,
                        cwd=project,
                        env=env,
                        stdin=stdin,
                        stdout=subprocess.PIPE if metadata else None,
                        start_new_session=True,
                        pass_fds=lock_fds,
                    )
            if child is None:
                return cancelled_result(cancelled())
        except OSError as error:
            print(f"Could not launch Codex: {error}", file=sys.stderr, flush=True)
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
        if metadata:
            if stdout is None:
                raise RuntimeError("Missing Codex capture pipe")
            reader = select.poll()
            reader.register(stdout, select.POLLIN)
            parser_args = [
                sys.executable,
                "-B",
                "-m",
                "few_chat2agent.integrations.codex.codex_notice",
                str(metadata),
            ]
            parser_args.extend(
                [
                    str(session_file or ""),
                    (reservation.identity or "") if reservation else "",
                ]
            )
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
                    raise RuntimeError("Missing Codex cancellation deadline")
                if now >= cancel_deadline + SIGNAL_GRACE:
                    raise subprocess.TimeoutExpired(command, 2 * SIGNAL_GRACE)
            if exited and exit_deadline is None:
                exit_deadline = now + CAPTURE_GRACE

            parser_code = parser.poll() if parser else None
            if metadata and reservation and not reservation.identity:
                # The first thread event is enough to exclude competing resumes,
                # but only a completed capture may confirm the identity.
                with open(metadata, "rb", opener=notice_log_fd) as stream:
                    line = stream.readline(256)
                if line.endswith(b"\n"):
                    row = json.loads(line, object_pairs_hook=unique_object)
                    if not quota_evidence.valid_capture_row(row):
                        raise ValueError("Incompatible capture evidence")
                    candidate = row.get("provisional")
                    if candidate:
                        reservation.reserve(candidate)
                        if session_record:
                            preserve_session(
                                session_record, reservation.identity, ".provisional"
                            )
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
                # Keep a reader on Codex stdout if the parser stops early.
                readable = True
                if stdout is None:
                    raise RuntimeError("Missing Codex capture pipe")
                drained = not os.read(stdout.fileno(), 65536)
                if not drained and not capture_failed:
                    report_capture_error("parser exited before consuming Codex output")
                    capture_failed = True
            capture_done = not metadata or drained
            if exited and (
                (not emergency and cancel_deadline is None) or cancel_complete
            ):
                if capture_done:
                    break
                if exit_deadline is None:
                    raise RuntimeError("Missing Codex exit deadline")
                if now >= exit_deadline:
                    if not capture_failed:
                        report_capture_error("output did not close after Codex exited")
                    capture_failed = True
                    break
            if not readable:
                time.sleep(POLL_INTERVAL)
        code = child.wait()
        if number:
            return cancelled_result(number, code, capture_failed=capture_failed)
        functional = None
        if code == 0 and metadata and not capture_failed:
            functional = captured_functional(
                metadata, reservation.identity if reservation else None
            )
        return RunResult(
            "codex",
            128 - code if code < 0 else code,
            process_exit=code,
            capture_failed=capture_failed,
            functional=functional,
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
                # In direct mode the final tree check will retain the fence.
                pass


def captured_functional(metadata, expected):
    if not expected or not confirmed_session(metadata, expected):
        return None
    try:
        rows = [
            json.loads(line, object_pairs_hook=unique_object)
            for line in read_text(
                metadata, limit=quota_evidence.METADATA_BYTES, private=True
            ).splitlines()
        ]
        if not all(
            quota_evidence.valid_capture_row(row) and "terminal" not in row
            for row in rows
        ):
            return None
        reports = [row["functional"] for row in rows if "functional" in row]
        if len(reports) == 1 and valid_functional(reports[0]):
            return reports[0]
    except (OSError, ValueError, RecursionError):
        pass
    return None


def confirmed_session(metadata, expected):
    try:
        observed, _ = quota_evidence.capture_evidence(metadata)
    except (OSError, ValueError, RecursionError):
        return False
    return bool(observed and observed == expected.lower())
