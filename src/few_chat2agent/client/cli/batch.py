"""Parse public batch arguments and invoke the orchestration service."""

import argparse
import base64
import shlex
import sys
import time
import uuid
from pathlib import Path

from pydantic import TypeAdapter

from few_chat2agent.client.transport import Client, ClientError
from few_chat2agent.shared import runtime as runtime_context
from few_chat2agent.shared.bundle import public_command
from few_chat2agent.shared.contracts.manifest import MAX_STATE, parse_manifest
from few_chat2agent.shared.contracts.wire import Identifier, Recovery, Submission
from few_chat2agent.shared.conversation import conversation
from few_chat2agent.shared.json_records import read_text
from few_chat2agent.shared.resources import canonical_project


def main(argv=None):
    if runtime_context.bind() is not None:
        raise ValueError("Private CLI execution is disabled")
    parser = argparse.ArgumentParser(
        prog=shlex.join(public_command("batch")),
        description="Schedule and manage coordinated tasks.",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    submit = commands.add_parser(
        "submit", help="Queue a batch without waiting for execution"
    )
    submit.add_argument("manifest", type=Path, help="Path to the batch manifest")
    submit.add_argument(
        "--id", help="Reuse an explicit submission ID (default: new ID)"
    )
    commands.add_parser("lookup", help="Recover a submission receipt").add_argument(
        "id", help="Full submission identifier"
    )
    commands.add_parser(
        "run",
        help="Execute a batch manifest",
        description="Execute a batch manifest.",
    ).add_argument("manifest", type=Path, help="Path to the batch manifest")
    commands.add_parser(
        "status", help="Display batch status", description="Display batch status."
    ).add_argument("id", help="Full batch identifier")
    commands.add_parser(
        "review",
        help="Acknowledge a completed batch",
        description="Acknowledge a completed batch.",
    ).add_argument("id", help="Full batch identifier")
    resume = commands.add_parser(
        "resume",
        help="Resume an existing batch",
        description="Resume an existing batch.",
    )
    resume.add_argument("id", help="Full batch identifier")
    resume.add_argument(
        "--retry-failed",
        action="store_true",
        help="Authorize recovery of confirmed failures",
    )
    resume.add_argument(
        "--project",
        action="append",
        default=[],
        help="Specify an originally authorized project (repeat)",
    )
    resume.add_argument(
        "--accept-partial",
        action="append",
        default=[],
        metavar="TASK_ID",
        help="Accept a partial task outcome",
    )
    resume.add_argument(
        "--resolved-blocked",
        action="append",
        default=[],
        metavar="TASK_ID",
        help="Confirm a blocked task has been resolved",
    )
    args = parser.parse_args(argv)
    try:
        if args.command in ("submit", "run"):
            raw = read_text(args.manifest, limit=MAX_STATE)
            manifest = parse_manifest(raw, args.manifest.absolute().parent)
            request = Submission(
                id=uuid.uuid4().hex if getattr(args, "id", None) is None else args.id,
                conversation=conversation(),
                manifest=manifest,
            )
            print(f"Submission ID {request.id}", file=sys.stderr, flush=True)
            receipt = Client().submit(request)
            print(f"BATCH_ID={receipt.id}", flush=True)
            return wait(receipt.id) if args.command == "run" else 0
        if args.command == "lookup":
            print(Client().lookup(args.id).model_dump_json())
            return 0
        client = Client()
        if args.command == "status":
            print(client.batch(args.id).model_dump_json())
            return 0
        TypeAdapter(Identifier).validate_python(args.id)
        if args.command == "review":
            print(client.review(args.id).model_dump_json())
            return 0
        request = Recovery(
            conversation=conversation(),
            retry_failed=args.retry_failed,
            projects=[str(canonical_project(path)) for path in args.project],
            accept_partial=args.accept_partial,
            resolved_blocked=args.resolved_blocked,
        )
        print(
            client.action(f"/v1/batches/{args.id}/resume", request).model_dump_json(),
            flush=True,
        )
        return wait(args.id)
    except ClientError as error:
        prefix = {75: "BUSY", 76: "UNKNOWN"}.get(error.code, "Batch")
        print(f"{prefix}: {error}", file=sys.stderr)
        return error.code
    except (OSError, ValueError, RuntimeError) as error:
        print(f"Batch: {error}", file=sys.stderr)
        return 2


def show_output(client, identifier, row, offsets):
    attempt = row.get("attempt_id")
    if not attempt or row["status"] in ("pending", "unknown"):
        return
    offset = offsets.get(attempt, 0)
    while True:
        response = client.read(
            f"/v1/batches/{identifier}/attempts/{attempt}/output?offset={offset}"
        ).model_dump()
        if (
            response["type"] != "few-chat2agent.output"
            or response["version"] != 1
            or response["offset"] != offset
        ):
            raise ValueError("Invalid execution output")
        data = base64.b64decode(response["data"], validate=True)
        if not data:
            return
        if hasattr(sys.stdout, "buffer"):
            sys.stdout.buffer.write(data)
            sys.stdout.buffer.flush()
        else:
            print(data.decode(errors="replace"), end="", flush=True)
        offset += len(data)
        offsets[attempt] = offset
        if row["status"] == "running":
            return


def wait(identifier):
    client = Client()
    offsets = {}
    while True:
        report = client.batch(identifier).model_dump()
        if (
            report["batch_id"] != identifier
            or report["type"] != "few-chat2agent.batch-status"
            or report["version"] != 2
        ):
            raise ValueError("Invalid batch status")
        status = report["status"]
        for row in report["tasks"]:
            show_output(client, identifier, row, offsets)
        if status in ("pending", "running"):
            time.sleep(0.25)
            continue
        if status == "unknown":
            return 76
        if status == "aborted" or report.get("cancellation_requested"):
            return 143
        if not report["tasks"]:
            raise ValueError("Empty batch status")
        for row in report["tasks"]:
            if row["status"] not in ("succeeded", "warning"):
                code = row.get("result", {}).get("exit_code") or 1
                print(
                    f"Batch task {row['id']}: {row['status']} ({code})", file=sys.stderr
                )
                return code
        return 0 if status in ("succeeded", "warning") else 2
