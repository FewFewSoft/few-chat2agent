"""Offline coverage for native quota evidence."""

import io
import json
import tempfile
import unittest
from contextlib import ExitStack, redirect_stdout
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

from isolated_tests import require_isolation

from few_chat2agent.worker.engines.codex import codex_notice, quota_evidence
from few_chat2agent.worker.engines.codex.quota_evidence import QuotaReset

SESSION = "12345678-1234-1234-1234-123456789abc"
NOW = 1800000000


def reset(at, minutes=300):
    return QuotaReset(((minutes, at),))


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
        from few_chat2agent.shared import runtime as runtime_context

        patcher = patch.object(runtime_context, "bundle_root", return_value=self.root)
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
                QuotaReset(((300, NOW + 30), (10080, NOW + 86400))),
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
                QuotaReset(((300, NOW + 30), (10080, NOW + 86400))),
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
