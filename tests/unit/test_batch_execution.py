"""Persistent batch execution dates, without operational batch launches."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from few_chat2agent.persistence import batch_execution


class BatchExecutionTests(unittest.TestCase):
    def test_finish_and_resume_clear_previous_finish(self):
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root) / ("a" * 32)
            directory.mkdir(mode=0o700)
            self.assertIsNone(batch_execution.read_execution(directory))
            with patch.object(batch_execution.time, "time", return_value=100):
                first = batch_execution.begin(directory)
            self.assertEqual(first["started_at"], 100)
            self.assertIsNone(first["finished_at"])
            with patch.object(batch_execution.time, "time", return_value=110):
                batch_execution.finish(directory, first)
            self.assertEqual(
                batch_execution.read_execution(directory)["finished_at"], 110
            )
            with patch.object(batch_execution.time, "time", return_value=120):
                second = batch_execution.begin(directory)
            self.assertEqual(batch_execution.read_execution(directory), second)
            self.assertIsNone(second["finished_at"])
            with self.assertRaises(ValueError):
                batch_execution.finish(directory, first)
            self.assertEqual(batch_execution.read_execution(directory), second)
