"""Contract tests for the terminal title, independent of its implementation."""

import io
import re
import unittest
from unittest.mock import Mock, patch

from few_chat2agent.client import monitor
from few_chat2agent.client.cli import monitor as tui
from few_chat2agent.worker.engines import handoff_config as config


class Terminal(io.StringIO):
    def isatty(self):
        return True


def titles(output):
    return re.findall(r"\x1b\]0;([^\x07]*)\x07", output)


class MonitorTitleContractTests(unittest.TestCase):
    def test_title_configuration_is_strict_and_not_frozen(self):
        base = dict(type="few-chat2agent.config", version=2)
        default = config.validate(base)
        expected = dict(enabled=True, completions=True, working=True, quota=True)
        self.assertEqual(config.serialize(default)["monitor"], {"title": expected})
        for name in expected:
            overridden = config.validate(dict(base, monitor={"title": {name: False}}))
            self.assertEqual(
                config.serialize(overridden)["monitor"],
                {"title": dict(expected, **{name: False})},
            )
            self.assertEqual(
                config.serialize_execution(overridden),
                config.serialize_execution(default),
            )
            for invalid in (0, 1, None, "false", [], {}):
                with self.subTest(name=name, invalid=invalid):
                    with self.assertRaises(ValueError):
                        config.validate(dict(base, monitor={"title": {name: invalid}}))
        for invalid in (
            None,
            True,
            {"unexpected": True},
            {"title": True},
            {"title": {"unexpected": True}},
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                config.validate(dict(base, monitor=invalid))

    def test_unread_completions_are_counted_once_until_focus_returns(self):
        screen = Mock()
        screen.getmaxyx.return_value = (10, 80)
        out = Terminal()
        title = tui.TerminalTitle(out)
        old = monitor.TaskView("p", "old", "Codex", 80, 90, "succeeded")
        # Even indistinguishable confirmed rows count as two occurrences.
        twin = monitor.TaskView("p", "same", "ChatGPT", 99, 102, "failed")
        batch = monitor.BatchView("b", "p", 0, 2, 2, "succeeded", 105, 107)
        enriched = monitor.BatchView(
            "b",
            "p",
            0,
            2,
            2,
            "succeeded",
            105,
            107,
            submitted=98,
            pending=0,
            unknown=0,
            accepted=2,
        )
        legacy = monitor.BatchView("old", "p", 0, 1, 1, "unknown", 107)

        def snap(tasks, batches=(), count=0):
            return monitor.Snapshot(tasks, batches, (), active_count=count)

        snapshots = (
            snap((old,), count=1),
            snap((old, twin, twin)),
            snap((twin, old, twin)),
            monitor.Snapshot((), (), ("Control plane unavailable",), active_count=None),
            snap((old, twin, twin), (batch, legacy)),
            snap((old, twin, twin), (enriched, legacy)),
            snap((old, twin, twin), (enriched, legacy)),
        )
        keys = (591, -1, -1, -1, 591, 590, ord("q"))
        step = 0

        def getch():
            nonlocal step
            key = keys[step]
            step += 1
            return key

        screen.getch.side_effect = getch
        with (
            patch.object(tui.curses, "curs_set"),
            patch.object(
                tui.curses,
                "keyname",
                side_effect=lambda key: b"kxOUT" if key == 591 else b"kxIN",
            ),
            patch.object(tui, "draw", return_value=(0, 5, 0)),
            patch.object(monitor, "snapshot", side_effect=lambda: snapshots[step]),
            patch.object(tui.time, "monotonic", side_effect=lambda: step * 2),
            patch.object(tui.time, "time", side_effect=iter(range(100, 150))),
        ):
            self.assertEqual(tui.run(screen, title), 0)
        title.close()
        self.assertEqual(
            titles(out.getvalue()),
            ["🤖1", "🔔2 🤖0", "🔔2 🤖?", "🔔3 🤖0", "🤖0"],
        )

    def test_preferences_control_only_title_and_focus_not_clipboard(self):
        base = dict(type="few-chat2agent.config", version=2)
        cases = (
            ({}, ["🤖2 🕒82% 📅96%"], True),
            ({"enabled": False}, [], False),
            ({"completions": False}, ["🤖2 🕒82% 📅96%"], False),
            ({"working": False}, ["🕒82% 📅96%"], True),
            ({"quota": False}, ["🤖2"], True),
            ({"completions": False, "working": False, "quota": False}, [], False),
        )
        snapshot = monitor.Snapshot(
            (), (), (), monitor.QuotaView(title=("🕒82%", "📅96%")), active_count=2
        )
        for options, expected, focus in cases:
            with self.subTest(options=options):
                settings = config.validate(dict(base, monitor={"title": options}))
                screen = Mock()
                screen.getmaxyx.return_value = (10, 80)
                screen.getch.side_effect = [ord("p"), ord("c"), ord("q")]
                out = Terminal()
                with (
                    patch.object(config, "load", return_value=settings),
                    patch.object(tui.sys, "stdin", Terminal()),
                    patch.object(tui.sys, "stdout", out),
                    patch.object(
                        tui,
                        "public_command",
                        return_value=("few-chat2agent", "monitor"),
                    ),
                    patch.object(tui, "refresh_prompt", return_value="fixture prompt"),
                    patch.object(tui.curses, "curs_set"),
                    patch.object(
                        tui.curses,
                        "wrapper",
                        side_effect=lambda fn, *args, **kwargs: fn(
                            screen, *args, **kwargs
                        ),
                    ),
                    patch.object(tui, "draw", return_value=(0, 5, 0)),
                    patch.object(monitor, "snapshot", return_value=snapshot),
                ):
                    self.assertEqual(tui.main([]), 0)
                data = out.getvalue()
                self.assertEqual(titles(data), expected)
                self.assertEqual("\x1b[?1004h" in data, focus)
                self.assertEqual("\x1b[?1004l" in data, focus)
                self.assertIn("\x1b]52;c;", data)
                if not expected:
                    self.assertNotIn("\x1b[22;0t", data)
                    self.assertNotIn("\x1b[23;0t", data)
