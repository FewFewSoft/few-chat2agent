"""Pure configuration contract checks, with no operational file access."""

import unittest
from pathlib import Path
from unittest.mock import patch

from few_chat2agent.config import handoff_config as config


class ConfigurationTests(unittest.TestCase):
    def test_sections_and_frozen_defaults(self):
        settings = config.parse('{"type": "few-chat2agent.config", "version": 1}')
        self.assertEqual(config.serialize(settings), config.DEFAULTS)
        self.assertEqual(settings.orchestration.host_max_parallel, 8)
        self.assertEqual(settings.codex.model, "gpt-6.2-sol")

    def test_comments_and_strings(self):
        settings = config.parse("""{
            // Single line
            "type": "few-chat2agent.config", "version": 1, /* multiple
            lines */
            "desktop_commander": {"readiness_probe": "/tmp/a//b/*c*/\\\"d"}
        }""")
        self.assertEqual(settings.desktop_commander.readiness_probe, '/tmp/a//b/*c*/"d')
        self.assertTrue(settings.notifications.capture_metadata)

    def test_strict_json(self):
        invalid = (
            '{"type":"few-chat2agent.config","version":1,}',
            "{version:2}",
            "{'version':2}",
            '{"type":"few-chat2agent.config","version":1,"type":"few-chat2agent.config","version":1}',
            '{"type":"few-chat2agent.config","version":1} /*',
            '{"type":"few-chat2agent.config","version":1,"unknown":null}',
            '{"version":true}',
            '{"type":"few-chat2agent.config","version":1,"cancellation":{"sigterm_timeout_seconds":NaN}}',
            '{"type":"few-chat2agent.config","version":1,"cancellation":{"sigterm_timeout_seconds":Infinity}}',
            '{"type":"few-chat2agent.config","version":1,"cancellation":{"sigterm_timeout_seconds":-Infinity}}',
            '{"type":"few-chat2agent.config","version":1,"codex":{"sandbox":null}}',
            '{"type":"few-chat2agent.config","version":1,"agents":{"codex":{"model":null}}}',
            '{"type":"few-chat2agent.config","version":1,"notifications":{"capture_metadata":1}}',
            '{"type":"few-chat2agent.config","version":1,"orchestration":{"host_max_parallel":0}}',
            '{"type":"few-chat2agent.config","version":1,"agents":{"codex":{"color":"always"}}}',
            '{"type":"few-chat2agent.config","version":1,"orchestration":{"host_max_parallel":1/*x*/2}}',
        )
        for raw in invalid:
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                config.parse(raw)

    def test_explicit_native_defaults(self):
        settings = config.parse(
            '{"type":"few-chat2agent.config","version":1,"agents":{"codex":{"model":null,"model_reasoning_effort":null}}}'
        )
        self.assertIsNone(settings.codex.model)
        self.assertIsNone(settings.codex.model_reasoning_effort)
        self.assertIn("WARNING", "\n".join(config.model_lines(settings)))
        explicit_model = config.validate(
            {
                "type": "few-chat2agent.config",
                "version": 1,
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
                "version": 1,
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
            {"type": "few-chat2agent.batch-state", "version": 1},
            {"type": "few-chat2agent.config", "version": True},
            {"type": "few-chat2agent.config", "version": 2},
        ):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                config.validate(fields)

    def test_extra_args_and_frozen_command(self):
        from few_chat2agent.integrations.codex import codex_adapter as adapter

        def settings(args):
            return config.validate(
                {
                    "type": "few-chat2agent.config",
                    "version": 1,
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
