"""Deterministic rhythm checks without wall-clock waits or host access."""
import math
import random
import statistics
import unittest
from unittest.mock import Mock

from bongo_timing import TapRhythm


class PauseRandom(random.Random):
    def __init__(self, seed):
        super().__init__(seed)
        self.elapsed = 0.0
        self.taps = 0
        self.pauses = []

    def uniform(self, low, high):
        value = super().uniform(low, high)
        self.pauses.append((self.elapsed, self.taps, low == 0.9, value))
        return value


class TimingTests(unittest.TestCase):
    def sample(self, rate, seed=913, duration=1200):
        rng = PauseRandom(seed)
        rhythm = TapRhythm(rng)
        delays = []
        while rng.elapsed < duration:
            rng.taps += 1
            delay = rhythm.delay(rate, True)
            delays.append(delay)
            rng.elapsed += delay
        return delays, rng.pauses

    def test_fixed_mode_is_exact_and_does_not_sample_rng(self):
        rng = Mock()
        rhythm = TapRhythm(rng)
        for rate in (1.0, 4.0, 8.0, 12.0):
            self.assertEqual(rhythm.delay(rate), 1.0 / rate)
        self.assertEqual(rng.mock_calls, [])

    def test_simulation_preserves_long_term_average_across_supported_rates(self):
        for rate in (1.0, 4.0, 8.0, 12.0):
            for seed in (19, 77, 913):
                with self.subTest(rate=rate, seed=seed):
                    rhythm = TapRhythm(random.Random(seed))
                    delays = [rhythm.delay(rate, True) for _ in range(100_000)]
                    self.assertTrue(all(math.isfinite(delay) and delay > 0 for delay in delays))
                    self.assertAlmostEqual(statistics.mean(delays), 1.0 / rate,
                                           delta=0.015 / rate)
                    self.assertGreater(len({round(delay, 4) for delay in delays}), 100)

    def test_pauses_have_variable_spacing_and_allow_clusters_and_long_runs(self):
        for rate in (4.0, 8.0, 12.0):
            for seed in (19, 77, 913):
                with self.subTest(rate=rate, seed=seed):
                    _, pauses = self.sample(rate, seed)
                    gaps = [b[0] - a[0] for a, b in zip(pauses, pauses[1:])]
                    runs = [b[1] - a[1] for a, b in zip(pauses, pauses[1:])]
                    self.assertGreater(len(pauses), 65)
                    self.assertGreater(statistics.stdev(gaps) / statistics.mean(gaps), 0.65)
                    self.assertLess(min(gaps), 2.0)
                    self.assertGreater(max(gaps), 20.0)
                    self.assertGreater(max(runs), 12 * min(runs))
                    self.assertGreater(sum(is_long for _, _, is_long, _ in pauses), 3)

    def test_pause_frequency_tracks_time_instead_of_click_count(self):
        per_minute = []
        for rate in (1.0, 4.0, 8.0, 12.0):
            with self.subTest(rate=rate):
                _, pauses = self.sample(rate, duration=3600)
                per_minute.append(len(pauses) / 60)
                self.assertTrue(all(0.18 <= pause <= 0.65 if not is_long
                                    else 0.9 <= pause <= 2.2
                                    for _, _, is_long, pause in pauses))
        self.assertGreater(min(per_minute), 4)
        self.assertLess(max(per_minute), 10)
        self.assertLess(max(per_minute) / min(per_minute), 1.4)

    def test_continuous_tempo_persists_without_pause_boundaries(self):
        for rate in (1.0, 4.0, 8.0, 12.0):
            with self.subTest(rate=rate):
                rhythm = TapRhythm(random.Random(913))
                delays = [rhythm.delay(rate, True) for _ in range(20_000)]
                pairs = [(a, b) for a, b in zip(delays, delays[1:])
                         if a < 1.35 / rate and b < 1.35 / rate]
                x, y = zip(*pairs)
                self.assertGreater(statistics.correlation(x, y), 0.3)
                self.assertGreater(statistics.stdev(x), 0.08 / rate)

    def test_pauses_do_not_trigger_compensation_before_or_after(self):
        def controlled(chance):
            rng = Mock()
            rng.gauss.side_effect = [1.3, 0.4, -0.2, 0.1]
            rng.triangular.return_value = 1.0
            rng.random.side_effect = chance
            rng.uniform.return_value = 1.55
            return TapRhythm(rng)

        for rate in (1.0, 4.0, 8.0, 12.0):
            with self.subTest(rate=rate):
                rested = controlled([0.99, 0.0, 0.99])
                steady = controlled([0.99, 0.99, 0.99])
                actual = [rested.delay(rate, True) for _ in range(3)]
                baseline = [steady.delay(rate, True) for _ in range(3)]
                self.assertEqual(actual[0], baseline[0])
                self.assertAlmostEqual(actual[1] - baseline[1], 1.55)
                self.assertEqual(actual[2], baseline[2])

    def test_short_and_long_pauses_are_optional_at_every_gui_frequency(self):
        for step in range(10, 121):
            rate = step / 10
            with self.subTest(rate=rate):
                period = 1 / rate
                short = -math.expm1(-period / 9)
                long = -math.expm1(-period / 65)
                rng = Mock()
                rng.gauss.return_value = 0.0
                rng.triangular.return_value = 1.0
                rng.uniform.side_effect = [0.9, 0.18]
                rng.random.side_effect = [0.99, long / 2,
                                         long + (1 - long) * short / 2, 0.99]
                rhythm = TapRhythm(rng)
                baseline, rest, pause, following = [rhythm.delay(rate, True) for _ in range(4)]
                self.assertAlmostEqual(rest - baseline, 0.9)
                self.assertAlmostEqual(pause - baseline, 0.18)
                self.assertEqual(following, baseline)
                self.assertGreaterEqual(baseline, 0.6 / rate)

    def test_simulation_bounds_peak_rate_and_has_no_growing_plan(self):
        for rate in (0.1, 1.0, 4.0, 8.0, 12.0, 1000.0, 1e308):
            with self.subTest(rate=rate):
                rhythm = TapRhythm(random.Random(77))
                fields = set(vars(rhythm))
                delays = [rhythm.delay(rate, True) for _ in range(10_000)]
                self.assertTrue(all(math.isfinite(delay) and delay >= 0.6 / rate
                                    for delay in delays))
                self.assertEqual(set(vars(rhythm)), fields)
                self.assertFalse(any(isinstance(value, (list, dict))
                                     for value in vars(rhythm).values()))

    def test_rate_change_discards_previous_tempo_state(self):
        rng = Mock()
        rng.gauss.side_effect = [2.0, 0.0, -1.0, 0.0]
        rng.triangular.return_value = 1.0
        rng.random.return_value = 0.99
        rhythm = TapRhythm(rng)
        rhythm.delay(1.0, True)
        rhythm.delay(12.0, True)
        self.assertEqual(rhythm._rate, 12.0)
        self.assertAlmostEqual(rhythm._pace, -math.exp(-1 / 12 / 2.5))
        self.assertEqual(rng.gauss.call_count, 4)

    def test_switch_off_and_reset_discard_previous_tempo_state(self):
        rhythm = TapRhythm(random.Random(2))
        rhythm.delay(4.0, True)
        self.assertEqual(rhythm.delay(4.0, False), 0.25)
        self.assertEqual((rhythm._rate, rhythm._pace), (None, 0.0))
        rhythm.delay(4.0, True)
        rhythm.reset()
        self.assertEqual((rhythm._rate, rhythm._pace), (None, 0.0))

    def test_same_seed_reproduces_timing(self):
        a = TapRhythm(random.Random(17))
        b = TapRhythm(random.Random(17))
        self.assertEqual([a.delay(4, True) for _ in range(1000)],
                         [b.delay(4, True) for _ in range(1000)])

    def test_unrepresentable_intervals_are_rejected_before_sampling(self):
        rng = Mock()
        for rate in (1e-308, 1e-309):
            with self.subTest(rate=rate), self.assertRaises(ValueError):
                TapRhythm(rng).delay(rate, True)
        with self.assertRaises(ValueError):
            TapRhythm(rng).delay(1e-309)
        self.assertEqual(TapRhythm(rng).delay(1e-308), 1e308)
        self.assertEqual(rng.mock_calls, [])

    def test_invalid_rate_does_not_reach_rng(self):
        rng = Mock()
        for rate in (0, -1, float("nan"), float("inf")):
            with self.subTest(rate=rate):
                with self.assertRaises(ValueError):
                    TapRhythm(rng).delay(rate, True)
        self.assertEqual(rng.mock_calls, [])


if __name__ == "__main__":
    unittest.main()
