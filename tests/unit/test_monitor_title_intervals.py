"""Exercise completion-only titles across two focus intervals."""

import io
import unittest
from unittest.mock import Mock, patch

from few_chat2agent.client import monitor
from few_chat2agent.client.cli import monitor as tui
from few_chat2agent.shared.config.common import TitleSettings


class TitleIntervals(unittest.TestCase):
    def test_restore_on_gain_and_rearm_with_strict_completion_boundary(self):
        screen = Mock()
        screen.getch.side_effect = [591, -1, 590, 591, -1, ord("q")]
        output = io.StringIO()
        title = tui.TerminalTitle(output)
        options = TitleSettings(working=False, quota=False)
        first = monitor.TaskView("p", "one", "Codex", 90, 103, "warning")
        boundary = monitor.TaskView("p", "two", "ChatGPT", 99, 107, "failed")
        active = monitor.TaskView("p", "live", "Codex", 108, None, "running")
        batch = monitor.BatchView("b", "p", 0, 3, 3, "blocked", 99, 109)
        initial = monitor.Snapshot((), (), ())
        recent = monitor.Snapshot((first,), (), ())
        later = monitor.Snapshot((first, boundary, active), (batch,), ())
        with (
            patch.object(tui.curses, "curs_set"),
            patch.object(
                tui.curses, "keyname", side_effect=[b"kxOUT", b"kxIN", b"kxOUT"]
            ),
            patch.object(tui, "draw", return_value=(0, 5, 0)),
            patch.object(
                monitor,
                "snapshot",
                side_effect=[initial, recent, recent, recent, later, later],
            ),
            patch.object(tui.time, "monotonic", side_effect=range(6)),
            patch.object(tui.time, "time", side_effect=range(100, 112)),
        ):
            self.assertEqual(tui.run(screen, title, options), 0)
        title.close()
        self.assertEqual(
            output.getvalue(),
            "\x1b[?1004h\x1b[22;0t\x1b]0;🔔1\x07\x1b[23;0t"
            "\x1b[22;0t\x1b]0;🔔1\x07\x1b[?1004l\x1b[23;0t",
        )
