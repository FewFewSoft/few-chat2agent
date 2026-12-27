"""Synthetic first-turn lookup and notification regression checks."""

import io
import json
import unittest
from contextlib import contextmanager, nullcontext
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from few_chat2agent.config import handoff_config as config
from few_chat2agent.coordination import task_registry
from few_chat2agent.integrations.codex import codex_notice, codex_sessions
from few_chat2agent.integrations.codex.quota_evidence import capture_row
from few_chat2agent.orchestration.tasks import run_codex
from few_chat2agent.persistence.task_result import RunResult

SESSION = "01234567-89ab-4def-8123-0123456789ab"
OTHER = "01234567-89ab-4def-8123-0123456789ac"
STARTED = datetime(2026, 1, 1, 0, 1, tzinfo=UTC).timestamp()
ROOT = Path("/fixture/codex/sessions")
MODEL = {"model": "gpt-6.2-sol", "model_reasoning_effort": "medium"}


def row(kind, payload):
    return json.dumps({"type": kind, "payload": payload}).encode() + b"\n"


META = row("session_meta", {"id": SESSION})
CONTEXT = row("turn_context", {"model": "gpt-6.2-sol", "effort": "medium"})


def entry(session=SESSION):
    name = f"rollout-fixture-{session}.jsonl"
    result = Mock(path=name)
    result.name = name
    result.is_file.return_value = True
    return result


