#!/usr/bin/env python3
"""Command-line adapters for the shared task registry."""

import os
import re
import shlex
import sys
import time
from functools import partial

from few_chat2agent.cli.help_text import help_rows
from few_chat2agent.config import handoff_config
from few_chat2agent.coordination.task_registry import (
    UnknownTask,
    cancel_all_quota_waits,
    deliver,
    end,
    quota_wait,
    start,
    status,
    unresolved,
)
from few_chat2agent.system.bundle import public_command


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
            ),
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
            ("RESUME_ID", "Existing Codex session ID"),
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
        usage = f"Usage: {executable} manual start PROJECT LABEL | end TOKEN EXIT_CODE [--outcome warning] | status"
        if args in (["-h"], ["--help"]):
            registry_help(usage, manual=True)
            return 0
        arity = {"start": 3, "end": 3, "status": 1}.get(command)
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
        if args[0] == "--all":
            count = cancel_all_quota_waits()
            if count:
                print(
                    f"Pending quota retry cancellations requested: {count}", flush=True
                )
            else:
                print("No pending automatic quota retries.", flush=True)
            return 0
        if quota_wait(args[0], cancel=True) != "waiting":
            print("Task is not waiting for quota", file=sys.stderr)
            return 3
        print(f"Quota wait cancellation requested for task {args[0]}", flush=True)
    elif command == "start" and len(args) in (3, 4, 5):
        pid = int(args[3]) if len(args) >= 4 else None
        resume = args[4] if len(args) == 5 else None
        notifications = handoff_config.load().notifications
        start(
            args[1],
            args[2],
            pid=pid,
            resume=resume,
            notify=partial(cli_notify, broadcast=notifications.broadcast.enabled),
            show_full_prompt=notifications.broadcast.show_full_prompt,
            inspect_command=os.environ.get("FEW_CHAT2AGENT_INSPECT_COMMAND", "")
            if pid is not None
            else "",
        )
    elif command == "end" and (len(args) in (3, 4) or manual and len(args) == 5):
        if (
            not manual
            and len(args) == 4
            and (args[3] == "--outcome" or args[3].startswith("--outcome="))
        ):
            raise ValueError("Outcome override is only available for manual END")
        if not re.fullmatch("[0-9]{1,3}", args[2]):
            raise ValueError("Invalid token or exit code")
        try:
            notifications = handoff_config.load().notifications
            end(
                args[1],
                int(args[2]),
                metadata=args[3] if len(args) == 4 else None,
                manual=manual,
                manual_warning=manual and len(args) == 5,
                show_quota=notifications.broadcast.show_quota,
                notify=partial(
                    cli_notify,
                    bell=notifications.rings_for_task(),
                    broadcast=notifications.broadcast.enabled,
                ),
            )
        except UnknownTask as error:
            print(error, file=sys.stderr)
            return 3
    elif args == ["status"]:
        snapshot = status()
        if snapshot is None:
            print("🤖 0 active tasks")
            return 0
        active, _ = snapshot
        print(f"🤖 {len(active)} active tasks")
        if active:
            print()
        for task in active:
            started = time.strftime("%Y-%m-%d %H:%M", time.localtime(task["started"]))
            suffix = " (termination unknown)" if unresolved(task) else ""
            print(f"{started} {task['mode']} [{task['project']}]{suffix}")
            print(f"  {task['label']}")
    else:
        raise ValueError(usage)
    return 0
