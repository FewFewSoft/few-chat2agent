"""Exercise launcher decisions without spawning a process or mounting anything."""

import os
import runpy
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

launcher = runpy.run_path(
    str(Path(__file__).resolve().parents[1] / "isolated_tests.py")
)


class FixtureIsolationTests(unittest.TestCase):
    def setUp(self):
        self.run_dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(
            patch.dict(launcher["verify_termination"].__globals__, RUN=self.run_dir)
        )

    def test_snapshot_excludes_private_trees_and_rejects_source_links(self):
        source = self.run_dir / "checkout"
        for name in ("tests", "src", "convention", "conf.samples", "specs"):
            (source / name).mkdir(parents=True)
        for name in ("pyproject.toml", "uv.lock", "LICENSE", "README.md", "AGENTS.md"):
            (source / name).touch()
        for name in (".venv", "data", "conf", "tests/runs", "src/__pycache__"):
            (source / name).symlink_to("unavailable")
        (source / "src/module.py").touch()
        target = self.run_dir / "snapshot"
        launcher["snapshot"](source, target)
        self.assertEqual(list((target / "src").iterdir()), [target / "src/module.py"])
        self.assertFalse((target / "conf").exists())
        self.assertFalse((target / "data").exists())
        self.assertEqual(list((target / "tests/runs").iterdir()), [])
        self.assertEqual(list((target / ".venv").iterdir()), [])
        (source / "src/link.py").symlink_to("module.py")
        with self.assertRaises(SystemExit):
            launcher["snapshot"](source, self.run_dir / "unsafe")

    def test_selectors_are_integration_only(self):
        for module in ("test_service", "test_scheduler"):
            self.assertTrue(launcher["selected_tests"](module))
            unit = launcher["PROJECT"] / "tests/unit" / f"{module}.py"
            self.assertFalse(unit.exists())

    def test_requires_verified_supervision_before_fork(self):
        with (
            patch.object(os, "getpid", return_value=2),
            patch.object(os, "fork") as fork,
            patch.dict(
                launcher["supervise"].__globals__, require_isolation=lambda: None
            ),
        ):
            with self.assertRaises(SystemExit):
                launcher["supervise"]("test_scheduler")
            fork.assert_not_called()

    def test_reaps_adopted_descendant_before_success(self):
        with (
            patch.object(os, "read", return_value=b"1"),
            patch.object(
                os, "waitpid", side_effect=[(2, 0), (9, 0), ChildProcessError]
            ) as wait,
        ):
            self.assertTrue(launcher["verify_termination"](2, 3))
            self.assertEqual(wait.call_count, 3)
            wait.assert_called_with(-1, os.WNOHANG)

    def test_live_descendant_blocks_cleanup(self):
        with (
            patch.object(time, "monotonic", side_effect=[0, 2]),
            patch.object(os, "waitpid", side_effect=[(2, 0), (0, 0)]),
        ):
            self.assertFalse(launcher["verify_termination"](2, 3))

    def test_crash_and_premature_exit_fail_closed(self):
        for status in (0, 9, 256):
            events = [(2, status), ChildProcessError]
            with (
                patch.object(os, "read", return_value=b"" if not status else b"1"),
                patch.object(os, "waitpid", side_effect=events),
            ):
                self.assertFalse(launcher["verify_termination"](2, 3))

    def test_only_confirmed_success_removes_artifacts(self):
        finish = launcher["finish_run"]
        self.assertFalse(finish(self.run_dir, True))
        (self.run_dir / "quiescent").touch()
        self.assertFalse(finish(self.run_dir, False))
        self.assertTrue(self.run_dir.exists())
        self.assertTrue(finish(self.run_dir, True))
        self.assertFalse(self.run_dir.exists())
