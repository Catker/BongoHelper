"""Token observation regressions without game access or wall-clock sleeps."""
import unittest

from bongo_tokens import TokenTracker


class TokenTrackerTests(unittest.TestCase):
    def setUp(self):
        self.tracker = TokenTracker()
        self.now = 0.0
        self.wall = 1_700_000_000.0
        self.counts = {"normal": 0, "emote": 90}
        self.observe()

    def observe(self, seconds=1, **counts):
        self.now += seconds
        self.wall += seconds
        self.counts.update(counts)
        return self.tracker.observe(self.counts, self.now, self.wall)

    def advance(self, seconds):
        while seconds:
            step = min(4, seconds)
            self.observe(step)
            seconds -= step

    def snapshot(self, kind="normal"):
        return self.tracker.snapshot(kind, self.now, self.wall)

    def establish_interval(self, seconds=60):
        self.observe(normal=1)
        for quantity in (2, 3):
            self.advance(seconds - 1)
            self.observe(normal=quantity)

    def test_initial_inventory_and_consumption_are_not_replenishments(self):
        self.assertIsNone(self.snapshot()["last_at"])
        self.observe(normal=3)
        detected = self.snapshot()["last_at"]
        self.assertEqual(self.observe(normal=2), [])
        self.assertEqual(self.observe(normal=0), [])
        self.assertEqual(self.snapshot()["last_at"], detected)
        self.assertEqual(self.snapshot()["samples"], 0)

    def test_three_increases_produce_median_interval_and_countdown(self):
        self.observe(normal=1)
        self.advance(59)
        self.observe(normal=2)
        self.assertEqual(self.snapshot()["status"], "learning")
        self.assertEqual(self.snapshot()["samples"], 1)
        self.advance(69)
        self.observe(normal=3)
        result = self.snapshot()
        self.assertEqual(result["status"], "estimating")
        self.assertEqual(result["samples"], 2)
        self.assertEqual(result["remaining"], 65)
        self.assertEqual(result["next_at"], self.wall + 65)
        self.advance(10)
        self.assertEqual(self.snapshot()["remaining"], 55)

    def test_kinds_are_independent_and_batch_gain_is_one_event(self):
        events = self.observe(normal=4, emote=92)
        self.assertEqual([(ev["name"], ev["gain"]) for ev in events],
                         [("normal", 4), ("emote", 2)])
        self.assertEqual(events[0]["before"], 0)
        self.assertEqual(events[0]["after"], 4)
        self.assertEqual(events[0]["at"], self.wall)
        self.assertEqual(self.snapshot()["samples"], 0)
        emote_time = self.snapshot("emote")["last_at"]
        self.observe(normal=5)
        self.assertEqual(self.snapshot("emote")["last_at"], emote_time)
        self.assertEqual(self.snapshot("emote")["gain"], 2)

    def test_unknown_read_retains_time_but_cannot_create_recovery_increase(self):
        self.establish_interval()
        last_at = self.snapshot()["last_at"]
        self.observe(6, normal=None)
        self.assertEqual(self.snapshot()["status"], "loading")
        self.assertEqual(self.snapshot()["last_at"], last_at)
        self.assertEqual(self.observe(normal=6), [])
        self.assertEqual(self.snapshot()["status"], "paused")
        self.advance(59)
        self.observe(normal=7)
        self.assertEqual(self.snapshot()["last_at"], self.wall)
        self.assertEqual(self.snapshot()["samples"], 2)
        self.assertEqual(self.snapshot()["status"], "estimating")

    def test_long_gap_or_backwards_monotonic_clock_requires_new_baseline(self):
        for seconds in (10, -2):
            with self.subTest(seconds=seconds):
                self.tracker = TokenTracker()
                self.counts = {"normal": 0, "emote": 90}
                self.observe()
                self.observe(normal=1)
                last_at = self.snapshot()["last_at"]
                self.assertEqual(self.observe(seconds, normal=5), [])
                self.assertEqual(self.snapshot()["last_at"], last_at)
                self.assertEqual(self.snapshot()["status"], "paused")

    def test_stocked_period_is_excluded_from_estimated_intervals(self):
        self.observe(normal=9)
        self.advance(59)
        self.observe(normal=10)
        self.assertEqual(self.snapshot()["status"], "stocked")
        self.advance(100)
        self.observe(normal=8)
        self.assertEqual(self.snapshot()["status"], "paused")
        self.advance(59)
        self.observe(normal=9)
        self.assertEqual(self.snapshot()["samples"], 1)
        self.assertEqual(self.snapshot()["status"], "learning")

    def test_either_kind_under_ten_keeps_observation_eligible(self):
        self.observe(emote=0)
        self.observe(normal=15, emote=1)
        self.advance(59)
        self.observe(normal=16, emote=2)
        self.advance(59)
        self.observe(normal=17, emote=3)
        self.assertEqual(self.snapshot()["status"], "estimating")
        self.assertEqual(self.snapshot("emote")["status"], "estimating")

    def test_prediction_uses_monotonic_time_when_wall_clock_changes(self):
        self.establish_interval()
        self.wall += 3600
        self.advance(10)
        result = self.snapshot()
        self.assertEqual(result["remaining"], 50)
        self.assertEqual(result["next_at"], self.wall + 50)

    def test_overdue_estimate_does_not_roll_forward(self):
        self.establish_interval()
        self.advance(61)
        result = self.snapshot()
        self.assertEqual(result["status"], "overdue")
        self.assertEqual(result["remaining"], 0)
        self.assertLess(result["next_at"], self.wall)
        self.advance(100)
        self.assertEqual(self.snapshot()["status"], "overdue")

    def test_irregular_intervals_do_not_claim_an_arrival_time(self):
        self.observe(normal=1)
        self.advance(59)
        self.observe(normal=2)
        self.advance(179)
        self.observe(normal=3)
        self.assertEqual(self.snapshot()["status"], "irregular")
        self.assertIsNone(self.snapshot()["next_at"])

    def test_estimate_keeps_only_five_recent_intervals(self):
        self.observe(normal=1)
        for quantity in range(2, 9):
            self.advance(59)
            self.observe(normal=quantity)
        self.assertEqual(self.snapshot()["samples"], 5)
        self.assertEqual(self.snapshot()["remaining"], 60)

    def test_stale_snapshot_pauses_prediction(self):
        self.establish_interval()
        result = self.tracker.snapshot("normal", self.now + 10, self.wall + 10)
        self.assertEqual(result["status"], "loading")
        self.assertIsNone(result["next_at"])

    def test_brief_inventory_reload_preserves_intervals_and_detects_net_increase_once(self):
        self.establish_interval()
        self.advance(58)
        self.observe(normal=None)
        self.assertEqual(self.snapshot()["status"], "loading")
        events = self.observe(normal=4)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["gain"], 1)
        self.assertEqual(self.snapshot()["samples"], 3)
        self.assertEqual(self.snapshot()["status"], "estimating")
        self.assertEqual(self.observe(normal=4), [])

    def test_invalid_counts_cannot_be_interpreted_as_zero_or_a_grant(self):
        for value in (None, -1, True, 1.5):
            with self.subTest(value=value):
                self.observe(6, normal=value)
                self.assertEqual(self.snapshot()["status"], "loading")
                self.assertEqual(self.observe(normal=1), [])


if __name__ == "__main__":
    unittest.main()
