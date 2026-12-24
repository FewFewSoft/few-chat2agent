"""Cooperative cancellation and launch serialization for the task manager."""

import os
import re
import signal
import sys
from contextlib import contextmanager, nullcontext

from few_chat2agent.coordination import task_registry
from few_chat2agent.persistence.json_records import read_json, read_text
from few_chat2agent.system.signal_tree import Escalation

SCOPE_ENV = "FEW_CHAT2AGENT_CONVERSATION"
ID = r"[0-9a-f]{32}"


def conversation():
    scope = os.environ.get(SCOPE_ENV)
    if scope is not None and not re.fullmatch(ID, scope):
        raise ValueError(f"{SCOPE_ENV} must be a 32-character lowercase hexadecimal ID")
    return scope


def batch_abort_requested(directory):
    marker = directory / "aborted.json"
    try:
        record = read_json(read_text(marker, limit=256, private=True))
    except FileNotFoundError:
        return False
    if (
        not isinstance(record, dict)
        or type(record.get("version")) is not int
        or record
        != {"type": "few-chat2agent.batch-abort", "version": 1, "requested": True}
        or record["requested"] is not True
    ):
        raise ValueError(
            "Incompatible batch abort marker; preserve the marker and refuse admission"
        )
    return True


class Cancellation:
    def __init__(self, base, *, token=None, batch=None, settings=None):
        self.base = base.base if isinstance(base, Cancellation) else base
        self.token = token
        self.batch = batch
        self.confirmed = False
        self.escalation = Escalation(settings)

    def requested(self, state=None):
        if self.confirmed or self.token is None and self.batch is None:
            return self.confirmed
        if state is None:
            with task_registry.locked_registry(write=False) as (_, current):
                return self.requested(current)
        batch = self.batch
        batch_aborted = False
        if batch is not None:
            try:
                batch_aborted = batch_abort_requested(batch)
            except (OSError, ValueError) as error:
                print(f"Batch cancellation evidence invalid: {error}", file=sys.stderr)
                batch_aborted = True
        if batch is not None and batch_aborted:
            location = batch
        elif self.token is not None and state.get(self.token, {}).get("abort"):
            location = task_registry.registry_root()
        else:
            return False
        # The writer might have died after publishing the name but before fsync.
        fd = os.open(location, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        self.confirmed = True
        return True

    def __call__(self):
        return signal.SIGINT if self.requested() else self.base()

    @contextmanager
    def admission(self):
        lock = (
            task_registry.locked_registry(write=True)
            if self.token or self.batch
            else nullcontext((None, {}))
        )
        with lock as (_, state):
            yield not (self.requested(state) or self.base())


def launch_gate(cancelled):
    if isinstance(cancelled, Cancellation):
        return cancelled.admission()
    return nullcontext(not cancelled())
