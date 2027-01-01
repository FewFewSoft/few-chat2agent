"""Run with python3 -I -B tests/isolated_tests.py private_runtime."""

import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

PROJECT = Path(__file__).resolve().parents[2]
INTERNAL = PROJECT / "src/few_chat2agent"


def preflight():
    if not (sys.flags.isolated and sys.dont_write_bytecode):
        raise SystemExit("Use the isolated test launcher")
    if (
        PROJECT != Path("/source")
        or Path.cwd() != PROJECT
        or Path(__file__).resolve() != PROJECT / "tests/integration/private_runtime.py"
        or INTERNAL.resolve(strict=True) != INTERNAL
        or any(p.is_symlink() for p in INTERNAL.glob("*.py"))
    ):
        raise SystemExit("Unexpected source location")
    # Codexync copies contain no Git metadata. Reject linked or redirected metadata.
    for directory in (PROJECT, *PROJECT.parents):
        if os.path.lexists(directory / ".git"):
            raise SystemExit("Expected an isolated source copy without Git metadata")
    sys.path.insert(0, str(PROJECT / "tests"))
    from isolated_tests import require_isolation

    require_isolation()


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
            "pty.spawn",
            "signal.pthread_kill",
        )
    ):
        raise PermissionError("Process, signal and network access disabled")
    if event in ("open", "os.listdir", "os.scandir") and isinstance(
        args[0], (str, bytes)
    ):
        path = Path(os.path.abspath(os.fsdecode(args[0])))
        if path.parts[1:2] == ("dev",) or (
            path.parts[1:2] == ("proc",) and path.parts[2:4] != ("self", "fd")
        ):
            raise PermissionError("Terminal and process access disabled")
        target = path.resolve()
        if target != runtime.root and runtime.root not in target.parents:
            if (
                INTERNAL not in target.parents
                and Path(os.__file__).parent not in target.parents
                and PROJECT / ".venv/lib" not in target.parents
            ):
                raise PermissionError(
                    "Read outside fixture and trusted source directories"
                )
        if event == "open" and args[2] & (
            os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC
        ):
            if runtime.root not in target.parents:
                raise PermissionError("Write outside fixture")


