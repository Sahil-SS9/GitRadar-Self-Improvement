"""Stage 4b: the offline report compares new ranking with old, on unseen marks only.

For each mark in the newest 30% (never used to tune anything), the repo's place
in the list as it was shown is set against its place under the learned weights,
within the same recorded list. Useful moving up and not-useful moving down both
count as gains. The report states how many marks, wins, losses and ties, the
mean gain and a 95% interval from a fixed-seed resampling, and a verdict:
better only if the whole interval is above zero, worse only if below, otherwise
cannot tell yet. It never activates anything.
"""

import json
import os
import unittest
from datetime import timedelta

from learn_harness import LearnCase, NOON, fill, iso, load_learn, run_learn
from test_learn_train import mark


def lifted(label, number, position=10, n=20, features=("source:library",)):
    """A mark made at `position` in a list of `n`; every other repo in it is plain."""
    candidates = [{"repo": f"o/{number}-{i}", "pos": i, "f": ["source:other", "stars:0"]} for i in range(n)]
    candidates[position] = {"repo": f"m/{number}", "pos": position, "f": sorted(features)}
    return {"repo": f"m/{number}", "label": label, "at": iso(NOON + timedelta(hours=number)), "position": position,
            "list": {"kind": "idea-check", "at": iso(NOON), "idea": "x", "candidates": candidates}}


class EvaluateTests(LearnCase):
    def setUp(self):
        super().setUp()
        self.learn = load_learn(self)
        self.library = {**{name: 0.0 for name in self.learn.FEATURES}, "source:library": 0.10}
        self.zero = {name: 0.0 for name in self.learn.FEATURES}

    def test_a_useful_repo_moved_up_is_a_gain_and_a_not_useful_one_moved_up_is_a_loss(self):
        up = self.learn.evaluate(self.library, [lifted(1, 1)])
        down = self.learn.evaluate(self.library, [lifted(0, 1)])
        self.assertEqual((up["wins"], up["losses"]), (1, 0))
        self.assertEqual((down["wins"], down["losses"]), (0, 1))
        self.assertAlmostEqual(up["mean_gain"], -down["mean_gain"])
        self.assertGreater(up["mean_gain"], 0)

    def test_the_gain_is_the_change_in_reciprocal_position(self):
        report = self.learn.evaluate(self.library, [lifted(1, 1, position=10)])
        order = [c["repo"] for c in self.learn.rerank(lifted(1, 1)["list"]["candidates"], self.library)]
        new = order.index("m/1")
        self.assertLess(new, 10)
        self.assertAlmostEqual(report["mean_gain"], 1 / (new + 1) - 1 / 11, places=5)

    def test_unchanged_places_are_ties(self):
        report = self.learn.evaluate(self.zero, [lifted(1, i) for i in range(5)])
        self.assertEqual((report["wins"], report["losses"], report["ties"], report["mean_gain"]), (0, 0, 5, 0))

    def test_the_counts_add_up(self):
        marks = [lifted(1, 1), lifted(0, 2), lifted(1, 3, features=("source:other",)), lifted(1, 4)]
        report = self.learn.evaluate(self.library, marks)
        self.assertEqual(report["n"], 4)
        self.assertEqual(report["wins"] + report["losses"] + report["ties"], 4)
        self.assertEqual((report["useful"], report["not_useful"]), (3, 1))

    def test_better_needs_the_whole_interval_above_zero(self):
        report = self.learn.evaluate(self.library, [lifted(1, i) for i in range(30)])
        self.assertGreater(report["ci_low"], 0)
        self.assertEqual(report["verdict"], "better")

    def test_worse_needs_the_whole_interval_below_zero(self):
        report = self.learn.evaluate(self.library, [lifted(0, i) for i in range(30)])
        self.assertLess(report["ci_high"], 0)
        self.assertEqual(report["verdict"], "worse")

    def test_a_mix_cannot_tell(self):
        marks = [lifted(1, i) for i in range(15)] + [lifted(0, 100 + i) for i in range(15)]
        self.assertEqual(self.learn.evaluate(self.library, marks)["verdict"], "cannot tell yet")

    def test_a_positive_average_with_an_interval_across_zero_is_not_better(self):
        marks = [lifted(1, i) for i in range(18)] + [lifted(0, 100 + i) for i in range(12)]
        report = self.learn.evaluate(self.library, marks)
        self.assertGreater(report["mean_gain"], 0)
        self.assertLess(report["ci_low"], 0)
        self.assertEqual(report["verdict"], "cannot tell yet")

    def test_no_change_at_all_cannot_tell_it_is_not_better(self):
        report = self.learn.evaluate(self.zero, [lifted(1, i) for i in range(30)])
        self.assertEqual((report["ci_low"], report["ci_high"], report["verdict"]), (0, 0, "cannot tell yet"))

    def test_the_interval_is_the_same_every_time(self):
        marks = [lifted(i % 2, i, position=5 + i % 9) for i in range(40)]
        self.assertEqual(self.learn.evaluate(self.library, marks), self.learn.evaluate(self.library, marks))

    def test_no_marks_is_no_report_not_a_crash(self):
        report = self.learn.evaluate(self.library, [])
        self.assertEqual((report["n"], report["verdict"]), (0, "cannot tell yet"))


