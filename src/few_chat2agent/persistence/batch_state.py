"""Durable attempt records, worker evidence and receipt validation."""

import json
import os
import re
import stat
from dataclasses import asdict, dataclass, fields
from pathlib import Path

from few_chat2agent.persistence.json_records import (
    unique_object,
    write_state,
)
from few_chat2agent.persistence.task_result import RunResult, valid_result
from few_chat2agent.system.process_identity import worker_identity

SESSION_PATTERN = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")


@dataclass(frozen=True)
class Attempt:
    attempt_id: str
    project: Path
    receipt: Path
    task_id: str

    def __post_init__(self):
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", self.attempt_id):
            raise ValueError("Invalid attempt id")
        if not self.receipt.is_absolute() or not self.receipt.name:
            raise ValueError("Receipt must be an absolute file path")
        directory = self.receipt.parent.resolve(strict=True)
        if directory == self.project or self.project in directory.parents:
            raise ValueError("Receipt must be outside the project")

    @property
    def identity(self):
        return dict(
            type="few-chat2agent.attempt-claim",
            version=1,
            attempt_id=self.attempt_id,
            project=str(self.project),
            task_id=self.task_id,
        )

    @property
    def claim_path(self):
        return self.receipt.with_name(self.receipt.name + ".started")

    @property
    def worker_path(self):
        return self.receipt.with_name(self.receipt.name + ".worker")

    def publish_worker(self):
        write_state(
            self.worker_path,
            dict(
                self.identity,
                type="few-chat2agent.attempt-worker",
                **worker_identity(os.getpid()),
            ),
        )

    def worker_record(self):
        record = self.read_record(self.worker_path)
        if record is None:
            return None
        pid, ticks, boot_id = (record[key] for key in ("pid", "start_ticks", "boot_id"))
        if (
            type(pid) is not int
            or not 0 < pid < 2**31
            or type(ticks) is not int
            or not 0 <= ticks < 2**64
            or not isinstance(boot_id, str)
            or not SESSION_PATTERN.fullmatch(boot_id)
        ):
            raise ValueError("Invalid worker identity")
        return record

    def worker_is_live(self):
        try:
            record = self.worker_record()
            return record is not None and record == dict(
                self.identity,
                type="few-chat2agent.attempt-worker",
                **worker_identity(record["pid"]),
            )
        except (OSError, ValueError):
            return False

    def claim(self):
        if os.path.lexists(self.receipt):
            raise FileExistsError(f"Receipt already exists: {self.receipt}")
        write_state(self.claim_path, self.identity)

    def finish(self, result):
        if not valid_result(result) or self.read_record(self.claim_path) is None:
            raise ValueError("Cannot publish an invalid or unclaimed attempt result")
        write_state(
            self.receipt,
            dict(
                self.identity, type="few-chat2agent.task-receipt", result=asdict(result)
            ),
        )

    def read_record(self, path):
        def opener(name, flags):
            return os.open(name, flags | os.O_NOFOLLOW | os.O_NONBLOCK)

        try:
            with open(path, "rb", opener=opener) as stream:
                info = os.fstat(stream.fileno())
                if (
                    not stat.S_ISREG(info.st_mode)
                    or info.st_uid != os.getuid()
                    or stat.S_IMODE(info.st_mode) != 0o600
                ):
                    raise ValueError("Unsafe attempt record")
                data = stream.read(4097)
        except FileNotFoundError:
            return None
        if len(data) > 4096:
            raise ValueError("Attempt record is too large")
        try:
            record = json.loads(data, object_pairs_hook=unique_object)
        except RecursionError as error:
            raise ValueError("Attempt record nesting is too deep") from error
        identity = self.identity
        if path == self.receipt:
            identity = dict(identity, type="few-chat2agent.task-receipt")
        elif path == self.worker_path:
            identity = dict(identity, type="few-chat2agent.attempt-worker")
        elif path == self.session_path:
            identity = dict(identity, type="few-chat2agent.attempt-session")
        elif path == self.provisional_path:
            identity = dict(identity, type="few-chat2agent.attempt-provisional")
        if (
            not isinstance(record, dict)
            or type(record.get("version")) is not int
            or any(record.get(k) != v for k, v in identity.items())
        ):
            raise ValueError("Attempt record does not match its identity")
        keys = set(self.identity)
        if path == self.receipt:
            keys.add("result")
        elif path in (self.session_path, self.provisional_path):
            keys.add("session_id")
        elif path == self.worker_path:
            keys.update(("pid", "start_ticks", "boot_id"))
        if record.keys() != keys:
            raise ValueError("Invalid attempt record fields")
        return record

    @property
    def session_path(self):
        return self.claim_path.with_suffix(".session")

    @property
    def provisional_path(self):
        return self.claim_path.with_suffix(".provisional")

    def session(self, *, provisional=False):
        if self.read_record(self.claim_path) is None:
            return None
        record = self.read_record(
            self.provisional_path if provisional else self.session_path
        )
        value = record.get("session_id") if record else None
        return (
            value
            if isinstance(value, str) and SESSION_PATTERN.fullmatch(value)
            else None
        )

    def status(self) -> tuple[str, RunResult | None]:
        """Return (not_started, unknown, or finished) and a verified result, if present."""
        record = self.read_record(self.receipt)
        claim = self.read_record(self.claim_path)
        # Do not accept a receipt alongside incompatible coordination evidence.
        worker = self.worker_record()
        session_ids = set()
        for path in (self.session_path, self.provisional_path):
            evidence = self.read_record(path)
            if evidence is not None:
                value = evidence["session_id"]
                if (
                    claim is None
                    or not isinstance(value, str)
                    or not SESSION_PATTERN.fullmatch(value)
                ):
                    raise ValueError("Invalid attempt session evidence")
                session_ids.add(value)
        if len(session_ids) > 1:
            raise ValueError("Conflicting attempt session evidence")
        if worker is not None and claim is None:
            raise ValueError("Worker evidence without attempt claim")
        if record is None:
            return ("unknown" if claim is not None else "not_started"), None
        if claim is None or not isinstance(record.get("result"), dict):
            raise ValueError("Receipt is missing its claim or result")
        expected = {field.name for field in fields(RunResult)}
        if record["result"].keys() != expected:
            raise ValueError("Incomplete receipt result")
        try:
            result = RunResult(**record["result"])
        except TypeError as error:
            raise ValueError("Invalid receipt result") from error
        if not valid_result(result):
            raise ValueError("Invalid receipt result")
        return ("unknown" if result.kind == "unknown" else "finished"), result
