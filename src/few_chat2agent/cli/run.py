"""Validate the public direct-run request and delegate task execution."""

import shlex
import sys

from few_chat2agent.config import handoff_config
from few_chat2agent.coordination import project_lock
from few_chat2agent.orchestration.tasks import run_codex
from few_chat2agent.orchestration.tasks.task_input import USAGE, task_input
from few_chat2agent.system.bundle import public_command


def main(args):
    if args in (["-h"], ["--help"]):
        print(USAGE.replace("few-chat2agent", shlex.join(public_command()), 1))
        return 0
    try:
        settings = handoff_config.load()
        if args[:1] in (["--attempt-id"], [project_lock.RESERVATION_OPTION]):
            project_lock.require_verified_execution_profile()
        task, repositories, write_scopes = task_input(args, settings)
    except (OSError, ValueError, RuntimeError) as error:
        message = str(error)
        if message == USAGE:
            message = USAGE.replace("few-chat2agent", shlex.join(public_command()), 1)
        print(message, file=sys.stderr)
        return 2
    return run_codex.run_direct(task, repositories, write_scopes, settings)
