"""Batch CLI rejects obsolete input before connecting to the service."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from isolated_tests import require_isolation


class BatchCliTests(unittest.TestCase):
    def test_invalid_input_never_reaches_service(self):
        require_isolation()
        from few_chat2agent.client.cli import batch

        with (
            tempfile.TemporaryDirectory() as name,
            patch.object(batch, "Client") as client,
        ):
            path = Path(name) / "manifest"
            task = dict(id="a", project=name, prompt="work")
            raw = dict(type="few-chat2agent.batch-manifest", version=2, tasks=[task])
            for invalid in (
                dict(raw, version=1),
                dict(raw, type="few-chat2agent.batch-state"),
                dict(raw, tasks=[dict(task, depends_on=["a"])]),
                dict(
                    raw,
                    tasks=[
                        dict(task, repositories_ro=["repo"], repositories_rw=["repo"])
                    ],
                ),
                dict(raw, tasks=[dict(task, write_scopes=["/../escape"])]),
            ):
                path.write_text(json.dumps(invalid))
                self.assertEqual(batch.main(["run", str(path)]), 2)
            path.unlink()
            os.mkfifo(path)
            self.assertEqual(batch.main(["run", str(path)]), 2)
            client.assert_not_called()
