"""Exercise ownership across independent editable checkout processes."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from fixture_bundle import prepare_bundle
from isolated_tests import require_isolation


class RuntimeStorageTests(unittest.TestCase):
    def test_separate_checkouts_share_one_durable_account_binding(self):
        require_isolation()
        from few_chat2agent.shared.runtime_storage import BINDING, UNCLAIMED

        with tempfile.TemporaryDirectory(prefix="storage fixtures ") as temporary:
            root = Path(temporary)
            checkouts = [prepare_bundle(root / name) for name in ("first", "second")]
            environments = []
            for index in range(len(checkouts)):
                home = root / f"home-{index}"
                home.mkdir(mode=0o700)
                environments.append(dict(os.environ, HOME=str(home)))
            binding = Path("/tmp/home") / BINDING

            # Manual dispatch is disabled. Exercise the same ownership boundary
            # directly in separate editable interpreters with distinct HOME values.
            probe = """
import sys
from few_chat2agent.shared.bundle import bundle_root
from few_chat2agent.shared.runtime_storage import data_root

try:
    print(data_root(bundle_root(), write=sys.argv[1] == "claim"))
except ValueError as error:
    print(error, file=sys.stderr)
    sys.exit(2)
"""

            def command(index, action):
                return [
                    str(checkouts[index] / ".venv/bin/python"),
                    "-I",
                    "-B",
                    "-c",
                    probe,
                    action,
                ]

            def invoke(index, action):
                return subprocess.run(
                    command(index, action),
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
                    command(0, "claim"),
                    cwd=root,
                    env=environments[0],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                ) as first,
                subprocess.Popen(
                    command(1, "claim"),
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
            self.assertEqual(
                responses[owner][0].strip(), str(checkouts[owner] / "data")
            )
            self.assertFalse((checkouts[other] / "data").exists())
            original = binding.read_bytes()
            self.assertEqual(invoke(owner, "status").stdout, responses[owner][0])
            self.assertEqual(invoke(other, "status").returncode, 2)
            self.assertEqual(invoke(owner, "claim").returncode, 0)
            self.assertEqual(binding.read_bytes(), original)
            binding.write_bytes(b"incomplete ownership")
            self.assertEqual(invoke(owner, "status").returncode, 2)
            self.assertEqual(invoke(owner, "claim").returncode, 2)
            self.assertEqual(binding.read_bytes(), b"incomplete ownership")
