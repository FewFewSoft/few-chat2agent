"""Exercise ownership with a synthetic account and checkout directories."""

import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import patch

from few_chat2agent.system import runtime_context, runtime_storage

ROOT = Path(__file__).resolve().parents[2]


class RuntimeStorageTests(unittest.TestCase):
    def setUp(self):
        fixture = Path(self.enterContext(tempfile.TemporaryDirectory(dir=ROOT)))
        self.home = fixture / "account"
        self.first = fixture / "first"
        self.second = fixture / "second"
        for path in (self.home, self.first, self.second):
            path.mkdir(mode=0o700)
        self.enterContext(
            patch.object(
                runtime_storage.pwd,
                "getpwuid",
                return_value=SimpleNamespace(pw_dir=str(self.home)),
            )
        )
        self.binding = self.home / runtime_storage.BINDING
        self.binding.write_bytes(runtime_storage.UNCLAIMED)
        self.binding.chmod(0o600)

    def test_read_only_and_conflicting_checkout(self):
        self.assertEqual(runtime_storage.data_root(self.first), self.first / "data")
        self.assertEqual(self.binding.read_bytes(), runtime_storage.UNCLAIMED)
        self.assertFalse((self.first / "data").exists())
        data = runtime_storage.data_root(self.first, write=True)
        before = self.binding.read_bytes()
        self.assertEqual(runtime_storage.data_root(self.first), data)
        for write in (False, True):
            with self.assertRaises((ValueError, OSError)):
                runtime_storage.data_root(self.second, write=write)
        self.assertFalse((self.second / "data").exists())
        self.assertEqual(self.binding.read_bytes(), before)

    def test_simultaneous_claims(self):
        ready = Barrier(2)

        def claim(root):
            ready.wait(timeout=5)
            try:
                runtime_storage.data_root(root, write=True)
            except (OSError, ValueError):
                return False
            return True

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(claim, (self.first, self.second)))
        self.assertEqual(sum(results), 1)
        winner = self.first if results[0] else self.second
        self.assertEqual(runtime_storage.data_root(winner), winner / "data")

    def test_missing_binding_with_coordination_evidence_refuses(self):
        data = runtime_storage.data_root(self.first, write=True)
        (data / "locks").mkdir(mode=0o700)
        self.binding.unlink()
        with self.assertRaises(ValueError):
            runtime_storage.data_root(self.first, write=True)
        self.assertFalse(self.binding.exists())
        with self.assertRaises(ValueError):
            runtime_storage.data_root(self.second, write=True)
        with self.assertRaises(ValueError):
            runtime_storage.data_root(self.second)

    def test_replaced_data_and_unsafe_binding_refuse(self):
        data = runtime_storage.data_root(self.first, write=True)
        data.rename(data.with_name("old-data"))
        data.mkdir(mode=0o700)
        with self.assertRaises(ValueError):
            runtime_storage.data_root(self.first, write=True)
        self.binding.unlink()
        self.binding.symlink_to(data)
        with self.assertRaises(OSError):
            runtime_storage.data_root(self.first, write=True)

    def test_home_override_does_not_change_binding(self):
        with patch.dict(os.environ, HOME=str(self.second)):
            runtime_storage.data_root(self.first, write=True)
        self.assertTrue(self.binding.is_file())
        self.assertFalse((self.second / runtime_storage.BINDING).exists())

    def test_canonical_paths_and_private_modes(self):
        with (
            patch.object(runtime_context, "bundle_root", return_value=self.first),
            patch.object(runtime_context, "bind", return_value=None),
        ):
            for name in (
                "batches",
                "manifests",
                "locks",
                "tasks",
                "tmp",
                "desktop-commander",
            ):
                path = runtime_context.coordination_path(name)
                self.assertEqual(path, self.first / "data" / name)
                self.assertFalse(path.exists())
                self.assertEqual(
                    runtime_context.coordination_path(name, write=True), path
                )
                self.assertEqual(path.stat().st_mode & 0o777, 0o700)
            self.assertEqual(
                runtime_context.coordination_path("conf"), self.first / "conf"
            )
            path = self.first / "data/tmp"
            path.rmdir()
            path.symlink_to(self.second, target_is_directory=True)
            for write in (False, True):
                with self.assertRaises((OSError, ValueError)):
                    runtime_context.coordination_path("tmp", write=write)

    def test_unsafe_binding_permissions_are_not_repaired(self):
        runtime_storage.data_root(self.first, write=True)
        self.binding.chmod(0o644)
        for write in (False, True):
            with self.assertRaises(ValueError):
                runtime_storage.data_root(self.first, write=write)
        self.assertEqual(self.binding.stat().st_mode & 0o777, 0o644)

    def test_creation_preserves_restrictive_umask(self):
        previous = os.umask(0o777)
        try:
            data = runtime_storage.data_root(self.first, write=True)
            runtime_storage.create_directory(data / "locks")
        finally:
            observed = os.umask(previous)
        self.assertEqual(observed, 0o777)
        self.assertEqual(data.stat().st_mode & 0o777, 0o700)
        self.assertEqual((data / "locks").stat().st_mode & 0o777, 0o700)
        self.assertEqual(self.binding.stat().st_mode & 0o777, 0o600)

    def test_unclaimed_binding_cannot_cover_existing_coordination(self):
        data = self.first / "data"
        data.mkdir(mode=0o700)
        (data / "locks").mkdir(mode=0o700)
        for write in (False, True):
            with self.assertRaises(ValueError):
                runtime_storage.data_root(self.first, write=write)
        self.assertEqual(self.binding.read_bytes(), runtime_storage.UNCLAIMED)

    def test_setup_commissions_missing_binding_only_with_consent(self):
        self.binding.unlink()
        with self.assertRaises(ValueError):
            runtime_storage.data_root(self.first, write=True, confirm=lambda: False)
        self.assertFalse(self.binding.exists())
        self.assertFalse((self.first / "data").exists())
        data = runtime_storage.data_root(self.first, write=True, confirm=lambda: True)
        before = self.binding.read_bytes()
        self.assertEqual(self.binding.stat().st_mode & 0o777, 0o600)

        def unexpected():
            self.fail("Existing ownership must not ask for confirmation")

        self.assertEqual(
            runtime_storage.data_root(self.first, write=True, confirm=unexpected),
            data,
        )
        with self.assertRaises(ValueError):
            runtime_storage.data_root(self.second, write=True, confirm=unexpected)
        self.assertEqual(self.binding.read_bytes(), before)

    def test_setup_refuses_missing_binding_with_previous_execution_data(self):
        self.binding.unlink()
        data = self.first / "data"
        data.mkdir(mode=0o700)
        (data / "locks").mkdir(mode=0o700)
        with self.assertRaises(ValueError):
            runtime_storage.data_root(self.first, write=True, confirm=lambda: True)
        self.assertFalse(self.binding.exists())
