"""Exercise ownership across independent editable checkout processes."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from fixture_bundle import prepare_bundle, public_command
from isolated_tests import require_isolation


class RuntimeStorageTests(unittest.TestCase):
    def test_separate_checkouts_share_one_durable_account_binding(self):
        require_isolation()
        from few_chat2agent.system.runtime_storage import BINDING, UNCLAIMED

        with tempfile.TemporaryDirectory(prefix="storage fixtures ") as temporary:
            root = Path(temporary)
            checkouts = [prepare_bundle(root / name) for name in ("first", "second")]
            environments = []
            for index in range(len(checkouts)):
                home = root / f"home-{index}"
                home.mkdir(mode=0o700)
                environments.append(dict(os.environ, HOME=str(home)))
            binding = Path("/tmp/home") / BINDING

            def invoke(index, *args):
                return subprocess.run(
                    public_command(checkouts[index], "manual", *args),
                    cwd=root,
                    env=environments[index],
                    capture_output=True,
                    text=True,
                    timeout=10,
                )

            for index in range(len(checkouts)):
                self.assertEqual(invoke(index, "status").returncode, 0)
                self.assertFalse((checkouts[index] / "data").exists())
            self.assertEqual(binding.read_bytes(), UNCLAIMED)
            with (
                subprocess.Popen(
                    public_command(checkouts[0], "manual", "start", "project", "first"),
                    cwd=root,
                    env=environments[0],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                ) as first,
                subprocess.Popen(
                    public_command(
                        checkouts[1], "manual", "start", "project", "second"
                    ),
                    cwd=root,
                    env=environments[1],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                ) as second,
            ):
                responses = [child.communicate(timeout=10) for child in (first, second)]
                codes = [first.returncode, second.returncode]
            self.assertCountEqual(codes, [0, 2], responses)
            owner = codes.index(0)
            other = 1 - owner
            token = responses[owner][0].strip()
            self.assertFalse((checkouts[other] / "data").exists())
            original = binding.read_bytes()
            self.assertIn("1 active tasks", invoke(owner, "status").stdout)
            self.assertEqual(invoke(other, "status").returncode, 2)
            self.assertEqual(invoke(owner, "end", token, "0").returncode, 0)
            self.assertEqual(binding.read_bytes(), original)
            binding.write_bytes(b"incomplete ownership")
            self.assertEqual(invoke(owner, "status").returncode, 2)
            self.assertEqual(invoke(owner, "start", "project", "refuse").returncode, 2)
            self.assertEqual(binding.read_bytes(), b"incomplete ownership")
