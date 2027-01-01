"""Pure configuration contract checks, with no operational file access."""

import unittest
from pathlib import Path
from unittest.mock import patch

from few_chat2agent.shared.config import common
from few_chat2agent.shared.config.common import batch_backend
from few_chat2agent.worker.engines import handoff_config as config
from few_chat2agent.worker.engines.codex import settings as codex_settings


class ConfigurationTests(unittest.TestCase):
    def test_independent_bridge_selection(self):
        base = dict(type="few-chat2agent.config", version=2)
        self.assertEqual(config.validate(base).bridge, "desktop-commander")
        for backend in ("codex", "null"):
            for bridge in ("desktop-commander", "null"):
                settings = config.validate(dict(base, backend=backend, bridge=bridge))
                self.assertEqual((settings.backend, settings.bridge), (backend, bridge))
                saved = config.serialize(settings)
                self.assertEqual(config.serialize(config.validate(saved)), saved)
                self.assertEqual(
                    config.serialize_execution(settings),
                    config.serialize_execution(
                        config.validate(dict(base, backend=backend))
                    ),
                )
        for value in (None, False, 0, [], {}, "", "Null", "null ", "unknown"):
            with self.assertRaisesRegex(ValueError, "Invalid bridge"):
                config.validate(dict(base, bridge=value))

    def test_null_only_requires_both_providers_and_forbids_real_overrides(self):
        for backend, bridge in (
            ("codex", "null"),
            ("null", "desktop-commander"),
            ("codex", "desktop-commander"),
        ):
            with patch.object(
                config,
                "load",
                return_value=config.Settings(backend=backend, bridge=bridge),
            ):
                with self.assertRaisesRegex(ValueError, "both null"):
                    config.load_null_only()
        with patch.object(
            config, "load", return_value=config.Settings(backend="null", bridge="null")
        ):
            settings = config.load_null_only()
            self.assertEqual(batch_backend(settings, []), "null")
            with self.assertRaisesRegex(ValueError, "real execution"):
                batch_backend(settings, ["codex"])

    def test_sections_and_frozen_defaults(self):
        settings = config.parse('{"type": "few-chat2agent.config", "version": 2}')
        self.assertEqual(config.serialize(settings), config.DEFAULTS)
        self.assertEqual(settings.orchestration.host_max_parallel, 8)
        self.assertEqual(codex_settings.native(settings).model, "gpt-6.2-sol")
        with self.assertRaises(TypeError):
            settings.agents["codex"] = None

    def test_history_settings(self):
        base = dict(type="few-chat2agent.config", version=2)
        defaults = config.validate(base).history
        self.assertEqual(defaults, common.HistorySettings(30, 7, 60))
        self.assertEqual(
            config.validate(dict(base, history={"retention_reviewed_days": 2})).history,
            common.HistorySettings(30, 2, 60),
        )
        for field in config.DEFAULTS["history"]:
            for value in (True, 0, -1, 1.0, "1", None):
                with self.assertRaises(ValueError):
                    config.validate(dict(base, history={field: value}))

    def test_completion_bell_settings(self):
        default = config.Settings().notifications
        self.assertEqual(default.bell, "none")
        self.assertFalse(default.rings_for_task())
        self.assertFalse(default.rings_for_task(in_batch=True))
        for mode, standalone, batch_task in (
            ("all", True, True),
            ("final", True, False),
            ("none", False, False),
        ):
            with self.subTest(mode=mode):
                settings = config.validate(
                    {
                        "type": "few-chat2agent.config",
                        "version": 2,
                        "notifications": {"bell": mode},
                    }
                )
                self.assertEqual(settings.notifications.bell, mode)
                self.assertEqual(settings.notifications.rings_for_task(), standalone)
                self.assertEqual(
                    settings.notifications.rings_for_task(in_batch=True), batch_task
                )
        for mode in ("ALL", "batch", "", None, True, 1, []):
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                config.validate(
                    {
                        "type": "few-chat2agent.config",
                        "version": 2,
                        "notifications": {"bell": mode},
                    }
                )

    def test_broadcast_is_a_boolean_defaulting_to_false(self):
        self.assertFalse(config.Settings().notifications.broadcast.enabled)
        for value in (False, True):
            settings = config.validate(
                {
                    "type": "few-chat2agent.config",
                    "version": 2,
                    "notifications": {"broadcast": {"enabled": value}},
                }
            )
            self.assertIs(settings.notifications.broadcast.enabled, value)
        for value in (0, "false", None):
            with self.assertRaises(ValueError):
                config.validate(
                    {
                        "type": "few-chat2agent.config",
                        "version": 2,
                        "notifications": {"broadcast": {"enabled": value}},
                    }
                )

    def test_broadcast_options_are_separate_from_bell_and_capture(self):
        raw = {
            "type": "few-chat2agent.config",
            "version": 2,
            "agents": {"codex": {"capture_metadata": False, "color": "always"}},
            "notifications": {
                "bell": "all",
                "broadcast": {
                    "enabled": False,
                    "show_full_prompt": False,
                    "show_quota": False,
                },
            },
        }
        settings = config.validate(raw)
        self.assertFalse(codex_settings.native(settings).capture_metadata)
        self.assertNotIn(
            "capture_metadata", dict(codex_settings.native(settings).options())
        )
        self.assertTrue(settings.notifications.rings_for_task(in_batch=True))
        self.assertFalse(settings.notifications.broadcast.enabled)
        self.assertFalse(settings.notifications.broadcast.show_full_prompt)
        self.assertFalse(settings.notifications.broadcast.show_quota)
        for old in (
            {"broadcast": False},
            {"capture_metadata": False},
            {"limit_reminder": False},
            {"monitor": {}},
            {"broadcast": {"bell": "all"}},
            {"broadcast": {"show_quota": 1}},
        ):
            with self.subTest(old=old), self.assertRaises(ValueError):
                config.validate(dict(raw, notifications=old))

    def test_unpublished_completion_bell_key_is_rejected(self):
        with self.assertRaises(ValueError):
            config.validate(
                {
                    "type": "few-chat2agent.config",
                    "version": 2,
                    "notifications": {"completion_bell": "batch"},
                }
            )

    def test_unsupported_manifest_version(self):
        from few_chat2agent.shared.contracts import manifest

        with self.assertRaisesRegex(ValueError, "Unsupported batch manifest version 1"):
            manifest.require_version(
                dict(type="few-chat2agent.batch-manifest", version=1), "manifest"
            )

    def test_comments_and_strings(self):
        settings = config.parse("""{
            // Single line
            "type": "few-chat2agent.config", "version": 2, /* multiple
            lines */
            "desktop_commander": {"readiness_probe": "/tmp/a//b/*c*/\\\"d"}
        }""")
        self.assertEqual(settings.desktop_commander.readiness_probe, '/tmp/a//b/*c*/"d')
        self.assertTrue(codex_settings.native(settings).capture_metadata)

    def test_strict_json(self):
        invalid = (
            '{"type":"few-chat2agent.config","version":2,}',
            "{version:2}",
            "{'version':2}",
            '{"type":"few-chat2agent.config","version":2,"type":"few-chat2agent.config","version":2}',
            '{"type":"few-chat2agent.config","version":2} /*',
            '{"type":"few-chat2agent.config","version":2,"unknown":null}',
            '{"version":true}',
            '{"type":"few-chat2agent.config","version":2,"cancellation":{"sigterm_timeout_seconds":NaN}}',
            '{"type":"few-chat2agent.config","version":2,"cancellation":{"sigterm_timeout_seconds":Infinity}}',
            '{"type":"few-chat2agent.config","version":2,"cancellation":{"sigterm_timeout_seconds":-Infinity}}',
            '{"type":"few-chat2agent.config","version":2,"codex":{"sandbox":null}}',
            '{"type":"few-chat2agent.config","version":2,"agents":{"codex":{"model":null}}}',
            '{"type":"few-chat2agent.config","version":2,"agents":{"codex":{"capture_metadata":1}}}',
            '{"type":"few-chat2agent.config","version":2,"orchestration":{"host_max_parallel":0}}',
            '{"type":"few-chat2agent.config","version":2,"agents":{"codex":{"color":"always"}}}',
            '{"type":"few-chat2agent.config","version":2,"orchestration":{"host_max_parallel":1/*x*/2}}',
        )
        for raw in invalid:
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                config.parse(raw)

    def test_explicit_native_defaults(self):
        settings = config.parse(
            '{"type":"few-chat2agent.config","version":2,"agents":{"codex":{"model":null,"model_reasoning_effort":null}}}'
        )
        self.assertIsNone(codex_settings.native(settings).model)
        self.assertIsNone(codex_settings.native(settings).model_reasoning_effort)
        self.assertIn("WARNING", "\n".join(codex_settings.model_lines(settings)))
        explicit_model = config.validate(
            {
                "type": "few-chat2agent.config",
                "version": 2,
                "agents": {
                    "codex": {"model": "fixture", "model_reasoning_effort": None}
                },
            }
        )
        self.assertEqual(codex_settings.native(explicit_model).model, "fixture")
        self.assertIsNone(codex_settings.native(explicit_model).model_reasoning_effort)
        self.assertIn(
            "native configuration unknown",
            codex_settings.model_record(explicit_model)["model_reasoning_effort"][
                "source"
            ],
        )

    def test_sample_and_nested_partial(self):
        sample = (
            Path(__file__).resolve().parents[2] / "conf.samples/few-chat2agent.jsonc"
        )
        self.assertEqual(
            config.serialize(config.parse(sample.read_text())), config.DEFAULTS
        )
        settings = config.validate(
            {
                "type": "few-chat2agent.config",
                "version": 2,
                "agents": {
                    "codex": {"model_catalog": {"cache_hours": 2}, "extra_args": []}
                },
                "workflow": {"git": True},
            }
        )
        self.assertEqual(codex_settings.native(settings).model_catalog.cache_hours, 2)
        self.assertTrue(settings.git)
        self.assertEqual(codex_settings.native(settings).extra_args, ())
        self.assertEqual(
            config.serialize(config.validate(config.serialize(settings))),
            config.serialize(settings),
        )

    def test_type_and_version_refused(self):
        for fields in (
            {"version": 1},
            {"type": "few-chat2agent.config"},
            {"type": "few-chat2agent.batch-state", "version": 2},
            {"type": "few-chat2agent.config", "version": True},
            {"type": "few-chat2agent.config", "version": 1},
        ):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                config.validate(fields)

    def test_extra_args_and_frozen_command(self):
        from few_chat2agent.worker.engines.codex import codex_adapter as adapter

        def settings(args):
            return config.validate(
                {
                    "type": "few-chat2agent.config",
                    "version": 2,
                    "agents": {"codex": {"extra_args": args}},
                }
            )

        for args in (
            ["--model=foreign"],
            ["-m", "foreign"],
            ["--json"],
            ["--add-dir=/"],
            ["-c", "profiles.x.model=bad"],
            ["--config=model=bad"],
            ["--"],
            ["resume"],
            ["--ambiguous-native"],
            ["--sandbox", "read-only", "-s=workspace-write"],
            ["-c", "sandbox_mode=read-only", "--sandbox=workspace-write"],
            [True],
        ):
            with self.subTest(args=args), self.assertRaises(ValueError):
                settings(args)
        chosen = settings(
            [
                "--skip-git-repo-check",
                "--sandbox",
                "read-only",
                "-c",
                "approval_policy=on-request",
                "--native-example=a b;$()",
            ]
        )
        with patch.object(adapter, "probe", return_value=b" --json ") as probe:
            command, capture = adapter.codex_command(
                "fake", Path("/fixture"), None, {}, lambda: False, settings=chosen
            )
            self.assertTrue(capture)
            self.assertEqual(probe.call_args.args[0], ["fake", "exec", "--help"])
            self.assertEqual(probe.call_count, 1)
            self.assertIn("--native-example=a b;$()", command)
            self.assertIn("--skip-git-repo-check", command)
            session = "01234567-89ab-4def-8123-456789abcdef"
            resumed = adapter.quota_resume_command(command, None, session, chosen)
            self.assertIn("--native-example=a b;$()", resumed)
            for altered in (command[:-1], [*command, "--json"], command[:-2] + ["-"]):
                with self.assertRaises(ValueError):
                    adapter.quota_resume_command(altered, None, session, chosen)
            with self.assertRaises(ValueError):
                adapter.quota_resume_command(command, None, session, settings([]))
            no_skip, _ = adapter.codex_command(
                "fake", Path("/fixture"), None, {}, lambda: False, settings=settings([])
            )
            self.assertNotIn("--skip-git-repo-check", no_skip)
            with self.assertRaises(ValueError):
                adapter.codex_command(
                    "fake",
                    Path("/fixture"),
                    None,
                    {},
                    lambda: False,
                    scoped=True,
                    settings=settings([]),
                )

    def test_git_policy_instructions(self):
        from dataclasses import replace

        from few_chat2agent.worker.execution import workflow_policy

        self.assertIn(
            b"do not perform Git operations", workflow_policy(config.Settings())
        )
        self.assertIn(
            b"only within the authorized scope",
            workflow_policy(replace(config.Settings(), git=True)),
        )
