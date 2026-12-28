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
from few_chat2agent.orchestration.batch import batch, batch_scheduler
from few_chat2agent.orchestration.tasks import run_codex
from few_chat2agent.persistence.task_result import RunResult, valid_result

TOKEN = "a" * 32
SESSION = "01234567-89ab-4def-8123-0123456789ab"
WARNING = dict(
    type="few-chat2agent.functional-result",
    version=2,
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
            (task_registry, "refresh_quota", Mock(return_value=("fixture quota",))),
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
                    notifications=task_registry_cli.handoff_config.NotificationSettings(
                        broadcast=task_registry_cli.handoff_config.BroadcastSettings(
                            show_quota=False
                        )
                    )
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
                terminal.deliver(
                    "fixture", phase, code, io.StringIO(), bell=True, broadcast=True
                )
                self.assertIn(f"\a\x1b[1;{color}m".encode(), write.call_args.args[1])

    def test_completion_bell_can_be_disabled_without_losing_notice(self):
        for phase in ("START", "WAIT", "RESUME", "UNKNOWN", "END", "WARNING", "ERROR"):
            for bell in (True, False):
                with (
                    self.subTest(phase=phase, bell=bell),
                    patch.object(terminal.runtime_context, "bind", return_value=None),
                    patch.object(terminal, "write_terminals") as write,
                ):
                    output = io.StringIO()
                    terminal.deliver(
                        "fixture", phase, 0, output, bell=bell, broadcast=True
                    )
                    self.assertIn("fixture", output.getvalue())
                    payload = write.call_args.args[0]
                    self.assertIn(b"fixture", payload)
                    self.assertEqual(
                        b"\a" in payload,
                        bell and phase in ("END", "WARNING", "ERROR"),
                    )

    def test_terminal_delivery_is_silent_by_default(self):
        for phase in ("START", "WAIT", "RESUME", "UNKNOWN", "END", "WARNING", "ERROR"):
            with (
                self.subTest(phase=phase),
                patch.object(terminal.runtime_context, "bind", return_value=None),
                patch.object(terminal, "write_terminals") as write,
            ):
                output = io.StringIO()
                terminal.deliver("fixture", phase, 0, output)
                self.assertIn("fixture", output.getvalue())
                write.assert_not_called()

    def test_broadcast_disabled_keeps_stdout_and_independent_bell(self):
        for phase in ("START", "WAIT", "RESUME", "UNKNOWN", "END", "WARNING", "ERROR"):
            for bell in (True, False):
                with (
                    self.subTest(phase=phase, bell=bell),
                    patch.object(terminal.runtime_context, "bind", return_value=None),
                    patch.object(terminal, "write_terminals") as write,
                ):
                    output = io.StringIO()
                    terminal.deliver(
                        "fixture", phase, 0, output, bell=bell, broadcast=False
                    )
                    self.assertIn("fixture", output.getvalue())
                    if bell and phase in ("END", "WARNING", "ERROR"):
                        write.assert_called_once_with(b"\a")
                    else:
                        write.assert_not_called()

    def test_manual_bell_mode(self):
        for mode in ("all", "final", "none"):
            self.state[TOKEN] = dict(
                mode="Manual", started=100, project="fixture", label="work"
            )
            settings = task_registry_cli.handoff_config.Settings(
                notifications=task_registry_cli.handoff_config.NotificationSettings(
                    bell=mode,
                    broadcast=task_registry_cli.handoff_config.BroadcastSettings(
                        show_quota=False
                    ),
                )
            )
            with patch.object(
                task_registry_cli.handoff_config, "load", return_value=settings
            ):
                self.assertEqual(
                    task_registry_cli.main(["end", TOKEN, "0"], manual=True), 0
                )
            self.assertEqual(
                task_registry_cli.cli_notify.call_args.kwargs["bell"], mode != "none"
            )

    def test_batch_completion_rings_once_from_frozen_policy(self):
        for mode in ("all", "final", "none"):
            for code in (0, 7, 130):
                state = {"settings": {"notifications": {"bell": mode}}}
                with (
                    self.subTest(mode=mode, code=code),
                    patch.object(batch_scheduler, "schedule", return_value=code) as run,
                    patch.object(
                        batch.batch_execution, "begin", return_value={}
                    ) as begin,
                    patch.object(batch.batch_execution, "finish") as finish,
                    patch.object(batch, "ring_completion") as ring,
                    patch.object(
                        batch.handoff_config, "load", side_effect=AssertionError
                    ),
                ):
                    self.assertEqual(
                        batch.schedule_with_completion_bell(Path("/fixture"), state),
                        code,
                    )
                    run.assert_called_once_with(Path("/fixture"), state)
                    begin.assert_called_once_with(Path("/fixture"))
                    finish.assert_called_once_with(Path("/fixture"), {})
                    self.assertEqual(ring.call_count, int(mode == "final"))

    def test_batch_bell_is_bare_best_effort_and_uses_no_private_terminal(self):
        with (
            patch.object(terminal.runtime_context, "bind", return_value=None),
            patch.object(terminal, "write_terminals") as write,
        ):
            terminal.ring_completion()
            write.assert_called_once_with(b"\a")
            write.side_effect = OSError("fixture")
            terminal.ring_completion()
        with (
            patch.object(terminal.runtime_context, "bind", return_value=Mock()),
            patch.object(terminal, "write_terminals") as write,
        ):
            terminal.ring_completion()
            write.assert_not_called()

    def test_quota_collection_is_independent_of_notification_preferences(self):
        for notify, show_quota, mode, uncertain in (
            (Mock(), False, "Codex", False),
            (Mock(), True, "Codex", False),
            (None, False, "Codex", False),
            (Mock(), True, "Manual", False),
            (Mock(), True, "Codex", True),
        ):
            with self.subTest(show_quota=show_quota, mode=mode, uncertain=uncertain):
                self.state[TOKEN] = dict(
                    mode=mode,
                    started=100,
                    project="fixture",
                    label="work",
                    pid=42,
                    identity=["fixture", "1"],
                )
                task_registry.refresh_quota.reset_mock()
                with (
                    patch.object(task_registry.os, "getpid", return_value=42),
                    patch.object(task_registry, "stale", return_value=False),
                ):
                    task_registry.end(
                        TOKEN,
                        0,
                        notify=notify,
                        show_quota=show_quota,
                        uncertain=uncertain,
                    )
                collected = mode == "Codex" and not uncertain
                self.assertEqual(task_registry.refresh_quota.call_count, int(collected))
                if notify is not None:
                    self.assertEqual(
                        notify.call_args.kwargs["reminder"],
                        ("fixture quota",) if show_quota and collected else (),
                    )

    def test_batch_notice_classification_preserves_native_code(self):
        for outcome, code, phase, marker in [
            ("WARNING", 0, "WARNING", "⚠️ WARN"),
            ("SUCCEEDED", 0, "END", "✅ END"),
            ("PARTIAL", 0, "WARNING", "⚠️ WARN"),
            ("FAILED", 0, "ERROR", "❌ ERROR"),
            ("BLOCKED", 0, "ERROR", "❌ ERROR"),
            ("PARTIAL", 7, "END", "❌ ERROR"),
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
            replace(result, functional=dict(WARNING, version=1)),
            replace(result, functional=dict(WARNING, outcome="UNKNOWN")),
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

    def test_v2_status_priority_and_validation_failure(self):
        for statuses, expected in (
            (["running", "unknown", "failed", "warning"], "running"),
            (["unknown", "failed"], "unknown"),
            (["pending", "failed"], "pending"),
            (["failed", "warning", "succeeded"], "failed"),
            (["warning", "succeeded"], "warning"),
            (["succeeded"], "succeeded"),
        ):
            with (
                self.subTest(statuses=statuses),
                patch.object(
                    batch_scheduler,
                    "rows_for",
                    return_value=[dict(status=s) for s in statuses],
                ),
                patch.object(
                    batch_scheduler.emergency_abort,
                    "batch_abort_requested",
                    return_value=False,
                ),
            ):
                report = batch_scheduler.status_report(
                    Path("/fixture"), {"batch_id": "fixture"}
                )
                self.assertEqual((report["version"], report["status"]), (2, expected))
        state = {
            "manifest": {"tasks": [dict(id="task", project="/fixture", depends_on=[])]}
        }
        attempt = Mock(attempt_id="fixture")
        attempt.session.return_value = None
        for outcome, result, expected, code in (
            ("finished", RunResult("codex", 0, process_exit=0), "failed", 1),
            (
                "finished",
                RunResult("codex", 0, process_exit=0, capture_failed=True),
                "failed",
                1,
            ),
            ("unknown", None, "unknown", 76),
            ("unknown", RunResult("unknown", 76, stage="quiescence"), "unknown", 76),
        ):
            with self.subTest(outcome=outcome, result=result):
                attempt.status.return_value = (outcome, result)
                row = batch_scheduler.task_row(
                    Path("/fixture"), state, 0, attempt=attempt
                )
                self.assertEqual(row["status"], expected)
                self.assertEqual(
                    row["functional_outcome"],
                    "FAILED" if expected == "failed" else None,
                )
                self.assertEqual(batch_scheduler.refusal([row]), code)
                self.assertEqual(
                    batch_scheduler.admission_stopped(row), expected == "unknown"
                )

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
            "failed",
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


class StatusDisplayTests(unittest.TestCase):
    def test_status_omits_excluded_stale_count(self):
        for manual in (False, True):
            with (
                self.subTest(manual=manual),
                patch.object(
                    task_registry_cli, "public_command", return_value=["fixture"]
                ),
                patch.object(task_registry_cli, "status", return_value=([], 14)),
                redirect_stdout(io.StringIO()) as output,
            ):
                self.assertEqual(task_registry_cli.main(["status"], manual=manual), 0)
                self.assertEqual(output.getvalue(), "🤖 0 active tasks\n")
