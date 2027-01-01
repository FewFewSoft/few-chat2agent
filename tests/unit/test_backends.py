"""Backend selection and evidence checks using only synthetic inputs."""

import io
import json
import unittest
from dataclasses import asdict, replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

from few_chat2agent import dispatch as cli
from few_chat2agent.client import banner, monitor
from few_chat2agent.client.cli import run, task_registry_cli
from few_chat2agent.server.orchestration import intake, notices, scheduler
from few_chat2agent.server.orchestration.quota_view import quota_view
from few_chat2agent.shared.config import backends
from few_chat2agent.shared.config.common import batch_backend
from few_chat2agent.shared.contracts import manifest
from few_chat2agent.shared.contracts.quota import (
    Availability,
    Observation,
    RecoveryReset,
    Window,
    cache_stem,
    conclude,
)
from few_chat2agent.shared.contracts.task_result import RunResult, valid_result
from few_chat2agent.shared.notifications.catalog import Catalog, Selection
from few_chat2agent.worker import execution as run_task
from few_chat2agent.worker.engines import backends as integrations
from few_chat2agent.worker.engines import handoff_config as config
from few_chat2agent.worker.engines import recovery_policy
from few_chat2agent.worker.engines.backends import Capability, get_backend
from few_chat2agent.worker.engines.codex import backend, codex_adapter, codex_sessions
from few_chat2agent.worker.engines.codex import settings as codex_settings
from few_chat2agent.worker.engines.results import (
    confirmed_identity,
    valid_execution_result,
)

SESSION = "12345678-1234-1234-1234-123456789abc"
PROJECT = Path("/fixture/project")


class FixtureBackend:
    identifier = "fixture"
    capabilities = []

    def __init__(self):
        self.commands = []
        self.prepare_environment = Mock(return_value=None)

    def require_scope_settings(self, settings, scoped):
        if settings.backend != self.identifier or scoped:
            raise ValueError("Invalid fixture settings")

    def executable(self):
        return "/fixture/bin/fixture"

    def command(self, executable, project, resume, env, cancelled, *, scoped, settings):
        self.require_scope_settings(settings, scoped)
        return [executable, "simulate"], False

    def execute(self, command, project, env, task_file, metadata, *args):
        if command != [self.executable(), "simulate"] or metadata is not None:
            raise ValueError("Invalid fixture command")
        self.commands.append(command)
        return RunResult(self.identifier, 7, process_exit=7)


