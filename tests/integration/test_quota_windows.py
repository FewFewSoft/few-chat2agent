"""Synthetic quota display, cache migration and recovery compatibility."""

import json
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

from isolated_tests import require_isolation

from few_chat2agent.integrations.codex import quota_display as codex_notice
from few_chat2agent.orchestration.recovery.quota_recovery import QuotaReset, quota_reset

NOW = 1800000000


def window(minutes, used=20, reset=NOW + 30):
    return dict(window_minutes=minutes, used_percent=used, resets_at=reset)


def event(stamp, **limits):
    return dict(
        type="event_msg",
        timestamp=datetime.fromtimestamp(stamp, UTC).isoformat(),
        payload=dict(type="token_count", rate_limits=dict(limit_id="codex", **limits)),
    )


class QuotaWindowTests(unittest.TestCase):
    def setUp(self):
        require_isolation()
        fixture = tempfile.TemporaryDirectory()
        self.addCleanup(fixture.cleanup)
        self.home = Path(fixture.name)
        self.cache = self.home / "cache.json"
        self.log = self.home / "sessions" / "fixture.jsonl"
        self.log.parent.mkdir()

    def write_events(self, *rows):
        self.log.write_text("".join(json.dumps(row) + "\n" for row in rows))

    def reminder(self, now=NOW):
        with patch.object(codex_notice.time, "time", return_value=now):
            return codex_notice.quota_reminder(self.home, self.cache)

    def write_cache(self, record):
        self.cache.write_text(json.dumps(dict(home=str(self.home), **record)))
        self.cache.chmod(0o600)

    def test_plus_prolite_and_unknown_reordered_windows(self):
        self.write_events(
            event(
                NOW - 3,
                plan_type="plus",
                primary=window(300, 10),
                secondary=window(10080, 40),
            )
        )
        lines = self.reminder()
        self.assertIn("5-hour: 90% remaining", lines[1])
        self.assertIn("weekly: 60% remaining", lines[2])
        self.write_events(
            event(
                NOW - 2, plan_type="prolite", primary=window(10080, 45), secondary=None
            )
        )
        lines = self.reminder()
        self.assertEqual(len(lines), 2)
        self.assertIn("weekly: 55% remaining", lines[1])
        self.assertEqual(json.loads(self.cache.read_text())["plan_type"], "prolite")
        self.write_events(
            event(
                NOW - 1,
                plan_type="future",
                primary=window(10080),
                secondary=window(17, 30),
            )
        )
        lines = self.reminder()
        self.assertIn("17-minute: 70% remaining", lines[1])
        self.assertIn("weekly: 80% remaining", lines[2])
        self.log.unlink()
        self.assertEqual(self.reminder(), lines)
        self.assertEqual(
            self.reminder(NOW + 30), ("Usage snapshot: 31s ago (expired)",)
        )

    def test_unversioned_cache_refused_and_plan_change_tombstone(self):
        legacy = dict(stamp=NOW - 30, windows=[[10, NOW + 1000], [20, NOW + 10000]])
        self.write_cache(legacy)
        before = self.cache.read_bytes()
        self.assertEqual(self.reminder(), codex_notice.QUOTA_UNAVAILABLE)
        self.assertIsNone(codex_notice.read_quota_cache(self.cache, self.home, NOW))
        self.assertEqual(self.cache.read_bytes(), before)
        self.write_events(
            event(
                NOW - 30,
                plan_type="plus",
                primary=window(300, 10, NOW + 1000),
                secondary=window(10080, 20, NOW + 10000),
            )
        )
        self.assertIn("5-hour: 90% remaining", self.reminder()[1])
        self.assertEqual(json.loads(self.cache.read_text())["version"], 1)
        self.write_events(
            event(NOW - 1, plan_type="prolite", primary=None, secondary=None)
        )
        self.assertEqual(self.reminder(), codex_notice.QUOTA_UNAVAILABLE)
        record = json.loads(self.cache.read_text())
        self.assertEqual((record["plan_type"], record["windows"]), ("prolite", []))
        self.write_events(event(NOW - 2, plan_type="plus", primary=window(300)))
        self.assertEqual(self.reminder(), codex_notice.QUOTA_UNAVAILABLE)
        self.write_events(event(NOW, plan_type="prolite", primary=window(10080)))
        self.assertIn("weekly: 80% remaining", self.reminder()[1])

    def test_plan_change_without_cache_and_malformed_windows(self):
        old = event(NOW - 10, plan_type="plus", primary=window(300))
        for malformed in (
            window(True),
            window(300.0),
            window(0),
            window(300, True),
            window(300, float("nan")),
            window(300, -1),
            window(300, 101),
            window(300, reset=NOW - 1),
            window(300, reset=NOW + 18001),
            window(300, reset=float("inf")),
            {"window_minutes": 300},
        ):
            with self.subTest(malformed=malformed):
                self.cache.unlink(missing_ok=True)
                self.write_events(
                    old, event(NOW, plan_type="prolite", primary=malformed)
                )
                self.assertEqual(self.reminder(), codex_notice.QUOTA_UNAVAILABLE)
        self.cache.unlink()
        self.write_events(event(NOW, primary=window(300), secondary=window(300, 30)))
        self.assertEqual(self.reminder(), codex_notice.QUOTA_UNAVAILABLE)
        self.write_events(event(NOW, primary=window(300), secondary=window(300)))
        self.assertEqual(len(self.reminder()), 2)

    def test_recent_plan_observation_survives_log_disappearance(self):
        self.write_events(
            event(NOW - 10, plan_type="plus", primary=window(300)),
            event(NOW - 1, plan_type="plus", primary=None),
        )
        self.assertIn("5-hour: 80% remaining", self.reminder()[1])
        self.write_events(event(NOW - 5, plan_type="prolite", primary=window(10080)))
        self.assertEqual(self.reminder(), codex_notice.QUOTA_UNAVAILABLE)
        self.log.unlink()
        self.assertEqual(self.reminder(), codex_notice.QUOTA_UNAVAILABLE)

    def test_cache_integrity_freshness_and_provenance(self):
        good = dict(
            type="few-chat2agent.quota-cache",
            version=1,
            stamp=NOW - 10,
            observed_at=NOW - 10,
            plan_type=None,
            windows=[[10080, 20, NOW + 10000]],
        )
        for bad in (
            dict(good, version=True),
            dict(good, version=2),
            dict(good, type="few-chat2agent.model-cache"),
            {key: value for key, value in good.items() if key != "type"},
            dict(good, version=99),
            dict(good, stamp=NOW + 1),
            dict(good, plan_type=[]),
            dict(good, windows=[[300, 20, NOW + 30000]]),
            dict(good, windows=[[300, 20, NOW + 100], [300, 30, NOW + 100]]),
        ):
            self.write_cache(bad)
            before = self.cache.read_bytes()
            self.assertEqual(self.reminder(), codex_notice.QUOTA_UNAVAILABLE)
            self.assertEqual(self.cache.read_bytes(), before)
        self.write_cache(good)
        self.assertIn("weekly: 80% remaining", self.reminder()[1])
        self.assertEqual(self.reminder(NOW + 890), ("Usage snapshot: 15m ago (stale)",))
        self.cache.chmod(0o644)
        self.assertEqual(self.reminder(), codex_notice.QUOTA_UNAVAILABLE)
        self.write_cache(good)
        record = json.loads(self.cache.read_text())
        record["home"] = str(self.home / "other")
        self.cache.write_text(json.dumps(record))
        self.assertEqual(self.reminder(), codex_notice.QUOTA_UNAVAILABLE)
        record["home"] = str(self.home)
        self.cache.write_text(json.dumps(record)[:-1] + ',"version":2}')
        self.assertEqual(self.reminder(), codex_notice.QUOTA_UNAVAILABLE)

    def test_automatic_recovery_validates_supported_exhausted_windows(self):
        five = window(300, 100)
        weekly = window(10080, 20)
        five_reset = QuotaReset(((300, NOW + 30),))
        weekly_reset = QuotaReset(((10080, NOW + 30),))
        both = QuotaReset(((300, NOW + 30), (10080, NOW + 30)))
        for primary, secondary, expected in (
            (five, weekly, five_reset),
            (weekly, five, five_reset),
            (window(10080, 100), None, weekly_reset),
            (five, None, None),
            (five, window(17), None),
            (window(17, 100), weekly, None),
            (five, window(10080, 100), both),
            (five, window(10080, True), None),
            (dict(five, resets_at=float(NOW + 30)), weekly, None),
        ):
            with self.subTest(primary=primary, secondary=secondary):
                limits = dict(limit_id="codex", primary=primary, secondary=secondary)
                self.assertEqual(quota_reset(limits, NOW), expected)

    def test_blocking_window_label_and_latest_deadline(self):
        for five, weekly, label in (
            (NOW + 20, NOW + 30, "7-day"),
            (NOW + 30, NOW + 20, "5-hour"),
            (NOW + 30, NOW + 30, "5-hour and 7-day"),
        ):
            evidence = quota_reset(
                dict(
                    limit_id="codex",
                    primary=window(300, 100, five),
                    secondary=window(10080, 100, weekly),
                ),
                NOW,
            )
            self.assertEqual(evidence.deadline, max(five, weekly))
            self.assertEqual(evidence.label, label)