class PrivateTests(unittest.TestCase):
    session = "01234567-89ab-4def-8123-0123456789ab"
    other = "fedcba98-7654-4321-8765-43210fedcba9"

    def test_confirmation_requires_consistent_complete_stream(self):
        from few_chat2agent.worker.engines.codex import codex_notice

        path = runtime.root / "tmp/capture"
        thread = json.dumps(dict(type="thread.started", thread_id=self.session)) + "\n"
        other = thread.replace(self.session, self.other)
        for data in (
            "",
            other,
            thread + other,
            thread.rstrip(),
            thread + "{\n",
            thread
            + json.dumps(dict(type="turn.completed", session_id=self.other))
            + "\n",
            thread,
        ):
            output = io.StringIO()
            with (
                patch.object(sys, "stdin", io.TextIOWrapper(io.BytesIO(data.encode()))),
                patch.object(sys, "stdout", output),
            ):
                codex_notice.capture(path, expected=self.session.upper())
            self.assertEqual(
                "FEW_CHAT2AGENT_SESSION_ID=" in output.getvalue(), data == thread
            )
            self.assertEqual(
                codex_backend.session.confirmed_session(path, self.session),
                data == thread,
            )

    def test_native_messages_never_supply_functional_declarations(self):
        from few_chat2agent.worker.engines.codex import codex_notice

        path = runtime.root / "tmp/functional-capture"
        self.addCleanup(path.unlink)
        report = dict(
            type="few-chat2agent.functional-result",
            version=2,
            outcome="SUCCEEDED",
            summary="Fixture checks passed",
        )
        thread = dict(type="thread.started", thread_id=self.session)
        start = dict(type="turn.started")
        final = dict(
            type="item.completed",
            item=dict(type="agent_message", text=json.dumps(report)),
        )
        end = dict(type="turn.completed")
        invalid = dict(
            type="item.completed",
            item=dict(
                type="agent_message", text=json.dumps(dict(report, outcome="DONE"))
            ),
        )
        duplicate = dict(
            type="item.completed",
            item=dict(
                type="agent_message",
                text='{"version":1,"version":1,"outcome":"SUCCEEDED","summary":"fixture"}',
            ),
        )
        incompatible = [
            dict(report, type="few-chat2agent.task-receipt"),
            dict(report, version=True),
            dict(report, version=1),
            {key: value for key, value in report.items() if key != "type"},
        ]
        for stream in (
            *(
                [
                    thread,
                    start,
                    dict(
                        type="item.completed",
                        item=dict(type="agent_message", text=json.dumps(bad)),
                    ),
                    end,
                ]
                for bad in incompatible
            ),
            [thread, start, final, end],
            [thread, start, end],
            [thread, start, invalid, end],
            [thread, start, duplicate, end],
            [thread, start, final],
            [thread, start, final, end, dict(type="error", message="failure")],
            [
                thread,
                start,
                final,
                end,
                dict(type="thread.started", thread_id=self.other),
            ],
            [thread, start, final, end, final],
        ):
            data = "".join(json.dumps(event) + "\n" for event in stream)
            with (
                patch.object(sys, "stdin", io.TextIOWrapper(io.BytesIO(data.encode()))),
                patch.object(sys, "stdout", io.StringIO()),
            ):
                codex_notice.capture(path)
            captured = [json.loads(line) for line in path.read_text().splitlines()]
            self.assertTrue(captured)
            self.assertFalse(any("functional" in row for row in captured))

    def test_dependency_validation(self):
        from few_chat2agent.shared.contracts.manifest import normalize_manifest

        project = str(runtime.root / "projects")
        task = dict(id="first", project=project, prompt="fixture")
        for tasks in (
            [dict(task, depends_on=["absent"])],
            [dict(task, depends_on=["first"])],
            [
                dict(task, depends_on=["second"]),
                dict(task, id="second", depends_on=["first"]),
            ],
        ):
            with self.assertRaises(ValueError):
                normalize_manifest(
                    dict(type="few-chat2agent.batch-manifest", version=2, tasks=tasks),
                    runtime.root,
                    snapshot=True,
                )

    def test_configuration_defaults_partial_and_strict_validation(self):
        path = runtime.root / "conf/few-chat2agent.jsonc"
        self.addCleanup(path.unlink, missing_ok=True)
        self.assertEqual(
            handoff_config.serialize(handoff_config.load()), sample_defaults
        )
        self.assertEqual(
            handoff_config.serialize(handoff_config.Settings()), sample_defaults
        )
        path.write_text(
            '{"type":"few-chat2agent.config","version":2,"notifications":{"broadcast":{"show_full_prompt":false}}}'
        )
        settings = handoff_config.load()
        self.assertFalse(settings.notifications.broadcast.show_full_prompt)
        self.assertTrue(settings.orchestration.live_inspect)
        self.assertTrue(settings.notifications.broadcast.show_quota)
        from few_chat2agent.worker.engines.codex import settings as codex_settings

        self.assertEqual(
            dict(codex_settings.native(settings).options())["model"], "gpt-6.2-sol"
        )
        self.assertEqual(
            codex_settings.model_record(settings)["model"]["source"],
            "application default",
        )
        for raw in (
            '{"version":1}',
            '{"type":"few-chat2agent.config","version":2,"agents":{"codex":{"model":null}}}',
            '{"type":"few-chat2agent.config","version":2,"agents":{"codex":{"model_reasoning_effort":null,"color":null}}}',
            '{"type":"few-chat2agent.config","version":2,"notifications":{"broadcast":{"show_quota":1}}}',
            '{"type":"few-chat2agent.config","version":2,"orchestration":{"host_max_parallel":0}}',
            '{"type":"few-chat2agent.config","version":2,"orchestration":{"host_max_parallel":1000000000}}',
            '{"type":"few-chat2agent.config","version":2,"orchestration":{"probe_timeout_seconds":31}}',
            '{"type":"few-chat2agent.config","version":2,"cancellation":{"sigint_timeout_seconds":-1}}',
            '{"type":"few-chat2agent.config","version":2,"cancellation":{"sigterm_timeout_seconds":NaN}}',
            '{"type":"few-chat2agent.config","version":2,"agents":{"codex":{"model_catalog":{"cache_hours":0}}}}',
            '{"type":"few-chat2agent.config","version":2,"desktop_commander":{"readiness_probe":"relative"}}',
            '{"type":"few-chat2agent.config","version":2,"notifications":{"broadcast":{"show_quota":true,"show_quota":false}}}',
            '{"type":"few-chat2agent.config","version":2,"notifications":null}',
        ):
            with self.subTest(raw=raw):
                path.write_text(raw)
                with self.assertRaises(ValueError):
                    handoff_config.load()
        path.write_text(
            '{"type":"few-chat2agent.config","version":2,"agents":{"codex":{"model":null,"model_reasoning_effort":null}}}'
        )
        settings = handoff_config.load()
        self.assertEqual(
            codex_settings.model_record(settings)["model"]["source"],
            "native configuration unknown",
        )
        with patch.object(codex_adapter, "probe", return_value=b" --json "):
            command, _ = codex_adapter.codex_command(
                "codex",
                runtime.root / "projects",
                None,
                {},
                lambda: False,
                scoped=True,
                settings=settings,
            )
        self.assertNotIn("--model", command)
        self.assertFalse(any("model_reasoning_effort" in arg for arg in command))
        self.assertIn(
            "resume",
            codex_adapter.quota_resume_command(command, None, self.session, settings),
        )

    def test_unrelated_config_files_are_ignored(self):
        current = runtime.root / "conf/few-chat2agent.jsonc"
        self.addCleanup(current.unlink, missing_ok=True)
        for name in ("handoff.json", "handoff.jsonc"):
            legacy = runtime.root / "conf" / name
            legacy.symlink_to("/unreadable-legacy-fixture")
            self.addCleanup(legacy.unlink, missing_ok=True)
            self.assertEqual(
                handoff_config.serialize(handoff_config.load()), sample_defaults
            )
            self.assertTrue(legacy.is_symlink())
            current.write_text(
                '{ /* current */ "type":"few-chat2agent.config","version": 2 }'
            )
            self.assertEqual(
                handoff_config.serialize(handoff_config.load()), sample_defaults
            )
            self.assertTrue(legacy.is_symlink())
            current.unlink()
            legacy.unlink()

    def test_configuration_rejects_unsafe_file_and_size(self):
        path = runtime.root / "conf/few-chat2agent.jsonc"
        target = runtime.root / "conf/target.json"
        self.addCleanup(path.unlink, missing_ok=True)
        self.addCleanup(target.unlink, missing_ok=True)
        target.write_text('{"type":"few-chat2agent.config","version":2}')
        path.symlink_to(target)
        with self.assertRaises(OSError):
            handoff_config.load()
        path.unlink()
        os.link(target, path)
        with self.assertRaises(ValueError):
            handoff_config.load()
        path.unlink()
        path.write_bytes(b" " * 65537)
        with self.assertRaises(ValueError):
            handoff_config.load()
        path.write_bytes(b"\xff")
        with self.assertRaises(UnicodeError):
            handoff_config.load()

    def test_configured_arguments(self):
        path = runtime.root / "conf/few-chat2agent.jsonc"
        path.write_text(
            '{"type":"few-chat2agent.config","version":2,"orchestration":{"probe_timeout_seconds":5},"agents":{"codex":'
            '{"model":"fixture","extra_args":["--sandbox","read-only","--skip-git-repo-check"],"model_reasoning_effort":"high"}}}'
        )
        self.addCleanup(path.unlink)
        session = "01234567-89ab-4def-8123-0123456789ab"
        prefix = [
            "codex",
            "exec",
            "--color",
            "never",
            "--model",
            "fixture",
            "-c",
            'model_reasoning_effort="high"',
            "-c",
            'model_reasoning_summary="auto"',
            "-c",
            'model_verbosity="medium"',
            "--sandbox",
            "read-only",
        ]
        expected = prefix + ["resume", "--skip-git-repo-check", "--json", session, "-"]
        for resume in (None, session):
            with patch.object(
                codex_adapter, "probe", return_value=b" --json "
            ) as probe:
                command, capture = codex_adapter.codex_command(
                    "codex",
                    runtime.root / "projects",
                    resume,
                    {},
                    lambda: False,
                    scoped=True,
                )
            self.assertTrue(capture)
            self.assertEqual(probe.call_args.args[-1], 5)
            self.assertEqual(
                command,
                expected
                if resume
                else prefix + ["--skip-git-repo-check", "--json", "-"],
            )
            self.assertEqual(
                codex_adapter.quota_resume_command(
                    command, resume, session, handoff_config.load()
                ),
                expected,
            )

    def test_quota_rejects_unmanaged_flags(self):
        with self.assertRaises(ValueError):
            codex_adapter.quota_resume_command(
                ["codex", "exec", "--add-dir", "/", "--json", "-"],
                None,
                "01234567-89ab-4def-8123-0123456789ab",
                handoff_config.Settings(),
            )

    def test_invalid_configuration_precedes_probes(self):
        path = runtime.root / "conf/few-chat2agent.jsonc"
        self.addCleanup(path.unlink)
        for data in (
            "{",
            '{"version":true}',
            '{"version":1,"version":1}',
            '{"type":"few-chat2agent.config","version":2,"orchestration":{"probe_timeout_seconds":true}}',
            '{"type":"few-chat2agent.config","version":2,"agents":{"codex":{"model":"--full-auto"}}}',
            '{"type":"few-chat2agent.config","version":2,"agents":{"codex":{"sandbox":"danger-full-access"}}}',
            '{"type":"few-chat2agent.config","version":2,"agents":{"codex":{"color":"always"}}}',
            '{"type":"few-chat2agent.config","version":2,"agents":{"codex":{"args":["--add-dir","/"]}}}',
        ):
            path.write_text(data)
            with (
                patch.object(codex_adapter, "probe") as probe,
                self.assertRaises(ValueError),
            ):
                codex_adapter.codex_command(
                    "codex", runtime.root / "projects", None, {}, lambda: False
                )
            probe.assert_not_called()

    def setUp(self):
        runtime.check()
        events.clear()

    def test_refusals(self):
        with self.assertRaises(RuntimeError):
            runtime_context.install_private(
                runtime.root, run=None, notify=None, identity=None
            )
        with self.assertRaises(ValueError):
            runtime.project(runtime.root / "home")
        alias = runtime.root / "projects/alias"
        alias.symlink_to(runtime.root / "home")
        with self.assertRaises(ValueError):
            runtime.project(alias)
        with self.assertRaises(PermissionError):
            guard("os.listdir", ("/dev/pts",))
        with self.assertRaises(PermissionError):
            guard("subprocess.Popen", ())

    def test_command_selection(self):
        session = "01234567-89ab-4def-8123-0123456789ab"
        project = runtime.root / "projects"
        for resume in (None, session):
            with patch.object(
                codex_adapter, "probe", return_value=b"  --json  "
            ) as probe:
                command, capture = codex_adapter.codex_command(
                    "codex", project, resume, {}, lambda: False, scoped=True
                )
            self.assertTrue(capture)
            prefix = codex_adapter._prefix("codex", handoff_config.Settings())
            flags = ["--skip-git-repo-check", "--json"]
            resumed = [*prefix, "resume", *flags, session, "-"]
            self.assertEqual(command, resumed if resume else [*prefix, *flags, "-"])
            self.assertEqual(probe.call_count, 1)
            self.assertEqual(
                probe.call_args.args[0],
                ["codex", "exec"] + (["resume"] if resume else []) + ["--help"],
            )
            self.assertEqual(
                codex_adapter.quota_resume_command(
                    command, resume, session, handoff_config.Settings()
                ),
                resumed,
            )

    def test_private_storage(self):
        data = runtime_context.coordination_path("data", write=True)
        self.assertEqual(data, runtime.root / "data")
        self.assertFalse(any(data.iterdir()))
        self.assertEqual(events, [])


