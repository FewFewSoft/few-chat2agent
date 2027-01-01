"""Synthetic section G checks. Run via tests/isolated_tests.py test_model_catalog."""

import ctypes  # Load the standard-library runtime before installing the audit guard.
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

PROJECT = Path(__file__).resolve().parents[2]
INTERNAL = PROJECT / "src/few_chat2agent"


def main():
    if (
        PROJECT != Path("/source")
        or Path.cwd() != PROJECT
        or not sys.flags.isolated
        or not sys.dont_write_bytecode
        or INTERNAL.resolve() != INTERNAL
        or any(p.is_symlink() for p in INTERNAL.glob("*.py"))
    ):
        raise SystemExit("Unsafe fixture source or interpreter")
    sys.path.insert(0, str(PROJECT / "tests"))
    from isolated_tests import require_isolation

    require_isolation()
    # This standalone test never invokes Git or any orchestrator entry point.
    with tempfile.TemporaryDirectory(prefix=".model-fixture-", dir="/tmp") as name:
        root = Path(name)
        for entry in ("home", "codex", "tmp", "conf", "projects"):
            (root / entry).mkdir(mode=0o700)
        os.environ.clear()
        os.environ.update(
            HOME=str(root / "home"),
            CODEX_HOME=str(root / "codex"),
            TMPDIR=str(root / "tmp"),
            PATH="",
        )
        os.chdir(root)
        tempfile.tempdir = str(root / "tmp")

        from few_chat2agent.shared import runtime as runtime_context

        runtime_context.install_private(
            root, run=lambda *a: None, notify=lambda *a: None, identity=lambda *a: None
        )
        stdlib = Path(os.__file__).parent

        def guard(event, args):
            if event.startswith(
                (
                    "subprocess.",
                    "socket.",
                    "os.exec",
                    "os.spawn",
                    "os.posix_spawn",
                    "os.fork",
                    "os.kill",
                    "os.system",
                    "ctypes.dlopen",
                )
            ):
                raise PermissionError("External processes and networking disabled")
            if event in ("open", "os.listdir", "os.scandir") and isinstance(
                args[0], (str, bytes)
            ):
                target = Path(os.fsdecode(args[0])).absolute().resolve()
                if target != root and root not in target.parents:
                    if (
                        INTERNAL not in target.parents
                        and stdlib not in target.parents
                        and PROJECT / ".venv/lib" not in target.parents
                    ):
                        raise PermissionError("Outside synthetic fixture")
                    if event == "open" and args[2] & (
                        os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC
                    ):
                        raise PermissionError("Outside synthetic fixture writes")

        # ctypes is a trusted dependency; further library loading is prohibited by guard.
        assert ctypes.pythonapi is not None
        sys.addaudithook(guard)

        from few_chat2agent.client import banner
        from few_chat2agent.server.persistence import control_plane
        from few_chat2agent.shared.contracts import task_result
        from few_chat2agent.worker.engines import handoff_config as config
        from few_chat2agent.worker.engines.codex import codex_adapter as adapter
        from few_chat2agent.worker.engines.codex import model_catalog as catalog
        from few_chat2agent.worker.engines.codex import settings as codex_settings
        from few_chat2agent.worker.engines.codex.codex_sessions import (
            fresh_session_parameters,
            session_parameters,
        )
        from few_chat2agent.worker.engines.results import (
            valid_execution_result,
        )

        class Test(unittest.TestCase):
            def test_catalog_transitions_and_failures(self):
                now = datetime.now(UTC)
                source = root / "codex/models_cache.json"
                directory = root / "data"

                def model(slug, visibility="list", default="low", priority=1):
                    return dict(
                        slug=slug,
                        visibility=visibility,
                        priority=priority,
                        supported_reasoning_levels=[
                            {"effort": "low"},
                            {"effort": "high"},
                        ],
                        default_reasoning_level=default,
                    )

                def write(models, age=10):
                    source.write_text(
                        json.dumps(
                            dict(
                                fetched_at=(now - timedelta(seconds=age)).isoformat(),
                                client_version="0.169.0",
                                models=models,
                            )
                        )
                    )

                write([model("a"), model("b"), model("secret", "hide")])
                state = catalog.refresh(source, directory, now, 86400)
                self.assertIsNone(state["history"][0]["diff"])
                self.assertIsNone(state["current"]["upstream_default"])
                self.assertEqual(set(state["current"]["models"]), {"a", "b"})
                write([model("a", "hide"), model("b", default="high"), model("c")], 5)
                state = catalog.refresh(source, directory, now, 86400)
                self.assertEqual(state["history"][-1]["diff"]["removed"], ["a"])
                self.assertEqual(state["history"][-1]["diff"]["added"], ["c"])
                self.assertEqual(list(state["history"][-1]["diff"]["changed"]), ["b"])
                persisted = (directory / "model-catalog.json").read_bytes()
                for invalid in (
                    [{"slug": "broken", "visibility": "list"}],
                    [],
                    [model("b", "unrecognized"), model("c")],
                    [model("b", ""), model("c")],
                ):
                    write(invalid, 1)
                    with self.assertRaises(ValueError):
                        catalog.refresh(source, directory, now, 86400)
                    self.assertEqual(
                        (directory / "model-catalog.json").read_bytes(), persisted
                    )
                write([model("b")], 86401)
                with self.assertRaises(ValueError):
                    catalog.refresh(source, directory, now, 86400)
                self.assertEqual(
                    (directory / "model-catalog.json").read_bytes(), persisted
                )
                source.write_text("{")
                with self.assertRaises(ValueError):
                    catalog.refresh(source, directory, now, 86400)
                with (
                    patch.object(sys, "stdout", io.StringIO()) as stdout,
                    patch.object(sys, "stderr", io.StringIO()) as stderr,
                ):
                    self.assertEqual(catalog.main(["refresh"]), 1)
                    self.assertIn("Codex models_cache.json", stdout.getvalue())
                    self.assertIn("Upstream default model: Unknown", stdout.getvalue())
                    self.assertIn("refresh unavailable", stderr.getvalue())
                self.assertEqual(
                    (directory / "model-catalog.json").read_bytes(), persisted
                )
                output = io.StringIO()
                catalog.display(
                    state,
                    config.validate(
                        {
                            "type": "few-chat2agent.config",
                            "version": 2,
                            "agents": {"codex": {"model": "a"}},
                        }
                    ),
                    now,
                    output,
                )
                self.assertIn("WARNING: configured model a", output.getvalue())
                self.assertNotIn("secret", output.getvalue())
                # Priority and hidden model changes alone are invisible.
                write(
                    [
                        model("a", "hide", priority=999),
                        model("b", default="high", priority=42),
                        model("c"),
                    ],
                    3,
                )
                state = catalog.refresh(source, directory, now, 86400)
                self.assertEqual(
                    state["history"][-1]["diff"], dict(added=[], removed=[], changed={})
                )
                write([model("b", "hide"), model("c", "api_only")], 2)
                state = catalog.refresh(source, directory, now, 86400)
                self.assertEqual(state["history"][-1]["diff"]["removed"], ["b", "c"])
                self.assertEqual(state["current"]["models"], {})
                # Fresh observations with no explicit default keep it unknown.
                with (
                    patch.object(sys, "stdout", io.StringIO()),
                    patch.object(sys, "stderr", io.StringIO()),
                ):
                    self.assertEqual(catalog.main(["refresh"]), 0)
                    self.assertEqual(catalog.main(["status"]), 0)
                persisted = (directory / "model-catalog.json").read_bytes()
                with (
                    patch.object(catalog, "datetime", wraps=datetime) as clock,
                    patch.object(sys, "stdout", io.StringIO()) as stdout,
                    patch.object(sys, "stderr", io.StringIO()) as stderr,
                ):
                    clock.now.return_value = now - timedelta(seconds=100)
                    self.assertEqual(catalog.main(["banner"]), 1)
                    self.assertIn("(stale)", stdout.getvalue())
                    self.assertIn("refresh unavailable", stderr.getvalue())
                self.assertEqual(
                    (directory / "model-catalog.json").read_bytes(), persisted
                )
                snapshot = directory / "model-catalog.json"
                for incompatible in (
                    *(dict(state, version=version) for version in (True, 0, 2)),
                    dict(state, type="few-chat2agent.quota-cache"),
                    {key: value for key, value in state.items() if key != "type"},
                ):
                    snapshot.write_text(json.dumps(incompatible))
                    before = snapshot.read_bytes()
                    with self.assertRaises(ValueError):
                        catalog.load_state(snapshot)
                    with self.assertRaises(ValueError):
                        catalog.refresh(source, directory, now, 86400)
                    self.assertEqual(snapshot.read_bytes(), before)
                snapshot.write_bytes(persisted)

            def test_explicit_and_unset(self):
                settings = config.validate(
                    {
                        "type": "few-chat2agent.config",
                        "version": 2,
                        "agents": {
                            "codex": {
                                "model": "custom",
                                "model_reasoning_effort": "high",
                            }
                        },
                    }
                )
                self.assertNotIn(
                    "recommendation", "\n".join(codex_settings.model_lines(settings))
                )
                self.assertNotIn(
                    "WARNING", "\n".join(codex_settings.model_lines(config.Settings()))
                )
                native = config.validate(
                    {
                        "type": "few-chat2agent.config",
                        "version": 2,
                        "agents": {
                            "codex": {"model": None, "model_reasoning_effort": None}
                        },
                    }
                )
                self.assertEqual(
                    "\n".join(codex_settings.model_lines(native)).count("WARNING"), 2
                )
                self.assertEqual(
                    config.serialize(config.validate(config.serialize(settings))),
                    config.serialize(settings),
                )
                session = "01234567-89ab-4def-8123-0123456789ab"
                with patch.object(adapter, "probe", return_value=b" --json "):
                    command, capture = adapter.codex_command(
                        "fake", root, None, {}, lambda: False, settings=settings
                    )
                    resumed, _ = adapter.codex_command(
                        "fake", root, session, {}, lambda: False, settings=settings
                    )
                    self.assertEqual(
                        adapter.quota_resume_command(command, None, session, settings),
                        resumed,
                    )
                    self.assertIn("custom", command)
                    self.assertIn('model_reasoning_effort="high"', command)
                    self.assertTrue(capture)
                    record = codex_settings.model_record(settings)
                    self.assertEqual(record["model"]["configured"], "custom")
                    self.assertEqual(
                        record["model_reasoning_effort"]["configured"], "high"
                    )
                    self.assertTrue(codex_settings.valid_model_record(record))
                model_only = config.validate(
                    {
                        "type": "few-chat2agent.config",
                        "version": 2,
                        "agents": {"codex": {"model": "custom"}},
                    }
                )
                lines = "\n".join(codex_settings.model_lines(model_only))
                self.assertNotIn("gpt-6.2-sol", lines)
                self.assertIn("medium", lines)
                effort_only = config.validate(
                    {
                        "type": "few-chat2agent.config",
                        "version": 2,
                        "agents": {"codex": {"model_reasoning_effort": "high"}},
                    }
                )
                lines = "\n".join(codex_settings.model_lines(effort_only))
                self.assertIn("gpt-6.2-sol", lines)
                self.assertNotIn("medium", lines)

            def test_bounded_banner_fallback(self):
                output = io.StringIO()
                timeout = subprocess.TimeoutExpired("fixture", 1)
                cached = subprocess.CompletedProcess(
                    ["fixture"],
                    0,
                    stdout=b'{"client":"Cached catalog","models":{}}',
                    stderr=b"",
                )
                with patch.object(
                    banner.subprocess, "run", side_effect=[timeout, cached]
                ) as run:
                    banner.show_catalog(output)
                self.assertIn("📚 Model catalog · Cached catalog", output.getvalue())
                self.assertEqual(
                    [call.args[0][5:] for call in run.call_args_list],
                    [["banner", "--data"], ["status", "--compact", "--data"]],
                )
                for call in run.call_args_list:
                    self.assertEqual(
                        call.args[0][:5],
                        [sys.executable, "-I", "-B", "-m", catalog.__name__],
                    )
                    self.assertEqual(call.kwargs["timeout"], 1)
                with patch.object(banner.subprocess, "run", side_effect=timeout):
                    banner.show_catalog(output)
                self.assertIn("Unavailable", output.getvalue())

            def test_frozen_settings_and_receipts(self):
                settings = config.validate(
                    {
                        "type": "few-chat2agent.config",
                        "version": 2,
                        "agents": {
                            "codex": {
                                "model": "fixture",
                                "model_reasoning_effort": "high",
                            }
                        },
                    }
                )
                directory = root / "tmp"
                store = control_plane.Store(directory / "control.sqlite3")
                project = root / "projects/demo"
                project.mkdir()
                with store.transaction() as db:
                    store.insert_batch(
                        db,
                        "fixture",
                        dict(
                            type="few-chat2agent.batch-manifest",
                            version=2,
                            tasks=[
                                dict(id="demo", project=str(project), prompt="work")
                            ],
                        ),
                        config.serialize_execution(settings),
                    )
                (root / "conf/few-chat2agent.jsonc").write_text(
                    json.dumps(
                        {
                            "type": "few-chat2agent.config",
                            "version": 2,
                            "agents": {"codex": {"model": "changed"}},
                        }
                    )
                )
                with store.snapshot() as db:
                    saved = json.loads(
                        db.execute("SELECT settings FROM submissions").fetchone()[0]
                    )
                self.assertEqual(
                    config.serialize_execution(config.validate(saved)),
                    config.serialize_execution(settings),
                )
                self.assertEqual(
                    dict(codex_settings.native(config.load()).options())["model"],
                    "changed",
                )
                session = "01234567-89ab-4def-8123-0123456789ab"
                session_dir = root / "codex/sessions/2026/12/22"
                session_dir.mkdir(parents=True)
                (session_dir / f"rollout-fixture-{session}.jsonl").write_text(
                    json.dumps({"type": "session_meta", "payload": {"id": session}})
                    + "\n"
                    + json.dumps(
                        {
                            "type": "turn_context",
                            "payload": {"model": "observed", "effort": "medium"},
                        }
                    )
                    + "\n"
                )
                history = root / "codex/sessions/2025/01/01"
                history.mkdir(parents=True)
                for index in range(1041):
                    (history / f"unrelated-{index}.jsonl").touch()
                with self.assertRaises(ValueError):
                    session_parameters(session, project)
                started = datetime(2026, 12, 23, 0, 1, tzinfo=UTC).timestamp()
                record = codex_settings.model_record(
                    settings, fresh_session_parameters(session, started, project)
                )
                self.assertEqual(record["model"]["configured"], "fixture")
                self.assertEqual(record["model"]["observed"], "observed")
                self.assertEqual(record["model_reasoning_effort"]["observed"], "medium")
                result = task_result.RunResult(
                    "codex", 0, process_exit=0, model_settings=record
                )
                self.assertTrue(valid_execution_result(result, "codex"))
                invalid = task_result.RunResult(
                    "codex", 0, process_exit=0, model_settings={}
                )
                self.assertFalse(valid_execution_result(invalid, "codex"))

        result = unittest.TextTestRunner(verbosity=2).run(
            unittest.defaultTestLoader.loadTestsFromTestCase(Test)
        )
        return (
            0
            if result.wasSuccessful() and result.testsRun and not result.skipped
            else 1
        )


if __name__ == "__main__":
    sys.exit(main())
