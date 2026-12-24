"""Reject incompatible document headers before processing their payloads."""

import io
import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from few_chat2agent.coordination import emergency_abort
from few_chat2agent.integrations.codex.quota_evidence import (
    capture_row,
    valid_capture_row,
)
from few_chat2agent.orchestration.batch import batch, batch_scheduler
from few_chat2agent.orchestration.tasks import live_inspection


def incompatible(record):
    return (
        {key: value for key, value in record.items() if key != "type"},
        dict(record, type="few-chat2agent.config"),
        dict(record, version=True),
        dict(record, version=2),
        {key: value for key, value in record.items() if key != "version"},
    )


class FormatHeaderTests(unittest.TestCase):
    def test_abort_and_conversation_headers(self):
        directory = Path("/fixture")
        abort = dict(type="few-chat2agent.batch-abort", version=1, requested=True)
        conversation = dict(
            type="few-chat2agent.batch-conversation", version=1, scope="a" * 32
        )
        for module, reader, record, result in (
            (emergency_abort, emergency_abort.batch_abort_requested, abort, True),
            (batch, batch.batch_conversation, conversation, "a" * 32),
        ):
            with patch.object(module, "read_text", return_value=json.dumps(record)):
                self.assertEqual(reader(directory), result)
            for invalid in incompatible(record):
                with (
                    patch.object(module, "read_text", return_value=json.dumps(invalid)),
                    self.assertRaises(ValueError),
                ):
                    reader(directory)

    def test_recovery_authorization_header(self):
        previous = SimpleNamespace(attempt_id="previous")
        attempt = SimpleNamespace(
            attempt_id="retry", receipt=Path("/fixture/retry.json")
        )
        record = batch_scheduler.recovery_record(attempt, previous, "failed")
        for invalid in incompatible(record):
            with (
                patch.object(
                    batch_scheduler, "read_text", return_value=json.dumps(invalid)
                ),
                patch.object(
                    batch_scheduler, "task_row", return_value={"status": "failed"}
                ),
                self.assertRaises(ValueError),
            ):
                batch_scheduler.verify_recovery_record(
                    Path("/fixture"), {}, 0, attempt, previous
                )

    def test_pane_launch_header_precedes_worker_actions(self):
        record = dict(type="few-chat2agent.pane-launch", version=1, args=[])
        for invalid in incompatible(record):
            execute = Mock()
            with (
                patch.object(
                    live_inspection, "read_text", return_value=json.dumps(invalid)
                ),
                patch.object(live_inspection, "enable_subreaper") as subreaper,
                self.assertRaises(ValueError),
            ):
                live_inspection.pane_worker(Path("/fixture"), execute)
            subreaper.assert_not_called()
            execute.assert_not_called()

    def test_capture_evidence_header(self):
        record = capture_row(session="01234567-89ab-4def-8123-456789abcdef")
        self.assertTrue(valid_capture_row(record))
        for invalid in incompatible(record):
            self.assertFalse(valid_capture_row(invalid))

    def test_notice_ignores_duplicate_and_untyped_capture_headers(self):
        from few_chat2agent.integrations.codex.codex_notice import notice_fields

        valid = json.dumps(capture_row(tokens=12)).encode() + b"\n"
        invalid = (
            b'{"tokens":12}\n',
            b'{"type":"few-chat2agent.capture-evidence","version":true,"version":1,"tokens":12}\n',
        )
        with patch("builtins.open", return_value=io.BytesIO(valid)):
            self.assertEqual(notice_fields(Path("/fixture")), ["tokens: 12"])
        for raw in invalid:
            with patch("builtins.open", return_value=io.BytesIO(valid + raw)):
                self.assertEqual(notice_fields(Path("/fixture")), [])
