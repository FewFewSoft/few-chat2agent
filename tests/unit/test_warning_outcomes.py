"""Warning classification with mocked service, evidence and terminals."""

import io
import json
import stat
import sys
import unittest
from contextlib import nullcontext, redirect_stdout
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from few_chat2agent.client.cli import task_registry_cli
from few_chat2agent.client.transport import ClientError
from few_chat2agent.server.orchestration import notices
from few_chat2agent.shared.config import common
from few_chat2agent.shared.contracts.task_result import RunResult, valid_result
from few_chat2agent.shared.notifications import terminal
from few_chat2agent.worker import process
from few_chat2agent.worker.engines import handoff_config
from few_chat2agent.worker.engines.codex import codex_notice, execution
from few_chat2agent.worker.engines.codex.quota_evidence import (
    capture_row,
    valid_capture_row,
)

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
        for target, name, value in (
            (task_registry_cli, "public_command", lambda: ["fixture"]),
            (
                task_registry_cli.handoff_config,
                "load",
                lambda: SimpleNamespace(
                    notifications=common.NotificationSettings(
                        broadcast=common.BroadcastSettings(show_quota=False)
                    )
                ),
            ),
            (task_registry_cli, "cli_notify", Mock()),
        ):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

        client = self.enterContext(
            patch.object(task_registry_cli, "Client")
        ).return_value
        self.action = client.action
        self.action.return_value.model_dump.return_value = {"message": "🤖 0 ⚠️ WARN"}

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
        self.assertTrue(self.action.call_args.args[1].warning)
        self.assertEqual(self.action.call_args.args[1].exit_code, 255)
        self.action.side_effect = ClientError("Closed", 3)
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
        self.action.side_effect = ValueError("Invalid manual token")
        with self.assertRaises(ValueError):
            task_registry_cli.main(
                ["end", TOKEN, "0", "--outcome", "warning"], manual=True
            )
        task_registry_cli.cli_notify.assert_not_called()

    def test_rejected_warning_preserves_other_task_and_count(self):
        self.action.side_effect = ValueError("Invalid manual token")
        with self.assertRaises(ValueError):
            task_registry_cli.main(
                ["end", TOKEN, "0", "--outcome", "warning"], manual=True
            )
        task_registry_cli.cli_notify.assert_not_called()
        self.action.side_effect = None
        self.action.return_value.model_dump.return_value = {"message": "🤖 1 ⚠️ WARN"}
        self.assertEqual(
            task_registry_cli.main(
                ["end", TOKEN, "0", "--outcome", "warning"], manual=True
            ),
            0,
        )
        self.action.side_effect = ClientError("Closed", 3)
        self.assertIn("🤖 1", task_registry_cli.cli_notify.call_args.args[0])
        self.assertEqual(
            task_registry_cli.main(
                ["end", TOKEN, "0", "--outcome", "warning"], manual=True
            ),
            3,
        )
        self.action.side_effect = ClientError("Closed", 3)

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
            settings = task_registry_cli.handoff_config.Settings(
                notifications=common.NotificationSettings(
                    bell=mode,
                    broadcast=common.BroadcastSettings(show_quota=False),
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

    def test_managed_notice_classification_and_quota_preferences(self):
        store = Mock()
        db = Mock()
        store.snapshot.return_value = nullcontext(db)
        for state, marker in (
            ("warning", "WARN"),
            ("partial", "WARN"),
            ("failed", "ERROR"),
            ("succeeded", "END"),
            ("unknown", "UNKNOWN"),
        ):
            for show in (False, True):
                settings = handoff_config.Settings(
                    notifications=common.NotificationSettings(
                        broadcast=common.BroadcastSettings(show_quota=show)
                    )
                )
                frozen = json.dumps(handoff_config.serialize_execution(settings))
                db.execute.return_value.fetchone.return_value = (
                    state,
                    "p",
                    "codex",
                    frozen,
                    False,
                    None,
                    "{}",
                    "batch",
                    "a",
                )
                with (
                    patch.object(notices, "count", return_value=1),
                    patch.object(
                        notices, "refresh_usage", return_value=("usage",)
                    ) as refresh,
                    patch.object(terminal, "deliver") as deliver,
                ):
                    notices.managed(store, "worker", "END")
                self.assertIn(marker, deliver.call_args.args[0])
                self.assertEqual(refresh.call_count, int(state != "unknown"))
                self.assertEqual(
                    deliver.call_args.kwargs["reminder"],
                    ("usage",) if show and state != "unknown" else (),
                )

    def test_batch_completion_rings_once_from_frozen_policy(self):
        store = Mock()
        db = Mock()
        store.snapshot.return_value = nullcontext(db)
        for mode in ("all", "final", "none"):
            for state in ("succeeded", "failed", "aborted"):
                settings = replace(
                    handoff_config.Settings(),
                    notifications=replace(common.NotificationSettings(), bell=mode),
                )
                frozen = json.dumps(handoff_config.serialize_execution(settings))
                with (
                    self.subTest(mode=mode, state=state),
                    patch.object(notices, "count", return_value=0),
                    patch.object(notices, "refresh_usage", return_value=()),
                    patch.object(terminal, "deliver") as deliver,
                    patch.object(terminal, "ring_completion") as ring,
                    patch.object(handoff_config, "load", side_effect=AssertionError),
                ):
                    for finished in (None, 110):
                        db.execute.return_value.fetchone.return_value = (
                            state,
                            "p",
                            "codex",
                            frozen,
                            False,
                            finished,
                            "{}",
                            "batch",
                            "a",
                        )
                        notices.managed(store, "worker", "END")
                        self.assertEqual(
                            deliver.call_args.kwargs["bell"], mode == "all"
                        )
                        self.assertEqual(
                            ring.call_count,
                            int(mode == "final" and finished is not None),
                        )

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
        self.assertFalse(valid_capture_row(capture_row(functional=WARNING)))

    def test_native_parser_receives_expected_identity_and_reports_provisional(self):
        project = Path("/fixture")
        for expected in (None, SESSION):
            child = Mock(returncode=0)
            child.wait.return_value = 0
            parser = Mock()
            parser.poll.return_value = 0
            poll = Mock()
            poll.poll.return_value = [(1, 1)]
            provisional = Mock(return_value=SESSION)
            row = json.dumps(capture_row(provisional=SESSION)).encode() + b"\n"
            with (
                patch.object(Path, "open", return_value=io.BytesIO()),
                patch.object(
                    process.subprocess, "Popen", side_effect=[child, parser]
                ) as spawn,
                patch.object(process.select, "poll", return_value=poll),
                patch.object(process.os, "waitid", return_value=object()),
                patch.object(process.os, "read", return_value=b""),
                patch.object(execution, "open", return_value=io.BytesIO(row)),
            ):
                result = execution.execute(
                    ["codex"],
                    project,
                    {},
                    project / "task",
                    project / "metadata",
                    lambda: 0,
                    on_provisional=provisional,
                    expected_session=expected,
                )
            self.assertEqual(spawn.call_args.args[0][-1], expected or "")
            if expected:
                provisional.assert_not_called()
            else:
                provisional.assert_called_once_with(SESSION)
            self.assertIsNone(result.functional)

    def test_dag_status_and_failure_precedence(self):
        from few_chat2agent.server.orchestration import scheduler

        self.assertEqual(scheduler.ACCEPTED, ("succeeded", "warning"))
        self.assertEqual(scheduler.aggregate(["warning", "succeeded"]), "warning")
        for state in ("unknown", "aborted", "failed", "blocked", "partial", "skipped"):
            self.assertEqual(scheduler.aggregate(["warning", state]), state)

    def test_manual_default_success_error(self):
        for code, marker in ((0, "✅ END"), (9, "❌ ERROR")):
            self.action.return_value.model_dump.return_value = {"message": marker}
            self.assertEqual(
                task_registry_cli.main(["end", TOKEN, str(code)], manual=True), 0
            )
            message, phase, actual = task_registry_cli.cli_notify.call_args.args
            self.assertEqual((phase, actual), ("END", code))
            self.assertIn(marker, message)

    def test_final_agent_message_never_declares_warning(self):
        thread = dict(type="thread.started", thread_id=SESSION)
        start = dict(type="turn.started")
        final = dict(
            type="item.completed",
            item=dict(type="agent_message", text=json.dumps(WARNING)),
        )
        end = dict(type="turn.completed")
        for events, expected in (
            ([thread, start, final, end], None),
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


class StatusDisplayTests(unittest.TestCase):
    def test_status_omits_excluded_stale_count(self):
        for manual in (False, True):
            with (
                self.subTest(manual=manual),
                patch.object(
                    task_registry_cli, "public_command", return_value=["fixture"]
                ),
                patch.object(
                    task_registry_cli.monitor,
                    "snapshot",
                    return_value=task_registry_cli.monitor.Snapshot((), (), ()),
                ),
                redirect_stdout(io.StringIO()) as output,
            ):
                self.assertEqual(task_registry_cli.main(["status"], manual=manual), 0)
                self.assertEqual(output.getvalue(), "🤖 0 active tasks\n")
