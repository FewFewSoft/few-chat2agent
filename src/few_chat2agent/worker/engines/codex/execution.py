"""Execute a native Codex command and independently supervise JSON capture."""

import json
import sys

from few_chat2agent.shared.json_records import unique_object
from few_chat2agent.shared.notifications.diagnostics import capture_error
from few_chat2agent.worker.engines.codex import quota_evidence
from few_chat2agent.worker.engines.codex.codex_sessions import notice_log_fd
from few_chat2agent.worker.engines.codex.settings import identifier
from few_chat2agent.worker.process import run_child


def execute(
    command,
    project,
    env,
    task_file,
    metadata,
    cancelled,
    report_capture_error=capture_error,
    *,
    on_provisional=None,
    expected_session=None,
):
    """Run the mission, preserving Codex's status independently of JSON capture."""

    def parser_command():
        return [
            sys.executable,
            "-B",
            "-m",
            "few_chat2agent.worker.engines.codex.codex_notice",
            str(metadata),
            expected_session or "",
        ]

    def observe():
        nonlocal expected_session
        if not on_provisional or expected_session:
            return
        with open(metadata, "rb", opener=notice_log_fd) as stream:
            line = stream.readline(256)
        if line.endswith(b"\n"):
            row = json.loads(line, object_pairs_hook=unique_object)
            if not quota_evidence.valid_capture_row(row):
                raise ValueError("Incompatible capture evidence")
            candidate = row.get("provisional")
            if candidate:
                expected_session = on_provisional(candidate)

    return run_child(
        identifier,
        command,
        project,
        env,
        task_file.open("rb"),
        cancelled,
        parser_command=parser_command if metadata else None,
        observe=observe if metadata else None,
        report_capture_error=report_capture_error,
    )


def confirmed_session(metadata, expected):
    try:
        observed, _ = quota_evidence.capture_evidence(metadata)
    except (OSError, ValueError, RecursionError):
        return False
    return bool(observed and observed == expected.lower())
