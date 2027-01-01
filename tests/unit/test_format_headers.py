"""Reject incompatible document headers before processing their payloads."""

import io
import json
import unittest
from pathlib import Path
from unittest.mock import patch

from few_chat2agent.worker.engines.codex.quota_evidence import (
    capture_row,
    valid_capture_row,
)


def incompatible(record):
    return (
        {key: value for key, value in record.items() if key != "type"},
        dict(record, type="few-chat2agent.config"),
        dict(record, version=True),
        dict(record, version=record["version"] + 1),
        {key: value for key, value in record.items() if key != "version"},
    )


class FormatHeaderTests(unittest.TestCase):
    def test_manifest_and_result_headers(self):
        from few_chat2agent.shared.contracts import manifest
        from few_chat2agent.shared.contracts.task_result import FunctionalResult

        for record, validate in (
            (
                dict(type="few-chat2agent.batch-manifest", version=2),
                lambda value: manifest.require_version(value, "manifest"),
            ),
            (
                dict(
                    type="few-chat2agent.functional-result",
                    version=2,
                    outcome="WARNING",
                    summary="fixture",
                ),
                FunctionalResult.model_validate,
            ),
        ):
            validate(record)
            for invalid in incompatible(record):
                with self.assertRaises(ValueError):
                    validate(invalid)

    def test_capture_evidence_header(self):
        record = capture_row(session="01234567-89ab-4def-8123-456789abcdef")
        self.assertTrue(valid_capture_row(record))
        for invalid in incompatible(record):
            self.assertFalse(valid_capture_row(invalid))

    def test_notice_ignores_duplicate_and_untyped_capture_headers(self):
        from few_chat2agent.worker.engines.codex.codex_notice import notice_fields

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
