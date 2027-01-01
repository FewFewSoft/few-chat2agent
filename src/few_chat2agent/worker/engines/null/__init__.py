"""Synthetic execution through the public result command only."""

from tempfile import TemporaryFile

from few_chat2agent.shared.bundle import public_command
from few_chat2agent.shared.config.backends import NULL
from few_chat2agent.shared.contracts.capabilities import Capability
from few_chat2agent.shared.contracts.task_result import FunctionalResult
from few_chat2agent.worker.process import run_child

identifier = NULL
capabilities: list[Capability] = []


def prepare_environment():
    return None


def require_scope_settings(settings, scoped):
    if settings.backend != identifier:
        raise ValueError("Execution backend identity mismatch")


def executable():
    return public_command()[0]


def command(path, project, resume, env, cancelled, *, scoped, settings):
    require_scope_settings(settings, scoped)
    if resume is not None:
        raise ValueError("Null does not support session resume")
    argv = public_command("agent", "result", "submit")
    if path != argv[0]:
        raise ValueError("Unexpected null executable")
    return argv, False


def execute(
    command, project, env, task_file, metadata, cancelled, report_capture_error
):
    if command != public_command("agent", "result", "submit") or metadata is not None:
        raise ValueError("Invalid null execution command or capture")
    declaration = FunctionalResult(
        type="few-chat2agent.functional-result",
        version=2,
        outcome="SUCCEEDED",
        summary="Synthetic null execution completed. No task work or provider calls.",
    )
    print(declaration.summary, flush=True)
    with TemporaryFile(dir=task_file.parent) as stdin:
        stdin.write(declaration.model_dump_json().encode())
        stdin.seek(0)
        return run_child(
            identifier,
            command,
            project,
            dict(env, PYTHONDONTWRITEBYTECODE="1"),
            stdin,
            cancelled,
        )
