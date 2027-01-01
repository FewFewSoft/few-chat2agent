"""Compact work row rendering and viewport contracts."""

import unittest
from unittest.mock import Mock, patch

from few_chat2agent.client import monitor
from few_chat2agent.client.cli import monitor as tui


class MonitorPromptContractTests(unittest.TestCase):
    def test_omit_prompts_for_active_and_recent_batch_and_standalone(self):
        prompt = "Read AGENTS.md first\n" + "X" * 450 + "\tEND\x1b"
        active = monitor.BatchView(
            "a" * 32, "/home/fixture/p", 1, 0, 2, None, 100, prompt=prompt
        )
        recent = monitor.BatchView(
            "b" * 32, "/home/fixture/p", 0, 2, 2, "succeeded", 100, 105, prompt=prompt
        )
        task = monitor.TaskView(
            "/home/fixture/p",
            "bounded label",
            "Codex",
            90,
            106,
            "succeeded",
            prompt=prompt,
        )
        running = monitor.TaskView(
            "/home/fixture/p",
            "bounded label",
            "Codex",
            90,
            None,
            "running",
            prompt=prompt,
        )
        with patch.dict("os.environ", {"HOME": "/home/fixture"}):
            lines = [
                row.text
                for row in tui.lines(
                    monitor.Snapshot((task, running), (active, recent), ()), 110
                )
            ]
        split = lines.index(tui.RECENT_HEADING)
        active_rows, recent_rows = lines[:split], lines[split + 1 :]
        index = next(i for i, line in enumerate(active_rows) if "◆ Batch" in line)
        self.assertEqual(active_rows[index], "  ◆ Batch    ~/p  ·  " + "a" * 12)
        self.assertEqual(active_rows[index + 1], "    " + tui.progress(active))
        self.assertEqual(
            len([line for line in active_rows if line.startswith("  ")]), 3
        )
        self.assertEqual(len(recent_rows), 2)
        self.assertTrue(all(line.endswith("  ~/p") for line in recent_rows))
        self.assertFalse(
            any(
                "bounded label" in line or "Read AGENTS.md" in line or "\x1b" in line
                for line in lines
            )
        )

    def test_active_batch_without_verified_prompt_has_no_extra_line(self):
        batch = monitor.BatchView("a" * 32, "p", 0, 0, 2, None, 100, prompt=None)
        lines = [
            line.text for line in tui.lines(monitor.Snapshot((), (batch,), ()), 110)
        ]
        index = next(i for i, line in enumerate(lines) if "◆ Batch" in line)
        self.assertEqual(lines[index + 1], "    " + tui.progress(batch))
        self.assertEqual(lines[index + 2], "")

    def test_active_only_overflow_scrolls_without_moving_headings(self):
        screen = Mock()
        screen.getmaxyx.return_value = (12, 80)
        long = "  [1/2/5] " + "X" * 150 + "TAIL"
        body = [
            tui.Line("CODEX USAGE"),
            tui.Line("quota"),
            tui.Line("ACTIVE"),
            tui.Line(long),
            tui.Line(tui.RECENT_HEADING),
            tui.Line("short"),
        ]
        result = tui.draw(screen, body, 0, horizontal=999)
        self.assertEqual(result[2], tui.cell_width(long) - 79)
        rendered = {
            call.args[0]: call.args[2] for call in screen.addnstr.call_args_list
        }
        self.assertEqual(rendered[1], "CODEX USAGE")
        self.assertEqual(rendered[2], "quota")
        self.assertEqual(rendered[3], "ACTIVE")
        self.assertTrue(rendered[4].endswith("TAIL"))
        self.assertEqual(rendered[5], tui.RECENT_HEADING)
        self.assertEqual(rendered[11], "←/→ Scroll | R Redraw | P Prompt | Q Quit")

    def test_prompt_footer_navigation_only_when_needed(self):
        screen = Mock()
        screen.getmaxyx.return_value = (20, 100)
        tui.draw(screen, [], 0, prompt="short")
        self.assertEqual(
            screen.addnstr.call_args_list[-1].args[2],
            "R Redraw | Esc/P Monitor | C Copy | Q Quit",
        )
        screen.reset_mock()
        tui.draw(screen, [], 0, prompt="long " * 1000)
        self.assertEqual(
            screen.addnstr.call_args_list[-1].args[2],
            "↑/↓ Scroll | PgUp/PgDn Page | R Redraw | Esc/P Monitor | C Copy | Q Quit",
        )
