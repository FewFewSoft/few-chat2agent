"""Contract for the user-facing monitor usage snapshot heading."""

import unittest

from few_chat2agent.shared.contracts.monitor import format_quota
from few_chat2agent.shared.contracts.quota import (
    Availability,
    Observation,
    Window,
    rows,
)


class UsageSnapshotContractTests(unittest.TestCase):
    def test_same_heading_for_fresh_stale_and_expired_snapshots(self):
        stamp = 100000
        ages = (
            (0, "0s"),
            (155, "2m"),
            (1044, "17m"),
            (4331, "1h"),
            (187263, "2d"),
        )
        for age, expected in ages:
            now = stamp + age
            for status, expired in (
                (Availability.AVAILABLE, False),
                (Availability.STALE, False),
                (Availability.STALE, True),
            ):
                with self.subTest(age=age, status=status, expired=expired):
                    observation = Observation(
                        status,
                        (Window("weekly", "Codex weekly", 4, title_icon="📅"),),
                        stamp,
                        expired=expired,
                    )
                    view = format_quota(observation, now, "CODEX")
                    self.assertEqual(
                        view.rows,
                        (
                            f"⏳ Usage snapshot: {expected} ago",
                            "Codex weekly: 96% remaining",
                        ),
                    )
                    self.assertEqual(view.status, status)
                    self.assertEqual(view.title, ("📅96%",))

    def test_expired_reset_preserves_last_known_percentage_not_suffix(self):
        observation = Observation(
            Availability.AVAILABLE,
            (Window("weekly", "Codex weekly", 4, 100060, "📅"),),
            100000,
        )
        view = format_quota(observation, 101044, "CODEX")
        self.assertEqual(
            view.rows,
            (
                "⏳ Usage snapshot: 17m ago",
                "Codex weekly: 96% remaining · reset elapsed",
            ),
        )
        self.assertEqual(view.status, Availability.STALE)

    def test_only_monitor_snapshot_age_uses_one_unit(self):
        stamp = 100000
        now = stamp + 155
        observation = Observation(
            Availability.AVAILABLE,
            (Window("weekly", "Codex weekly", 4, now + 4331),),
            stamp,
        )
        self.assertEqual(
            format_quota(observation, now, "CODEX").rows,
            (
                "⏳ Usage snapshot: 2m ago",
                "Codex weekly: 96% remaining · resets in 1h 12m",
            ),
        )
        self.assertEqual(
            rows(observation, now),
            (
                "Usage snapshot: 2m 35s ago",
                "Codex weekly: 96% remaining · resets in 1h 12m",
            ),
        )
