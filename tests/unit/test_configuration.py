"""Pure configuration contract checks, with no operational file access."""

import unittest
from pathlib import Path
from unittest.mock import patch

from few_chat2agent.config import handoff_config as config


class ConfigurationTests(unittest.TestCase):
    def test_sections_and_frozen_defaults(self):
        settings = config.parse('{"type": "few-chat2agent.config", "version": 2}')
        self.assertEqual(config.serialize(settings), config.DEFAULTS)
        self.assertEqual(settings.orchestration.host_max_parallel, 8)
        self.assertEqual(settings.codex.model, "gpt-6.2-sol")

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
        self.assertFalse(settings.codex.capture_metadata)
        self.assertNotIn("capture_metadata", dict(settings.codex.options()))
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

    def test_batch_snapshot_requires_current_complete_settings(self):
        from copy import deepcopy

        from few_chat2agent.orchestration.batch import manifest

        directory = Path("/fixture/batch")
        project = "/fixture/project"
        task = dict(
            id="a",
            project=project,
            prompt="work",
            depends_on=[],
            repositories_ro=[],
            repositories_rw=[],
        )
        state = dict(
            type="few-chat2agent.batch-state",
            version=2,
            batch_id=directory.name,
            manifest=dict(
                type="few-chat2agent.batch-manifest",
                version=2,
                max_parallel=1,
                tasks=[task],
            ),
            settings=config.serialize(config.Settings()),
            resources={
                "a": dict(
                    type="few-chat2agent.resource-snapshot",
                    version=1,
                    roots={project: dict(mode="rw", identity=[[1, 3], [1, 2], [1, 1]])},
                    bindings={},
                )
            },
            recovery=dict(
                type="few-chat2agent.batch-recovery-settings",
                version=1,
                host_cap=8,
                capture_metadata=True,
                model_explicit=[],
            ),
        )
        with self.assertRaisesRegex(ValueError, "Unsupported batch manifest version 1"):
            manifest.require_version(dict(state["manifest"], version=1), "manifest")
        with self.assertRaisesRegex(ValueError, "Unsupported batch state version 1"):
            manifest.validate_state(directory, dict(state, version=1))
        self.assertEqual(manifest.validate_state(directory, state), state)
        old = deepcopy(state)
        old["settings"]["version"] = 1
        with self.assertRaises(manifest.IncompatibleBatchVersion):
            manifest.validate_state(directory, old)
        incomplete = deepcopy(state)
        del incomplete["settings"]["notifications"]["broadcast"]["show_quota"]
        with self.assertRaisesRegex(ValueError, "Incomplete frozen settings"):
            manifest.validate_state(directory, incomplete)

    def test_comments_and_strings(self):
        settings = config.parse("""{
            // Single line
            "type": "few-chat2agent.config", "version": 2, /* multiple
            lines */
            "desktop_commander": {"readiness_probe": "/tmp/a//b/*c*/\\\"d"}
        }""")
        self.assertEqual(settings.desktop_commander.readiness_probe, '/tmp/a//b/*c*/"d')
        self.assertTrue(settings.codex.capture_metadata)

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
        self.assertIsNone(settings.codex.model)
        self.assertIsNone(settings.codex.model_reasoning_effort)
        self.assertIn("WARNING", "\n".join(config.model_lines(settings)))
        explicit_model = config.validate(
            {
                "type": "few-chat2agent.config",
                "version": 2,
                "agents": {
                    "codex": {"model": "fixture", "model_reasoning_effort": None}
                },
            }
        )
        self.assertEqual(explicit_model.codex.model, "fixture")
        self.assertIsNone(explicit_model.codex.model_reasoning_effort)
        self.assertIn(
            "native configuration unknown",
            config.model_record(explicit_model)["model_reasoning_effort"]["source"],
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
        self.assertEqual(settings.model_catalog.cache_hours, 2)
        self.assertTrue(settings.git)
        self.assertEqual(settings.codex.extra_args, ())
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
        from few_chat2agent.integrations.codex import codex_adapter as adapter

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

        from few_chat2agent.orchestration.tasks.run_codex import workflow_policy

        self.assertIn(
            b"do not perform Git operations", workflow_policy(config.Settings())
        )
        self.assertIn(
            b"only within the authorized scope",
            workflow_policy(replace(config.Settings(), git=True)),
        )
