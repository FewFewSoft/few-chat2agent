#!/usr/bin/env python3
"""Command-line adapters for the shared task registry."""

import re
import shlex
import sys
import time
from pathlib import Path

from pydantic import TypeAdapter

from few_chat2agent.client import monitor
from few_chat2agent.client.cli.help_text import help_rows
from few_chat2agent.client.transport import Client, ClientError
from few_chat2agent.shared.bundle import public_command
from few_chat2agent.shared.contracts.wire import (
    Completion,
    Identifier,
    Notice,
    WireDocument,
)
from few_chat2agent.shared.notifications.terminal import deliver
from few_chat2agent.worker.engines import handoff_config


def cli_notify(
    message, phase, code, *, token=None, bell=False, broadcast=False, **details
):
    deliver(
        message,
        phase,
        code,
        sys.stderr if phase == "START" else sys.stdout,
        bell=bell,
        broadcast=broadcast,
        **details,
    )
    if token is not None:
        print(token, flush=True)


def registry_help(usage, *, manual):
    print(usage)
    print(
        "\nTrack manual tasks.\n"
        if manual
        else "\nReport agent task lifecycle events.\n"
    )
    print(
        help_rows(
            "Commands",
            (
                ("start", "Register a new task"),
                ("end", "Report task completion"),
                ("status", "Display active task count"),
            )
            + (("quiescence", "Verify backend quiescence without mutation"),) * manual,
        )
    )
    arguments = [
        ("PROJECT", "Target project"),
        ("LABEL", "Short task description"),
        ("TOKEN", "Task token returned by start"),
        ("EXIT_CODE", "Actual task exit status"),
    ]
    if not manual:
        arguments += [
            ("CODEX_PID", "Coding agent process ID"),
            ("RESUME_ID", "Existing engine session ID"),
            ("METADATA_FILE", "Path to captured execution metadata"),
        ]
    print()
    print(help_rows("Arguments", arguments))
    options = [("-h, --help", "Show this help message and exit")]
    if manual:
        options.append(("--outcome warning", "Report completion with a warning"))
    print()
    print(help_rows("Options", options))


def main(args, *, manual=False, cancel=False):
    executable = shlex.join(public_command())
    usage = f"Usage: {executable} notify start PROJECT LABEL [CODEX_PID [RESUME_ID]] | end TOKEN EXIT_CODE [METADATA_FILE] | status"
    command = args[0] if args else ""
    if manual:
        usage = f"Usage: {executable} manual start PROJECT LABEL | end TOKEN EXIT_CODE [--outcome warning] | status | quiescence"
        if args in (["-h"], ["--help"]):
            registry_help(usage, manual=True)
            return 0
        arity = {"start": 3, "end": 3, "status": 1, "quiescence": 1}.get(command)
        if arity is None:
            print(usage, file=sys.stderr)
            return 2
        if len(args) != arity and not (
            command == "end" and len(args) == 5 and args[3:] == ["--outcome", "warning"]
        ):
            return 2

    if not manual and not cancel and args in (["-h"], ["--help"]):
        registry_help(usage, manual=False)
        return 0

    if cancel:
        source = shlex.join(public_command("cancel-quota-wait", "--all"))
        cancel_usage = (
            f"Usage: {executable} cancel-quota-wait TASK_ID | --all\n"
            "Cancel a pending automatic quota retry by full task ID, or all pending retries.\n"
            f"Example: {source}"
        )
        if len(args) != 1:
            print(cancel_usage, file=sys.stderr)
            return 2
        if args[0] in ("-h", "--help"):
            print(cancel_usage)
            print()
            print(
                help_rows(
                    "Arguments and options",
                    (
                        ("TASK_ID", "Cancel the retry for a specific task"),
                        ("--all", "Cancel all pending automatic quota retries"),
                        ("-h, --help", "Show this help message and exit"),
                    ),
                )
            )
            return 0
        client = Client()
        if args[0] == "--all":
            count = client.action(
                "/v1/attempts/cancel-waits", WireDocument()
            ).model_dump()["count"]
            print(
                f"Pending quota retry cancellations requested: {count}"
                if count
                else "No pending automatic quota retries."
            )
        else:
            print(client.cancel_wait(args[0]).model_dump_json())
    elif args == ["status"]:
        snapshot = monitor.snapshot()
        if snapshot.active_count is None:
            raise ValueError("Control plane unavailable")
        print(f"🤖 {snapshot.active_count} active tasks")
        for task in snapshot.tasks:
            if task.finished is None:
                started = time.strftime("%Y-%m-%d %H:%M", time.localtime(task.started))
                print(f"{started} {task.mode} [{task.project}]")
                print(f"  {task.label}")
        for batch in snapshot.batches:
            if batch.finished is None:
                print(f"Batch {batch.id} [{batch.projects}]")
    elif command == "start" and len(args) in (3, 4, 5):
        settings = handoff_config.load().notifications
        request = Notice(
            manual=manual,
            project=args[1],
            label=args[2],
            pid=int(args[3]) if len(args) >= 4 else None,
            session=args[4].lower() if len(args) == 5 else None,
        )
        response = Client().action("/v1/notices", request).model_dump()
        cli_notify(
            response["message"],
            "START",
            0,
            token=response["id"],
            broadcast=settings.broadcast.enabled,
        )
    elif command == "end" and (len(args) in (3, 4) or manual and len(args) == 5):
        if (
            not re.fullmatch("[0-9]{1,3}", args[2])
            or len(args) == 4
            and args[3].startswith("--outcome")
        ):
            raise ValueError("Invalid completion arguments")
        TypeAdapter(Identifier).validate_python(args[1])
        request = Completion(
            manual=manual,
            exit_code=int(args[2]),
            warning=manual and len(args) == 5,
            metadata=str(Path(args[3]).absolute()) if len(args) == 4 else None,
        )
        settings = handoff_config.load().notifications
        try:
            response = (
                Client().action(f"/v1/notices/{args[1]}/end", request).model_dump()
            )
        except ClientError as error:
            print(error, file=sys.stderr)
            return error.code
        cli_notify(
            response["message"],
            "WARNING" if request.warning else "END",
            request.exit_code,
            bell=settings.rings_for_task(),
            broadcast=settings.broadcast.enabled,
        )
    else:
        raise ValueError(usage)
    return 0
