"""Parse scoped Task Manager arguments and render service results."""

import argparse
import shlex
import sys

from pydantic import TypeAdapter

from few_chat2agent.client.cli.help_text import help_rows
from few_chat2agent.client.transport import Client
from few_chat2agent.shared import conversation as emergency_abort
from few_chat2agent.shared import resources
from few_chat2agent.shared.bundle import public_command
from few_chat2agent.shared.contracts.wire import Abort, Identifier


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
    parser.add_argument(
        "action", choices=("list", "status", "abort"), help="Task action"
    )
    parser.add_argument(
        "kind", nargs="?", choices=("task", "batch"), help="Target kind"
    )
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
            str(resources.canonical_project(args.project)),
        ]
        if not scope[0]:
            raise ValueError(
                f"Set {emergency_abort.SCOPE_ENV} to the conversation ID used at launch"
            )
        if args.batch_project and args.kind != "batch":
            raise ValueError("--batch-project is only valid for a batch target")
        projects = [
            scope[1],
            *[str(resources.canonical_project(path)) for path in args.batch_project],
        ]
        request = Abort(conversation=scope[0], projects=projects)
        client = Client()
        if args.action == "list" and args.kind is None and args.id is None:
            result = client.action("/v1/tasks/list", request)
        elif args.action != "list" and args.kind and args.id:
            TypeAdapter(Identifier).validate_python(args.id)
            if args.action == "status":
                result = client.action(
                    f"/v1/tasks/{args.kind}/{args.id}/status", request
                )
            elif args.kind == "batch":
                result = client.abort(args.id, scope[0], projects)
            else:
                result = client.control(
                    f"/v1/tasks/{args.id}/abort", request.model_dump()
                )
        else:
            raise ValueError(
                "Expected list or status/abort followed by task/batch and a full ID"
            )
        print(result.model_dump_json())
    except (OSError, ValueError) as error:
        print(f"Task Manager: {error}", file=sys.stderr)
        return 2
    return 0
