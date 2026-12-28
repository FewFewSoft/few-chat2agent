"""Parse public batch arguments and invoke the orchestration service."""

import argparse
import shlex
import sys
from dataclasses import dataclass
from pathlib import Path

from few_chat2agent.coordination import project_lock
from few_chat2agent.orchestration.batch import batch
from few_chat2agent.system import runtime_context
from few_chat2agent.system.bundle import public_command


@dataclass(frozen=True)
class RecoveryRequest:
    project: list[str]
    accept_partial: list[str]
    resolved_blocked: list[str]


def main(argv=None):
    if runtime_context.bind() is not None:
        raise ValueError("Private CLI execution is disabled")
    parser = argparse.ArgumentParser(
        prog=shlex.join(public_command("batch")),
        description="Schedule and manage coordinated tasks.",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser(
        "run",
        help="Execute a batch manifest",
        description="Execute a batch manifest.",
    ).add_argument("manifest", type=Path, help="Path to the batch manifest")
    commands.add_parser(
        "status", help="Display batch status", description="Display batch status."
    ).add_argument("id", help="Full batch identifier")
    resume = commands.add_parser(
        "resume", help="Resume an existing batch", description="Resume an existing batch."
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
    target = str(args.manifest if args.command == "run" else args.id)
    try:
        if args.command == "run":
            return batch.run_manifest(args.manifest)
        if args.command == "status":
            return batch.status(args.id)
        if not args.retry_failed and (
            args.project or args.accept_partial or args.resolved_blocked
        ):
            raise ValueError("Recovery confirmations require --retry-failed")
        recovery = (
            RecoveryRequest(args.project, args.accept_partial, args.resolved_blocked)
            if args.retry_failed
            else None
        )
        return batch.resume_batch(args.id, recovery)
    except project_lock.AdmissionTimeout as error:
        print(f"BUSY: {error}", file=sys.stderr)
        return project_lock.BUSY_EXIT
    except project_lock.ProjectBusy as error:
        print(f"BUSY: already reserved or running: {error}", file=sys.stderr)
        return project_lock.BUSY_EXIT
    except project_lock.ProjectUnknown as error:
        print(
            f"UNKNOWN: resource fenced after unconfirmed execution: {error or target}",
            file=sys.stderr,
        )
        return project_lock.UNKNOWN_EXIT
    except (OSError, ValueError, RuntimeError) as error:
        print(f"Batch: {error}", file=sys.stderr)
        return 2