class ModelObservationTests(unittest.TestCase):
    def lookup(self, directories, prefix=META + CONTEXT):
        def scan(path):
            if path not in directories:
                raise FileNotFoundError(path)
            return nullcontext(iter(directories[path]))

        with (
            patch.dict("os.environ", {"CODEX_HOME": "/fixture/codex"}, clear=True),
            patch.object(Path, "is_symlink", return_value=False),
            patch.object(codex_sessions.os, "scandir", side_effect=scan) as scanned,
            patch("builtins.open", return_value=io.BytesIO(prefix)) as opened,
        ):
            result = codex_sessions.fresh_session_parameters(SESSION, STARTED)
        return result, scanned, opened

    def test_adjacent_dates_ignore_large_irrelevant_history(self):
        for date in ("2025/12/31", "2026/01/01", "2026/01/02"):
            with self.subTest(date=date):
                result, scanned, opened = self.lookup(
                    {
                        ROOT / "2025/01/01": [entry(OTHER)] * 1041,
                        ROOT / date: [entry(OTHER), entry()],
                    }
                )
                self.assertEqual(result, MODEL)
                self.assertEqual(scanned.call_count, 3)
                opened.assert_called_once()

    def test_exact_id_and_ambiguity_and_relevant_budget(self):
        day = ROOT / "2026/01/01"
        for directories in (
            {day: [entry(OTHER)]},
            {day: [entry(), entry()]},
            {day: [entry()], ROOT / "2025/12/31": [entry()]},
            {day: [entry(), *([entry(OTHER)] * 1024)]},
            {},
        ):
            result, _, opened = self.lookup(directories)
            self.assertEqual(result, {})
            opened.assert_not_called()

    def test_unverified_or_incomplete_first_context(self):
        for prefix in (
            row("session_meta", {"id": OTHER}) + CONTEXT,
            row("session_meta", {"id": SESSION, "session_id": OTHER}) + CONTEXT,
            META + b"invalid\n" + CONTEXT,
            META + CONTEXT[:-1],
            META,
            META + row("turn_context", {}) + CONTEXT,
            META + row("turn_context", {"model": "valid", "effort": 3}) + CONTEXT,
            META + b'{"type":"turn_context","payload":{"model":"a","model":"b"}}\n',
            META + row("event_msg", {"type": "task_complete"}) + CONTEXT,
        ):
            with self.subTest(prefix=prefix):
                result, _, _ = self.lookup({ROOT / "2026/01/01": [entry()]}, prefix)
                self.assertEqual(result, {})

    def test_byte_limit_and_model_without_effort(self):
        directory = {ROOT / "2026/01/01": [entry()]}
        with patch.object(codex_sessions, "MODEL_MAX_BYTES", len(META) + 10):
            result, _, _ = self.lookup(directory)
            self.assertEqual(result, {})
        result, _, _ = self.lookup(
            directory, META + row("turn_context", {"model": "native-model"})
        )
        self.assertEqual(
            result, {"model": "native-model", "model_reasoning_effort": None}
        )

    def test_completion_requires_fresh_launch_and_no_retry(self):
        metadata = Path("/fixture/metadata")
        project = Path("/fixture")
        with (
            patch.object(run_codex, "fresh_observation", return_value=MODEL) as observe,
            patch.object(run_codex, "read_text", return_value=str(STARTED)),
            patch.object(Path, "exists", autospec=True, return_value=False) as exists,
        ):
            self.assertEqual(
                run_codex.completed_observation(metadata, project, None, False), MODEL
            )
            observe.assert_called_once_with(metadata, project, STARTED)
            observe.reset_mock()
            self.assertEqual(
                run_codex.completed_observation(metadata, project, SESSION, False), {}
            )
            self.assertEqual(
                run_codex.completed_observation(metadata, project, None, True), {}
            )
            for filename in ("resume-metadata", "capture-error"):
                exists.side_effect = lambda path, name=filename: path.name == name
                self.assertEqual(
                    run_codex.completed_observation(metadata, project, None, False), {}
                )
            observe.assert_not_called()

    def test_resumed_turn_never_reads_first_turn(self):
        with patch.object(run_codex.quota_recovery, "capture_evidence") as capture:
            self.assertEqual(
                run_codex.fresh_observation(
                    Path("/fixture/metadata"), Path("/fixture"), STARTED, resume=SESSION
                ),
                {},
            )
            capture.assert_not_called()

    def test_concise_model_summaries_and_provenance(self):
        observed = {"model": "observed", "model_reasoning_effort": "high"}
        warning = " | WARNING: OpenAI defaults may change and affect quotas."
        cases = (
            ({}, observed, "model: gpt-6.2-sol (medium)"),
            (
                {"model": "explicit", "model_reasoning_effort": "low"},
                observed,
                "model: explicit (low)",
            ),
            (
                {"model": "explicit", "model_reasoning_effort": None},
                observed,
                "model: explicit (high, native)" + warning,
            ),
            (
                {"model": "explicit", "model_reasoning_effort": None},
                {},
                "model: explicit" + warning,
            ),
            (
                {"model": None, "model_reasoning_effort": None},
                observed,
                "model: observed (high, native)" + warning,
            ),
            (
                {"model": None, "model_reasoning_effort": None},
                {"model": "observed"},
                "model: observed (native)" + warning,
            ),
            (
                {"model": None, "model_reasoning_effort": None},
                {},
                "model: native default" + warning,
            ),
        )
        for options, observation, expected in cases:
            with self.subTest(options=options, observation=observation):
                settings = config.validate(
                    {
                        "type": "few-chat2agent.config",
                        "version": 2,
                        "agents": {"codex": options},
                    }
                )
                record = config.model_record(settings, observation)
                self.assertTrue(config.valid_model_record(record))
                self.assertEqual(config.model_summary(record), expected)
                self.assertEqual(record["model"]["observed"], observation.get("model"))
                if observation:
                    self.assertEqual(
                        record["model"]["observed_source"],
                        "session turn_context (first turn)",
                    )

    def test_wait_uses_fresh_observation_but_resume_does_not_infer(self):
        settings = config.validate(
            {
                "type": "few-chat2agent.config",
                "version": 2,
                "agents": {"codex": {"model": None, "model_reasoning_effort": None}},
            }
        )
        project = Path("/fixture")
        metadata = project / "metadata"
        original = RunResult("codex", 1, process_exit=1)

        def wait(token, reset, cancelled, notify, prepare):
            notify("Waiting for Codex quota", "WAIT", 0)
            return "waiting"

        with (
            patch.object(run_codex.os, "open", return_value=42),
            patch.object(run_codex.os, "fdopen", return_value=io.StringIO()),
            patch.object(run_codex, "execute", side_effect=[original, original]),
            patch.object(run_codex, "descendants_quiescent", return_value=True),
            patch.object(run_codex, "quota_resume_command", return_value=[]),
            patch.object(run_codex, "confirmed_session", return_value=True),
            patch.object(run_codex, "fresh_observation", return_value=MODEL),
            patch.object(
                run_codex.quota_recovery,
                "recovery",
                return_value=(SESSION, SimpleNamespace(label="5h")),
            ),
            patch.object(run_codex.quota_recovery, "wait", side_effect=wait),
            patch.object(task_registry, "deliver") as deliver,
        ):
            run_codex._run_attempts(
                [],
                project,
                {},
                project / "task",
                metadata,
                lambda: 0,
                None,
                Mock(),
                (),
                None,
                "a" * 32,
                None,
                None,
                Mock(),
                Mock(),
                settings,
            )
        waiting, resuming = [call.args[0] for call in deliver.call_args_list]
        self.assertIn("model: gpt-6.2-sol (medium, native)", waiting)
        self.assertIn("model: native default", resuming)
        for message in (waiting, resuming):
            self.assertEqual(message.count("model:"), 1)
            self.assertEqual(message.count("WARNING"), 1)

    def test_unscoped_capture_fields_do_not_infer_native_model(self):
        raw = json.dumps(capture_row(session=SESSION)).encode() + b"\n"
        with (
            patch("builtins.open", return_value=io.BytesIO(raw)),
            patch.object(codex_sessions, "session_parameters") as legacy,
        ):
            self.assertEqual(
                codex_notice.notice_fields(Path("/fixture/metadata")),
                [f"session: {SESSION}"],
            )
            legacy.assert_not_called()

    def test_end_and_error_have_one_model_before_tokens_and_session(self):
        token = "a" * 32
        raw = b"".join(
            json.dumps(capture_row(**fields)).encode() + b"\n"
            for fields in ({"tokens": 1025}, {"session": SESSION})
        )
        for code, marker in ((0, "✅ END"), (7, "❌ ERROR")):
            state = {token: dict(mode="Codex", started=100, project="fixture")}

            @contextmanager
            def transition(*args):
                yield None, state

            notify = Mock()
            with (
                patch.object(task_registry, "transition", transition),
                patch.object(task_registry, "save"),
                patch.object(task_registry, "refresh_quota", return_value=()),
                patch.object(task_registry.time, "time", return_value=105),
                patch("builtins.open", return_value=io.BytesIO(raw)),
                patch.object(codex_sessions, "session_parameters") as legacy,
            ):
                task_registry.end(
                    token,
                    code,
                    metadata=Path("/fixture/metadata"),
                    notify=notify,
                    model_record=config.model_record(config.Settings(), MODEL),
                )
                legacy.assert_not_called()
            message = notify.call_args.args[0]
            self.assertIn(marker, message)
            self.assertEqual(message.count("model:"), 1)
            self.assertIn(
                f"model: gpt-6.2-sol (medium) | tokens: 1,025 | session: {SESSION}",
                message,
            )
