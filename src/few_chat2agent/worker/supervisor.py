"""Dedicated Linux subreaper. The service alone owns durable state."""

import hashlib
import json
import os
import shlex
import shutil
import signal
import sys
import time
from contextlib import contextmanager
from dataclasses import asdict, replace
from pathlib import Path

from few_chat2agent.client.transport import Client
from few_chat2agent.shared import execution_gate, process_identity
from few_chat2agent.shared import runtime as runtime_context
from few_chat2agent.shared.bundle import public_command
from few_chat2agent.shared.contracts import intent
from few_chat2agent.shared.contracts.task_result import RunResult, cancelled_result
from few_chat2agent.worker import emergency_abort, handoff_process, quota_recovery
from few_chat2agent.worker.engines import handoff_config
from few_chat2agent.worker.engines.backends import Capability, get_backend
from few_chat2agent.worker.execution import (
    checked_execution,
    repository_scope,
    verify_snapshot,
    workflow_policy,
)


class Supervisor(emergency_abort.Cancellation):
    def __init__(self, job, base):
        self.job = job
        self.attempt = job["attempt"]
        self.execution_id = job["execution_id"]
        self.identity = process_identity.worker_identity(os.getpid())
        self.client = Client(Path(job["data"]))
        self.directory = Path.cwd()
        self.project = Path(job["task"]["project"])
        self.snapshot = job["resources"]
        self.settings = replace(
            handoff_config.validate(job["settings"]),
            backend=job["backend"],
            explicit=tuple(job["recovery"]["model_explicit"]),
        )
        super().__init__(base, settings=self.settings)
        self.session = None
        self.launched = False
        self.backend = get_backend(job["backend"])

    def report(self, event, **payload):
        response = self.client.control(
            f"/v1/attempts/{self.attempt}/worker/{event}",
            dict(
                identity=self.identity,
                binding=self.job["binding"],
                batch_id=self.job["batch"],
                execution_id=self.execution_id,
                **payload,
            ),
        )
        state = response.state
        if event == "claim" and state == "claimed":
            if (
                response.execution_id is None
                or response.execution_id <= self.execution_id
            ):
                raise ValueError("Invalid continuation identity")
            self.execution_id = response.execution_id
        if state == "cancelled":
            self.confirmed = True
        return state

    @contextmanager
    def admission(self):
        with execution_gate.gate(self.directory.parent):
            if self.report("gate") != "running" or self():
                yield False
                return
            verify_snapshot(
                self.project, self.snapshot, "Resources changed before launch"
            )
            self.launched = True
            yield True

    def provisional(self, session):
        if self.report("session", session=session) != "running":
            raise ValueError("Session reservation refused")
        self.session = session
        return session

    def prompt(self, retry):
        body = (
            quota_recovery.CONTINUATION
            if retry
            else self.job["task"]["prompt"].encode()
        )
        if "-r" in self.attempt:
            body += b"\nExplicit recovery. Inspect existing work and partial effects before acting. Preserve prior changes.\n"
        command = shlex.join(public_command("agent", "result", "submit"))
        declaration = (
            "\n\nBefore finishing, submit your self-assessment as JSON on stdin to "
            f"{command}. Use agent result schema for the contract. Report completed work, "
            "checks and limitations. Use SUCCEEDED or WARNING only when all mandatory "
            "criteria are met. On transport failure explicitly retry the identical submission "
            "for this execution. Your final message is not a declaration.\n"
        )
        return (
            body
            + repository_scope(self.project, self.snapshot)
            + workflow_policy(self.settings)
            + declaration.encode()
        )

    def execute(self, command, env, retry=False):
        env = dict(env, FEW_CHAT2AGENT_EXECUTION_ID=str(self.execution_id))
        suffix = "-retry" if retry else ""
        prompt = self.directory / ("prompt" + suffix)
        capture = Capability.EXECUTION_METADATA in self.backend.capabilities
        metadata = self.directory / ("metadata" + suffix) if capture else None
        with prompt.open("xb") as stream:
            stream.write(self.prompt(retry))
        if metadata is not None:
            metadata.touch(mode=0o600, exist_ok=False)
        if self.report("artifacts") != "running":
            return cancelled_result(signal.SIGINT), None
        started = time.time()
        callbacks = {}
        if capture:
            callbacks.update(
                on_provisional=self.provisional, expected_session=self.session
            )
        result = checked_execution(
            self.backend,
            command,
            self.project,
            env,
            prompt,
            metadata,
            self,
            lambda error: print("Capture failed", flush=True),
            **callbacks,
        )
        finished = time.time()
        confirmed = None
        if (
            self.session
            and Capability.SESSION in self.backend.capabilities
            and not result.capture_failed
            and self.backend.session.confirmed_session(metadata, self.session) is True
        ):
            confirmed = self.session
        if Capability.MODEL_CATALOG in self.backend.capabilities:
            observed = {}
            if confirmed and not retry and not self.job.get("requested_session"):
                observed = self.backend.model_catalog.fresh_observation(
                    metadata, self.project, started, resume=None
                )
            result = replace(
                result,
                model_settings=self.backend.model_catalog.model_record(
                    self.settings, observed
                ),
            )
        if (
            retry
            or self()
            or not confirmed
            or result.kind != self.backend.identifier
            or not result.process_exit
            or result.process_exit < 0
            or Capability.QUOTA not in self.backend.capabilities
        ):
            return result, confirmed
        evidence = self.backend.quota.recovery(
            metadata,
            confirmed,
            self.project,
            env,
            started,
            finished,
            diagnose=lambda reason: print("Quota recovery refused", flush=True),
        )
        if (
            not evidence
            or evidence[0] != confirmed
            or not quota_recovery.valid_deadline(evidence[1].deadline)
        ):
            return result, confirmed
        if not handoff_process.descendants_quiescent(self):
            return RunResult(
                "unknown", 76, stage="quiescence", process_exit=result.process_exit
            ), None
        return self.resume(command, env, result, evidence[1])

    def resume(self, command, env, result, reset):
        deadline = reset.deadline + 60
        if (
            self.report(
                "wait", deadline=deadline, session=self.session, result=asdict(result)
            )
            != "waiting"
        ):
            return cancelled_result(signal.SIGTERM, result.process_exit), None
        last = None
        while not self():
            remaining = deadline - time.time()
            now = time.monotonic()
            if remaining <= 0:
                break
            if last is None or now - last >= quota_recovery.broadcast_interval(
                remaining
            ):
                cancel = shlex.join(public_command("cancel-quota-wait", self.attempt))
                print(
                    f"WAIT {self.attempt} {reset.label} {remaining:.0f}s until {deadline}. Cancel with {cancel}",
                    flush=True,
                )
                last = now
            if self.report("gate") != "running":
                break
            time.sleep(min(1, remaining))
        if self() or self.report("claim") != "claimed":
            return cancelled_result(signal.SIGTERM, result.process_exit), None
        verify_snapshot(
            self.project, self.snapshot, "Resources changed during quota wait"
        )
        retry = self.backend.session.quota_resume_command(
            command, self.job.get("requested_session"), self.session, self.settings
        )
        print(f"RESUME {self.attempt} {reset.label}", flush=True)
        return self.execute(retry, env, True)

    def prepare(self):
        diagnostic = "Check project resources and execution permissions"
        try:
            verify_snapshot(
                self.project, self.snapshot, "Resources changed before execution"
            )
            diagnostic = "Check native toolchain setup and executable permissions"
            if self.backend.prepare_environment() is not None:
                raise ValueError
            diagnostic = "Check the prepared bundle CLI for agent result submit"
            cli = Path(public_command()[0])
            if os.pathsep in str(cli.parent):
                raise ValueError
            os.environ["PATH"] = str(cli.parent) + os.pathsep + os.environ["PATH"]
            if shutil.which(cli.name) != str(cli):
                raise ValueError
            diagnostic = "Check execution backend executable permissions"
            executable = self.backend.executable()
            if executable:
                return executable
            diagnostic = (
                f"Required executable {self.backend.identifier} missing after "
                "toolchain preparation. Check installation and PATH"
            )
        except Exception:
            pass
        print(f"Supervisor preparation failed: {diagnostic}.", flush=True)
        return None

    def run(self):
        if self.report("start") != "running":
            return cancelled_result(signal.SIGINT), None
        executable = self.prepare()
        if not executable:
            return RunResult("infrastructure_error", 2, stage="prepare"), None
        env = dict(
            runtime_context.worker_environment(self.client.data),
            FEW_CHAT2AGENT_ATTEMPT=self.attempt,
            FEW_CHAT2AGENT_BATCH_ID=self.job["batch"],
            FEW_CHAT2AGENT_EXECUTION_ID=str(self.execution_id),
        )
        requested = self.job.get("requested_session")
        if requested:
            if Capability.SESSION not in self.backend.capabilities:
                raise ValueError("Backend lacks session support")
            self.provisional(requested)
            try:
                if (
                    self.backend.session.verify_resume(requested, self.project)
                    is not None
                ):
                    raise ValueError("Invalid session verification")
            except (OSError, ValueError):
                print(
                    "Supervisor preparation failed: cannot verify requested session",
                    flush=True,
                )
                return RunResult("infrastructure_error", 2, stage="prepare"), None
        command, capture = self.backend.command(
            executable,
            self.project,
            requested,
            env,
            self,
            scoped=self.job["task"].get("write_scopes") not in (None, ["/"]),
            settings=self.settings,
        )
        if self():
            return cancelled_result(self()), None
        if capture is not (Capability.EXECUTION_METADATA in self.backend.capabilities):
            raise ValueError("Required capture unavailable")
        return self.execute(command, env)


def main():
    job = json.load(sys.stdin)
    binding = job.pop("binding")
    if hashlib.sha256(intent.encode(job)).hexdigest() != binding:
        raise ValueError("Invalid intent")
    job["binding"] = binding
    if Path.cwd() != Path(job["data"]) / "execution" / job["batch"] / job["attempt"]:
        raise ValueError("Invalid working directory")
    handoff_process.enable_subreaper()
    with handoff_process.handled_signals() as base:
        worker = Supervisor(job, base)
        signal.signal(signal.SIGUSR1, lambda *_: setattr(worker, "confirmed", True))
        try:
            result, session = worker.run()
        except Exception:
            print(
                "Supervisor failed during execution"
                if worker.launched
                else "Supervisor preparation failed: check runtime identity, session and capture settings.",
                flush=True,
            )
            result = (
                RunResult("unknown", 76, stage="quiescence")
                if worker.launched
                else RunResult("infrastructure_error", 2, stage="prepare")
            )
            session = None
        quiescent = handoff_process.descendants_quiescent(worker)
        worker.report(
            "finish", result=asdict(result), session=session, quiescent=quiescent
        )


if __name__ == "__main__":
    main()
