"""Read-only projection and terminal monitor tests using fixtures only."""

import base64
import io
import os
import tempfile
import textwrap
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
            self.assertTrue(
                any("ChatGPT" in row.text and "✗" in row.text for row in rendered)
            )
        with tempfile.TemporaryDirectory() as root:
            fd = os.open(root, os.O_DIRECTORY)
            try:
                registry_store.save(fd, stored)
                self.assertEqual(registry_store.read_state(fd), stored)
            finally:
                os.close(fd)
        with patch.object(
            task_registry.time, "time", return_value=105 + task_registry.TTL
        ):
            self.assertEqual(
                monitor.project_tasks(stored.values(), 105 + task_registry.TTL),
                (),
            )

    def test_inline_active_and_batch_child_not_duplicated(self):
        tasks = [
            dict(mode="Manual", started=100, project="p", label="direct"),
            dict(
                mode="Codex",
                started=100,
                project="p",
                label="batch child",
                pid=42,
                identity=["fixture", "1"],
                supervised=True,
                batch_id="a" * 32,
            ),
        ]
        with (
            patch.object(task_registry.time, "time", return_value=101),
            patch.object(task_registry, "identity", return_value=["fixture", "1"]),
        ):
            rows = monitor.project_tasks(tasks, 101)
        self.assertEqual([row.label for row in rows], ["direct"])
        self.assertEqual(rows[0].status, "running")

    def test_title_counts_registry_workers_without_counting_batches(self):
        tasks = {
            "direct": dict(mode="Manual", started=100, project="p", label="direct"),
            "child1": dict(
                mode="Codex",
                started=100,
                project="p",
                label="child1",
                pid=42,
                identity=["fixture", "1"],
                supervised=True,
                batch_id="a" * 32,
            ),
            "child2": dict(
                mode="Codex",
                started=100,
                project="p",
                label="child2",
                pid=43,
                identity=["fixture", "1"],
                supervised=True,
                batch_id="a" * 32,
            ),
            "done": dict(
                mode="Manual",
                started=90,
                finished=99,
                project="p",
                label="done",
                outcome="succeeded",
                exit_code=0,
            ),
            "stale": dict(
                mode="Manual",
                started=100 - task_registry.TTL,
                project="p",
                label="stale",
            ),
        }

        @contextmanager
        def read_only(*, write):
            self.assertFalse(write)
            yield None, tasks

        batch_view = monitor.BatchView("a" * 32, "p", 2, 0, 5, None, 100)
        with (
            patch.object(task_registry, "locked_registry", read_only),
            patch.object(task_registry.time, "time", return_value=101),
            patch.object(task_registry, "identity", return_value=["fixture", "1"]),
            patch.object(monitor, "batch_views", return_value=((batch_view,), ())),
            patch.object(monitor, "quota_view", return_value=monitor.QuotaView()),
        ):
            snap = monitor.snapshot()
        self.assertEqual(snap.active_count, 3)
        self.assertEqual(tui.title_summary(snap, 101).active, 3)
        self.assertEqual({row.label for row in snap.tasks}, {"direct", "done"})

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
            self.assertEqual(
                task_registry.start(
                    "p",
                    "batch child",
                    pid=os.getpid(),
                    supervised=True,
                    batch_id=batch_id,
                ),
                token,
            )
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
                self.assertEqual(
                    (result.current, result.done, result.maximum), (1, 3, 5)
                )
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
                    patch.object(
                        monitor.batch_scheduler, "status_report", return_value=report
                    ),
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
                patch.object(
                    monitor.batch,
                    "load_batch",
                    side_effect=monitor.IncompatibleBatchVersion("old v1 state"),
                ),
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
            patch.object(monitor, "quota_view", return_value=monitor.QuotaView()),
        ):
            snap = monitor.snapshot()
        self.assertEqual(snap, monitor.Snapshot((), (), ()))
        with (
            patch.object(task_registry, "locked_registry", side_effect=ValueError),
            patch.object(monitor, "batch_views", side_effect=ValueError),
            patch.object(monitor, "quota_view", return_value=monitor.QuotaView()),
        ):
            snap = monitor.snapshot()
        self.assertEqual(snap.tasks, ())
        self.assertEqual(len(snap.errors), 2)
        self.assertIsNone(snap.active_count)
        self.assertEqual(tui.title_summary(snap, 100).text(), "--:--:-- 🤖?")

    def test_no_global_chatgpt_activity_indicator(self):
        for errors in ((), ("Task registry unavailable",)):
            with self.subTest(errors=errors):
                rendered = tui.lines(monitor.Snapshot((), (), errors), 100)
                self.assertEqual(rendered[0].text, "")
                self.assertIn("ACTIVE", [row.text for row in rendered])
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
            patch.object(
                monitor.quota_display, "read_quota_cache", return_value=cached
            ) as read,
            patch.object(monitor.quota_display, "quota_observations") as scan,
            patch.object(monitor.quota_display, "write_quota_cache") as write,
        ):
            quota = monitor.quota_view(now)
        rows = quota.rows
        self.assertEqual((quota.five_hour, quota.weekly), ("72", "38"))
        read.assert_called_once_with(
            Path("/proc/self/fd/44/quota.json"), Path("/fixture/codex"), now
        )
        scan.assert_not_called()
        write.assert_not_called()
        original = monitor.quota_display.format_quota_snapshot(cached[:3], now)
        self.assertEqual(rows[1:], original[1:])
        self.assertEqual(rows[0], original[0])
        snap = monitor.Snapshot((), (), (), quota)
        self.assertEqual(
            tui.title_summary(snap, now).text(), "--:--:-- 🤖0 🕒72% 📅38%"
        )
        rendered = tui.lines(snap, now)
        heading = next(i for i, row in enumerate(rendered) if row.text == "CODEX USAGE")
        self.assertEqual(rendered[heading].tone, "heading")
        self.assertEqual(
            [row.text for row in rendered[heading + 1 : heading + 1 + len(rows)]],
            list(rows),
        )

    def test_title_quota_windows_are_independent_and_keep_last_known_values(self):
        cases = (
            ({300: (18, 2000)}, " 🕒82%"),
            ({10080: (2, 2000)}, " 📅98%"),
            ({300: (100, 2000), 10080: (0, 2000)}, " 🕒0% 📅100%"),
            ({300: (17.75, 2000)}, " 🕒82.25%"),
            ({60: (18, 2000)}, ""),
            (None, ""),
        )
        for windows, suffix in cases:
            for now in (1000, 1900, 2000):
                with (
                    self.subTest(windows=windows, now=now),
                    patch.object(task_registry, "registry_directory") as registry,
                    patch.object(
                        monitor.quota_display,
                        "read_quota_cache",
                        return_value=(1000, "fixture", windows, 1000),
                    ),
                ):
                    registry.return_value.__enter__.return_value = 44
                    quota = monitor.quota_view(now)
                    snap = monitor.Snapshot((), (), (), quota)
                    self.assertEqual(
                        tui.title_summary(snap, now).text(), "--:--:-- 🤖0" + suffix
                    )
                    self.assertEqual(
                        tui.title_summary(snap, now).text(True),
                        "🔔︎--:--:-- 🤖0" + suffix,
                    )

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
                historical = formatter(
                    snapshot, now, include_timestamp=True, include_historical=True
                )
                self.assertEqual(len(historical), 2)
                self.assertIn(status, historical[0])
                self.assertIn("last known", historical[0])
                self.assertIn("80% remaining", historical[1])
                self.assertIn(
                    "reset elapsed" if status == "expired" else "resets in",
                    historical[1],
                )
                with (
                    patch.object(task_registry, "registry_directory") as registry,
                    patch.object(
                        monitor.quota_display,
                        "read_quota_cache",
                        return_value=(*snapshot, 1000),
                    ),
                ):
                    registry.return_value.__enter__.return_value = 44
                    compact = monitor.quota_view(now)
                self.assertEqual(
                    compact.rows[0],
                    f"Usage snapshot: {tui.format_duration(now - 1000)} ago",
                )
                self.assertEqual(compact.rows[1:], historical[1:])
        with patch.object(
            task_registry, "registry_directory", side_effect=FileNotFoundError
        ):
            self.assertEqual(monitor.quota_view(1000), monitor.QuotaView())
        self.assertNotIn(
            "CODEX USAGE",
            [row.text for row in tui.lines(monitor.Snapshot((), (), ()), 1000)],
        )

    def test_redraw_forces_snapshot_refresh_and_preserves_view(self):
        screen = Mock()
        screen.getmaxyx.return_value = (10, 100)
        screen.getch.side_effect = [
            tui.curses.KEY_DOWN,
            ord("r"),
            ord("p"),
            ord("R"),
            ord("q"),
        ]
        snap = monitor.Snapshot((), (), ())
        with (
            patch.object(tui.curses, "curs_set"),
            patch.object(monitor, "snapshot", return_value=snap) as snapshot,
            patch.object(
                tui, "draw", side_effect=lambda *a, **k: (a[2], 5, k["horizontal"])
            ) as draw,
        ):
            self.assertEqual(tui.run(screen), 0)
        self.assertEqual(screen.clearok.call_args_list, [unittest.mock.call(True)] * 2)
        self.assertEqual(snapshot.call_count, 3)
        self.assertEqual(
            [call.args[2] for call in draw.call_args_list], [0, 1, 1, 0, 0]
        )
        self.assertEqual(draw.call_args_list[-1].kwargs["prompt"], tui.refresh_prompt())

    def test_footer_background_spans_full_width_in_both_views(self):
        for prompt in (None, tui.refresh_prompt()):
            for width in (32, 100):
                with self.subTest(prompt=prompt is not None, width=width):
                    screen = Mock()
                    screen.getmaxyx.return_value = (24, width)
                    body = [
                        tui.Line("ACTIVE"),
                        tui.Line(tui.RECENT_HEADING),
                        tui.Line("history " * 20),
                    ]
                    tui.draw(screen, body, 0, prompt=prompt)
                    footer_rows = [
                        call.args[0]
                        for call in screen.addnstr.call_args_list
                        if call.args[4] == tui.curses.A_REVERSE
                    ]
                    self.assertTrue(footer_rows)
                    self.assertEqual(footer_rows[-1], 23)
                    self.assertEqual(
                        screen.chgat.call_args_list,
                        [
                            unittest.mock.call(row, 0, -1, tui.curses.A_REVERSE)
                            for row in footer_rows
                        ],
                    )

    def test_footer_resize_between_draw_and_background_is_benign(self):
        screen = Mock()
        screen.getmaxyx.return_value = (10, 80)
        screen.chgat.side_effect = tui.curses.error
        tui.draw(screen, [tui.Line(tui.RECENT_HEADING), tui.Line("done")], 0)
        screen.refresh.assert_called_once()

    def test_footer_fixed_and_quit_only_closes_view(self):
        screen = Mock()
        screen.getmaxyx.return_value = (10, 80)
        screen.getch.return_value = ord("q")
        with (
            patch.object(tui.curses, "curs_set"),
            patch.object(
                monitor, "snapshot", return_value=monitor.Snapshot((), (), ())
            ) as snapshot,
        ):
            self.assertEqual(tui.run(screen), 0)
        snapshot.assert_called_once()
        self.assertTrue(
            any(
                call.args[0] == 9 and "Q Quit" in call.args[2]
                for call in screen.addnstr.call_args_list
            )
        )

    def test_unified_sections_and_confirmed_timestamp(self):
        batch_id = "a" * 32
        snap = monitor.Snapshot(
            (
                monitor.TaskView("live", "inline", "ChatGPT", 100, None, "running"),
                monitor.TaskView("done", "standalone", "Codex", 90, 110, "succeeded"),
            ),
            (
                monitor.BatchView(batch_id, "active-batch", 3, 2, 5, None, 100),
                monitor.BatchView(
                    batch_id, "blocked-batch", 0, 3, 4, "blocked", 111, 111
                ),
                monitor.BatchView(batch_id, "legacy-batch", 0, 3, 4, "unknown", 109),
            ),
            (),
            active_count=4,
        )
        rows = tui.lines(snap, 120)
        separator = next(
            i for i, row in enumerate(rows) if row.text == "RECENT COMPLETIONS"
        )
        active = "\n".join(row.text for row in rows[:separator])
        self.assertIn("ACTIVE", active)
        self.assertNotIn("ACTIVE  (", active)
        self.assertIn("active-batch", active)
        self.assertIn("[3/2/5]", active)
        self.assertIn("ChatGPT", active)
        self.assertNotIn("ChatGPT  ● Working", active)
        self.assertNotIn("BLOCKED", active)
        recent = rows[separator:]
        blocked = next(row for row in recent if "blocked-batch" in row.text)
        self.assertIn(tui.date_label(111), blocked.text)
        self.assertNotIn("ago", blocked.text)
        self.assertEqual(blocked.tone, "warning")
        done = next(row for row in recent if "standalone" in row.text)
        self.assertIn(tui.date_label(110), done.text)
        self.assertNotIn("ago", done.text)
        self.assertIn("✓", done.text)
        self.assertIn("⌛ 20s", done.text)
        self.assertEqual(done.tone, "success")
        legacy = next(row for row in recent if "legacy-batch" in row.text)
        self.assertIn("—", legacy.text)
        self.assertNotIn(tui.date_label(109), legacy.text)
        self.assertNotIn("ago", legacy.text)
        refreshed = tui.lines(snap, 121)
        self.assertEqual(refreshed[separator:], recent)
        self.assertIn(
            "Execution evidence unconfirmed", [row.text.strip() for row in recent]
        )
        clock = time.strftime("%H:%M:%S", time.localtime(111))
        self.assertEqual(tui.title_summary(snap, 120).text(), f"💻{clock} 🤖4")
        # A legacy batch can remain visible even after the 24-hour title window.
        self.assertEqual(
            tui.title_summary(snap, 111 + task_registry.TTL).text(),
            "--:--:-- 🤖4",
        )

    def test_completion_columns_fit_content_and_keep_inventory_labels(self):
        label = "A" * 115
        tasks = (
            monitor.TaskView("p", label, "Codex", 90, 100, "succeeded"),
            monitor.TaskView("p", "short", "ChatGPT", 90, 99, "failed"),
        )
        rows = tui.lines(monitor.Snapshot(tasks, (), ()), 110)
        success, failed = rows[-2:]
        self.assertIn(label, success.text)
        self.assertIn("✓  ⌛ 10s", success.text)
        self.assertIn("✗  ⌛ 9s", failed.text)
        self.assertEqual(
            tui.cell_width(success.text.split("  ·  ")[0]),
            tui.cell_width(failed.text.split("  ·  ")[0]),
        )

    def test_all_inventory_completion_rows_are_available(self):
        tasks = tuple(
            monitor.TaskView("p", f"task {i}", "Codex", 90, 100 + i, "succeeded")
            for i in range(25)
        )
        rows = tui.lines(monitor.Snapshot(tasks, (), ()), 130)
        self.assertEqual(sum("  ·  task " in row.text for row in rows), 25)

    def test_cell_window_handles_wide_characters_and_combining_marks(self):
        text = "a⌛b界e\u0301"
        self.assertEqual(tui.cell_width(text), 7)
        self.assertEqual(tui.cell_window(text, 1, 2), "⌛")
        self.assertEqual(tui.cell_window(text, 2, 2), " b")
        self.assertEqual(tui.cell_window(text, 3, 2), "b ")
        self.assertEqual(tui.cell_window(text, 6, 1), "e\u0301")

    def test_history_viewport_keeps_quota_active_heading_and_footer_fixed(self):
        screen = Mock()
        screen.getmaxyx.return_value = (10, 80)
        fixed = [
            tui.Line("CODEX USAGE"),
            tui.Line("ACTIVE"),
            tui.Line("  fixed worker"),
            tui.Line(tui.RECENT_HEADING),
        ]
        recent = [tui.Line(f"history {i} " + "x" * 95 + "tail") for i in range(10)]
        body = fixed + recent
        result = tui.draw(screen, body, 0)
        self.assertEqual(result, (0, 4, 0))
        first = {call.args[0]: call.args[2] for call in screen.addnstr.call_args_list}
        self.assertEqual(
            first[9], "←/→/↑/↓ Scroll | PgUp/PgDn Page | R Redraw | P Prompt | Q Quit"
        )
        screen.reset_mock()
        result = tui.draw(screen, body, 3, horizontal=8)
        self.assertEqual(result, (3, 4, 8))
        shifted = {call.args[0]: call.args[2] for call in screen.addnstr.call_args_list}
        self.assertEqual([first[i] for i in range(5)], [shifted[i] for i in range(5)])
        self.assertEqual(first[9], shifted[9])
        self.assertEqual(shifted[5], tui.cell_window(recent[3].text, 8, 79))
        screen.reset_mock()
        result = tui.draw(screen, body, 100, horizontal=100)
        self.assertEqual(result, (6, 4, tui.cell_width(recent[-1].text) - 79))
        self.assertTrue(
            any(call.args[2].endswith("tail") for call in screen.addnstr.call_args_list)
        )
        screen.getmaxyx.return_value = (30, 200)
        result = tui.draw(screen, body, 100, horizontal=100)
        self.assertEqual(result[0], 0)
        self.assertEqual(result[2], 0)

    def test_footer_only_advertises_available_history_axes(self):
        fixed = [tui.Line("ACTIVE"), tui.Line(tui.RECENT_HEADING)]
        for history, expected in (
            (["small"], tui.FOOTER),
            (["x" * 100], "←/→ Scroll | " + tui.FOOTER),
            (["small"] * 20, "↑/↓ Scroll | PgUp/PgDn Page | " + tui.FOOTER),
        ):
            with self.subTest(expected=expected):
                screen = Mock()
                screen.getmaxyx.return_value = (10, 80)
                tui.draw(screen, fixed + [tui.Line(line) for line in history], 0)
                self.assertEqual(screen.addnstr.call_args_list[-1].args[2], expected)
        screen = Mock()
        screen.getmaxyx.return_value = (5, 80)
        tui.draw(screen, fixed[:1] * 10 + fixed[1:] + [tui.Line("history")], 0)
        self.assertIn("Resize", screen.addnstr.call_args_list[-1].args[2])

    def test_monitor_horizontal_offset_survives_prompt_and_redraw(self):
        screen = Mock()
        screen.getmaxyx.return_value = (20, 80)
        screen.getch.side_effect = [
            tui.curses.KEY_RIGHT,
            ord("p"),
            tui.curses.KEY_RIGHT,
            ord("p"),
            tui.curses.KEY_LEFT,
            tui.curses.KEY_RIGHT,
            ord("r"),
            ord("q"),
        ]
        snap = monitor.Snapshot((), (), ())
        with (
            patch.object(tui.curses, "curs_set"),
            patch.object(monitor, "snapshot", return_value=snap),
            patch.object(
                tui, "draw", side_effect=lambda *a, **k: (a[2], 5, k["horizontal"])
            ) as draw,
        ):
            self.assertEqual(tui.run(screen), 0)
        self.assertEqual(
            [call.kwargs["horizontal"] for call in draw.call_args_list],
            [0, 4, 4, 4, 4, 0, 4, 4],
        )

    def test_prompt_toggle_uses_refresh_prompt_and_preserves_monitor_offset(self):
        screen = Mock()
        screen.getmaxyx.return_value = (10, 80)
        screen.getch.side_effect = [
            tui.curses.KEY_DOWN,
            ord("p"),
            tui.curses.KEY_DOWN,
            ord("P"),
            ord("q"),
        ]
        snap = monitor.Snapshot((), (), ())
        with (
            patch.object(tui.curses, "curs_set"),
            patch.object(monitor, "snapshot", return_value=snap),
            patch.object(
                tui, "draw", side_effect=lambda *a, **k: (a[2], 5, k["horizontal"])
            ) as draw,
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
        self.assertIn(
            "via the worker access tool, refresh the currently active opt-ins", prompt
        )
        styles = {"heading": 42, "success": 43, "error": 44}
        for feedback, style in (
            ("✅ Copied", 43),
            ("❌ Copy unavailable", 44),
            ("", 44),
        ):
            with self.subTest(feedback=feedback):
                screen.reset_mock()
                tui.draw(screen, [], 0, styles, prompt=prompt, copy_status=feedback)
                calls = screen.addnstr.call_args_list
                rendered = [call.args[2] for call in calls]
                self.assertEqual(rendered[0], tui.PROMPT_HEADING)
                self.assertEqual(calls[0].args[4], 42)
                self.assertEqual(rendered[1], "")
                self.assertEqual(rendered[2:-3], textwrap.wrap(prompt, 79))
                self.assertEqual(rendered[-3:-1], ["", feedback])
                self.assertEqual(calls[-2].args[4], style)
                self.assertIn("P Monitor", rendered[-1])

    def test_prompt_banner_wraps_long_repository_path(self):
        screen = Mock()
        screen.getmaxyx.return_value = (20, 80)
        prompt = 'Read "/home/user/' + "long-repository-" * 8 + 'copy/convention/FOUNDATION.md"'
        tui.draw(screen, [], 0, prompt=prompt)
        rendered = [call.args[2] for call in screen.addnstr.call_args_list]
        self.assertEqual(rendered[2:-3], textwrap.wrap(prompt, 79))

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
            ord("c"),
            ord("p"),
            27,
            ord("["),
            ord("O"),
            ord("c"),
            27,
            ord("["),
            ord("I"),
            27,
            -1,
            ord("c"),
            ord("q"),
        ]
        title = Mock()
        title.enable_focus.return_value = True
        title.copy_prompt.return_value = True
        snap = monitor.Snapshot((), (), ())
        with (
            patch.object(tui.curses, "curs_set"),
            patch.object(tui.curses, "set_escdelay") as delay,
            patch.object(monitor, "snapshot", return_value=snap),
            patch.object(
                tui, "draw", side_effect=lambda *a, **k: (a[2], 5, k["horizontal"])
            ) as draw,
        ):
            self.assertEqual(tui.run(screen, title), 0)
        delay.assert_called_once_with(100)
        title.copy_prompt.assert_called_once_with(tui.refresh_prompt())
        calls = [call.kwargs for call in draw.call_args_list]
        self.assertTrue(
            all(call["prompt"] == tui.refresh_prompt() for call in calls[2:11])
        )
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
            patch.object(
                tui, "draw", side_effect=lambda *a, **k: (a[2], 5, k["horizontal"])
            ) as draw,
        ):
            self.assertEqual(tui.run(screen), 0)
        self.assertEqual(
            draw.call_args_list[2].kwargs["copy_status"], "❌ Copy unavailable"
        )
        self.assertIsNone(draw.call_args_list[3].kwargs["prompt"])

    def test_copy_feedback_expires_and_restarts(self):
        screen = Mock()
        screen.getmaxyx.return_value = (10, 80)
        clock = [0.0]
        events = iter(
            [
                (0, ord("p")),
                (0, ord("c")),
                (4, -1),
                (4, ord("c")),
                (8, -1),
                (9, -1),
                (10, ord("c")),
                (11, 27),
                (11, ord("p")),
                (11, ord("q")),
            ]
        )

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
            patch.object(
                tui, "draw", side_effect=lambda *a, **k: (a[2], 5, k["horizontal"])
            ) as draw,
        ):
            self.assertEqual(tui.run(screen, title), 0)
        self.assertEqual(title.copy_prompt.call_count, 3)
        self.assertEqual(
            [call.kwargs["copy_status"] for call in draw.call_args_list],
            [
                "",
                "",
                "✅ Copied",
                "✅ Copied",
                "✅ Copied",
                "✅ Copied",
                "",
                "✅ Copied",
                "",
                "",
            ],
        )

    def test_title_only_changes_when_needed_and_restores(self):
        output = io.StringIO()
        title = tui.TerminalTitle(output)
        self.assertTrue(title.enable_focus())
        title.update("--:--:-- 🤖0")
        title.update("--:--:-- 🤖0")
        title.update("--:--:-- 🤖1")
        title.close()
        title.close()
        self.assertEqual(
            output.getvalue(),
            "\x1b[?1004h\x1b[22;0t\x1b]0;--:--:-- 🤖0\x07"
            "\x1b]0;--:--:-- 🤖1\x07\x1b[?1004l\x1b[23;0t",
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
        title.update.assert_called_once_with("--:--:-- 🤖0")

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
        self.assertEqual(
            tui.TitleSummary(2, 102).text(notice.pending), f"🔔︎{clock} 🤖2"
        )
        self.assertEqual(tui.TitleSummary(2, 102).text(), f"💻{clock} 🤖2")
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
