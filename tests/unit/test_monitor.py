"""Read-only projection and terminal monitor tests using fixtures only."""

import base64
import io
import os
import textwrap
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from few_chat2agent.client import monitor
from few_chat2agent.client.cli import monitor as tui
from few_chat2agent.server.orchestration import quota_view as quota_projection
from few_chat2agent.shared.contracts.monitor import TTL
from few_chat2agent.worker.engines.codex import quota_display


class MonitorTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(
            patch.object(
                quota_projection.handoff_config,
                "load",
                return_value=quota_projection.handoff_config.Settings(),
            )
        )

    def test_snapshot_uses_only_service_and_fails_closed(self):
        from few_chat2agent.client.transport import ClientError

        with patch("few_chat2agent.client.transport.Client") as client:
            read = client.return_value.read
            read.return_value.model_dump.return_value = dict(
                type="few-chat2agent.monitor",
                version=2,
                tasks=[],
                batches=[],
                errors=[],
                quota=dict(
                    rows=[],
                    title=[],
                    engine="",
                    status=monitor.Availability.UNAVAILABLE.value,
                ),
                active_count=0,
            )
            self.assertEqual(monitor.snapshot(), monitor.Snapshot((), (), ()))
            read.assert_called_once_with("/v1/monitor")
            read.return_value.model_dump.return_value["version"] = 1
            unavailable = monitor.Snapshot(
                (), (), ("Control plane unavailable",), active_count=None
            )
            self.assertEqual(monitor.snapshot(), unavailable)
            read.side_effect = ClientError("Disconnected")
            self.assertEqual(monitor.snapshot(), unavailable)
            self.assertEqual(tui.title_summary(unavailable, 100).text(), "🤖?")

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

        with (
            patch.dict(os.environ, {"CODEX_HOME": "/fixture/codex"}),
            patch.object(
                quota_display, "read_quota_cache", return_value=cached
            ) as read,
            patch.object(quota_display, "quota_observations") as scan,
            patch.object(quota_display, "write_quota_cache") as write,
        ):
            quota = quota_projection.quota_view(now, Path("/fixture"))
        rows = quota.rows
        self.assertEqual(quota.title, ("🕒72%", "📅38%"))
        read.assert_called_once_with(
            Path("/fixture/quota.json"), Path("/fixture/codex"), now
        )
        scan.assert_not_called()
        write.assert_not_called()
        original = quota_display.format_quota_snapshot(cached[:3], now)
        self.assertEqual(rows[1:], original[1:])
        self.assertEqual(rows[0], "⏳ Usage snapshot: 50s ago")
        snap = monitor.Snapshot((), (), (), quota)
        self.assertEqual(tui.title_summary(snap, now).text(), "🤖0 🕒72% 📅38%")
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
                    patch.object(
                        quota_display,
                        "read_quota_cache",
                        return_value=(1000, "fixture", windows, 1000),
                    ),
                ):
                    quota = quota_projection.quota_view(now, Path("/fixture"))
                    snap = monitor.Snapshot((), (), (), quota)
                    self.assertEqual(
                        tui.title_summary(snap, now).text(), "🤖0" + suffix
                    )
                    self.assertEqual(
                        tui.title_summary(snap, now).text(1),
                        "🔔1 🤖0" + suffix,
                    )

    def test_quota_monitor_keeps_historical_but_broadcast_hides_percentages(self):
        formatter = quota_display.format_quota_snapshot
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
                    patch.object(
                        quota_display,
                        "read_quota_cache",
                        return_value=(*snapshot, 1000),
                    ),
                ):
                    compact = quota_projection.quota_view(now, Path("/fixture"))
                self.assertEqual(
                    compact.rows[0],
                    "⏳ Usage snapshot: 15m ago"
                    if now == 1900
                    else "⏳ Usage snapshot: 16m ago",
                )
                self.assertEqual(compact.rows[1:], historical[1:])
        with patch.object(quota_display, "read_quota_cache", return_value=None):
            self.assertEqual(
                quota_projection.quota_view(1000, Path("/fixture")), monitor.QuotaView()
            )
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
                monitor.BatchView(
                    batch_id,
                    "active-batch",
                    1,
                    2,
                    5,
                    None,
                    100,
                    submitted=50,
                    pending=2,
                    unknown=0,
                ),
                monitor.BatchView(
                    batch_id,
                    "blocked-batch",
                    0,
                    4,
                    4,
                    "blocked",
                    111,
                    111,
                    submitted=50,
                    accepted=2,
                ),
                monitor.BatchView(batch_id, "legacy-batch", 0, 3, 4, "unknown", 109),
            ),
            (),
            active_count=2,
        )
        rows = tui.lines(snap, 120)
        separator = next(
            i for i, row in enumerate(rows) if row.text == "RECENT COMPLETIONS"
        )
        active = "\n".join(row.text for row in rows[:separator])
        self.assertIn("ACTIVE", active)
        self.assertNotIn("ACTIVE  (", active)
        self.assertIn("active-batch", active)
        self.assertIn("████████▓▓▓▓░░░░░░░░  🔄 1 ✅ 2 🕒 2  ⏳ Started 1m ago", active)
        self.assertNotIn("❓", active)
        self.assertNotIn(batch_id[:12], active)
        self.assertIn("⏳ Started 20s ago", active)
        self.assertIn("ChatGPT", active)
        self.assertNotIn("ChatGPT  ● Working", active)
        self.assertNotIn("BLOCKED", active)
        recent = rows[separator:]
        blocked = next(row for row in recent if "blocked-batch" in row.text)
        self.assertIn(tui.date_label(111), blocked.text)
        self.assertNotIn("ago", blocked.text)
        self.assertEqual(blocked.tone, "warning")
        self.assertIn("BLOCKED    ❌ 2/4  ⌛ 1m 1s", blocked.text)
        done = next(row for row in recent if row.text.endswith("  done"))
        self.assertIn(tui.date_label(110), done.text)
        self.assertNotIn("ago", done.text)
        self.assertIn("SUCCEEDED  ✅ 1/1", done.text)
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
        self.assertEqual(tui.title_summary(snap, 120).text(), "🤖2")
        # A legacy batch can remain visible even after the 24-hour title window.
        self.assertEqual(
            tui.title_summary(snap, 111 + TTL).text(),
            "🤖2",
        )

    def test_progress_unknown_and_missing_origins_preserve_order(self):
        batch = monitor.BatchView(
            "hidden",
            "queued",
            0,
            0,
            2,
            None,
            100,
            submitted=10,
            pending=1,
            unknown=1,
        )
        legacy = monitor.BatchView("old", "legacy", 1, 0, 2, None, 90)
        task = monitor.TaskView("missing", "", "Codex", None, None, "pending")
        snapshot = monitor.Snapshot(
            (task,), (legacy, batch), ("Unconfirmed execution for hidden",)
        )
        lines = [row.text for row in tui.lines(snapshot, 3671)]
        active = lines[lines.index("ACTIVE") + 1 : lines.index(tui.RECENT_HEADING)]
        self.assertIn("queued", active[0])
        self.assertTrue(active[1].endswith("🔄 0 ✅ 0 🕒 1 ❓ 1  ⏳ Started 1h ago"))
        self.assertIn("legacy", active[2])
        self.assertTrue(active[3].endswith("🔄 1 ✅ 0 🕒 ?"))
        self.assertIn("missing", active[4])
        self.assertNotIn("Started", active[4])
        self.assertNotIn("hidden", "\n".join(lines))
        self.assertIn("! Unconfirmed execution", lines)

    def test_history_acceptance_duration_and_absent_evidence(self):
        tasks = (
            monitor.TaskView("first", "", "Codex", None, 100, "failed"),
            monitor.TaskView("second", "", "ChatGPT", 101, 101, "warning"),
        )
        batches = (
            monitor.BatchView(
                "b",
                "third",
                0,
                2,
                2,
                "warning",
                4000,
                4001.9,
                submitted=100,
                accepted=2,
            ),
            monitor.BatchView("old", "legacy", 0, 2, 2, "succeeded", 90, 99),
        )
        history = tui.lines(monitor.Snapshot(tasks, batches, ()), 4100)[-4:]
        self.assertEqual(
            [row.text.split()[-1] for row in history],
            ["third", "second", "first", "legacy"],
        )
        self.assertIn("✅ 2/2  ⌛ 1h 5m", history[0].text)
        self.assertIn("✅ 1/1  ⌛ 0s", history[1].text)
        self.assertIn("❌ 0/1", history[2].text)
        self.assertNotIn("⌛", history[2].text)
        self.assertNotIn("⌛", history[3].text)
        self.assertNotIn("✅", history[3].text)
        self.assertNotIn("❌", history[3].text)

    def test_project_paths_are_shortened_only_for_display(self):
        home = "/home/fixture"
        inside = home + "/project"
        outside = home + "-other/project"
        relative = "relative/project"
        projects = ", ".join((inside, outside, relative, home))
        tasks = (
            monitor.TaskView(inside, "", "Codex", 90, None, "running"),
            monitor.TaskView(inside, inside, "Codex", 90, 100, "succeeded"),
            monitor.TaskView(outside, "", "Codex", 90, 100, "failed"),
            monitor.TaskView(home, "", "ChatGPT", 90, None, "running"),
        )
        batches = (
            monitor.BatchView("a" * 32, projects, 1, 0, 1, None, 90),
            monitor.BatchView("b" * 32, projects, 0, 1, 1, "succeeded", 100, 100),
        )
        snapshot = monitor.Snapshot(tasks, batches, ())
        with patch.dict(os.environ, {"HOME": home}):
            rendered = tui.lines(snapshot, 110)
        separator = next(
            i for i, row in enumerate(rendered) if row.text == "RECENT COMPLETIONS"
        )
        active = [row.text for row in rendered[:separator]]
        recent = [row.text for row in rendered[separator:]]
        expected = ", ".join(("~/project", outside, relative, "~"))
        self.assertTrue(any("◆ Batch    " + expected in row for row in active))
        self.assertTrue(any("◆ Batch" in row and expected in row for row in recent))
        self.assertTrue(any("Codex    ~/project  ⏳" in row for row in active))
        self.assertTrue(any("ChatGPT  ~  ⏳" in row for row in active))
        self.assertTrue(any(row.endswith("  ~/project") for row in recent))
        self.assertTrue(any(outside in row for row in recent))
        self.assertEqual(snapshot.tasks[0].project, inside)
        self.assertEqual(snapshot.batches[0].projects, projects)

    def test_completion_columns_fit_content_without_notice_labels(self):
        label = "A" * 115
        tasks = (
            monitor.TaskView("p", label, "Codex", 90, 100, "succeeded"),
            monitor.TaskView("p", "short", "ChatGPT", 90, 99, "failed"),
        )
        rows = tui.lines(monitor.Snapshot(tasks, (), ()), 110)
        success, failed = rows[-2:]
        self.assertNotIn(label, success.text)
        self.assertNotIn("short", failed.text)
        self.assertIn("SUCCEEDED  ✅ 1/1  ⌛ 10s", success.text)
        self.assertIn("FAILED     ❌ 0/1  ⌛ 9s", failed.text)
        self.assertEqual(
            tui.cell_width(success.text.removesuffix("p")),
            tui.cell_width(failed.text.removesuffix("p")),
        )

    def test_all_inventory_completion_rows_are_available(self):
        tasks = tuple(
            monitor.TaskView("p", f"task {i}", "Codex", 90, 100 + i, "succeeded")
            for i in range(25)
        )
        rows = tui.lines(monitor.Snapshot(tasks, (), ()), 130)
        self.assertEqual(sum(row.text.endswith("  p") for row in rows), 25)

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
        self.assertEqual(
            [first[i] for i in (0, 1, 2, 4)], [shifted[i] for i in (0, 1, 2, 4)]
        )
        self.assertEqual(shifted[3], tui.cell_window(fixed[2].text, 8, 79))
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
                self.assertEqual(
                    rendered[-1], "R Redraw | Esc/P Monitor | C Copy | Q Quit"
                )

    def test_prompt_banner_wraps_long_repository_path(self):
        screen = Mock()
        screen.getmaxyx.return_value = (20, 80)
        prompt = (
            'Read "/home/user/'
            + "long-repository-" * 8
            + 'copy/convention/FOUNDATION.md"'
        )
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
        title.update("🤖0")
        title.update("🤖0")
        title.update("🤖1")
        title.close()
        title.close()
        self.assertEqual(
            output.getvalue(),
            "\x1b[?1004h\x1b[22;0t\x1b]0;🤖0\x07\x1b]0;🤖1\x07\x1b[?1004l\x1b[23;0t",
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
        title.update.assert_called_once_with("🤖0")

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
        self.assertEqual(notice.away_since, 100)
        with patch.object(tui.curses, "keyname", return_value=b"kxIN"):
            self.assertTrue(notice.key(590, 102))
        self.assertIsNone(notice.away_since)
