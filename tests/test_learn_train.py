"""Stage 4b: the trainer is plain, deterministic and bounded.

About a dozen weights, each limited to +-0.10 and the total on one repo to
+-0.25. A feature needs five training marks behind it to move off zero, and
every weight is pulled towards zero. Same marks in, same weights out, byte for
byte, in whatever order they arrive. It trains on the marks it is given and
nothing else.
"""

import json
import random
import unittest
from datetime import timedelta

from learn_harness import LearnCase, NOON, iso, load_learn

PLAIN = ["source:other", "stars:0"]


def mark(learn, label, features, number, others=None):
    """A joined mark: the marked repo sits at position 1 in a list of four."""
    others = PLAIN if others is None else others
    candidates = [{"repo": f"o/{number}-a", "pos": 0, "f": others},
                  {"repo": f"m/{number}", "pos": 1, "f": sorted(features)},
                  {"repo": f"o/{number}-b", "pos": 2, "f": others},
                  {"repo": f"o/{number}-c", "pos": 3, "f": others}]
    return {"repo": f"m/{number}", "label": label, "at": iso(NOON + timedelta(hours=number)), "position": 1,
            "list": {"kind": "idea-check", "at": iso(NOON), "idea": "x", "candidates": candidates}}


class TrainCase(LearnCase):
    def setUp(self):
        super().setUp()
        self.learn = load_learn(self)

    def marks(self, spec):
        """spec: [(label, features, how many)]"""
        out, number = [], 0
        for label, features, count in spec:
            for _ in range(count):
                out.append(mark(self.learn, label, features, number))
                number += 1
        return out

    def signal(self, per_class=30):
        return self.marks([(1, ["source:library", "stars:100-999"], per_class),
                           (0, ["source:radar_lists", "stars:0"], per_class)])


class FitTests(TrainCase):
    def test_the_features_are_the_fixed_list_of_about_a_dozen(self):
        self.assertEqual(len(self.learn.FEATURES), 11)
        self.assertEqual(list(self.learn.FEATURES), sorted(self.learn.FEATURES))

    def test_weights_follow_the_signal(self):
        weights = self.learn.train_weights(self.signal())
        self.assertGreater(weights["source:library"], 0)
        self.assertGreater(weights["stars:100-999"], 0)
        self.assertLess(weights["source:radar_lists"], 0)

    def test_every_weight_is_within_the_bound_even_for_a_perfect_signal(self):
        weights = self.learn.train_weights(self.signal(per_class=200))
        self.assertEqual(set(weights), set(self.learn.FEATURES))
        for name, value in weights.items():
            self.assertLessEqual(abs(value), 0.10, name)
        self.assertEqual(weights["source:library"], 0.10)

    def test_the_raw_fit_is_pulled_towards_zero(self):
        raw = self.learn.fit(self.learn.fit_rows(self.signal(per_class=200)))
        self.assertLess(max(abs(w) for w in raw), 1.5)  # about 3.9 with no pull, however many marks
        weak = self.marks([(1, ["source:library"], 33), (0, ["source:library"], 27), (0, ["source:radar_lists"], 33),
                           (1, ["source:radar_lists"], 27)])
        weak_raw = self.learn.fit(self.learn.fit_rows(weak))
        self.assertLess(max(abs(w) for w in weak_raw), max(abs(w) for w in raw) / 2)

    def test_no_signal_gives_no_weight(self):
        marks = self.marks([(1, ["source:library"], 30), (0, ["source:library"], 30)])
        for value in self.learn.train_weights(marks).values():
            self.assertAlmostEqual(value, 0, delta=0.01)

    def test_a_feature_needs_five_marks_behind_it(self):
        base = [(1, ["source:library"], 30), (0, ["source:radar_lists"], 30)]
        four = self.marks(base + [(1, ["source:catalog"], 4)])
        five = self.marks(base + [(1, ["source:catalog"], 5)])
        self.assertEqual(self.learn.train_weights(four)["source:catalog"], 0)
        self.assertGreater(self.learn.train_weights(five)["source:catalog"], 0)

    def test_same_marks_same_weights_in_any_order(self):
        marks = self.signal()
        first = self.learn.train_weights(marks)
        shuffled = list(marks)
        random.Random(7).shuffle(shuffled)
        again = self.learn.train_weights(shuffled)
        self.assertEqual(json.dumps(first, sort_keys=True), json.dumps(again, sort_keys=True))
        self.assertEqual(json.dumps(first, sort_keys=True), json.dumps(self.learn.train_weights(marks), sort_keys=True))

    def test_a_feature_the_script_does_not_know_is_ignored(self):
        marks = self.signal()
        marks[0]["list"]["candidates"][1]["f"] = marks[0]["list"]["candidates"][1]["f"] + ["source:invented"]
        self.assertEqual(set(self.learn.train_weights(marks)), set(self.learn.FEATURES))

    def test_the_fit_uses_only_the_marks_it_is_given(self):
        train = self.signal(per_class=30)
        contrary = self.marks([(0, ["source:library", "stars:100-999"], 40), (1, ["source:radar_lists", "stars:0"], 40)])
        alone = self.learn.train_weights(train)
        self.assertEqual(self.learn.train_weights(train), alone)
        self.assertNotEqual(self.learn.train_weights(train + contrary), alone)


