"""Synthetic first-turn lookup and notification regression checks."""

import io
import json
import unittest
from contextlib import nullcontext
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import Mock, patch

from few_chat2agent.worker.engines import handoff_config as config
from few_chat2agent.worker.engines.codex import backend as codex_backend
from few_chat2agent.worker.engines.codex import codex_notice, codex_sessions
from few_chat2agent.worker.engines.codex import settings as codex_settings
from few_chat2agent.worker.engines.codex.quota_evidence import capture_row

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

    def test_supervisor_observes_only_confirmed_fresh_launch(self):
        from few_chat2agent.shared.contracts.task_result import RunResult
        from few_chat2agent.worker import supervisor

        for requested, retry, capture_failed, confirmed in (
            (None, False, False, True),
            (SESSION, False, False, True),
            (None, True, False, True),
            (None, False, True, True),
            (None, False, False, False),
        ):
            worker = Mock(return_value=0)
            worker.job = {"requested_session": requested}
            worker.session = SESSION
            worker.execution_id = 1
            worker.directory = Path("/fixture")
            worker.project = Path("/fixture/project")
            worker.backend = codex_backend
            worker.settings = config.Settings()
            worker.prompt.return_value = b"fixture"
            worker.report.return_value = "running"
            result = RunResult(
                "codex", 0, process_exit=0, capture_failed=capture_failed
            )
            with (
                patch.object(Path, "open", return_value=io.BytesIO()),
                patch.object(Path, "touch"),
                patch.object(supervisor, "checked_execution", return_value=result),
                patch.object(supervisor.time, "time", return_value=STARTED),
                patch.object(
                    codex_backend.session, "confirmed_session", return_value=confirmed
                ),
                patch.object(
                    codex_backend.model_catalog, "fresh_observation", return_value=MODEL
                ) as observe,
            ):
                supervisor.Supervisor.execute(worker, [], {}, retry)
            if confirmed and not capture_failed and not requested and not retry:
                observe.assert_called_once_with(
                    worker.directory / "metadata", worker.project, STARTED, resume=None
                )
            else:
                observe.assert_not_called()

    def test_resumed_turn_never_reads_first_turn(self):
        with patch.object(codex_backend.quota_evidence, "capture_evidence") as capture:
            self.assertEqual(
                codex_backend.model_catalog.fresh_observation(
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
                record = codex_settings.model_record(settings, observation)
                self.assertTrue(codex_settings.valid_model_record(record))
                self.assertEqual(codex_settings.model_summary(record), expected)
                self.assertEqual(record["model"]["observed"], observation.get("model"))
                if observation:
                    self.assertEqual(
                        record["model"]["observed_source"],
                        "session turn_context (first turn)",
                    )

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
