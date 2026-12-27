"""Read-only projection and terminal monitor tests using fixtures only."""
import base64
import io
import os
import tempfile
import time
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import Mock, patch

from few_chat2agent.cli import monitor as tui
from few_chat2agent.coordination import task_registry
from few_chat2agent.orchestration import monitor
from few_chat2agent.persistence import registry_store


class MonitorTests(unittest.TestCase):
    def test_confirmed_inline_history_round_trip_and_expiry(self):
        token = "a" * 32
        task = dict(mode="Manual", started=100, project="p", label="inline")
        state = {token: task}

        @contextmanager
        def transition(*args):
            yield 1, state

        with (
            patch.object(task_registry, "transition", transition),
            patch.object(task_registry, "save") as save,
            patch.object(task_registry.time, "time", return_value=105),
        ):
            self.assertEqual(task_registry.end(token, 7, manual=True), 7)
            stored = save.call_args.args[1]
            record = stored[token]
            self.assertEqual(record["finished"], 105)
            self.assertEqual(record["outcome"], "failed")
            self.assertEqual(record["exit_code"], 7)
            self.assertFalse(record["uncertain"])
            rows = monitor.project_tasks(stored.values(), 105)
            self.assertEqual(rows[0].status, "failed")
            rendered = tui.lines(monitor.Snapshot(rows, (), ()), 105)
            self.assertTrue(any("ChatGPT" in row.text and "ERROR" in row.text for row in rendered))
        with tempfile.TemporaryDirectory() as root:
            fd = os.open(root, os.O_DIRECTORY)
            try:
                registry_store.save(fd, stored)
                self.assertEqual(registry_store.read_state(fd), stored)
            finally:
                os.close(fd)
        with patch.object(task_registry.time, "time", return_value=105 + task_registry.TTL):
            self.assertEqual(
                monitor.project_tasks(stored.values(), 105 + task_registry.TTL),
                (),
            )

    def test_inline_active_and_batch_child_not_duplicated(self):
        tasks = [
            dict(mode="Manual", started=100, project="p", label="direct"),
            dict(
                mode="Codex", started=100, project="p", label="batch child",
                pid=42, identity=["fixture", "1"], supervised=True, batch_id="a" * 32,
            ),
        ]
        with (
            patch.object(task_registry.time, "time", return_value=101),
            patch.object(task_registry, "identity", return_value=["fixture", "1"]),
        ):
            rows = monitor.project_tasks(tasks, 101)
        self.assertEqual([row.label for row in rows], ["direct"])
        self.assertEqual(rows[0].status, "running")

    def test_unscoped_batch_identity_is_retained_and_history_is_not_active(self):
        token = "b" * 32
        batch_id = "a" * 32
        state = {}

        @contextmanager
        def transition(*args):
            yield 1, state

        with (
            patch.object(task_registry, "transition", transition),
            patch.object(task_registry, "save") as save,
            patch.object(task_registry, "refresh_quota", return_value=()),
            patch.object(task_registry.secrets, "token_hex", return_value=token),
            patch.object(task_registry, "identity", return_value=["fixture", "1"]),
            patch.object(task_registry.time, "time", return_value=100),
        ):
            self.assertEqual(task_registry.start(
                "p", "batch child", pid=os.getpid(), supervised=True, batch_id=batch_id
            ), token)
            state.update(save.call_args.args[1])
            self.assertEqual(state[token]["batch_id"], batch_id)
            self.assertNotIn("scope", state[token])
            self.assertEqual(task_registry.end(token, 0), 0)
            history = save.call_args.args[1]
            self.assertEqual(history[token]["outcome"], "succeeded")
        with tempfile.TemporaryDirectory() as root:
            fd = os.open(root, os.O_DIRECTORY)
            try:
                registry_store.save(fd, history)
                self.assertEqual(registry_store.read_state(fd), history)
            finally:
                os.close(fd)

        @contextmanager
        def read_only(*, write):
            self.assertFalse(write)
            yield None, history

        with (
            patch.object(task_registry, "registry_root", return_value=Path("/fixture")),
            patch.object(Path, "exists", return_value=True),
            patch.object(task_registry, "locked_registry", read_only),
        ):
            self.assertEqual(task_registry.status(), ([], 0))

    def test_batch_status_only_when_stable_and_counts_ignore_dependencies(self):
        report = dict(
            batch_id="a" * 32,
            status="failed",
            tasks=[
                {"status": "succeeded", "depends_on": []},
                {"status": "failed", "depends_on": []},
                {"status": "blocked", "depends_on": ["b"]},
                {"status": "running", "depends_on": []},
                {"status": "unknown", "depends_on": []},
            ],
        )
        for active in (True, False, None):
            with self.subTest(active=active):
                result = monitor.project_batch(
                    report, projects="p", updated=100, supervisor_active=active
                )
                self.assertEqual((result.current, result.done, result.maximum), (1, 3, 5))
                self.assertIsNone(result.status)
        report["tasks"][3]["status"] = "warning"
        with_live_supervisor = monitor.project_batch(
            report, projects="p", updated=100, supervisor_active=True
        )
        self.assertIsNone(with_live_supervisor.status)
        stable = monitor.project_batch(
            report, projects="p", updated=100, supervisor_active=False
        )
        self.assertEqual(stable.status, "failed")
        self.assertEqual((stable.current, stable.done, stable.maximum), (0, 4, 5))
        self.assertIn("[0/4/5]", tui.progress(stable))
        report["status"] = "pending"
        pending = monitor.project_batch(
            report, projects="p", updated=100, supervisor_active=False
        )
        self.assertIsNone(pending.status)

    def test_batch_collection_checks_supervisor_before_and_after(self):
        report = {
            "batch_id": "a" * 32,
            "status": "succeeded",
            "tasks": [{"status": "succeeded"}],
        }
        identity = (1, 2, 3)
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root) / report["batch_id"]
            directory.mkdir(mode=0o700)
            state = {"manifest": {"tasks": [{"project": "/fixture/p"}]}}
            for locks, expected in (
                (({identity}, set()), None),
                ((set(), {identity}), None),
                ((set(), set()), "succeeded"),
            ):
                with (
                    self.subTest(locks=locks),
                    patch.object(monitor.batch, "state_root", return_value=Path(root)),
                    patch.object(monitor.batch, "load_batch", return_value=state),
                    patch.object(monitor.batch_scheduler, "status_report", return_value=report),
                    patch.object(monitor, "supervisor_identity", return_value=identity),
                    patch.object(monitor, "lock_identities", side_effect=locks),
                ):
                    rows, errors = monitor.batch_views(directory.stat().st_mtime)
                    self.assertEqual(errors, ())
                    self.assertEqual(len(rows), 1)
                    self.assertEqual(rows[0].status, expected)

    def test_monitor_excludes_incompatible_batches(self):
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root) / ("a" * 32)
            directory.mkdir(mode=0o700)
            with (
                patch.object(monitor.batch, "state_root", return_value=Path(root)),
                patch.object(monitor.batch, "load_batch",
                             side_effect=monitor.IncompatibleBatchVersion("old v1 state")),
                patch.object(monitor, "lock_identities", return_value=set()),
            ):
                rows, errors = monitor.batch_views(100)
            self.assertEqual(rows, ())
            self.assertEqual(errors, ())

    def test_snapshot_uses_read_only_registry_and_reports_errors(self):
        @contextmanager
        def read_only(*, write):
            self.assertFalse(write)
            yield None, {}

        with (
            patch.object(task_registry, "locked_registry", read_only),
            patch.object(monitor, "batch_views", return_value=((), ())),
            patch.object(monitor, "quota_view", return_value=()),
        ):
            snap = monitor.snapshot()
        self.assertEqual(snap, monitor.Snapshot((), (), ()))
        with (
            patch.object(task_registry, "locked_registry", side_effect=ValueError),
            patch.object(monitor, "batch_views", side_effect=ValueError),
            patch.object(monitor, "quota_view", return_value=()),
        ):
            snap = monitor.snapshot()
        self.assertEqual(snap.tasks, ())
        self.assertEqual(len(snap.errors), 2)

    def test_no_global_chatgpt_activity_indicator(self):
        for errors in ((), ("Task registry unavailable",)):
            with self.subTest(errors=errors):
                rendered = tui.lines(monitor.Snapshot((), (), errors), 100)
                self.assertEqual(rendered[0].text, "")
                self.assertIn("ACTIVE  (0)", [row.text for row in rendered])
                self.assertFalse(any("ChatGPT" in row.text for row in rendered))
                for error in errors:
                    self.assertIn("! " + error, [row.text for row in rendered])

    def test_quota_view_reads_only_existing_cache_and_preserves_broadcast_format(self):
        now = 1000
        stamp = 950
        windows = {300: (28, 1800), 10080: (62, 200000)}
        cached = (stamp, "fixture", windows, stamp)

        @contextmanager
        def read_only(*, write):
            self.assertFalse(write)
            yield 44

        with (
            patch.dict(os.environ, {"CODEX_HOME": "/fixture/codex"}),
            patch.object(task_registry, "registry_directory", read_only),
            patch.object(monitor.quota_display, "read_quota_cache", return_value=cached) as read,
            patch.object(monitor.quota_display, "quota_observations") as scan,
            patch.object(monitor.quota_display, "write_quota_cache") as write,
        ):
            rows = monitor.quota_view(now)
        read.assert_called_once_with(Path("/proc/self/fd/44/quota.json"), Path("/fixture/codex"), now)
        scan.assert_not_called()
        write.assert_not_called()
        original = monitor.quota_display.format_quota_snapshot(cached[:3], now)
        self.assertEqual(rows[1:], original[1:])
        self.assertEqual(rows[0], original[0] + " · " + tui.date_label(stamp))
        snap = monitor.Snapshot((), (), (), rows)
        rendered = tui.lines(snap, now)
        heading = next(i for i, row in enumerate(rendered) if row.text == "CODEX USAGE")
        self.assertEqual(rendered[heading].tone, "heading")
        self.assertEqual([row.text for row in rendered[heading+1:heading+1+len(rows)]], list(rows))

    def test_quota_monitor_keeps_historical_but_broadcast_hides_percentages(self):
        formatter = monitor.quota_display.format_quota_snapshot
        snapshot = (1000, "fixture", {300: (20, 2000)})
        for now, status in ((1900, "stale"), (2000, "expired")):
            with self.subTest(status=status):
                rows = formatter(snapshot, now, include_timestamp=True)
                self.assertEqual(len(rows), 1)
                self.assertIn(status, rows[0])
                self.assertNotIn("%", rows[0])
                self.assertIn(tui.date_label(1000), rows[0])
                historical = formatter(snapshot, now, include_timestamp=True, include_historical=True)
                self.assertEqual(len(historical), 2)
                self.assertIn(status, historical[0])
                self.assertIn("last known", historical[0])
                self.assertIn("80% remaining", historical[1])
                self.assertIn("reset elapsed" if status == "expired" else "resets in", historical[1])
        with patch.object(task_registry, "registry_directory", side_effect=FileNotFoundError):
            self.assertEqual(monitor.quota_view(1000), ())
        self.assertNotIn("CODEX USAGE", [row.text for row in tui.lines(
            monitor.Snapshot((), (), ()), 1000
        )])

    def test_redraw_forces_snapshot_refresh_and_preserves_view(self):
        screen = Mock()
        screen.getmaxyx.return_value = (10, 100)
        screen.getch.side_effect = [
            tui.curses.KEY_DOWN, ord("r"), ord("p"), ord("R"), ord("q")
        ]
        snap = monitor.Snapshot((), (), ())
        with (
            patch.object(tui.curses, "curs_set"),
            patch.object(monitor, "snapshot", return_value=snap) as snapshot,
            patch.object(tui, "draw", side_effect=lambda *a, **k: (a[2], 5)) as draw,
        ):
            self.assertEqual(tui.run(screen), 0)
        self.assertEqual(screen.clearok.call_args_list, [unittest.mock.call(True)] * 2)
        self.assertEqual(snapshot.call_count, 3)
        self.assertEqual([call.args[2] for call in draw.call_args_list], [0, 1, 1, 0, 0])
        self.assertEqual(draw.call_args_list[-1].kwargs["prompt"], tui.refresh_prompt())

    def test_footer_fixed_and_quit_only_closes_view(self):
        screen = Mock()
        screen.getmaxyx.return_value = (10, 80)
        screen.getch.return_value = ord("q")
        with (
            patch.object(tui.curses, "curs_set"),
            patch.object(monitor, "snapshot", return_value=monitor.Snapshot((), (), ())) as snapshot,
        ):
            self.assertEqual(tui.run(screen), 0)
        snapshot.assert_called_once()
        self.assertTrue(any(
            call.args[0] == 9 and "Q Quit" in call.args[2]
            for call in screen.addnstr.call_args_list
        ))


    def test_unified_sections_and_confirmed_timestamp(self):
        batch_id = "a" * 32
        snap = monitor.Snapshot(
            (
                monitor.TaskView("live", "inline", "ChatGPT", 100, None, "running"),
                monitor.TaskView("done", "standalone", "Codex", 90, 110, "succeeded"),
            ),
            (
                monitor.BatchView(batch_id, "active-batch", 1, 2, 4, None, 100),
                monitor.BatchView(batch_id, "blocked-batch", 0, 3, 4, "blocked", 111, 111),
                monitor.BatchView(batch_id, "legacy-batch", 0, 3, 4, "unknown", 109),
            ),
            (),
        )
        rows = tui.lines(snap, 120)
        separator = next(i for i, row in enumerate(rows) if row.text == "RECENT COMPLETIONS")
        active = "\n".join(row.text for row in rows[:separator])
        self.assertIn("ACTIVE  (2)", active)
        self.assertIn("active-batch", active)
        self.assertIn("[1/2/4]", active)
        self.assertIn("ChatGPT", active)
        self.assertNotIn("ChatGPT  ● Working", active)
        self.assertNotIn("BLOCKED", active)
        recent = rows[separator:]
        blocked = next(row for row in recent if "blocked-batch" in row.text)
        self.assertIn(tui.date_label(111), blocked.text)
        self.assertIn("9s ago", blocked.text)
        self.assertEqual(blocked.tone, "warning")
        done = next(row for row in recent if "standalone" in row.text)
        self.assertIn(tui.date_label(110), done.text)
        self.assertIn("10s ago", done.text)
        self.assertEqual(done.tone, "success")
        legacy = next(row for row in recent if "legacy-batch" in row.text)
        self.assertIn("—", legacy.text)
        self.assertNotIn(tui.date_label(109), legacy.text)
        self.assertNotIn("ago", legacy.text)
        refreshed = tui.lines(snap, 121)
        self.assertIn("10s ago", next(row.text for row in refreshed if "blocked-batch" in row.text))
        self.assertIn("11s ago", next(row.text for row in refreshed if "standalone" in row.text))
        self.assertEqual(tui.age_label(130, 120), "0s ago")
        self.assertIn("Execution evidence unconfirmed", [row.text.strip() for row in recent])
        clock = time.strftime("%H:%M:%S", time.localtime(111))
        self.assertEqual(tui.title_summary(snap, 120).text(), f"✓{clock} ⚙︎2 ⚐3")
        # A legacy batch can remain visible even after the 24-hour title window.
        self.assertEqual(
            tui.title_summary(snap, 111 + task_registry.TTL).text(),
            "--:--:-- ⚙︎2 ⚐0",
        )

    def test_prompt_toggle_uses_refresh_prompt_and_preserves_monitor_offset(self):
        screen = Mock()
        screen.getmaxyx.return_value = (10, 80)
        screen.getch.side_effect = [
            tui.curses.KEY_DOWN, ord("p"), tui.curses.KEY_DOWN, ord("P"), ord("q")
        ]
        snap = monitor.Snapshot((), (), ())
        with (
            patch.object(tui.curses, "curs_set"),
            patch.object(monitor, "snapshot", return_value=snap),
            patch.object(tui, "draw", side_effect=lambda *a, **k: (a[2], 5)) as draw,
        ):
            self.assertEqual(tui.run(screen), 0)
        calls = draw.call_args_list
        self.assertEqual([call.args[2] for call in calls], [0, 1, 0, 1, 1])
        self.assertEqual(
            [call.kwargs["prompt"] for call in calls],
            [None, None, tui.refresh_prompt(), tui.refresh_prompt(), None],
        )

    def test_prompt_banner_spacing_and_feedback(self):
        screen = Mock()
        screen.getmaxyx.return_value = (12, 80)
        prompt = tui.refresh_prompt()
        self.assertIn("via the worker access tool, refresh the currently active opt-ins", prompt)
        styles = {"heading": 42, "success": 43, "error": 44}
        for feedback, style in (("✅ Copied", 43), ("❌ Copy unavailable", 44), ("", 44)):
            with self.subTest(feedback=feedback):
                screen.reset_mock()
                tui.draw(screen, [], 0, styles, prompt=prompt, copy_status=feedback)
                calls = screen.addnstr.call_args_list
                rendered = [call.args[2] for call in calls]
                self.assertEqual(rendered[0], tui.PROMPT_HEADING)
                self.assertEqual(calls[0].args[4], 42)
                self.assertEqual(rendered[1], "")
                self.assertEqual(" ".join(rendered[2:-3]), prompt)
                self.assertEqual(rendered[-3:-1], ["", feedback])
                self.assertEqual(calls[-2].args[4], style)
                self.assertIn("P Monitor", rendered[-1])

    def test_prompt_banner_wraps_at_narrow_width(self):
        screen = Mock()
        screen.getmaxyx.return_value = (20, 32)
        tui.draw(screen, [], 0, prompt=tui.refresh_prompt(), copy_status="✅ Copied")
        rendered = [call.args[2] for call in screen.addnstr.call_args_list]
        separator = rendered.index("")
        self.assertEqual(" ".join(rendered[:separator]), tui.PROMPT_HEADING)
        self.assertIn("✅ Copied", rendered)

    def test_copy_prompt_sends_exact_utf8_via_osc52(self):
        output = io.StringIO()
        title = tui.TerminalTitle(output)
        prompt = "A prompt — Miaw!\nSecond line"
        self.assertTrue(title.copy_prompt(prompt))
        encoded = base64.b64encode(prompt.encode("utf-8")).decode("ascii")
        self.assertEqual(output.getvalue(), f"\x1b]52;c;{encoded}\x07")
        broken = Mock()
        broken.write.side_effect = OSError("fixture")
        self.assertFalse(tui.TerminalTitle(broken).copy_prompt(prompt))

    def test_prompt_copy_and_esc_with_focus_reporting(self):
        screen = Mock()
        screen.getmaxyx.return_value = (10, 80)
        # A C outside prompt is ignored; raw focus loss/gain must not close it.
        screen.getch.side_effect = [
            ord("c"), ord("p"), 27, ord("["), ord("O"), ord("c"),
            27, ord("["), ord("I"), 27, -1, ord("c"), ord("q")
        ]
        title = Mock()
        title.enable_focus.return_value = True
        title.copy_prompt.return_value = True
        snap = monitor.Snapshot((), (), ())
        with (
            patch.object(tui.curses, "curs_set"),
            patch.object(tui.curses, "set_escdelay") as delay,
            patch.object(monitor, "snapshot", return_value=snap),
            patch.object(tui, "draw", side_effect=lambda *a, **k: (a[2], 5)) as draw,
        ):
            self.assertEqual(tui.run(screen, title), 0)
        delay.assert_called_once_with(100)
        title.copy_prompt.assert_called_once_with(tui.refresh_prompt())
        calls = [call.kwargs for call in draw.call_args_list]
        self.assertTrue(all(call["prompt"] == tui.refresh_prompt() for call in calls[2:11]))
        self.assertIsNone(calls[11]["prompt"])
        self.assertEqual(calls[6]["copy_status"], "✅ Copied")
        self.assertIn(unittest.mock.call(150), screen.timeout.call_args_list)
        self.assertEqual(calls[11]["copy_status"], "")

    def test_esc_and_copy_fallback_without_focus_reporting(self):
        screen = Mock()
        screen.getmaxyx.return_value = (10, 80)
        screen.getch.side_effect = [ord("P"), ord("C"), 27, ord("q")]
        snap = monitor.Snapshot((), (), ())
        with (
            patch.object(tui.curses, "curs_set"),
            patch.object(monitor, "snapshot", return_value=snap),
            patch.object(tui, "draw", side_effect=lambda *a, **k: (a[2], 5)) as draw,
        ):
            self.assertEqual(tui.run(screen), 0)
        self.assertEqual(draw.call_args_list[2].kwargs["copy_status"], "❌ Copy unavailable")
        self.assertIsNone(draw.call_args_list[3].kwargs["prompt"])

    def test_copy_feedback_expires_and_restarts(self):
        screen = Mock()
        screen.getmaxyx.return_value = (10, 80)
        clock = [0.0]
        events = iter([
            (0, ord("p")), (0, ord("c")), (4, -1), (4, ord("c")),
            (8, -1), (9, -1), (10, ord("c")), (11, 27),
            (11, ord("p")), (11, ord("q")),
        ])

        def getch():
            clock[0], key = next(events)
            return key

        screen.getch.side_effect = getch
        title = Mock()
        title.enable_focus.return_value = False
        title.copy_prompt.return_value = True
        snap = monitor.Snapshot((), (), ())
        with (
            patch.object(tui.curses, "curs_set"),
            patch.object(tui.time, "monotonic", side_effect=lambda: clock[0]),
            patch.object(monitor, "snapshot", return_value=snap),
            patch.object(tui, "draw", side_effect=lambda *a, **k: (a[2], 5)) as draw,
        ):
            self.assertEqual(tui.run(screen, title), 0)
        self.assertEqual(title.copy_prompt.call_count, 3)
        self.assertEqual(
            [call.kwargs["copy_status"] for call in draw.call_args_list],
            ["", "", "✅ Copied", "✅ Copied", "✅ Copied", "✅ Copied",
             "", "✅ Copied", "", ""],
        )

    def test_title_only_changes_when_needed_and_restores(self):
        output = io.StringIO()
        title = tui.TerminalTitle(output)
        self.assertTrue(title.enable_focus())
        title.update("--:--:-- ⚙︎0 ⚐0")
        title.update("--:--:-- ⚙︎0 ⚐0")
        title.update("--:--:-- ⚙︎1 ⚐0")
        title.close()
        title.close()
        self.assertEqual(
            output.getvalue(),
            "\x1b[?1004h\x1b[22;0t\x1b]0;--:--:-- ⚙︎0 ⚐0\x07"
            "\x1b]0;--:--:-- ⚙︎1 ⚐0\x07\x1b[?1004l\x1b[23;0t",
        )

    def test_title_ignores_write_failure(self):
        output = Mock()
        output.write.side_effect = OSError("fixture")
        title = tui.TerminalTitle(output)
        title.update("first")
        title.update("second")
        self.assertEqual(output.write.call_count, 1)
        title.close()
        self.assertEqual(output.write.call_count, 2)

    def test_monitor_uses_same_snapshot_for_title_and_body(self):
        screen = Mock()
        screen.getmaxyx.return_value = (10, 80)
        screen.getch.return_value = ord("q")
        title = Mock()
        snap = monitor.Snapshot((), (), ())
        with (
            patch.object(tui.curses, "curs_set"),
            patch.object(monitor, "snapshot", return_value=snap) as snapshot,
        ):
            self.assertEqual(tui.run(screen, title), 0)
        snapshot.assert_called_once()
        title.update.assert_called_once_with("--:--:-- ⚙︎0 ⚐0")



    def test_notice_requires_confirmed_focus_loss_and_new_completion(self):
        notice = tui.FocusNotice()

        def focus(event, now):
            for key in (27, ord("["), ord(event)):
                self.assertTrue(notice.key(key, now))

        notice.observe(100)
        self.assertFalse(notice.pending)
        focus("O", 101)
        notice.observe(100)
        self.assertFalse(notice.pending)
        notice.observe(102)
        self.assertTrue(notice.pending)
        clock = time.strftime("%H:%M:%S", time.localtime(102))
        self.assertEqual(tui.TitleSummary(2, 8, 102).text(notice.pending), f"🔔︎{clock} ⚙︎2 ⚐8")
        self.assertEqual(tui.TitleSummary(2, 8, 102).text(), f"✓{clock} ⚙︎2 ⚐8")
        focus("O", 103)
        notice.observe(None)
        self.assertTrue(notice.pending)
        focus("I", 104)
        self.assertFalse(notice.pending)
        notice.observe(105)
        self.assertFalse(notice.pending)
        focus("O", 106)
        notice.observe(105)
        self.assertFalse(notice.pending)
        notice.observe(107)
        self.assertTrue(notice.pending)

    def test_focus_parser_preserves_other_keys_and_rejects_incomplete_reports(self):
        notice = tui.FocusNotice()
        self.assertTrue(notice.key(27, 100))
        self.assertTrue(notice.key(ord("["), 100))
        self.assertFalse(notice.key(ord("q"), 100))
        self.assertIsNone(notice.away_since)
        self.assertTrue(notice.key(27, 101))
        self.assertFalse(notice.key(-1, 102))
        self.assertFalse(notice.key(ord("O"), 103))
        self.assertIsNone(notice.away_since)
        self.assertFalse(notice.key(tui.curses.KEY_UP, 104))


    def test_focus_parser_supports_extended_terminfo_keys(self):
        notice = tui.FocusNotice()
        with patch.object(tui.curses, "keyname", return_value=b"kxOUT"):
            self.assertTrue(notice.key(591, 100))
        notice.observe(101)
        self.assertTrue(notice.pending)
        with patch.object(tui.curses, "keyname", return_value=b"kxIN"):
            self.assertTrue(notice.key(590, 102))
        self.assertFalse(notice.pending)
        self.assertIsNone(notice.away_since)
