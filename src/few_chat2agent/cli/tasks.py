"""Parse scoped Task Manager arguments and render service results."""

import argparse
import json
import shlex
import sys

from few_chat2agent.cli.help_text import help_rows
from few_chat2agent.coordination import emergency_abort, project_lock
from few_chat2agent.orchestration.tasks.task_manager import batch_action, task_action
from few_chat2agent.system.bundle import public_command


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog=shlex.join(public_command("tasks")),
        description="Inspect and abort tasks.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=help_rows(
            "Actions",
            (
                ("list", "List tasks within the current scope"),
                ("status", "Inspect a task or batch"),
                ("abort", "Abort a task or batch"),
                ("task", "Target an individual task"),
                ("batch", "Target an entire batch"),
            ),
        ),
    )
    parser.add_argument("project", help="Target project")
    parser.add_argument("action", choices=("list", "status", "abort"), help="Task action")
    parser.add_argument("kind", nargs="?", choices=("task", "batch"), help="Target kind")
    parser.add_argument("id", nargs="?", help="Full task or batch identifier")
    parser.add_argument(
        "--batch-project",
        action="append",
        default=[],
        metavar="PROJECT",
        help="Include an additional authorized batch project (repeat)",
    )
    args = parser.parse_args(argv)
    try:
        scope = [
            emergency_abort.conversation(),
            str(project_lock.canonical_project(args.project)),
        ]
        if not scope[0]:
            raise ValueError(
                f"Set {emergency_abort.SCOPE_ENV} to the conversation ID used at launch"
            )
        if args.batch_project and args.kind != "batch":
            raise ValueError("--batch-project is only valid for a batch target")
        if args.action == "list" and args.kind is None and args.id is None:
            print(
                json.dumps(
                    dict(
                        type="few-chat2agent.task-list",
                        version=1,
                        tasks=task_action("list", scope, None),
                    )
                )
            )
        elif args.action != "list" and args.kind and args.id:
            if args.kind == "batch":
                additional = [
                    str(project_lock.canonical_project(path))
                    for path in args.batch_project
                ]
                return batch_action(args.action, scope, args.id, additional)
            print(
                json.dumps(
                    dict(
                        type="few-chat2agent.task-status",
                        version=1,
                        **task_action(args.action, scope, args.id),
                    )
                )
            )
        else:
            raise ValueError(
                "Expected list or status/abort followed by task/batch and a full ID"
            )
    except (OSError, ValueError) as error:
        print(f"Task Manager: {error}", file=sys.stderr)
        return 2
    return 0
