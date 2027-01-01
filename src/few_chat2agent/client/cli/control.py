"""Foreground server and offline functional-result commands."""

import argparse
import json
import os
import shlex
import sys
from pathlib import Path

from pydantic import ValidationError

from few_chat2agent.client.transport import Client, ClientError
from few_chat2agent.shared.bundle import public_command
from few_chat2agent.shared.contracts.task_result import FunctionalResult
from few_chat2agent.shared.contracts.wire import RESULT_LIMIT
from few_chat2agent.shared.json_records import read_text


def failure(message, code=2, errors=None):
    data = dict(
        type="few-chat2agent.api-error", version=1, exit_code=code, message=message
    )
    if errors:
        data["errors"] = errors
    print(json.dumps(data), file=sys.stderr)
    return code


def main(command, args):
    parser = argparse.ArgumentParser(prog=shlex.join(public_command(command)))
    agent = parser.add_subparsers(required=True)
    result = agent.add_parser("result", help="Work with functional declarations")
    actions = result.add_subparsers(dest="action", required=True)
    actions.add_parser("schema", help="Print JSON Schema")
    for action in ("validate", "submit"):
        actions.add_parser(
            action, help=f"{action.capitalize()} a declaration"
        ).add_argument(
            "file", nargs="?", type=Path, help="Read JSON from FILE (default: stdin)"
        )
    options = parser.parse_args(args)
    if options.action == "schema":
        print(json.dumps(FunctionalResult.model_json_schema()))
        return 0
    limit = RESULT_LIMIT
    try:
        raw = (
            read_text(options.file, limit=limit)
            if options.file is not None
            else sys.stdin.buffer.read(limit + 1).decode()
        )
        if len(raw.encode()) > limit:
            raise ValueError("Declaration input too large")
        declaration = FunctionalResult.parse_document(raw)
    except (OSError, ValueError) as error:
        details = (
            error.errors(include_input=False, include_url=False, include_context=False)
            if isinstance(error, ValidationError)
            else []
        )
        return failure(
            "Invalid functional result. Check UTF-8 input and agent result schema.",
            errors=details,
        )
    if options.action == "submit":
        batch = os.environ.get("FEW_CHAT2AGENT_BATCH_ID")
        execution = os.environ.get("FEW_CHAT2AGENT_EXECUTION_ID", "")
        if (
            not batch
            or not execution.isascii()
            or not execution.isdecimal()
            or execution.startswith("0")
        ):
            return failure(
                "Agent result submit requires worker batch and execution IDs"
            )
        try:
            print(
                Client()
                .submit_result(batch, int(execution), declaration)
                .model_dump_json()
            )
        except ClientError as error:
            return failure(str(error), error.code)
        except ValueError:
            return failure("Invalid worker batch or execution ID")
        return 0
    print(declaration.model_dump_json())
    return 0