if __name__ == "__main__":
    preflight()
    global sample_defaults
    sample_defaults = json.loads(
        "\n".join(
            line
            for line in (PROJECT / "conf.samples/few-chat2agent.jsonc")
            .read_text()
            .splitlines()
            if not line.lstrip().startswith("//")
        )
    )
    os.umask(0o077)
    with tempfile.TemporaryDirectory(
        dir="/tmp", prefix=".few-chat2agent-private-"
    ) as name:
        root = Path(name)
        for child in ("home", "codex", "tmp", "conf", "projects"):
            (root / child).mkdir(mode=0o700)
        os.chdir(root)
        os.environ.clear()
        os.environ.update(
            HOME=str(root / "home"),
            CODEX_HOME=str(root / "codex"),
            TMPDIR=str(root / "tmp"),
            PATH="",
        )
        tempfile.tempdir = str(root / "tmp")

        from few_chat2agent.shared import runtime as runtime_context

        events = []
        runtime = runtime_context.install_private(
            root,
            run=lambda task, cancelled: guard("subprocess.Popen", ()),
            notify=lambda message, phase, code, **details: events.append((phase, code)),
            identity=lambda pid: ["fixture", str(pid)],
        )
        sys.addaudithook(guard)
        from few_chat2agent.worker.engines import handoff_config
        from few_chat2agent.worker.engines.codex import backend as codex_backend
        from few_chat2agent.worker.engines.codex import codex_adapter

        try:
            result = unittest.main(exit=False).result
            if not result.wasSuccessful() or result.skipped or not result.testsRun:
                raise SystemExit(1)
        finally:
            os.chdir(PROJECT)