class BackendTests(unittest.TestCase):
    def bind_fixture(self, fixture):
        self.enterContext(patch.object(backends, "AVAILABLE", {"codex", "fixture"}))
        self.enterContext(patch.dict(integrations._BACKENDS, fixture=fixture))
        return replace(config.Settings(), backend="fixture")

    def test_null_contract_and_native_evidence_rejection(self):
        engine = get_backend("null")
        self.assertEqual(engine.capabilities, [])
        self.assertEqual(banner.engine_banner(engine), "Model catalog: Not implemented")
        self.assertEqual(
            integrations.catalog("null", PROJECT),
            dict(backend="null", available=False, snapshot=None),
        )
        settings = replace(config.Settings(), backend="null")
        recovery = recovery_policy.recovery_snapshot(
            settings, settings.orchestration.host_max_parallel
        )
        self.assertIs(recovery["capture_metadata"], False)
        self.assertFalse(
            recovery_policy.valid_recovery(
                settings, dict(recovery, capture_metadata=True), {"a": "null"}
            )
        )
        self.assertTrue(confirmed_identity("null", None, None))
        self.assertFalse(confirmed_identity("null", SESSION, SESSION))
        self.assertFalse(confirmed_identity("codex", None, None))
        result = RunResult("null", 0, process_exit=0)
        self.assertTrue(valid_execution_result(result, "null"))
        self.assertFalse(
            valid_execution_result(replace(result, capture_failed=True), "null")
        )
        self.assertFalse(
            valid_execution_result(replace(result, model_settings={}), "null")
        )
        with self.assertRaises(ValueError):
            engine.execute(
                ["arbitrary"], PROJECT, {}, PROJECT / "task", None, lambda: 0, None
            )
        with self.assertRaises(ValueError):
            engine.command(
                "invalid",
                PROJECT,
                SESSION,
                {},
                lambda: 0,
                scoped=False,
                settings=settings,
            )

    def test_simulated_execution_and_missing_capabilities(self):
        fixture = FixtureBackend()
        settings = self.bind_fixture(fixture)
        with self.assertRaisesRegex(ValueError, "session support"):
            self.admit(settings, {})
        self.assertEqual(fixture.commands, [])
        command = [fixture.executable(), "simulate"]
        result = run_task.checked_execution(
            fixture, command, PROJECT, {}, PROJECT / "task", None
        )
        self.assertEqual(result, RunResult("fixture", 7, process_exit=7))
        self.assertEqual(fixture.commands, [command])

    def test_notification_cli_sends_runner_identity_to_service(self):
        with (
            patch.object(config, "load", return_value=config.Settings()),
            patch.object(task_registry_cli, "Client") as client,
        ):
            action = client.return_value.action
            action.return_value.model_dump.return_value = dict(
                message="fixture", id="0" * 32
            )
            args = ["start", str(PROJECT), "task", "123", SESSION]
            self.assertEqual(task_registry_cli.main(args), 0)
            self.assertEqual(action.call_args.args[1].pid, 123)
            self.assertEqual(action.call_args.args[1].session, SESSION)
            self.assertEqual(task_registry_cli.main(["end", "0" * 32, "0"]), 0)
            self.assertFalse(action.call_args.args[1].manual)

    def test_capabilities_are_copied_and_identity_checked(self):
        info = integrations.capabilities("codex")
        info.clear()
        self.assertEqual(integrations.capabilities("codex"), list(Capability))
        with (
            patch.object(backend, "identifier", "other"),
            self.assertRaises(ValueError),
        ):
            get_backend("codex")
        with self.assertRaisesRegex(ValueError, "identity"):
            backend.execution_metadata.verify_command(
                [], None, False, replace(config.Settings(), backend="other")
            )

    def test_invalid_capabilities_fail_closed(self):
        fixture = FixtureBackend()
        self.bind_fixture(fixture)
        for change in (None, {}, ["quota"], [1], [Capability.QUOTA] * 2):
            with self.subTest(change=change):
                fixture.capabilities = change
                with self.assertRaisesRegex(ValueError, "capabilities"):
                    get_backend("fixture")
        for capability in Capability:
            with self.subTest(capability=capability):
                fixture.capabilities = [capability]
                with self.assertRaisesRegex(ValueError, "operation"):
                    get_backend("fixture")
        fixture.capabilities = [Capability.QUOTA]
        fixture.quota = SimpleNamespace(fetch=lambda: None, recovery=None)
        with self.assertRaisesRegex(ValueError, "fetch"):
            get_backend("fixture")
        fixture.quota.fetch = lambda *args, **kwargs: None
        with self.assertRaisesRegex(ValueError, "recovery"):
            get_backend("fixture")

    def test_connection_and_execution_use_their_own_engine_data(self):
        fixture = FixtureBackend()
        settings = self.bind_fixture(fixture)
        fixture.capabilities = [Capability.MODEL_CATALOG]
        fixture.model_catalog = SimpleNamespace(
            **{name: Mock() for name in integrations._HELPERS[Capability.MODEL_CATALOG]}
        )
        fixture.model_catalog.catalog_view.return_value = Catalog(model="small")
        fixture.model_catalog.banner.return_value = Catalog(
            client="Fixture 1",
            models={"small": {"efforts": [], "default_effort": None}},
            model="small",
            stale=True,
        )
        output = io.StringIO()
        with (
            patch.object(config, "load", return_value=settings),
            patch.object(banner, "Client") as client,
        ):
            client.return_value.banner_catalog.return_value = None
            banner.show_catalog(output)
            self.assertIn("Fixture 1 (stale)", output.getvalue())
            self.assertIn("🤖 Model: small", output.getvalue())
            record = codex_settings.model_record(config.Settings())
            self.assertEqual(
                banner.engine_banner(get_backend("codex"), record=record),
                "model: gpt-6.2-sol (medium)",
            )
        fixture.model_catalog.model_summary.assert_not_called()
        fixture.model_catalog.model_summary.return_value = Selection("small")
        self.assertEqual(banner.engine_banner(fixture, record={}), "model: small")
        fixture.model_catalog.banner.assert_called_once()

    def test_dynamic_quota_and_configured_banner(self):
        fixture = FixtureBackend()
        settings = self.bind_fixture(fixture)
        with patch.object(config, "load", return_value=settings):
            output = io.StringIO()
            banner.show_catalog(output)
            self.assertIn("Not implemented", output.getvalue())
            self.assertEqual(quota_view(100, PROJECT).status, Availability.ABSENT)
            self.assertEqual(quota_view(100, PROJECT).rows, ("Not implemented",))
            self.assertEqual(notices.refresh_usage(PROJECT, fixture, PROJECT), ())
            fixture.capabilities = [Capability.QUOTA]
            fixture.quota = SimpleNamespace(
                fetch=Mock(return_value=Observation(Availability.UNAVAILABLE)),
                recovery=Mock(),
            )
            self.assertEqual(quota_view(100, PROJECT), monitor.QuotaView())
            fixture.quota.fetch.assert_called_once_with(
                PROJECT / "quota-fixture.json", 100
            )
            fixture.quota.fetch.return_value = Observation(
                Availability.AVAILABLE,
                (
                    Window("burst", "Burst", 25, title_icon="B"),
                    Window("daily", "Daily", reset=160),
                    Window("other", "Other"),
                    Window("long", "Long", 0, title_icon="L"),
                ),
                90,
            )
            view = quota_view(100, PROJECT)
            self.assertEqual(view.engine, "FIXTURE")
            self.assertEqual(view.title, ("B75%", "L100%"))
            self.assertEqual(
                view.rows[1:],
                (
                    "Burst: 75% remaining",
                    "Daily: resets in 1m",
                    "Other: Unavailable",
                    "Long: 100% remaining",
                ),
            )
            fixture.quota.fetch.return_value = replace(
                fixture.quota.fetch.return_value, stale_at=120
            )
            stale = quota_view(120, PROJECT)
            self.assertEqual(stale.status, Availability.STALE)
            self.assertEqual(stale.rows[0], "⏳ Usage snapshot: 30s ago")
            expired = quota_view(160, PROJECT)
            self.assertEqual(expired.status, Availability.STALE)
            self.assertEqual(expired.rows[0], "⏳ Usage snapshot: 1m ago")
            self.assertEqual(expired.title, view.title)
            self.assertIn("reset elapsed", expired.rows[2])
            fixture.quota.recovery.assert_not_called()

    def test_quota_conclusion_rejects_ambiguous_or_invalid_data(self):
        window = Window("daily", "Daily", 30, 200)
        for observation in (
            None,
            Observation(Availability.ABSENT),
            Observation(Availability.AVAILABLE),
            Observation(Availability.AVAILABLE, (window, window)),
            Observation(Availability.AVAILABLE, (window,), 101),
            Observation(Availability.AVAILABLE, (replace(window, used=True),)),
            Observation(Availability.AVAILABLE, (replace(window, label="Daily\n"),)),
            Observation(Availability.AVAILABLE, (replace(window, title_icon="B\x07"),)),
            Observation(Availability.AVAILABLE, (replace(window, reset=float("nan")),)),
        ):
            with self.subTest(observation=observation):
                self.assertEqual(
                    conclude(observation, 100), Observation(Availability.UNAVAILABLE)
                )

    def test_completion_rechecks_partial_windows_after_collection(self):
        fixture = FixtureBackend()
        fixture.capabilities = [Capability.QUOTA]
        fixture.quota = SimpleNamespace(
            fetch=Mock(
                return_value=Observation(
                    Availability.AVAILABLE,
                    (Window("z", "Daily", reset=101), Window("a", "Burst", 25)),
                    90,
                )
            ),
            recovery=Mock(),
        )
        self.bind_fixture(fixture)
        with patch.object(notices.time, "time", side_effect=[100, 101]):
            reminder = notices.refresh_usage(PROJECT, fixture, PROJECT)
        fixture.quota.fetch.assert_called_once_with(
            PROJECT / "quota-fixture.json", 100, collect=True, cwd=PROJECT
        )
        self.assertEqual(len(reminder), 1)
        self.assertIn("expired", reminder[0])
        self.assertNotIn("%", reminder[0])
        fixture.quota.recovery.assert_not_called()

    def test_missing_core_and_incomplete_helpers_fail_before_preparation(self):
        fixture = FixtureBackend()
        self.bind_fixture(fixture)
        for name in integrations._CORE:
            with self.subTest(operation=name), patch.object(fixture, name, None):
                with self.assertRaisesRegex(ValueError, name):
                    get_backend("fixture")
        for capability, operations in integrations._HELPERS.items():
            fixture.capabilities = [capability]
            helper = getattr(backend, capability.value)
            setattr(fixture, capability.value, helper)
            for name in operations:
                with self.subTest(operation=name), patch.object(helper, name, None):
                    with self.assertRaisesRegex(ValueError, name):
                        get_backend("fixture")
        fixture.prepare_environment.assert_not_called()

    def test_native_recovery_maps_only_verified_reset_fields(self):
        from few_chat2agent.worker.engines.codex.quota_evidence import QuotaReset

        reset = QuotaReset(((300, 123), (10080, 123)))
        with patch.object(
            backend.quota_evidence, "recovery", return_value=(SESSION, reset)
        ) as evidence:
            args = (PROJECT / "capture", SESSION, PROJECT, {}, 10, 20)
            diagnose = Mock()
            self.assertEqual(
                backend.quota.recovery(*args, diagnose=diagnose),
                (SESSION, RecoveryReset(123, "5-hour and 7-day")),
            )
            evidence.assert_called_once_with(*args, diagnose=diagnose)
            evidence.return_value = None
            self.assertIsNone(backend.quota.recovery(*args, diagnose=diagnose))

    def admit(self, settings, task):
        store = MagicMock()
        db = store.transaction.return_value.__enter__.return_value
        db.execute.return_value.fetchone.return_value = None
        raw = dict(
            type="few-chat2agent.batch-manifest",
            version=2,
            tasks=[dict(id="a", project=str(PROJECT), prompt="work", **task)],
        )
        return intake.submit(store, "a" * 32, raw, None, lambda: settings)

    def test_unimplemented_scope_checks_stop_admission(self):
        fixture = Mock(
            identifier="fixture",
            capabilities=[Capability.SESSION, Capability.EXECUTION_METADATA],
        )
        settings = self.bind_fixture(fixture)
        fixture.execution_metadata.capture_enabled.return_value = True
        fixture.require_scope_settings.return_value = NotImplemented
        with self.assertRaisesRegex(ValueError, "scope verification"):
            self.admit(settings, {"write_scopes": ["/src"]})
        fixture.prepare_environment.assert_not_called()
        fixture.execute.assert_not_called()

    def test_unimplemented_execution_is_rejected(self):
        fixture = FixtureBackend()
        self.bind_fixture(fixture)
        fixture.execute = Mock(return_value=NotImplemented)
        with self.assertRaisesRegex(ValueError, "Invalid execution result"):
            run_task.checked_execution(get_backend("fixture"))
        fixture.execute = Mock(side_effect=NotImplementedError)
        with self.assertRaises(NotImplementedError):
            run_task.checked_execution(get_backend("fixture"))

    def test_reject_unsupported_model_evidence(self):
        fixture = FixtureBackend()
        self.bind_fixture(fixture)
        result = RunResult(
            "fixture",
            0,
            process_exit=0,
            model_settings=codex_settings.model_record(config.Settings()),
        )
        with patch.object(fixture, "execute", return_value=result):
            with self.assertRaisesRegex(ValueError, "Invalid execution result"):
                run_task.checked_execution(fixture)

    def test_model_validation_uses_receipt_backend(self):
        fixture = Mock(identifier="fixture", capabilities=[Capability.MODEL_CATALOG])
        self.bind_fixture(fixture)
        result = RunResult(
            "fixture", 0, process_exit=0, model_settings={"custom": "evidence"}
        )
        self.assertTrue(valid_result(result, "fixture"))
        fixture.model_catalog.valid_model_record.assert_not_called()
        self.assertFalse(valid_result(replace(result, model_settings=[]), "fixture"))
        payload = {"result": asdict(result)}
        fixture.model_catalog.valid_model_record.return_value = True
        self.assertEqual(scheduler.checked_result(payload, "fixture"), result)
        for value in (False, NotImplemented):
            fixture.model_catalog.valid_model_record.return_value = value
            with self.assertRaisesRegex(ValueError, "Invalid technical receipt"):
                scheduler.checked_result(payload, "fixture")
        with self.assertRaisesRegex(ValueError, "Invalid technical receipt"):
            scheduler.checked_result(
                {"result": asdict(replace(result, kind="codex"))}, "codex"
            )
        fixture.capabilities = []
        with self.assertRaisesRegex(ValueError, "Invalid technical receipt"):
            scheduler.checked_result(payload, "fixture")

    def test_recovery_checks_frozen_model_provenance(self):
        settings = config.validate(
            {
                "type": config.DEFAULTS["type"],
                "version": 2,
                "agents": {"codex": {"model": "gpt-6.2-sol"}},
            }
        )
        recovery = recovery_policy.recovery_snapshot(settings, 8)
        self.assertTrue(
            recovery_policy.valid_recovery(settings, recovery, {"task": "codex"})
        )
        restored = replace(
            config.validate(config.serialize(settings)),
            explicit=tuple(recovery["model_explicit"]),
        )
        record = codex_settings.model_record(settings)
        self.assertTrue(backend.model_catalog.compatible_models(record, restored))
        default = codex_settings.model_record(config.Settings())
        self.assertTrue(codex_settings.valid_model_record(default))
        self.assertFalse(backend.model_catalog.compatible_models(default, restored))
        drift = codex_settings.model_record(settings, {"model": "other"})
        self.assertFalse(backend.model_catalog.compatible_models(drift, restored))

    def test_cache_ownership_is_independent_of_default_selection(self):
        self.bind_fixture(FixtureBackend())
        with patch.object(backends, "DEFAULT", "fixture"):
            self.assertEqual(cache_stem("codex"), "quota")
            self.assertEqual(cache_stem("fixture"), "quota-fixture")
        with patch.object(backends, "AVAILABLE", {"../escape", "a/b", "Fixture"}):
            for name in backends.AVAILABLE:
                with self.assertRaises(ValueError):
                    cache_stem(name)

    def test_disabled_capture_rejects_metadata_before_launch(self):
        fixture = Mock(
            identifier="fixture",
            capabilities=[Capability.EXECUTION_METADATA, Capability.SESSION],
        )
        settings = self.bind_fixture(fixture)
        fixture.execution_metadata.capture_enabled.return_value = False
        with self.assertRaisesRegex(ValueError, "Batch capture required"):
            self.admit(settings, {})
        fixture.execute.assert_not_called()

    def test_recovery_policy_follows_effective_backend(self):
        fixture = Mock(
            identifier="fixture", capabilities=[Capability.EXECUTION_METADATA]
        )
        self.bind_fixture(fixture)
        settings = config.Settings()
        selected = {"task": "fixture"}
        fixture.execution_metadata.capture_enabled.return_value = False
        recovery = recovery_policy.recovery_snapshot(settings, 8, selected)
        self.assertIs(recovery["capture_metadata"], False)
        self.assertTrue(recovery_policy.valid_recovery(settings, recovery, selected))
        self.assertFalse(
            recovery_policy.valid_recovery(settings, recovery, {"task": "codex"})
        )
        for field in ("version", "host_cap", "capture_metadata"):
            self.assertFalse(
                recovery_policy.valid_recovery(
                    settings, {**recovery, field: 1.0}, selected
                )
            )
        fixture.execution_metadata.capture_enabled.return_value = NotImplemented
        with self.assertRaisesRegex(ValueError, "capture policy"):
            recovery_policy.recovery_snapshot(settings, 8, selected)

    def test_selection_and_mixed_overrides(self):
        settings = config.Settings()
        self.assertEqual(settings.backend, "codex")
        self.assertEqual(backends.resolve_backend(settings.backend), "codex")
        with patch.object(backends, "AVAILABLE", {"codex", "fixture"}):
            self.assertEqual(backends.resolve_backend("fixture", "codex"), "codex")
            tasks = [
                dict(id="first", project=str(PROJECT), prompt="one"),
                dict(id="second", project=str(PROJECT), prompt="two", backend="codex"),
            ]
            raw = dict(
                type="few-chat2agent.batch-manifest",
                version=2,
                tasks=tasks,
                backend="fixture",
            )
            normalized = manifest.normalize_manifest(raw, PROJECT, snapshot=True)
            self.assertEqual(
                manifest.resolved_backends(settings, normalized),
                {"first": "fixture", "second": "codex"},
            )
            with self.assertRaises(ValueError):
                backends.resolve_backend("codex", "invalid", "fixture")
        with self.assertRaises(ValueError):
            get_backend("fixture")

    def test_invalid_selection_rejected_before_launch(self):
        for value in (None, True, [], "", "Codex", "fixture"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                config.validate(
                    dict(type="few-chat2agent.config", version=2, backend=value)
                )
            with self.assertRaises(ValueError):
                manifest.normalize_manifest(
                    dict(
                        type="few-chat2agent.batch-manifest",
                        version=2,
                        backend=value,
                        tasks=[],
                    ),
                    PROJECT,
                )
        with (
            patch.object(cli.runtime_context, "bind", return_value=None),
            patch.object(cli.bundle, "public_command"),
            patch.object(run, "Client") as client,
            patch.object(run, "task_input") as task_input,
            patch("sys.stderr", new_callable=io.StringIO) as errors,
        ):
            args = ["run", str(PROJECT), "--backend", "unknown", "--task", "work"]
            self.assertEqual(cli.main(args), 2)
            self.assertIn("Unknown or invalid execution backend", errors.getvalue())
            task_input.assert_not_called()
            client.assert_not_called()

    def test_override_preflight_uses_effective_settings(self):
        fixture = FixtureBackend()
        fixture.capabilities = [Capability.SESSION, Capability.EXECUTION_METADATA]
        fixture.session = backend.session
        fixture.execution_metadata = Mock()
        fixture.execution_metadata.capture_enabled.return_value = True
        fixture.execute = Mock()
        self.bind_fixture(fixture)
        settings = config.Settings()
        declared = {
            "backend": "fixture",
            "tasks": [{"id": "a"}, {"id": "b", "backend": "fixture"}],
        }
        selected = manifest.resolved_backends(settings, declared)
        self.assertEqual(batch_backend(settings, selected.values()), "fixture")
        declared["tasks"][1]["backend"] = "codex"
        with self.assertRaisesRegex(ValueError, "Mixed backends"):
            batch_backend(
                settings, manifest.resolved_backends(settings, declared).values()
            )
        fixture.prepare_environment.assert_not_called()
        with (
            patch.dict(integrations._BACKENDS, fixture=backend),
            self.assertRaises(ValueError),
        ):
            get_backend("fixture")

    def test_public_run_sends_selected_backend_without_local_launch(self):
        fixture = FixtureBackend()
        self.bind_fixture(fixture)
        with (
            patch.object(cli.runtime_context, "bind", return_value=None),
            patch.object(cli.bundle, "public_command"),
            patch.object(
                run,
                "task_input",
                return_value=((PROJECT, None, b"work", "work", False), {}, ["/"]),
            ),
            patch.object(run, "Client") as client,
            patch.object(run, "wait", return_value=7),
        ):
            args = ["run", str(PROJECT), "--backend", "fixture", "--task", "work"]
            self.assertEqual(cli.main(args), 7)
            request = client.return_value.submit.call_args.args[0]
            self.assertTrue(request.direct)
            self.assertEqual(request.manifest["tasks"][0]["backend"], "fixture")
            fixture.prepare_environment.assert_not_called()

    def test_catalog_exposes_current_snapshot_without_watcher_history(self):
        current = {"models": {}, "source": "Codex models_cache.json"}
        state = dict(current=current, previous={}, history=[{}])
        with patch.object(backend.catalog_store, "load_state", return_value=state):
            self.assertEqual(
                integrations.catalog("codex", PROJECT),
                {"backend": "codex", "available": True, "snapshot": current},
            )

    def test_catalog_and_execution_command(self):
        self.assertEqual(
            json.loads(json.dumps(backend.capabilities)),
            [item.value for item in Capability],
        )
        with patch.object(
            backend.catalog_store, "load_state", return_value={"current": None}
        ):
            self.assertFalse(backend.model_catalog.catalog(PROJECT)["available"])
        settings = config.Settings()
        command = codex_adapter.expected_command(
            "/fixture/codex", SESSION, True, settings
        )
        with patch.object(backend, "executable", return_value=command[0]):
            backend.execution_metadata.verify_command(command, SESSION, True, settings)
            for changed in (
                command[:-1],
                [*command, "--extra"],
                ["other", *command[1:]],
            ):
                with self.assertRaises(ValueError):
                    backend.execution_metadata.verify_command(
                        changed, SESSION, True, settings
                    )
            with self.assertRaises(ValueError):
                backend.execution_metadata.verify_command(command, None, True, settings)

    def test_native_resume_requires_unique_matching_header(self):
        header = (
            json.dumps(dict(type="session_meta", payload=dict(id=SESSION))).encode()
            + b"\n"
        )
        with (
            patch.object(codex_sessions.os, "environ", {"CODEX_HOME": "/fixture/home"}),
            patch.object(
                codex_sessions, "session_candidates", return_value=["rollout"]
            ) as candidates,
            patch("builtins.open", return_value=io.BytesIO(header)),
        ):
            backend.session.verify_resume(SESSION.upper(), PROJECT)
            for paths in ([], ["one", "two"]):
                candidates.return_value = paths
                with self.assertRaises(ValueError):
                    backend.session.verify_resume(SESSION, PROJECT)
            candidates.return_value = ["rollout"]
            with patch(
                "builtins.open",
                return_value=io.BytesIO(header.replace(SESSION.encode(), b"other")),
            ):
                with self.assertRaises(ValueError):
                    backend.session.verify_resume(SESSION, PROJECT)
