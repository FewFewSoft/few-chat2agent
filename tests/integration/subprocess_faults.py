"""Explicit fault adapters copied as sitecustomize.py only into test fixtures.

All changes are to dependencies in the fixture interpreter. Production source
files and admission checks are used as shipped.
"""

import os
import sys
import time
from contextlib import contextmanager
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import patch


def install():
    fault = os.environ.get("FIXTURE_FAULT")
    argv = sys.orig_argv[1:]
    module = None
    args = []
    if "-m" in argv:
        index = argv.index("-m")
        module = argv[index + 1]
        args = argv[index + 2 :]
    else:
        for index, value in enumerate(argv):
            if Path(value).name == "few-chat2agent" and len(argv) > index + 1:
                module = {
                    "run": "few_chat2agent.orchestration.tasks.run_codex",
                    "batch": "few_chat2agent.orchestration.batch.batch",
                }.get(argv[index + 1])
                args = argv[index + 2 :]
                break
    targets = {
        "few_chat2agent.orchestration.batch.batch": "batch",
        "few_chat2agent.orchestration.tasks.run_codex": "run_codex",
        "few_chat2agent.integrations.codex.codex_notice": "codex_notice",
    }
    if module not in targets or not fault:
        return
    target = targets[module]
    internal = Path(os.environ["FIXTURE_INTERNAL"])
    expected = Path(sys.prefix).parent / "src/few_chat2agent"
    if expected.resolve() != internal.resolve() or Path("/tmp") not in internal.parents:
        raise ValueError("Fault target is outside the private fixture")
    sys.path.insert(0, "/source/tests")
    from isolated_tests import verify_namespace

    verify_namespace()
    sys.path.pop(0)
    package = find_spec("few_chat2agent")
    if package is None or Path(package.origin).resolve().parent != internal.resolve():
        raise ValueError("Fault target is outside the imported fixture package")
    if fault == "parser-exit" and target == "codex_notice":
        os._exit(23)
    from few_chat2agent.coordination import emergency_abort
    from few_chat2agent.orchestration.recovery import quota_recovery
    from few_chat2agent.persistence.batch_state import Attempt

    def pause(marker, stop=lambda: False):
        marker.touch()
        deadline = time.monotonic() + 10
        while not stop() and time.monotonic() < deadline:
            time.sleep(0.02)

    if fault == "admission-clock":
        from few_chat2agent.coordination import project_lock

        original = project_lock.resource_admission
        gate = Path(os.environ["FIXTURE_ADMISSION_ROOT"])
        rank = int(os.environ["FIXTURE_ADMISSION_RANK"])
        timeout = os.environ["FIXTURE_ADMISSION_TIMEOUT"] == "1"
        acquisitions = 0

        def wait_for(name):
            deadline = time.monotonic() + 8
            while not (gate / name).exists():
                assert time.monotonic() < deadline, name
                time.sleep(0.01)

        class AdmissionClock:
            ticks = 0

            def monotonic(self):
                return self.ticks / 20

            def sleep(self, duration):
                assert abs(duration - 0.05) < 1e-9, duration
                self.ticks += 1
                if self.ticks == 1:
                    (gate / "admission-retried").touch()
                    if not timeout:
                        wait_for("admission-released")
                if self.ticks == 300:
                    (gate / "admission-deadline").touch()

        @contextmanager
        def resource_admission(directory):
            nonlocal acquisitions
            acquisitions += 1
            if acquisitions == rank:
                (gate / "admission-ready").touch()
                wait_for("admission-held")
                with patch.object(project_lock, "time", AdmissionClock()):
                    with original(directory) as fd:
                        yield fd
            else:
                with original(directory) as fd:
                    yield fd

        project_lock.resource_admission = resource_admission
    elif fault == "before-admission" and target == "batch":
        original = emergency_abort.launch_gate

        def launch_gate(cancelled):
            if isinstance(cancelled, emergency_abort.Cancellation) and cancelled.batch:
                pause(cancelled.batch / "before-admission", cancelled)
            return original(cancelled)

        emergency_abort.launch_gate = launch_gate
    elif fault == "before-spawn" and target == "batch":
        original = Attempt.claim

        def claim(attempt):
            original(attempt)
            pause(attempt.receipt.parent / "before-spawn")

        Attempt.claim = claim
    elif (
        fault in ("unconfirmed-quiescence", "quiescence-error")
        and target == "batch"
        and args[:1] == ["--v2-worker"]
    ):
        from few_chat2agent.orchestration.tasks import run_codex

        original = run_codex.descendants_quiescent

        def unconfirmed(cancelled=None):
            original(cancelled)
            if fault == "quiescence-error":
                raise ValueError("Fixture quiescence verification failed")
            return False

        run_codex.descendants_quiescent = unconfirmed
    elif fault == "before-receipt" and target == "batch":
        original = Attempt.finish

        def finish(attempt, result):
            marker = attempt.receipt.parent / "before-receipt"
            marker.write_text(str(os.getpid()))
            time.sleep(7)
            return original(attempt, result)

        Attempt.finish = finish
    elif fault == "worker-probe" and target == "batch":
        original = Attempt.worker_is_live

        def worker_is_live(attempt):
            running = original(attempt)
            if running:
                (attempt.project / "wait-first.release").touch()
                deadline = time.monotonic() + 5
                while not attempt.receipt.exists() and time.monotonic() < deadline:
                    time.sleep(0.01)
            return running

        Attempt.worker_is_live = worker_is_live
    elif fault == "between-tasks" and target == "batch":
        from few_chat2agent.orchestration.batch import batch_scheduler

        original = batch_scheduler.schedule

        def schedule(
            directory, state, batch_fd, resources, union, cap, policy, locks, cancelled
        ):
            sorter = batch_scheduler.TopologicalSorter
            first = state["manifest"]["tasks"][0]["id"]
            scheduler_graph = None

            class FixtureSorter(sorter):
                def __init__(self, *args, **kwargs):
                    nonlocal scheduler_graph
                    super().__init__(*args, **kwargs)
                    if scheduler_graph is None:
                        scheduler_graph = self

                def done(self, *names):
                    super().done(*names)
                    marker = directory / "between"
                    if (
                        self is scheduler_graph
                        and first in names
                        and not marker.exists()
                    ):
                        pause(marker, cancelled)

            with patch.object(batch_scheduler, "TopologicalSorter", FixtureSorter):
                return original(
                    directory,
                    state,
                    batch_fd,
                    resources,
                    union,
                    cap,
                    policy,
                    locks,
                    cancelled,
                )

        batch_scheduler.schedule = schedule
    elif fault in ("quota-clock", "quota-claimed"):
        original = quota_recovery.wait
        gate = Path(os.environ["FIXTURE_QUOTA_GATE"])

        class Clock:
            def time(self):
                return time.time() + (7 * 86400 + 120 if gate.exists() else 0)

            def monotonic(self):
                return time.monotonic()

            def sleep(self, seconds):
                return time.sleep(seconds)

        def wait(token, reset, cancelled, notify, prepare):
            with patch.object(quota_recovery, "time", Clock()):
                result = original(token, reset, cancelled, notify, prepare)
            if fault == "quota-claimed" and result == "waiting":
                pause(gate.parent / "retry-claimed", cancelled)
            return result

        quota_recovery.wait = wait


try:
    install()
except Exception as error:
    print(f"Fixture fault setup failed: {error}", file=sys.stderr, flush=True)
    os._exit(2)
