"""Validate the public direct-run request and delegate task execution."""

import shlex
import sys
import uuid

from few_chat2agent.client.cli.batch import wait
from few_chat2agent.client.cli.help_text import help_rows
from few_chat2agent.client.cli.task_input import USAGE, task_input
from few_chat2agent.client.transport import Client
from few_chat2agent.shared.bundle import public_command
from few_chat2agent.shared.config.backends import validate_backend
from few_chat2agent.shared.contracts.wire import Submission
from few_chat2agent.shared.conversation import conversation
from few_chat2agent.worker.engines import handoff_config


def main(args):
    if args in (["-h"], ["--help"]):
        print(USAGE.replace("few-chat2agent", shlex.join(public_command()), 1))
        print("\nRun a coding agent task.\n")
        print(help_rows("Arguments", (("PROJECT_DIR", "Target project directory"),)))
        print()
        print(
            help_rows(
                "Options",
                (
                    ("-h, --help", "Show this help message and exit"),
                    ("--task", "Provide task instructions inline"),
                    ("--task-file", "Read task instructions from a file"),
                    (
                        "--backend",
                        "Select the execution backend (codex, null for synthetic execution)",
                    ),
                    ("--resume", "Resume an existing agent session"),
                    ("--repo-ro", "Authorize read-only repository access"),
                    ("--repo-rw", "Authorize read-write repository access"),
                    ("--write-scope", "Restrict writes to a given directory"),
                ),
            )
        )
        return 0
    backend = None
    if args[1:2] == ["--backend"]:
        if len(args) < 3:
            raise ValueError(USAGE)
        backend = validate_backend(args[2])
        args = [args[0], *args[3:]]
    task, repositories, scopes = task_input(args, settings=handoff_config.Settings())
    project, resume, body, _, _ = task
    record = dict(
        id="direct",
        project=str(project),
        prompt=body.decode(),
        write_scopes=scopes,
        repositories_ro=[name for name, mode in repositories.items() if mode == "ro"],
        repositories_rw=[name for name, mode in repositories.items() if mode == "rw"],
    )
    if backend:
        record["backend"] = backend
    request = Submission(
        id=uuid.uuid4().hex,
        conversation=conversation(),
        direct=True,
        requested_session=resume.lower() if resume else None,
        manifest=dict(type="few-chat2agent.batch-manifest", version=2, tasks=[record]),
    )
    print(f"Submission ID {request.id}", file=sys.stderr, flush=True)
    receipt = Client().submit(request)
    print(f"TASK_ID={receipt.id}", flush=True)
    code = wait(receipt.id)
    print(f"FEW_CHAT2AGENT_EXIT_CODE={code}")
    return code
