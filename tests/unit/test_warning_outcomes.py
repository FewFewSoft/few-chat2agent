"""Warning classification with mocked registry, evidence and terminals."""

import io
import json
import stat
import sys
import unittest
from contextlib import contextmanager, nullcontext, redirect_stdout
from dataclasses import replace
from graphlib import TopologicalSorter
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from few_chat2agent.cli import task_registry_cli
from few_chat2agent.coordination import task_registry
from few_chat2agent.integrations.codex import codex_notice, execution
from few_chat2agent.integrations.codex.quota_evidence import capture_row
from few_chat2agent.notifications import terminal
from few_chat2agent.orchestration.batch import batch_scheduler
from few_chat2agent.orchestration.tasks import run_codex
from few_chat2agent.persistence.task_result import RunResult, valid_result

TOKEN = "a" * 32
SESSION = "01234567-89ab-4def-8123-0123456789ab"
WARNING = dict(
    type="few-chat2agent.functional-result",
    version=1,
    outcome="WARNING",
    summary="Checks passed; minor finding",
)


class WarningTests(unittest.TestCase):
    def setUp(self):
        self.state = {
            TOKEN: dict(mode="Manual", started=100, project="fixture", label="work")
        }

        @contextmanager
        def transition(*args):
            yield 1, self.state

        for target, name, value in (
            (task_registry, "transition", transition),
            (task_registry, "save", Mock()),
            (
                task_registry,
                "time",
                SimpleNamespace(time=lambda: 105, strftime=lambda *args: "00:00:00"),
            ),
            (task_registry_cli, "public_command", lambda: ["fixture"]),
            (
                task_registry_cli.handoff_config,
                "load",
                lambda: SimpleNamespace(
                    notifications=SimpleNamespace(limit_reminder=False)
                ),
            ),
            (task_registry_cli, "cli_notify", Mock()),
        ):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_manual_warning_preserves_code_and_helper_status(self):
        self.assertEqual(
            task_registry_cli.main(
                ["end", TOKEN, "255", "--outcome", "warning"], manual=True
            ),
            0,
        )
        message, phase, code = task_registry_cli.cli_notify.call_args.args
        self.assertEqual((phase, code), ("WARNING", 255))
        self.assertIn("⚠️ WARN", message)
        self.assertNotIn("exit code:", message)
        self.assertIn("🤖 0", message)
        self.assertEqual(self.state, {})
        self.assertEqual(
            task_registry_cli.main(
                ["end", TOKEN, "0", "--outcome", "warning"], manual=True
            ),
            3,
        )

    def test_invalid_manual_and_codex_tokens_do_not_mutate(self):
        for suffix in (
            ["--outcome"],
            ["--outcome", "WARNING"],
            ["warning"],
            ["--outcome", "warning", "--outcome", "warning"],
        ):
            self.assertEqual(
                task_registry_cli.main(["end", TOKEN, "0", *suffix], manual=True), 2
            )
        with self.assertRaises(ValueError):
            task_registry_cli.main(
                ["end", TOKEN, "256", "--outcome", "warning"], manual=True
            )
        with self.assertRaises(ValueError):
            task_registry_cli.main(["end", TOKEN, "0", "--outcome", "warning"])
        self.state[TOKEN]["mode"] = "Codex"
        original = self.state.copy()
        with self.assertRaises(ValueError):
            task_registry_cli.main(
                ["end", TOKEN, "0", "--outcome", "warning"], manual=True
            )
        self.assertEqual(self.state, original)
        task_registry.save.assert_not_called()
        task_registry_cli.cli_notify.assert_not_called()

    def test_rejected_warning_preserves_other_task_and_count(self):
        other = "b" * 32
        self.state[other] = dict(self.state[TOKEN])
        for flag in ("supervised", "scope", "cancelled", "uncertain"):
            self.state[TOKEN][flag] = True
            with self.assertRaises(ValueError):
                task_registry_cli.main(
                    ["end", TOKEN, "0", "--outcome", "warning"], manual=True
                )
            self.state[TOKEN].pop(flag)
        task_registry.save.assert_not_called()
        task_registry_cli.cli_notify.assert_not_called()
        self.assertEqual(
            task_registry_cli.main(
                ["end", TOKEN, "0", "--outcome", "warning"], manual=True
            ),
            0,
        )
        self.assertEqual(set(self.state), {other})
        self.assertIn("🤖 1", task_registry_cli.cli_notify.call_args.args[0])
        self.assertEqual(
            task_registry_cli.main(
                ["end", TOKEN, "0", "--outcome", "warning"], manual=True
            ),
            3,
        )
        self.assertEqual(set(self.state), {other})

    def test_terminal_colors_and_completion_bells(self):
        info = SimpleNamespace(st_uid=42, st_mode=stat.S_IFCHR, st_rdev=7)
        for phase, code, color in [
            ("WARNING", 19, "33"),
            ("END", 0, "32"),
            ("ERROR", 0, "31"),
            ("END", 19, "31"),
        ]:
            with (
                patch.object(terminal.runtime_context, "bind", return_value=None),
                patch.object(terminal.os, "listdir", return_value=["1"]),
                patch.object(terminal.os, "stat", return_value=info),
                patch.object(terminal.os, "fstat", return_value=info),
                patch.object(terminal.os, "getuid", return_value=42),
                patch.object(terminal.os, "open", return_value=9),
                patch.object(terminal.os, "close"),
                patch.object(terminal.os, "write") as write,
            ):
                terminal.deliver("fixture", phase, code, io.StringIO())
                self.assertIn(f"\a\x1b[1;{color}m".encode(), write.call_args.args[1])

    def test_batch_notice_classification_preserves_native_code(self):
        for outcome, code, phase, marker in [
            ("WARNING", 0, "WARNING", "⚠️ WARN"),
            ("SUCCEEDED", 0, "END", "✅ END"),
            ("PARTIAL", 0, "WARNING", "⚠️ WARN"),
            ("FAILED", 0, "ERROR", "❌ ERROR"),
            ("BLOCKED", 0, "ERROR", "❌ ERROR"),
            ("PARTIAL", 7, "END", "❌ ERROR"),
            ("UNKNOWN", 0, "ERROR", "❌ ERROR"),
            ("WARNING", 7, "END", "❌ ERROR"),
            (None, 0, "END", "✅ END"),
        ]:
            self.state[TOKEN] = dict(
                mode="Codex", started=100, project="fixture", label="work"
            )
            notify = Mock()
            self.assertEqual(
                task_registry.end(TOKEN, code, batch_result=outcome, notify=notify),
                code,
            )
            message, actual_phase, actual_code = notify.call_args.args
            self.assertEqual((actual_phase, actual_code), (phase, code))
            self.assertIn(marker, message)
            if code == 0 and outcome not in (None, "SUCCEEDED"):
                self.assertIn(f"outcome: {outcome}", message)
            self.assertNotIn("exit code:", message)

    def test_strict_warning_capture_and_result(self):
        result = RunResult("codex", 0, process_exit=0, functional=WARNING)
        self.assertTrue(valid_result(result))
        for bad in (
            replace(result, exit_code=1, process_exit=1),
            replace(result, capture_failed=True),
            replace(result, functional=dict(WARNING, version=True)),
            replace(result, functional=dict(WARNING, summary="")),
        ):
            self.assertFalse(valid_result(bad))
        rows = [
            capture_row(provisional=SESSION),
            capture_row(session=SESSION),
            capture_row(functional=WARNING),
        ]
        for records, expected in [
            (rows, WARNING),
            (rows + [rows[-1]], None),
            (rows + [capture_row(session_invalid=True)], None),
            (rows + [capture_row(terminal={"message": "failure"})], None),
            (rows[2:], None),
        ]:
            raw = "".join(json.dumps(row) + "\n" for row in records)
            with (
                patch(
                    "builtins.open",
                    side_effect=lambda *a, **k: io.BytesIO(raw.encode()),
                ),
                patch.object(execution, "read_text", return_value=raw),
            ):
                self.assertEqual(
                    execution.captured_functional(Path("/fixture"), SESSION), expected
                )
                self.assertIsNone(
                    execution.captured_functional(Path("/fixture"), "different")
                )

    def test_dag_status_and_failure_precedence(self):
        rows = [
            dict(id="warning", status="warning", depends_on=[]),
            dict(id="child", status="succeeded", depends_on=["warning"], result={}),
            dict(id="grandchild", status="succeeded", depends_on=["child"], result={}),
        ]
        batch_scheduler.dependency_rows(rows)
        self.assertEqual(batch_scheduler.refusal(rows), 0)
        with (
            patch.object(batch_scheduler, "rows_for", return_value=rows),
            patch.object(
                batch_scheduler.emergency_abort,
                "batch_abort_requested",
                return_value=False,
            ),
            redirect_stdout(io.StringIO()) as output,
        ):
            batch_scheduler.show_status(Path("/fixture"), {"batch_id": "fixture"})
        self.assertEqual(json.loads(output.getvalue())["status"], "warning")
        rows.extend(
            [
                dict(
                    id="failure",
                    status="failed",
                    depends_on=[],
                    result={"exit_code": 17},
                ),
                dict(id="blocked", status="pending", depends_on=["failure"]),
                dict(id="transitive", status="pending", depends_on=["blocked"]),
                dict(id="independent", status="pending", depends_on=[]),
            ]
        )
        batch_scheduler.dependency_rows(rows)
        self.assertEqual(
            [row["status"] for row in rows],
            [
                "warning",
                "succeeded",
                "succeeded",
                "failed",
                "blocked",
                "blocked",
                "pending",
            ],
        )
        self.assertEqual(batch_scheduler.refusal(rows), 17)

    def test_receipt_requires_confirmed_session_and_warning_cannot_retry(self):
        result = RunResult("codex", 0, process_exit=0, functional=WARNING)
        state = {
            "manifest": {
                "tasks": [dict(id="task", project="/fixture/project", depends_on=[])]
            }
        }
        attempt = Mock(attempt_id="fixture", receipt=Path("/fixture/receipt"))
        attempt.status.return_value = ("finished", result)
        attempt.session.return_value = SESSION
        row = batch_scheduler.task_row(Path("/fixture"), state, 0, attempt=attempt)
        self.assertEqual(row["status"], "warning")
        self.assertEqual(row["functional_outcome"], "WARNING")
        self.assertEqual(row["result"]["functional"], WARNING)
        attempt.session.return_value = None
        self.assertEqual(
            batch_scheduler.task_row(Path("/fixture"), state, 0, attempt=attempt)[
                "status"
            ],
            "unknown",
        )
        with (
            patch.object(batch_scheduler, "task_row", return_value=row),
            patch.object(
                batch_scheduler,
                "read_text",
                return_value=json.dumps(
                    batch_scheduler.recovery_record(attempt, attempt, "warning")
                ),
            ),
            self.assertRaises(ValueError),
        ):
            batch_scheduler.verify_recovery_record(
                Path("/fixture"), state, 0, attempt, attempt
            )

    def test_manual_default_success_error(self):
        for code, marker in ((0, "✅ END"), (9, "❌ ERROR")):
            self.state[TOKEN] = dict(
                mode="Manual", started=100, project="fixture", label="work"
            )
            self.assertEqual(
                task_registry_cli.main(["end", TOKEN, str(code)], manual=True), 0
            )
            message, phase, actual = task_registry_cli.cli_notify.call_args.args
            self.assertEqual((phase, actual), ("END", code))
            self.assertIn(marker, message)

    def test_final_agent_warning_requires_complete_matching_turn(self):
        thread = dict(type="thread.started", thread_id=SESSION)
        start = dict(type="turn.started")
        final = dict(
            type="item.completed",
            item=dict(type="agent_message", text=json.dumps(WARNING)),
        )
        end = dict(type="turn.completed")
        for events, expected in (
            ([thread, start, final, end], WARNING),
            ([thread, start, final], None),
            ([thread, start, final, end, dict(type="error", message="failure")], None),
            (
                [
                    thread,
                    start,
                    final,
                    end,
                    dict(
                        type="thread.started",
                        thread_id="12345678-1234-1234-1234-123456789abc",
                    ),
                ],
                None,
            ),
        ):
            data = "".join(json.dumps(event) + "\n" for event in events)
            metadata = io.StringIO()
            with (
                patch.object(sys, "stdin", io.TextIOWrapper(io.BytesIO(data.encode()))),
                redirect_stdout(io.StringIO()),
                patch(
                    "builtins.open",
                    return_value=nullcontext(metadata),
                ),
            ):
                codex_notice.capture(Path("/fixture"))
            reports = [
                row["functional"]
                for line in metadata.getvalue().splitlines()
                if "functional" in (row := json.loads(line))
            ]
            self.assertEqual(reports, [expected] if expected else [])

    def test_session_persistence_conflict_cannot_confirm(self):
        claim = dict(
            type="few-chat2agent.attempt-claim",
            version=1,
            attempt_id="fixture",
            project="/fixture/project",
            task_id="task",
        )
        provisional = dict(
            claim, type="few-chat2agent.attempt-provisional", session_id=SESSION
        )
        for evidence, expected in (
            (provisional, True),
            (
                dict(provisional, session_id="12345678-1234-1234-1234-123456789abc"),
                False,
            ),
        ):
            with (
                patch.object(
                    execution,
                    "read_text",
                    side_effect=[json.dumps(claim), json.dumps(evidence)],
                ),
                patch.object(execution, "write_state") as write,
            ):
                self.assertEqual(
                    execution.preserve_session(
                        Path("/fixture/receipt.started"), SESSION, ".session"
                    ),
                    expected,
                )
                self.assertEqual(write.call_count, int(expected))

    def test_batch_capture_requires_persisted_confirmation(self):
        result = RunResult("codex", 0, process_exit=0, functional=WARNING)
        for capture, persisted, expected in (
            (True, True, WARNING),
            (True, False, None),
            (False, True, None),
        ):
            with (
                patch.object(run_codex, "execute", return_value=result),
                patch.object(run_codex, "confirmed_session", return_value=capture),
                patch.object(run_codex, "preserve_session", return_value=persisted),
            ):
                observed = run_codex._run_attempts(
                    [],
                    Path("/fixture"),
                    {},
                    Path("/fixture/task"),
                    Path("/fixture/metadata"),
                    lambda: 0,
                    None,
                    Mock(),
                    (),
                    Path("/fixture/claim"),
                    None,
                    None,
                    None,
                    SimpleNamespace(identity=SESSION),
                    Mock(),
                    None,
                )
            self.assertEqual(observed.functional, expected)
            self.assertEqual(observed.exit_code, 0)

    def test_warning_skipped_when_collecting_ready_tasks(self):
        rows = [
            dict(id="warning", status="warning", depends_on=[]),
            dict(id="child", status="succeeded", depends_on=["warning"]),
            dict(id="grandchild", status="pending", depends_on=["child"]),
        ]
        graph = TopologicalSorter({row["id"]: row["depends_on"] for row in rows})
        graph.prepare()
        ready = []
        batch_scheduler.collect_ready(
            graph,
            rows,
            {row["id"]: i for i, row in enumerate(rows)},
            {row["id"]: row for row in rows},
            ready,
        )
        self.assertEqual(ready, [2])

    def test_cancelled_and_uncertain_notices_take_precedence(self):
        for uncertain, cancelled, code, phase, marker in (
            (False, True, 130, "END", "❌ ERROR"),
            (True, False, 76, "UNKNOWN", "UNKNOWN"),
        ):
            self.state[TOKEN] = dict(
                mode="Codex",
                started=100,
                project="fixture",
                label="work",
                supervised=True,
                pid=42,
                identity=["fixture", "fixture"],
            )
            with (
                patch.object(task_registry.os, "getpid", return_value=42),
                patch.object(task_registry, "stale", return_value=False),
            ):
                notify = Mock()
                self.assertEqual(
                    task_registry.end(
                        TOKEN,
                        code,
                        batch_result="WARNING",
                        cancelled=cancelled,
                        uncertain=uncertain,
                        notify=notify,
                    ),
                    code,
                )
            message, actual_phase, actual_code = notify.call_args.args
            self.assertEqual((actual_phase, actual_code), (phase, code))
            self.assertIn(marker, message)
            self.assertNotIn("⚠️ WARN", message)
            self.assertNotIn("exit code:", message)