class RerankTests(TrainCase):
    def candidates(self, n, features=None):
        return [{"repo": f"r/{i}", "pos": i, "f": (features or {}).get(i, PLAIN)} for i in range(n)]

    def weights(self, **values):
        weights = {name: 0.0 for name in self.learn.FEATURES}
        weights.update({k.replace("__", ":"): v for k, v in values.items()})
        return weights

    def order(self, candidates, weights):
        return [c["repo"] for c in self.learn.rerank(candidates, weights)]

    def test_zero_weights_leave_the_order_alone(self):
        self.assertEqual(self.order(self.candidates(8), self.weights()), [f"r/{i}" for i in range(8)])

    def test_a_positive_weight_lifts_a_close_match(self):
        candidates = self.candidates(20, {5: ["source:library"]})
        order = self.order(candidates, self.weights(source__library=0.10))
        self.assertLess(order.index("r/5"), 5)

    def test_a_poor_text_match_cannot_leap_over_a_strong_one(self):
        candidates = self.candidates(20, {19: sorted(self.learn.FEATURES)})
        weights = {name: 0.10 for name in self.learn.FEATURES}
        weights.update({"source:other": 0.0, "stars:0": 0.0})  # what the other nineteen carry
        order = self.order(candidates, weights)
        self.assertIn(order.index("r/19"), (14, 15))  # lifted about five places, never to the top
        self.assertEqual(order[0], "r/0")

    def test_the_total_on_one_repo_is_capped_at_a_quarter(self):
        row = {"f": sorted(self.learn.FEATURES)}
        self.assertEqual(self.learn.adjustment(row, {name: 0.10 for name in self.learn.FEATURES}), 0.25)
        self.assertEqual(self.learn.adjustment(row, {name: -0.10 for name in self.learn.FEATURES}), -0.25)

    def test_ties_keep_the_original_order(self):
        order = self.order(self.candidates(6, {2: ["source:library"], 3: ["source:library"]}), self.weights())
        self.assertEqual(order, [f"r/{i}" for i in range(6)])

    def test_the_reranked_list_holds_the_same_repos(self):
        candidates = self.candidates(12, {7: ["source:library"], 9: ["stars:1000+"]})
        weights = self.weights(source__library=0.1)
        weights["stars:1000+"] = 0.1
        order = self.order(candidates, weights)
        self.assertEqual(sorted(order), sorted(c["repo"] for c in candidates))


if __name__ == "__main__":
    unittest.main()
