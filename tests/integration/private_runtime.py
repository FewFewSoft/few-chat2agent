"""Run with python3 -I -B -S tests/isolated_tests.py private_runtime."""

import fcntl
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
        from few_chat2agent.integrations.codex import codex_notice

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
                run_codex.confirmed_session(path, self.session), data == thread
            )

    def test_functional_capture_requires_completed_consistent_turn(self):
        from few_chat2agent.integrations.codex import codex_notice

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
            dict(report, version=2),
            {key: value for key, value in report.items() if key != "type"},
        ]
        for stream, expected in (
            *(
                (
                    [
                        thread,
                        start,
                        dict(
                            type="item.completed",
                            item=dict(type="agent_message", text=json.dumps(bad)),
                        ),
                        end,
                    ],
                    None,
                )
                for bad in incompatible
            ),
            ([thread, start, final, end], report),
            ([thread, start, end], None),
            ([thread, start, invalid, end], None),
            ([thread, start, duplicate, end], None),
            ([thread, start, final], None),
            ([thread, start, final, end, dict(type="error", message="failure")], None),
            (
                [
                    thread,
                    start,
                    final,
                    end,
                    dict(type="thread.started", thread_id=self.other),
                ],
                None,
            ),
            ([thread, start, final, end, final], None),
        ):
            data = "".join(json.dumps(event) + "\n" for event in stream)
            with (
                patch.object(sys, "stdin", io.TextIOWrapper(io.BytesIO(data.encode()))),
                patch.object(sys, "stdout", io.StringIO()),
            ):
                codex_notice.capture(path)
            self.assertEqual(
                run_codex.captured_functional(path, self.session), expected
            )
            self.assertIsNone(run_codex.captured_functional(path, self.other))

    def test_functional_receipts_and_transitive_dependencies(self):
        from few_chat2agent.orchestration.batch import batch_scheduler
        from few_chat2agent.persistence.batch_state import asdict, write_state

        directory = runtime.root / "tmp/functional-batch"
        directory.mkdir(mode=0o700)
        project = runtime.root / "projects/functional"
        project.mkdir()
        tasks = [
            dict(id=name, project=str(project), depends_on=deps)
            for name, deps in [
                ("grandchild", ["child"]),
                ("child", ["first"]),
                ("first", []),
                ("independent", []),
                ("legacy", []),
                ("missing", []),
            ]
        ]
        state = dict(batch_id="fixture", manifest=dict(tasks=tasks))
        first = batch_scheduler.attempt_for(directory, state, 2)
        first.claim()
        run_codex.preserve_session(first.claim_path, self.session, ".session")
        first.finish(
            run_codex.RunResult(
                "codex",
                0,
                process_exit=0,
                functional=dict(
                    type="few-chat2agent.functional-result",
                    version=2,
                    outcome="PARTIAL",
                    summary="Acceptance checks incomplete",
                ),
            )
        )
        legacy = batch_scheduler.attempt_for(directory, state, 4)
        legacy.claim()
        result = asdict(run_codex.RunResult("codex", 0, process_exit=0))
        result.pop("functional")
        write_state(legacy.receipt, dict(legacy.identity, result=result))
        missing = batch_scheduler.attempt_for(directory, state, 5)
        missing.claim()
        missing.finish(run_codex.RunResult("codex", 0, process_exit=0))
        rows = batch_scheduler.rows_for(directory, state, verify_dependencies=True)
        self.assertEqual(
            [row["status"] for row in rows],
            ["blocked", "blocked", "partial", "pending", "unknown", "failed"],
        )
        self.assertTrue(batch_scheduler.admission_stopped(rows[4]))
        self.assertNotEqual(batch_scheduler.refusal(rows), 0)
        self.assertFalse(
            batch_scheduler.attempt_for(directory, state, 0).claim_path.exists()
        )
        independent = batch_scheduler.attempt_for(directory, state, 3)
        independent.claim()
        run_codex.preserve_session(independent.claim_path, self.session, ".session")
        independent.finish(
            run_codex.RunResult(
                "codex",
                0,
                process_exit=0,
                functional=dict(
                    type="few-chat2agent.functional-result",
                    version=2,
                    outcome="SUCCEEDED",
                    summary="Verified fixture",
                ),
            )
        )
        self.assertEqual(
            batch_scheduler.rows_for(directory, state, verify_dependencies=True)[3][
                "status"
            ],
            "succeeded",
        )
        self.assertEqual(independent.status()[1].functional["version"], 2)
        from few_chat2agent.persistence.batch_state import valid_result

        declaration = dict(
            type="few-chat2agent.functional-result",
            version=2,
            outcome="SUCCEEDED",
            summary="fixture",
        )
        self.assertFalse(
            valid_result(
                run_codex.RunResult(
                    "codex", 19, process_exit=19, functional=declaration
                )
            )
        )
        self.assertFalse(
            valid_result(
                run_codex.RunResult(
                    "codex",
                    0,
                    process_exit=0,
                    capture_failed=True,
                    functional=declaration,
                )
            )
        )

    def test_independent_branch_remains_admissible(self):
        import heapq
        from graphlib import TopologicalSorter

        from few_chat2agent.orchestration.batch import batch_scheduler

        rows = [
            dict(id=name, depends_on=deps, status="pending")
            for name, deps in [
                ("first", []),
                ("child", ["first"]),
                ("grandchild", ["child"]),
                ("independent", []),
                ("independent_child", ["independent"]),
            ]
        ]
        ranks = {row["id"]: rank for rank, row in enumerate(rows)}
        by_id = {row["id"]: row for row in rows}
        graph = TopologicalSorter({row["id"]: row["depends_on"] for row in rows})
        graph.prepare()
        ready = []
        batch_scheduler.collect_ready(graph, rows, ranks, by_id, ready)
        self.assertEqual(heapq.heappop(ready), 0)
        rows[0]["status"] = "partial"
        graph.done("first")
        batch_scheduler.collect_ready(graph, rows, ranks, by_id, ready)
        self.assertEqual([row["status"] for row in rows[1:3]], ["blocked", "blocked"])
        self.assertEqual(heapq.heappop(ready), 3)
        rows[3]["status"] = "succeeded"
        graph.done("independent")
        batch_scheduler.collect_ready(graph, rows, ranks, by_id, ready)
        self.assertEqual(heapq.heappop(ready), 4)
        graph.done("independent_child")
        self.assertFalse(graph.is_active())

    def test_dependency_validation(self):
        from few_chat2agent.orchestration.batch.manifest import normalize_manifest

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

    def test_batch_identity_requires_separate_confirmation(self):
        from few_chat2agent.persistence.batch_state import Attempt

        attempt = Attempt(
            "fixture",
            runtime.root / "projects",
            runtime.root / "tmp/receipt.json",
            "task",
        )
        attempt.claim()
        run_codex.preserve_session(attempt.claim_path, self.session, ".provisional")
        self.assertIsNone(attempt.session())
        self.assertEqual(attempt.session(provisional=True), self.session)
        run_codex.preserve_session(attempt.claim_path, self.session, ".session")
        self.assertEqual(attempt.session(), self.session)
        self.assertEqual(attempt.status(), ("unknown", None))

    def test_session_exclusion_and_uncertain_shutdown(self):
        first, second = run_codex.SessionReservation(), run_codex.SessionReservation()
        with patch.object(
            project_lock, "boot_id", return_value=(self.session + "\n").encode()
        ):
            try:
                first.reserve(self.other.upper())
                with self.assertRaises(project_lock.ProjectBusy):
                    second.reserve(self.other)
                second.reserve(self.session)
            finally:
                first.close(False)
                second.close(True)
            retry = run_codex.SessionReservation()
            try:
                with self.assertRaises(project_lock.ProjectUnknown):
                    retry.reserve(self.other)
            finally:
                retry.close(False)

    def test_resume_zero_requires_confirmation(self):
        metadata = runtime.root / "tmp/resume"
        args = ([], runtime.root, {}, runtime.root / "tmp/input")
        with (
            patch.object(project_lock, "boot_id", return_value=b"fixture"),
            patch.object(run_codex, "descendants_quiescent", return_value=True),
            patch.object(run_codex, "execute") as execute,
        ):

            def attempt(path):
                return run_codex.execute_with_quota_recovery(
                    *args,
                    path,
                    lambda: 0,
                    report_capture_error=lambda reason: None,
                    resume=self.session.upper(),
                )

            self.assertNotEqual(attempt(None).exit_code, 0)
            execute.assert_not_called()
            for row, failed, success in (
                ({}, False, False),
                ({"session": self.other}, False, False),
                ({"provisional": self.session}, False, False),
                ({"session": self.session}, True, False),
                ({"session": self.session}, False, True),
            ):
                metadata.write_text(
                    json.dumps(
                        dict(type="few-chat2agent.capture-evidence", version=1, **row)
                    )
                    + "\n"
                )
                execute.return_value = run_codex.RunResult(
                    "codex", 0, process_exit=0, capture_failed=failed
                )
                self.assertEqual(attempt(metadata).exit_code == 0, success)

    def test_quota_holds_session_and_checks_new_capture(self):
        directory = runtime.root / "tmp"
        metadata = directory / "initial"
        retry = directory / "resume-metadata"

        def wait(*args):
            competitor = run_codex.SessionReservation()
            try:
                with self.assertRaises(project_lock.ProjectBusy):
                    competitor.reserve(self.session)
            finally:
                competitor.close(False)
            retry.write_text(
                json.dumps(
                    {
                        "type": "few-chat2agent.capture-evidence",
                        "version": 1,
                        "session": self.other,
                    }
                )
                + "\n"
            )
            return "waiting"

        original = run_codex.RunResult("codex", 19, process_exit=19)
        with (
            patch.object(project_lock, "boot_id", return_value=b"fixture"),
            patch.object(run_codex, "descendants_quiescent", return_value=True),
            patch.object(
                run_codex,
                "execute",
                side_effect=[original, run_codex.RunResult("codex", 0, process_exit=0)],
            ),
            patch.object(
                run_codex.quota_recovery,
                "recovery",
                return_value=(
                    self.session,
                    run_codex.quota_recovery.QuotaReset(((300, 123),)),
                ),
            ),
            patch.object(run_codex.quota_recovery, "wait", side_effect=wait),
            patch.object(task_registry, "deliver"),
        ):
            result = run_codex.execute_with_quota_recovery(
                codex_adapter._prefix("codex", handoff_config.Settings())
                + ["--json", "-"],
                directory,
                {},
                directory / "input",
                metadata,
                lambda: 0,
                token="fixture",
                report_capture_error=lambda reason: None,
            )
        self.assertEqual(result, original)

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
        self.assertEqual(dict(settings.codex.options())["model"], "gpt-6.2-sol")
        self.assertEqual(
            handoff_config.model_record(settings)["model"]["source"],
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
            handoff_config.model_record(settings)["model"]["source"],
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
            "resume", codex_adapter.quota_resume_command(command, None, self.session)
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
        self.assertEqual(task_registry.registry_root(), runtime.root / "data/tasks")
        self.assertEqual(project_lock.lock_root(), runtime.root / "data/locks")
        self.assertEqual(batch.state_root(), runtime.root / "data/batches")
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
                codex_adapter.quota_resume_command(command, resume, session), resumed
            )

    def test_registry(self):
        def notify(message, phase, code, *, token=None, **details):
            with (task_registry.registry_root() / "lock").open("rb") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            task_registry.deliver(message, phase, code, None, **details)

        token = task_registry.start("fixture", "synthetic", pid=42, notify=notify)
        self.assertEqual(len(task_registry.status()[0]), 1)
        self.assertEqual(task_registry.end(token, 0, notify=notify), 0)
        self.assertEqual(task_registry.status(), ([], 0))
        self.assertEqual(events, [("START", 0), ("END", 0)])

    def test_private_storage_and_runner(self):
        with project_lock.lock_directory() as fd:
            self.assertTrue(
                os.path.samestat(os.fstat(fd), project_lock.lock_root().stat())
            )
        directory, state = batch.create_batch({"tasks": []}, {})
        self.assertEqual(directory, batch.batch_directory(state["batch_id"]))
        self.assertTrue((directory / "state.json").is_file())
        project = runtime.root / "projects/example"
        project.mkdir()
        result = run_codex.run_task(
            (project, None, "fixture", "label", False), None, False, lambda: 0
        )
        self.assertEqual(result.exit_code, 17)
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

        from few_chat2agent.system import runtime_context

        events = []
        runtime = runtime_context.install_private(
            root,
            run=lambda task, cancelled: run_codex.RunResult(
                "codex", 17, process_exit=17
            ),
            notify=lambda message, phase, code, **details: events.append((phase, code)),
            identity=lambda pid: ["fixture", str(pid)],
        )
        sys.addaudithook(guard)
        from few_chat2agent.config import handoff_config
        from few_chat2agent.coordination import project_lock, task_registry
        from few_chat2agent.integrations.codex import codex_adapter
        from few_chat2agent.orchestration.batch import batch
        from few_chat2agent.orchestration.tasks import run_codex

        try:
            unittest.main()
        finally:
            os.chdir(PROJECT)
