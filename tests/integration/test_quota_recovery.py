"""Offline coverage for quota evidence and the interruptible wait."""

import io
import json
import os
import shlex
import signal
import tempfile
import unittest
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from isolated_tests import require_isolation

from few_chat2agent.cli import task_registry_cli
from few_chat2agent.coordination import task_registry
from few_chat2agent.integrations.codex import codex_notice, quota_evidence
from few_chat2agent.orchestration.recovery import quota_recovery
from few_chat2agent.orchestration.tasks import run_codex
from few_chat2agent.persistence.batch_state import RunResult
from few_chat2agent.system.bundle import public_command

SESSION = "12345678-1234-1234-1234-123456789abc"
NOW = 1800000000


def reset(at, minutes=300):
    return quota_recovery.QuotaReset(((minutes, at),))


def limits(now, delay=30):
    return dict(
        limit_id="codex",
        rate_limit_reached_type="rate_limit_reached",
        primary=dict(window_minutes=300, used_percent=100, resets_at=now + delay),
        secondary=dict(window_minutes=10080, used_percent=20, resets_at=now + 86400),
    )


class QuotaRecoveryTests(unittest.TestCase):
    def setUp(self):
        require_isolation()
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        from few_chat2agent.system import runtime_context

        original = runtime_context.coordination_path
        patcher = patch.object(
            runtime_context,
            "coordination_path",
            side_effect=lambda name: (
                self.root / "registry" if name == "registry" else original(name)
            ),
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def rollout_path(self):
        directory = self.root / "sessions/2026/12/12"
        directory.mkdir(parents=True, exist_ok=True)
        return directory / f"rollout-test-{SESSION}.jsonl"

    def rollout_text(self, rows, session=SESSION):
        return "".join(
            json.dumps(row) + "\n"
            for row in [dict(type="session_meta", payload=dict(id=session)), *rows]
        )

    def test_only_structured_supported_quota_refusal(self):
        path = self.root / "metadata"
        terminal = {
            "codexErrorInfo": quota_evidence.REFUSAL,
            "rate_limits": limits(NOW),
        }

        def check(error, expected=None, session=SESSION):
            path.write_text(
                json.dumps(
                    {
                        "type": "few-chat2agent.capture-evidence",
                        "version": 1,
                        "session": session,
                    }
                )
                + "\n"
                + json.dumps(
                    {
                        "type": "few-chat2agent.capture-evidence",
                        "version": 1,
                        "terminal": error,
                    }
                )
                + "\n"
            )
            return quota_evidence.recovery(
                path, expected, self.root, {"CODEX_HOME": str(self.root)}, NOW - 1, NOW
            )

        self.assertEqual(check(terminal), (SESSION, reset(NOW + 30)))
        self.assertIsNone(
            check(terminal, expected="12345678-1234-1234-1234-123456789aaa")
        )
        self.assertIsNone(check(terminal, session="invalid"))
        self.assertIsNone(check(dict(terminal, codexErrorInfo="rateLimitExceeded")))
        self.assertIsNone(check({"message": "Usage limit reached"}))
        for primary, weekly, expiry in [
            (100, 20, NOW - 1),
            (100, 20, (NOW + 30) * 1000),
        ]:
            windows = limits(NOW)
            windows["primary"].update(used_percent=primary, resets_at=expiry)
            windows["secondary"]["used_percent"] = weekly
            self.assertIsNone(check(dict(terminal, rate_limits=windows)))
        windows = limits(NOW)
        windows["secondary"]["used_percent"] = 100
        self.assertEqual(
            check(dict(terminal, rate_limits=windows)),
            (
                SESSION,
                quota_recovery.QuotaReset(((300, NOW + 30), (10080, NOW + 86400))),
            ),
        )
        windows["primary"]["used_percent"] = 80
        self.assertEqual(
            check(dict(terminal, rate_limits=windows)),
            (SESSION, reset(NOW + 86400, 10080)),
        )
        windows["primary"] = None
        self.assertEqual(
            check(dict(terminal, rate_limits=windows)),
            (SESSION, reset(NOW + 86400, 10080)),
        )
        self.assertIsNone(
            check(dict(terminal, rate_limits=windows, individual_limit="unknown"))
        )
        self.assertIsNone(
            check(
                dict(
                    terminal,
                    rate_limits=dict(windows, secondary={"window_minutes": 300}),
                )
            )
        )
        del windows["primary"]
        self.assertIsNone(check(dict(terminal, rate_limits=windows)))
        for expired_or_outside in (NOW, NOW + 10080 * 60 + 1):
            windows = limits(NOW)
            windows["secondary"]["resets_at"] = expired_or_outside
            self.assertIsNone(check(dict(terminal, rate_limits=windows)))
        windows = limits(NOW)
        del windows["rate_limit_reached_type"]
        self.assertEqual(
            check(dict(terminal, rate_limits=windows)), (SESSION, reset(NOW + 30))
        )
        self.assertIsNone(check(dict(rate_limits=windows)))

    def test_rollout_requires_a_fresh_matching_terminal_error_and_snapshot(self):
        path = self.root / "metadata"
        path.write_text(
            json.dumps(
                {
                    "type": "few-chat2agent.capture-evidence",
                    "version": 1,
                    "session": SESSION,
                }
            )
            + "\n"
            + json.dumps(
                {
                    "type": "few-chat2agent.capture-evidence",
                    "version": 1,
                    "terminal": {"message": "refused"},
                }
            )
            + "\n"
        )
        directory = self.root / "sessions/2026/01/01"
        directory.mkdir(parents=True)
        rollout = directory / f"rollout-test-{SESSION}.jsonl"

        def event(stamp, payload):
            return dict(
                type="event_msg",
                payload=payload,
                timestamp=datetime.fromtimestamp(stamp, UTC).isoformat(),
            )

        error = dict(
            type="error", codex_error_info="usage_limit_exceeded", message="refused"
        )
        snapshot = dict(type="token_count", rate_limits=limits(NOW))
        header = dict(type="session_meta", payload=dict(id=SESSION))

        def check(observed, failed, refusal):
            rollout.write_text(
                "".join(
                    json.dumps(row) + "\n"
                    for row in [
                        header,
                        event(observed, snapshot),
                        event(failed, refusal),
                    ]
                )
            )
            return quota_evidence.recovery(
                path, None, self.root, {"CODEX_HOME": str(self.root)}, NOW - 10, NOW
            )

        self.assertEqual(check(NOW - 2, NOW - 1, error), (SESSION, reset(NOW + 30)))
        self.assertIsNone(check(NOW - 11, NOW - 1, error))
        self.assertIsNone(check(NOW - 9, NOW - 1, error))
        self.assertIsNone(check(NOW - 2, NOW - 1, dict(error, message="other")))
        self.assertIsNone(check(NOW - 2, NOW - 1, dict(error, type="turn_complete")))

    def test_streaming_rollout_retains_evidence_beyond_old_tail(self):
        path = self.rollout_path()
        metadata = self.root / "metadata"
        metadata.write_text(
            json.dumps(
                {
                    "type": "few-chat2agent.capture-evidence",
                    "version": 1,
                    "session": SESSION,
                }
            )
            + "\n"
            + json.dumps(
                {
                    "type": "few-chat2agent.capture-evidence",
                    "version": 1,
                    "terminal": {"message": "refused", "turn_id": "current"},
                }
            )
            + "\n"
        )

        def event(stamp, event_type, **payload):
            return dict(
                type="event_msg",
                timestamp=datetime.fromtimestamp(stamp, UTC).isoformat(),
                payload=dict(type=event_type, **payload),
            )

        start = event(NOW - 4, "task_started", turn_id="current")
        snapshot = event(
            NOW - 3, "token_count", rate_limits=limits(NOW), turn_id="current"
        )
        filler = event(NOW - 2, "agent_message", message="x" * 16000, turn_id="current")
        terminal = event(
            NOW - 1,
            "error",
            codex_error_info="usage_limit_exceeded",
            message="refused",
            turn_id="current",
        )
        rows = [start, snapshot, *([filler] * 64), terminal]
        diagnostics = []

        def check(records, expected=None, **options):
            path.write_text(self.rollout_text(records, **options))
            diagnostics.clear()
            self.assertEqual(
                quota_evidence.recovery(
                    metadata,
                    SESSION,
                    self.root,
                    {"CODEX_HOME": str(self.root)},
                    NOW - 5,
                    NOW,
                    diagnose=diagnostics.append,
                ),
                expected,
            )
            if expected is None:
                self.assertEqual(len(diagnostics), 1)

        check(rows, (SESSION, reset(NOW + 30)))
        self.assertGreater(path.stat().st_size, 1017912)
        reordered = limits(NOW)
        reordered["primary"], reordered["secondary"] = (
            reordered["secondary"],
            reordered["primary"],
        )
        check(
            [start, event(NOW - 3, "token_count", rate_limits=reordered), *rows[2:]],
            (SESSION, reset(NOW + 30)),
        )
        weekly_only = dict(
            limit_id="codex",
            plan_type="prolite",
            primary=dict(window_minutes=10080, used_percent=100, resets_at=NOW + 86400),
            secondary=None,
        )
        check(
            [start, event(NOW - 3, "token_count", rate_limits=weekly_only), *rows[2:]],
            (SESSION, reset(NOW + 86400, 10080)),
        )
        for conflict in (
            event(NOW - 4, "task_started", turn_id="current"),
            event(NOW - 4, "agent_message", turn_id="different"),
            event(NOW - 4, "agent_message", session_id="different"),
            event(NOW - 4, "turn_aborted"),
            event(NOW - 4, "error", message="unrelated"),
            event(NOW + 1, "agent_message"),
            dict(start, payload=[]),
            dict(start, timestamp="invalid"),
        ):
            with self.subTest(conflict=conflict):
                check([start, conflict, *rows[1:]])
        check(rows, session="different")
        check([*rows, event(NOW, "turn_aborted")])
        check(
            [*rows[:-1], dict(terminal, payload=dict(type="error", message="refused"))]
        )
        check(
            [event(NOW - 6, "token_count", rate_limits=limits(NOW)), start, *rows[2:]]
        )
        weekly = limits(NOW)
        weekly["secondary"]["used_percent"] = 100
        check(
            [start, event(NOW - 3, "token_count", rate_limits=weekly), *rows[2:]],
            (
                SESSION,
                quota_recovery.QuotaReset(((300, NOW + 30), (10080, NOW + 86400))),
            ),
        )

        conflict = event(
            NOW - 1,
            "error",
            codex_error_info="usage_limit_exceeded",
            message="refused",
            turn_id="current",
            rate_limits=limits(NOW),
        )
        check(
            [
                start,
                event(NOW - 3, "token_count", rate_limits=weekly),
                *rows[2:-1],
                conflict,
            ]
        )

        # An invalid record hidden before the former tail still prevents recovery.
        for invalid in (
            "{broken}",
            '{"type":"event_msg","type":"event_msg"}',
            json.dumps(
                dict(filler, payload=dict(type="agent_message", value=float("nan")))
            ),
        ):
            path.write_text(
                self.rollout_text(rows).replace("\n", "\n" + invalid + "\n", 1)
            )
            self.assertIsNone(
                quota_evidence.recovery(
                    metadata,
                    SESSION,
                    self.root,
                    {"CODEX_HOME": str(self.root)},
                    NOW - 5,
                    NOW,
                )
            )

    def test_streaming_limits_and_partial_records_have_safe_diagnostics(self):
        path = self.rollout_path()
        metadata = self.root / "metadata"
        metadata.write_text(
            json.dumps(
                {
                    "type": "few-chat2agent.capture-evidence",
                    "version": 1,
                    "session": SESSION,
                }
            )
            + "\n"
            + json.dumps(
                {
                    "type": "few-chat2agent.capture-evidence",
                    "version": 1,
                    "terminal": {"message": "refused"},
                }
            )
            + "\n"
        )
        header = self.rollout_text([])
        for content, limits_patch, reason in (
            (
                header + "x" * 200,
                {"ROLLOUT_IO_BYTES": 128},
                "rollout I/O budget exceeded",
            ),
            (
                header + "x" * 200,
                {"ROLLOUT_LINE_BYTES": 128},
                "rollout line size limit exceeded",
            ),
            (header + '{"type":"event_msg"}', {}, "incomplete rollout JSONL record"),
        ):
            with self.subTest(reason=reason), ExitStack() as stack:
                if limits_patch:
                    stack.enter_context(patch.multiple(quota_evidence, **limits_patch))
                path.write_text(content)
                diagnostics = []
                self.assertIsNone(
                    quota_evidence.recovery(
                        metadata,
                        SESSION,
                        self.root,
                        {"CODEX_HOME": str(self.root)},
                        NOW - 5,
                        NOW,
                        diagnose=diagnostics.append,
                    )
                )
                self.assertEqual(diagnostics, [reason])

    def test_inspection_reports_quota_refusal_before_fixture_cleanup(self):
        reason = "rollout I/O budget exceeded"
        (self.root / "quota-refusal").write_text(reason)
        (self.root / "status").write_text("19\n")
        stderr = io.StringIO()
        with (
            patch.object(
                run_codex.subprocess, "run", return_value=SimpleNamespace(returncode=0)
            ) as fake,
            redirect_stderr(stderr),
            redirect_stdout(io.StringIO()),
        ):
            status = run_codex.inspect(
                "fake-tmux",
                self.root,
                "fixture",
                self.root,
                [],
                True,
                {},
                lambda: 0,
                None,
                None,
                None,
                run_codex.handoff_config.Settings(),
            )
        self.assertEqual(status, 19)
        self.assertEqual(fake.call_count, 2)
        (self.root / "quota-refusal").unlink()
        self.assertEqual(stderr.getvalue(), f"Codex quota recovery refused: {reason}\n")

    def test_capture_rejects_truncated_and_inconsistent_streams(self):
        path = self.root / "metadata"
        thread = json.dumps(dict(type="thread.started", thread_id=SESSION)) + "\n"
        failure = (
            json.dumps(
                dict(
                    type="turn.failed",
                    error=dict(
                        codexErrorInfo="usageLimitExceeded", rate_limits=limits(NOW)
                    ),
                )
            )
            + "\n"
        )
        other = thread.replace(SESSION, "12345678-1234-1234-1234-123456789aaa")
        success = json.dumps(dict(type="turn.completed")) + "\n"
        turn = json.dumps(dict(type="turn.started")) + "\n"
        conflict = json.dumps(dict(type="error", message="different error")) + "\n"
        other_limit_failure = (
            json.dumps(
                dict(
                    type="turn.failed",
                    error=dict(
                        codexErrorInfo="usageLimitExceeded",
                        rate_limits=limits(NOW),
                        spend_control_reached=True,
                    ),
                )
            )
            + "\n"
        )
        for stream, accepted in (
            (thread + failure, True),
            (thread + failure.rstrip(), False),
            (thread + other + failure, False),
            (failure, False),
            (failure + thread, False),
            (thread + failure + "{broken\n", False),
            (thread + failure + success, False),
            (thread + failure + turn, False),
            (thread + failure + failure, False),
            (thread + conflict + failure, False),
            (thread + other_limit_failure, False),
        ):
            with patch.object(
                codex_notice.sys, "stdin", io.TextIOWrapper(io.BytesIO(stream.encode()))
            ):
                with redirect_stdout(io.StringIO()):
                    codex_notice.capture(path)
            self.assertEqual(
                bool(quota_evidence.recovery(path, None, self.root, {}, NOW - 1, NOW)),
                accepted,
            )

    def test_refusal_diagnostic_omits_captured_message_and_rollout_contents(self):
        metadata = self.root / "metadata"
        metadata.write_text(
            json.dumps(
                {
                    "type": "few-chat2agent.capture-evidence",
                    "version": 1,
                    "session": SESSION,
                }
            )
            + "\n"
            + json.dumps(
                {
                    "type": "few-chat2agent.capture-evidence",
                    "version": 1,
                    "terminal": {"message": "sensitive text"},
                }
            )
            + "\n"
        )
        self.rollout_path().write_text("sensitive rollout contents\n")
        diagnostics = []
        self.assertIsNone(
            quota_evidence.recovery(
                metadata,
                None,
                self.root,
                {"CODEX_HOME": str(self.root)},
                NOW - 1,
                NOW,
                diagnose=diagnostics.append,
            )
        )
        self.assertEqual(diagnostics, ["invalid capture metadata or rollout"])

    def test_wait_adapts_and_claims_at_reset_plus_sixty(self):
        token = task_registry.start("project", "test", pid=os.getpid())
        clock = [NOW]
        times = []
        notices = []

        def sleep(seconds):
            clock[0] += seconds

        def notify(message, phase, code):
            self.assertEqual((phase, code), ("WAIT", 0))
            times.append(clock[0] - NOW)
            notices.append(message)

        fixture_clock = SimpleNamespace(
            time=lambda: clock[0], monotonic=lambda: clock[0], sleep=sleep
        )
        state = quota_recovery.wait(
            token,
            reset(NOW + 12005 - 60),
            lambda: 0,
            notify,
            lambda: self.assertEqual(clock[0] - NOW, 12005),
            clock=fixture_clock,
        )
        self.assertEqual(state, "waiting")
        self.assertEqual(times[:5], [0, 3600, 5400, 7200, 8405])
        self.assertEqual(times[-2:], [11405, 11705])
        self.assertIn("1h 20m remaining", notices[3])
        self.assertIn("5m remaining", notices[-1])
        self.assertEqual(len(notices), len(times))
        self.assertIn("cancel-quota-wait " + token, notices[0])
        self.assertIsNone(task_registry.quota_wait(token, cancel=True))

    def test_weekly_wait_broadcast_cadence_and_two_unit_format(self):
        token = "fixture"
        elapsed = 0
        total = 3 * 86400 + 12 * 3600
        broadcasts = []
        phase = None

        def sleep(seconds):
            nonlocal elapsed
            elapsed += seconds

        def begin(task):
            nonlocal phase
            self.assertEqual(task, token)
            phase = "waiting"

        def claim(task, *, claim=False):
            nonlocal phase
            previous = phase
            if claim:
                phase = None
            return previous

        def notify(message, kind, code):
            self.assertEqual((kind, code), ("WAIT", 0))
            self.assertIn("7-day quota", message)
            broadcasts.append((elapsed, message))

        clock = SimpleNamespace(
            time=lambda: NOW + elapsed, monotonic=lambda: elapsed, sleep=sleep
        )
        with (
            patch.object(quota_recovery, "time", clock),
            patch.object(task_registry, "begin_quota_wait", begin),
            patch.object(task_registry, "quota_wait", claim),
        ):
            state = quota_recovery.wait(
                token,
                reset(NOW + total - 60, 10080),
                lambda: 0,
                notify,
                lambda: self.assertEqual(elapsed, total),
            )
        self.assertEqual(state, "waiting")
        self.assertIsNone(phase)
        self.assertIn("3d 12h remaining", broadcasts[0][1])
        remaining = [total - when for when, _ in broadcasts]
        self.assertEqual(
            remaining,
            [
                302400,
                259200,
                216000,
                172800,
                129600,
                86400,
                75600,
                64800,
                54000,
                43200,
                32400,
                21600,
                18000,
                14400,
                10800,
                7200,
                5400,
                3600,
                3000,
                2400,
                1800,
                1500,
                1200,
                900,
                600,
                300,
            ],
        )
        self.assertEqual(len(set(remaining)), len(remaining))

    def test_cancellation_during_periodic_broadcast_prevents_resume(self):
        token = task_registry.start("project", "test", pid=os.getpid())
        clock = [NOW]
        notices = []

        def sleep(seconds):
            clock[0] += seconds

        def notify(message, phase, code):
            self.assertEqual((phase, code), ("WAIT", 0))
            notices.append(message)
            if len(notices) == 2:
                self.assertEqual(
                    task_registry.quota_wait(token, cancel=True), "waiting"
                )

        fake = SimpleNamespace(
            time=lambda: clock[0], monotonic=lambda: clock[0], sleep=sleep
        )
        with patch.object(quota_recovery, "time", fake):
            state = quota_recovery.wait(
                token, reset(NOW + 900, 10080), lambda: 0, notify, self.fail
            )
        self.assertEqual(state, "cancelled")
        self.assertLess(clock[0], NOW + 960)
        self.assertEqual(len(notices), 2)
        self.assertIsNone(task_registry.quota_wait(token, claim=True))

    def test_restart_cannot_claim_old_wait(self):
        token = task_registry.start("project", "test", pid=os.getpid(), supervised=True)
        task_registry.begin_quota_wait(token)
        with task_registry.locked_registry(write=False) as (_, state):
            self.assertEqual(state[token]["quota_wait"], "waiting")
            self.assertNotIn("deadline", state[token])
            self.assertNotIn("reset", state[token])
        # A new worker identity (including a changed boot ID) invalidates the marker.
        with patch.object(task_registry, "identity", return_value=["new boot", "1"]):
            self.assertIsNone(task_registry.quota_wait(token, claim=True))
            self.assertEqual(task_registry.cancel_all_quota_waits(), 0)
            with self.assertRaises(task_registry.UnknownTask):
                task_registry.begin_quota_wait(token)

    def test_cancellation_wins_at_launch_gate_and_never_targets_an_active_task(self):
        token = task_registry.start("project", "test", pid=os.getpid())
        other = task_registry.start("project", "other", pid=os.getpid())

        def prepare():
            self.assertIsNone(task_registry.quota_wait(other, cancel=True))
            self.assertEqual(task_registry.quota_wait(token, cancel=True), "waiting")

        with patch.object(quota_recovery.time, "time", return_value=NOW):
            state = quota_recovery.wait(
                token, reset(NOW - 60), lambda: 0, lambda *args: None, prepare
            )
        self.assertEqual(state, "cancelled")
        self.assertIsNone(task_registry.quota_wait(token, cancel=True))

    def test_cancel_all_cli_only_marks_live_pending_retries(self):
        first = task_registry.start("project", "first", pid=os.getpid())
        second = task_registry.start("project", "second", pid=os.getpid())
        individual = task_registry.start("project", "individual", pid=os.getpid())
        claimed = task_registry.start("project", "claimed", pid=os.getpid())
        stale = task_registry.start("project", "stale", pid=os.getpid())
        manual = task_registry.start("project", "manual")
        for token in (first, second, individual, claimed, stale):
            task_registry.begin_quota_wait(token)
        self.assertEqual(task_registry.quota_wait(claimed, claim=True), "waiting")
        with task_registry.locked_registry(write=True) as (directory, state):
            state[stale]["identity"][0] = "expired boot"
            task_registry.save(directory, state)

        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(task_registry_cli.main([individual], cancel=True), 0)
            self.assertEqual(task_registry_cli.main(["--all"], cancel=True), 0)
            self.assertEqual(task_registry_cli.main(["--all"], cancel=True), 0)
        self.assertEqual(
            output.getvalue().splitlines(),
            [
                f"Quota wait cancellation requested for task {individual}",
                "Pending quota retry cancellations requested: 2",
                "No pending automatic quota retries.",
            ],
        )
        self.assertEqual(task_registry.quota_wait(first, claim=True), "cancelled")
        self.assertEqual(task_registry.quota_wait(second, claim=True), "cancelled")
        self.assertEqual(task_registry.quota_wait(individual, claim=True), "cancelled")
        with task_registry.locked_registry(write=False) as (_, state):
            self.assertNotIn("quota_wait", state[claimed])
            self.assertEqual(state[stale]["quota_wait"], "waiting")
            self.assertNotIn("quota_wait", state[manual])

    def test_cancel_all_at_launch_gate_blocks_retry(self):
        token = task_registry.start("project", "test", pid=os.getpid())

        def prepare():
            self.assertEqual(task_registry.cancel_all_quota_waits(), 1)

        with patch.object(quota_recovery.time, "time", return_value=NOW):
            state = quota_recovery.wait(
                token, reset(NOW - 60), lambda: 0, lambda *args: None, prepare
            )
        self.assertEqual(state, "cancelled")

    def test_cancel_cli_help_and_empty_registry(self):
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(task_registry_cli.main(["--help"], cancel=True), 0)
            self.assertEqual(task_registry_cli.main(["--all"], cancel=True), 0)
        self.assertIn(
            "Example: " + shlex.join(public_command("cancel-quota-wait", "--all")),
            output.getvalue(),
        )
        self.assertIn("No pending automatic quota retries.", output.getvalue())

    def test_signal_cancels_wait_before_launch_and_clears_its_state(self):
        token = task_registry.start("project", "test", pid=os.getpid())
        number = 0

        def notify(*args):
            nonlocal number
            number = signal.SIGINT

        with patch.object(quota_recovery.time, "time", return_value=NOW):
            state = quota_recovery.wait(
                token, reset(NOW + 30), lambda: number, notify, self.fail
            )
        self.assertIsNone(state)
        self.assertIsNone(task_registry.quota_wait(token, cancel=True))

    def test_recovery_never_waits_after_success_capture_failure_or_unsafe_cleanup(self):
        for result, quiescent in (
            (RunResult("codex", 0, process_exit=0), True),
            (RunResult("codex", 19, process_exit=19, capture_failed=True), True),
            (RunResult("codex", 19, process_exit=19), False),
            (run_codex.cancelled_result(signal.SIGINT), True),
        ):
            with ExitStack() as stack:
                execute = stack.enter_context(
                    patch.object(run_codex, "execute", return_value=result)
                )
                stack.enter_context(
                    patch.object(
                        run_codex, "descendants_quiescent", return_value=quiescent
                    )
                )
                stack.enter_context(
                    patch.object(
                        quota_recovery, "recovery", return_value=(SESSION, reset(NOW))
                    )
                )
                wait = stack.enter_context(patch.object(quota_recovery, "wait"))
                observed = run_codex.execute_with_quota_recovery(
                    ["codex", "exec", "--json", "-"],
                    self.root,
                    {},
                    self.root / "input",
                    self.root / "metadata",
                    lambda: 0,
                    token="task",
                )
            self.assertEqual(observed, result)
            execute.assert_called_once()
            wait.assert_not_called()
