"""The self-tuning rules written in the README, one test each.

The README lists five rules in a fixed order. These tests drive ``self_tune``
through each one so the README cannot drift from the code unnoticed: the
numbers (40, 10, 60, 20; 3 and 5 runs; a step of 25) are read from the
script's own defaults, not repeated here, and each test says which README
line it covers.

Each test builds a recent history of one kind of run plus today's run, then
asks which way the threshold moves.
"""

from unittest import mock

from test_settings import SettingsCase

START = 75


class TuningRuleTests(SettingsCase):
    def setUp(self):
        self.module = self.load()
        self.t = dict(self.module.DEFAULT_THRESHOLDS, star_threshold=START, history=[])
        self.step = self.t["star_adjust_step"]
        self.assertGreaterEqual(self.module.METRICS_LOOKBACK_DAYS, 4, "tests need a window of at least 4 prior runs")

    def tune(self, noise, signal, runs):
        """Run the tuner with ``runs - 1`` identical earlier runs plus today's."""
        prior = [{"noise_rate_pct": noise, "signal_rate_pct": signal}] * (runs - 1)
        with mock.patch.object(self.module, "load_metrics", return_value=list(prior)):
            updated, actions = self.module.self_tune(dict(self.t), noise, signal)
        return updated["star_threshold"], actions

    # README rule 1
    def test_high_noise_for_three_runs_raises_one_step(self):
        stars, actions = self.tune(noise=self.t["noise_high_threshold_pct"], signal=30.0, runs=3)
        self.assertEqual(stars, START + self.step, actions)
        self.assertTrue(actions[0].startswith("RAISE"), actions)

    def test_high_noise_for_only_two_runs_holds(self):
        stars, actions = self.tune(noise=90.0, signal=30.0, runs=2)
        self.assertEqual(stars, START, actions)
        self.assertTrue(actions[0].startswith("HOLD"), actions)

    # README rule 2
    def test_very_low_signal_for_five_runs_raises_one_step(self):
        stars, actions = self.tune(noise=30.0, signal=self.t["signal_low_threshold_pct"] - 1, runs=5)
        self.assertEqual(stars, START + self.step, actions)
        self.assertTrue(actions[0].startswith("RAISE"), actions)

    def test_very_low_signal_for_only_four_runs_holds(self):
        stars, actions = self.tune(noise=30.0, signal=0.0, runs=4)
        self.assertEqual(stars, START, actions)

    # README rule 3
    def test_good_signal_for_three_runs_lowers_one_step(self):
        stars, actions = self.tune(noise=30.0, signal=self.t["signal_high_threshold_pct"], runs=3)
        self.assertEqual(stars, START - self.step, actions)
        self.assertTrue(actions[0].startswith("LOWER"), actions)

    # README rule 4
    def test_low_noise_for_three_runs_lowers_one_step(self):
        stars, actions = self.tune(noise=self.t["noise_low_threshold_pct"] - 1, signal=30.0, runs=3)
        self.assertEqual(stars, START - self.step, actions)
        self.assertTrue(actions[0].startswith("LOWER"), actions)

    # README rule 5
    def test_middling_runs_hold(self):
        stars, actions = self.tune(noise=30.0, signal=30.0, runs=7)
        self.assertEqual(stars, START, actions)
        self.assertTrue(actions[0].startswith("HOLD"), actions)

    # README: "checked in this order, the first one that applies wins"
    def test_high_noise_beats_good_signal(self):
        stars, _ = self.tune(noise=90.0, signal=90.0, runs=3)
        self.assertEqual(stars, START + self.step)

    def test_very_low_signal_beats_low_noise(self):
        stars, _ = self.tune(noise=0.0, signal=0.0, runs=5)
        self.assertEqual(stars, START + self.step)

    def test_good_signal_beats_low_noise(self):
        stars, actions = self.tune(noise=0.0, signal=90.0, runs=3)
        self.assertEqual(stars, START - self.step)
        self.assertIn("signal", actions[0])

    # README: "stays between 25 and 500 ... AT LIMIT"
    def test_the_bounds_are_the_ones_the_readme_states(self):
        self.assertEqual((self.t["min_star_threshold"], self.t["max_star_threshold"]), (25, 500))
        self.assertEqual(self.t["star_threshold"], 75)

    def test_at_the_upper_limit_it_says_so_and_does_not_move(self):
        self.t["star_threshold"] = self.t["max_star_threshold"]
        stars, actions = self.tune(noise=90.0, signal=30.0, runs=3)
        self.assertEqual(stars, self.t["max_star_threshold"])
        self.assertTrue(actions[0].startswith("AT LIMIT"), actions)

    def test_a_step_that_would_overshoot_stops_at_the_bound(self):
        self.t["star_threshold"] = self.t["max_star_threshold"] - 10
        stars, _ = self.tune(noise=90.0, signal=30.0, runs=3)
        self.assertEqual(stars, self.t["max_star_threshold"])

    # README: "the last 30 are kept"
    def test_only_the_last_thirty_history_entries_are_kept(self):
        self.t["history"] = [{"tuned_at": f"2026-01-{i % 28 + 1:02d}", "star_threshold": 75, "actions": []} for i in range(45)]
        # One earlier run is needed: with none, the tuner stops at "not enough
        # data" before it records anything.
        earlier = [{"noise_rate_pct": 30.0, "signal_rate_pct": 30.0}]
        with mock.patch.object(self.module, "load_metrics", return_value=earlier):
            updated, _ = self.module.self_tune(dict(self.t), 30.0, 30.0)
        self.assertEqual(len(updated["history"]), 30)
        self.assertEqual(updated["history"][-1]["actions"][0][:4], "HOLD", "the newest entry is this run's")

    def test_with_no_earlier_run_nothing_is_tuned_or_recorded(self):
        with mock.patch.object(self.module, "load_metrics", return_value=[]):
            updated, actions = self.module.self_tune(dict(self.t), 90.0, 0.0)
        self.assertEqual(updated["star_threshold"], START)
        self.assertEqual(updated["history"], [])
        self.assertIn("Not enough data", actions[0])


class RetiredHelperTests(SettingsCase):
    """The old tuner's two helpers have no caller and are gone (decision Q2)."""

    def test_the_old_tuner_helpers_are_removed(self):
        module = self.load()
        for name in ("_adjust_threshold", "_count_consecutive"):
            self.assertFalse(hasattr(module, name), f"{name} should have been removed")

    def test_the_tuner_does_not_need_them(self):
        # One full pass through every rule with the helpers gone.
        module = self.load()
        thresholds = dict(module.DEFAULT_THRESHOLDS, star_threshold=START, history=[])
        earlier = [{"noise_rate_pct": 90.0, "signal_rate_pct": 30.0}] * 2
        with mock.patch.object(module, "load_metrics", return_value=earlier):
            updated, actions = module.self_tune(thresholds, 90.0, 30.0)
        self.assertEqual(updated["star_threshold"], START + thresholds["star_adjust_step"], actions)


if __name__ == "__main__":
    import unittest

    unittest.main()
