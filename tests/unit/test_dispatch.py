"""Public routing with all runtime and command effects replaced by fixtures."""

import io
import os
import unittest
from contextlib import redirect_stderr
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

from few_chat2agent import dispatch
from few_chat2agent.client.cli import task_registry_cli
from few_chat2agent.deployment import uninstall
from few_chat2agent.deployment.systemd import MANAGED_BRIDGE
from few_chat2agent.shared.config import bridges
from few_chat2agent.worker.engines import handoff_config


class DispatchTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {}, clear=True))
        self.stderr = self.enterContext(redirect_stderr(io.StringIO()))
        runtime = dispatch.runtime_context
        self.bind = self.enterContext(patch.object(runtime, "bind", return_value=None))
        self.identity = self.enterContext(
            patch.object(dispatch.bundle, "public_command", return_value=["fixture"])
        )
        self.layout = self.enterContext(patch.object(runtime, "instance_layout"))

    def test_invalid_command_skips_preflights(self):
        self.assertEqual(dispatch.main(["unknown", "--help"]), 2)
        self.assertIn("Usage:", self.stderr.getvalue())
        self.bind.assert_not_called()
        self.identity.assert_not_called()
        self.layout.assert_not_called()

    def test_domain_entry_points_receive_original_arguments(self):
        with (
            patch("few_chat2agent.deployment.cli.main", return_value=3) as lifecycle,
            patch("few_chat2agent.server.cli.main", return_value=4) as server,
            patch("few_chat2agent.bridges.cli.main", return_value=5) as bridge,
            patch("few_chat2agent.client.cli.control.main", return_value=6) as agent,
            patch.object(task_registry_cli, "main", return_value=7) as registry,
        ):
            for command in ("setup", "start", "stop", "uninstall", "requirements"):
                self.assertEqual(dispatch.main([command, "--help"]), 3)
                lifecycle.assert_called_with(
                    command, ["--help"], dispatch.COMMANDS[command]
                )
            self.assertEqual(dispatch.main(["serve"]), 4)
            server.assert_called_once_with("serve", [], dispatch.COMMANDS["serve"])
            self.assertEqual(dispatch.main(["bridge", "--readiness"]), 5)
            bridge.assert_called_once_with(
                "bridge", ["--readiness"], dispatch.COMMANDS["bridge"]
            )
            self.assertEqual(dispatch.main(["agent", "result", "schema"]), 6)
            agent.assert_called_once_with("agent", ["result", "schema"])
            self.assertEqual(dispatch.main(["notify", "status"]), 7)
            registry.assert_called_once_with(["status"])
            self.assertEqual(dispatch.main(["cancel-quota-wait", "--all"]), 7)
            registry.assert_called_with(["--all"], cancel=True)

    def test_guards_precede_handler(self):
        handler = Mock(return_value=7)
        with patch.dict(dispatch.HANDLERS, run=handler):
            os.environ[dispatch.runtime_context.RUNTIME_ROOT] = "/fixture"
            self.bind.return_value = object()
            self.assertEqual(dispatch.main(["run"]), 2)
            self.identity.assert_not_called()
            self.bind.return_value = None
            self.identity.side_effect = ValueError("identity")
            self.assertEqual(dispatch.main(["run"]), 2)
            self.layout.assert_not_called()
            self.identity.side_effect = None
            self.layout.side_effect = ValueError("root")
            self.assertEqual(dispatch.main(["run"]), 2)
            handler.assert_not_called()
            self.layout.side_effect = None
            self.assertEqual(dispatch.main(["run", "a b"]), 7)
            handler.assert_called_once_with("run", ["a b"], dispatch.COMMANDS["run"])

    def test_common_errors(self):
        error = RuntimeError("failure")
        error.code = 19
        with patch.dict(
            dispatch.HANDLERS,
            run=Mock(side_effect=[OSError("bad"), error, KeyboardInterrupt()]),
        ):
            self.assertEqual(dispatch.main(["run"]), 2)
            self.assertEqual(dispatch.main(["run"]), 19)
            self.assertEqual(dispatch.main(["run"]), 130)
        self.assertEqual(
            self.stderr.getvalue(), "few-chat2agent: bad\nfew-chat2agent: failure\n"
        )

    def test_only_exact_quiescence_uses_maintenance(self):
        with (
            patch.object(uninstall, "maintenance_quiescence") as check,
            patch.object(task_registry_cli, "main", return_value=8) as client,
        ):
            self.assertEqual(dispatch.main(["manual", "quiescence"]), 0)
            check.assert_called_once_with()
            self.assertEqual(self.identity.call_args_list, [call(), call()])
            client.assert_not_called()
            for args in (["status"], ["quiescence", "extra"]):
                self.assertEqual(dispatch.main(["manual", *args]), 8)
                client.assert_called_with(args, manual=True)
            check.assert_called_once_with()

    def test_bridge_refuses_changed_selection_before_provider(self):
        with (
            patch.object(handoff_config, "load_bridge", return_value=bridges.NULL),
            patch.object(
                handoff_config,
                "load",
                return_value=SimpleNamespace(bridge=bridges.DESKTOP),
            ),
            patch.object(dispatch.runtime_context, "null_bound", return_value=True),
            patch("few_chat2agent.bridges.null.main") as null,
            patch("few_chat2agent.bridges.desktop_commander.bridge.main") as desktop,
        ):
            self.assertEqual(dispatch.main(["bridge", "--foreground"]), 2)
            self.assertIn("Null-only binding", self.stderr.getvalue())
            os.environ[MANAGED_BRIDGE] = bridges.DESKTOP
            self.assertEqual(dispatch.main(["bridge", "--readiness"]), 2)
            self.assertIn("Managed bridge selection changed", self.stderr.getvalue())
            os.environ[MANAGED_BRIDGE] = bridges.NULL
            self.assertEqual(dispatch.main(["bridge", "--readiness"]), 2)
            self.assertIn("changed during readiness", self.stderr.getvalue())
            null.assert_not_called()
            desktop.assert_not_called()