def signal(index, label):
    return ["source:library", "stars:100-999"] if label else ["source:radar_lists", "stars:0"]


class CommandTests(LearnCase):
    def setUp(self):
        super().setUp()
        self.lists_dir()
        self.learn = load_learn(self)
        fill(self, 50, 50, features=signal)

    @property
    def path(self):
        return os.path.join(self.learn_dir, "versions.json")

    def data(self):
        with open(self.path, encoding="utf-8") as handle:
            return json.load(handle)

    def test_train_stores_a_report_on_the_held_back_marks_only(self):
        code, out, err = run_learn(self.settings, "train")
        self.assertEqual(code, 0, err)
        version = self.data()["versions"][0]
        report = version["report"]
        self.assertEqual(report["n"], version["held_out"]["n"])
        self.assertEqual(report["n"], 30)
        self.assertIn(report["verdict"], ("better", "worse", "cannot tell yet"))
        self.assertIn("unseen", out)

    def test_the_stored_report_is_what_evaluate_gives_on_the_held_back_slice(self):
        run_learn(self.settings, "train")
        radar = self.learn.load_radar(self.settings)
        _real, joined, _lost = self.learn.gather(radar)
        _train, test = self.learn.split(joined)
        version = self.data()["versions"][0]
        self.assertEqual(version["report"], self.learn.evaluate(version["weights"], test))

    def test_report_prints_the_numbers_and_the_reminder(self):
        run_learn(self.settings, "train")
        code, out, err = run_learn(self.settings, "report")
        self.assertEqual(code, 0, err)
        for text in ("v1", "unseen marks", "Wins", "losses", "ties", "Mean gain", "95%", "Verdict:",
                     "marks Sahil chose to mark"):
            self.assertIn(text, out)

    def test_report_json_is_the_stored_report(self):
        run_learn(self.settings, "train")
        code, out, _ = run_learn(self.settings, "report", "v1", "--json")
        self.assertEqual(json.loads(out), self.data()["versions"][0]["report"])

    def test_report_reads_only_the_versions_file(self):
        run_learn(self.settings, "train")
        os.remove(os.path.join(self.data_dir, "outcomes.json"))
        before = open(self.path, "rb").read()
        code, out, _ = run_learn(self.settings, "report")
        self.assertEqual(code, 0)
        self.assertEqual(open(self.path, "rb").read(), before)

    def test_report_never_activates_anything(self):
        run_learn(self.settings, "train")
        run_learn(self.settings, "report")
        self.assertIsNone(self.data()["active"])

    def test_report_defaults_to_the_active_version_then_the_latest(self):
        run_learn(self.settings, "train")
        run_learn(self.settings, "train")
        self.assertIn("v2", run_learn(self.settings, "report")[1])
        run_learn(self.settings, "activate", "v1")
        self.assertIn("v1", run_learn(self.settings, "report")[1])

    def test_report_with_no_versions_says_so(self):
        code, out, err = run_learn(self.settings, "report")
        self.assertEqual(code, 3)
        self.assertIn("no version", err)

    def test_the_verdict_is_shown_when_training_ends_and_nothing_is_activated(self):
        code, out, _ = run_learn(self.settings, "train")
        self.assertIn("Verdict:", out)
        self.assertIsNone(self.data()["active"])

    def test_a_held_back_mark_never_reaches_the_fit_so_the_report_is_unseen(self):
        # the report is computed from the version's own held-out slice; the slice is the newest 30
        run_learn(self.settings, "train")
        version = self.data()["versions"][0]
        radar = self.learn.load_radar(self.settings)
        _real, joined, _lost = self.learn.gather(radar)
        train, test = self.learn.split(joined)
        self.assertEqual(version["report"]["n"], len(test))
        self.assertEqual(version["weights"], self.learn.train_weights(train))
        self.assertEqual({m["repo"] for m in train} & {m["repo"] for m in test}, set())


if __name__ == "__main__":
    unittest.main()
