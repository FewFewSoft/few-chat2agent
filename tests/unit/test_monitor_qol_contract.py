"""Independent acceptance tests for the agreed Monitor QoL display."""

import time
import unittest
from unittest.mock import patch

from few_chat2agent.client import monitor
from few_chat2agent.client.cli import monitor as tui


class MonitorQolContractTests(unittest.TestCase):
    def test_agreed_monitor_layout(self):
        """Freeze the visible layout, not the renderer's internal helpers."""
        active_batch = monitor.BatchView(
            "active-batch-id",
            "/fixture/few-chat2agent",
            1,
            2,
            5,
            None,
            9900,
            submitted=9270,
            pending=2,
            unknown=0,
        )
        tasks = (
            monitor.TaskView(
                "/fixture/few-sync",
                "hidden objective",
                "Codex",
                9820,
                None,
                "running",
            ),
            monitor.TaskView(
                "/fixture/few-sync",
                "hidden objective",
                "Codex",
                4973,
                5000,
                "succeeded",
            ),
            monitor.TaskView(
                "/fixture/few-sync",
                "hidden objective",
                "Codex",
                3932,
                4000,
                "failed",
            ),
        )
        completed_batches = (
            monitor.BatchView(
                "success-id",
                "/fixture/few-chat2agent",
                0,
                5,
                5,
                "succeeded",
                8500,
                9000,
                submitted=8246,
                accepted=5,
            ),
            monitor.BatchView(
                "warning-id",
                "/fixture/few-sync",
                0,
                5,
                5,
                "warning",
                7600,
                8000,
                submitted=7508,
                accepted=5,
            ),
            monitor.BatchView(
                "partial-id",
                "/fixture/few-sync",
                0,
                5,
                5,
                "partial",
                6600,
                7000,
                submitted=6508,
                accepted=3,
            ),
            monitor.BatchView(
                "aborted-id",
                "/fixture/few-sync",
                0,
                5,
                5,
                "aborted",
                5800,
                6000,
                submitted=5799,
                accepted=2,
            ),
            monitor.BatchView(
                "failed-id",
                "/fixture/few-sync",
                0,
                5,
                5,
                "failed",
                2950,
                3000,
                submitted=2940,
                accepted=0,
            ),
        )
        snapshot = monitor.Snapshot(
            tasks,
            (active_batch, *completed_batches),
            (),
            active_count=2,
        )
        with (
            patch.dict("os.environ", {"HOME": "/fixture"}),
            patch.object(tui.time, "localtime", side_effect=time.gmtime),
        ):
            actual = tuple(line.text for line in tui.lines(snapshot, 10000))
        self.assertEqual(
            actual,
            (
                "",
                "ACTIVE",
                "  ◆ Batch    ~/few-chat2agent",
                "    ████████▓▓▓▓░░░░░░░░  🔄 1 ✅ 2 🕒 2  ⏳ Started 12m ago",
                "  ● Codex    ~/few-sync  ⏳ Started 3m ago",
                "",
                "RECENT COMPLETIONS",
                "  1970-01-01 02:30:00  ◆ Batch  SUCCEEDED  ✅ 5/5  "
                "⌛ 12m 34s  ~/few-chat2agent",
                "  1970-01-01 02:13:20  ◆ Batch  WARNING    ✅ 5/5  "
                "⌛ 8m 12s   ~/few-sync",
                "  1970-01-01 01:56:40  ◆ Batch  PARTIAL    ❌ 3/5  "
                "⌛ 8m 12s   ~/few-sync",
                "  1970-01-01 01:40:00  ◆ Batch  ABORTED    ❌ 2/5  "
                "⌛ 3m 21s   ~/few-sync",
                "  1970-01-01 01:23:20  ● Codex  SUCCEEDED  ✅ 1/1  "
                "⌛ 27s      ~/few-sync",
                "  1970-01-01 01:06:40  ● Codex  FAILED     ❌ 0/1  "
                "⌛ 1m 8s    ~/few-sync",
                "  1970-01-01 00:50:00  ◆ Batch  FAILED     ❌ 0/5  "
                "⌛ 1m       ~/few-sync",
            ),
        )

    def test_active_age_changes_granularity_at_unit_boundaries(self):
        now = 100000
        for elapsed, expected in (
            (0, "0s"),
            (59, "59s"),
            (60, "1m"),
            (3599, "59m"),
            (3600, "1h"),
            (86399, "23h"),
            (86400, "1d"),
            (90061, "1d"),
        ):
            with self.subTest(elapsed=elapsed):
                since = now - elapsed
                snapshot = monitor.Snapshot(
                    (monitor.TaskView("task", "", "Codex", since, None, "running"),),
                    (
                        monitor.BatchView(
                            "id",
                            "batch",
                            0,
                            0,
                            1,
                            None,
                            now,
                            submitted=since,
                            pending=1,
                            unknown=0,
                        ),
                    ),
                    (),
                )
                ages = [
                    row.text.split("⏳ Started ", 1)[1]
                    for row in tui.lines(snapshot, now)
                    if "⏳ Started " in row.text
                ]
                self.assertEqual(ages, [f"{expected} ago", f"{expected} ago"])

    def test_history_durations_are_frozen_and_naturally_formatted(self):
        for elapsed, expected in (
            (0, "0s"),
            (59, "59s"),
            (60, "1m"),
            (61, "1m 1s"),
            (3599, "59m 59s"),
            (3600, "1h"),
            (4122, "1h 8m"),
            (191520, "2d 5h"),
        ):
            with self.subTest(elapsed=elapsed):
                snapshot = monitor.Snapshot(
                    (
                        monitor.TaskView(
                            "task", "", "Codex", 1, 1 + elapsed, "succeeded"
                        ),
                    ),
                    (
                        monitor.BatchView(
                            "id",
                            "batch",
                            0,
                            1,
                            1,
                            "succeeded",
                            1,
                            1 + elapsed,
                            submitted=1,
                            accepted=1,
                        ),
                    ),
                    (),
                )
                now = 200000
                first = tuple(row.text for row in tui.lines(snapshot, now))
                later = tuple(row.text for row in tui.lines(snapshot, now + 600))
                self.assertEqual(first, later)
                for row in first[-2:]:
                    self.assertIn(f"⌛ {expected}", row)
                    self.assertIn("✅ 1/1", row)
                    self.assertNotIn("ago", row)
