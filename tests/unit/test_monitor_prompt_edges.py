"""Monitor payload and viewport edge cases."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from few_chat2agent.client import monitor
from few_chat2agent.client.cli import monitor as tui
from few_chat2agent.server.orchestration import projection
from few_chat2agent.server.persistence.control_plane import Store
from few_chat2agent.shared.notifications.labels import task_label
from few_chat2agent.worker.engines import handoff_config


class PromptEdges(unittest.TestCase):
    def test_direct_and_escaped_payload_budget(self):
        store = Store(Path(self.enterContext(tempfile.TemporaryDirectory())) / "db")
        settings = handoff_config.serialize_execution(handoff_config.Settings())
        prompts = ["short", "é\n" * 800]
        with store.transaction() as db:
            for index, prompt in enumerate(prompts):
                manifest = dict(
                    type="few-chat2agent.batch-manifest",
                    version=2,
                    tasks=[dict(id="task", project="/fixture", prompt=prompt)],
                )
                store.insert_batch(db, str(index), manifest, settings)
            db.execute("UPDATE submissions SET direct=1")
            db.execute("UPDATE submissions SET started_at=100 WHERE id='0'")
        with patch.object(projection, "quota_view", return_value=monitor.QuotaView()):
            view = projection.monitor(store)
            self.assertEqual([row["started"] for row in view["tasks"]], [100, None])
            self.assertEqual([row["prompt"] for row in view["tasks"]], prompts)
            self.assertEqual(view["tasks"][1]["label"], task_label(prompts[1]))
            full = json.dumps(view, ensure_ascii=False, separators=(",", ":"))
            limit = len(full.encode())
            with patch.object(projection, "LIMIT", limit):
                self.assertEqual(projection.monitor(store), view)
            with patch.object(projection, "LIMIT", limit - 1):
                bounded = projection.monitor(store)
        payload = json.dumps(bounded, ensure_ascii=False, separators=(",", ":"))
        self.assertLess(len(payload.encode()), limit)
        first, second = bounded["tasks"]
        self.assertEqual(first["prompt"], "short")
        self.assertIsNone(second["prompt"])
        self.assertTrue(second["prompt_unavailable"])
        self.assertEqual(bounded["active_count"], view["active_count"])
        lines = tui.lines(
            monitor.Snapshot(
                tuple(monitor.TaskView(**row) for row in bounded["tasks"]), (), ()
            ),
            100,
        )
        self.assertFalse(any("Prompt unavailable" in line.text for line in lines))
        self.assertTrue(any("Codex" in line.text for line in lines))

    def test_notice_controls_and_unread_identity(self):
        label = "A" * 110 + "\r\x00\x9b\x7f\u2028\u2029"
        item = monitor.TaskView("p", label, "ChatGPT", 90, 105, "succeeded")
        snapshot = monitor.Snapshot((item,), (), ())
        self.assertTrue(tui.lines(snapshot, 110)[-1].text.endswith("  p"))
        focus = tui.FocusNotice()
        focus.report(False, 100)
        focus.observe(snapshot, 110)
        updated = monitor.TaskView(
            "p", label, "ChatGPT", 90, 105, "succeeded", prompt="full"
        )
        focus.observe(monitor.Snapshot((updated,), (), ()), 111)
        self.assertEqual(focus.unread, 1)

    def test_active_width_and_resize(self):
        screen = Mock()
        screen.getmaxyx.return_value = (10, 40)
        body = [
            tui.Line("! " + "warning" * 30, "warning"),
            tui.Line("ACTIVE"),
            tui.Line("x" * 70 + "界"),
            tui.Line(tui.RECENT_HEADING),
            tui.Line("done"),
        ]
        self.assertEqual(tui.draw(screen, body, 50, horizontal=100)[2], 33)
        screen.getmaxyx.return_value = (10, 100)
        self.assertEqual(tui.draw(screen, body, 50, horizontal=100)[2], 0)
