"""Exercise human shell setup using isolated fixture configurations."""

import io
import json
import stat
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from few_chat2agent.bridges.desktop_commander import shell_config
from few_chat2agent.deployment import setup as setup_bootstrap


class ShellConfigTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name)
        self.unit = self.home / ".config/systemd/user/desktop-commander.service"
        self.path = self.home / ".claude-server-commander/config.json"
        self.value = {
            "defaultShell": "/bin/bash",
            "blockedCommands": ["sudo"],
            "allowedDirectories": ["/fixture"],
            "unknown": {"nested": ["preserve"]},
        }

    def write_config(self):
        self.path.parent.mkdir(exist_ok=True)
        self.path.write_text(json.dumps(self.value))
        self.path.chmod(0o640)

    def invoke(self, *, tty=True, answer=""):
        with (
            patch.object(shell_config.sys.stdin, "isatty", return_value=tty),
            patch("builtins.input", return_value=answer) as prompt,
            redirect_stdout(io.StringIO()) as stdout,
            redirect_stderr(io.StringIO()) as stderr,
        ):
            initial = shell_config.configure_default_shell(self.home, self.unit)
        return initial, prompt, stdout.getvalue(), stderr.getvalue()

    def test_existing_default_yes_changes_only_shell(self):
        self.write_config()
        initial, prompt, stdout, stderr = self.invoke()
        self.assertFalse(initial)
        prompt.assert_called_once_with("Configure /bin/sh as the default shell? [Y/n] ")
        self.assertIn("✅", stdout)
        self.assertIn("prepared PATH", stderr)
        self.assertEqual(
            json.loads(self.path.read_text()), dict(self.value, defaultShell="/bin/sh")
        )
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o640)
        self.assertFalse(self.path.with_name("config.json.lock").exists())

    def test_existing_no_preserves_exact_bytes(self):
        self.write_config()
        before = self.path.read_bytes()
        for answer in ("n", "no", "invalid"):
            with self.subTest(answer=answer):
                initial, prompt, _, _ = self.invoke(answer=answer)
                self.assertFalse(initial)
                prompt.assert_called_once()
                self.assertEqual(self.path.read_bytes(), before)

    def test_noninteractive_does_not_change_config(self):
        self.write_config()
        before = self.path.read_bytes()
        initial, prompt, _, stderr = self.invoke(tty=False)
        self.assertFalse(initial)
        prompt.assert_not_called()
        self.assertIn("interactive setup required", stderr)
        self.assertEqual(self.path.read_bytes(), before)

    def test_already_selected_no_prompt(self):
        self.value["defaultShell"] = "/bin/sh"
        self.write_config()
        before = self.path.read_bytes()
        initial, prompt, _, stderr = self.invoke()
        self.assertFalse(initial)
        prompt.assert_not_called()
        self.assertEqual(stderr, "")
        self.assertEqual(self.path.read_bytes(), before)

    def test_first_run_does_not_create_partial_native_config(self):
        initial, prompt, stdout, _ = self.invoke(answer="Y")
        self.assertTrue(initial)
        prompt.assert_called_once()
        self.assertIn("first start", stdout)
        self.assertFalse(self.path.parent.exists())
        self.assertIn(
            'Environment="SHELL=/bin/sh"',
            setup_bootstrap.render_unit(self.home, recommended_shell=initial),
        )

    def test_first_run_decline_or_noninteractive_no_unit_override(self):
        for tty, answer in ((True, "n"), (False, "")):
            initial, _, _, _ = self.invoke(tty=tty, answer=answer)
            self.assertFalse(initial)
            self.assertFalse(self.path.parent.exists())

    def test_previous_initial_shell_preserved_without_prompt(self):
        self.unit.parent.mkdir(parents=True)
        self.unit.write_text(
            setup_bootstrap.render_unit(self.home, recommended_shell=True)
        )
        initial, prompt, _, _ = self.invoke()
        self.assertTrue(initial)
        prompt.assert_not_called()
        self.assertFalse(self.path.parent.exists())

    def test_native_lock_held_leaves_config_unchanged(self):
        self.write_config()
        before = self.path.read_bytes()
        lock = self.path.with_name("config.json.lock")
        lock.mkdir()
        _, _, _, stderr = self.invoke()
        self.assertIn("unchanged", stderr)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertTrue(lock.is_dir())

    def test_shell_changed_during_confirmation_leaves_new_choice(self):
        self.write_config()

        def change():
            self.value["defaultShell"] = "/bin/zsh"
            self.path.write_text(json.dumps(self.value))
            return ""

        with (
            patch.object(shell_config.sys.stdin, "isatty", return_value=True),
            patch("builtins.input", side_effect=lambda _: change()),
            redirect_stderr(io.StringIO()) as stderr,
        ):
            shell_config.configure_default_shell(self.home, self.unit)
        self.assertIn("changed during confirmation", stderr.getvalue())
        self.assertEqual(json.loads(self.path.read_text())["defaultShell"], "/bin/zsh")

    def test_corrupt_or_duplicate_configuration_not_overwritten(self):
        self.write_config()
        for raw in (b"{", b'{"defaultShell":"/bin/bash","defaultShell":"/bin/zsh"}'):
            self.path.write_bytes(raw)
            _, prompt, _, stderr = self.invoke()
            prompt.assert_not_called()
            self.assertIn("unchanged", stderr)
            self.assertEqual(self.path.read_bytes(), raw)

    def test_config_symlink_refused(self):
        self.path.parent.mkdir()
        target = self.home / "other.json"
        target.write_text(json.dumps(self.value))
        self.path.symlink_to(target)
        _, prompt, _, stderr = self.invoke()
        prompt.assert_not_called()
        self.assertIn("unchanged", stderr)
        self.assertEqual(json.loads(target.read_text()), self.value)
        self.assertTrue(self.path.is_symlink())

    def test_eof_does_not_accept_default(self):
        self.write_config()
        before = self.path.read_bytes()
        with (
            patch.object(shell_config.sys.stdin, "isatty", return_value=True),
            patch("builtins.input", side_effect=EOFError),
            redirect_stderr(io.StringIO()),
        ):
            shell_config.configure_default_shell(self.home, self.unit)
        self.assertEqual(self.path.read_bytes(), before)
