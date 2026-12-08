"""Stage 4b: below the marks bar learning refuses, says why, and changes nothing.

The bar: at least learning.min_marks usable real marks (default 100), at least
25 useful and 25 not useful among them, at least 20 in the newest 30% that is
held back to test, and no sign of a bulk write. `status` shows the numbers
without trying.
"""

import json
import os
import unittest
from datetime import timedelta

from learn_harness import LearnCase, NOON, fill, iso, load_learn, run_learn


class AssessTests(LearnCase):
    def setUp(self):
        super().setUp()
        self.learn = load_learn(self)

    def joined(self, useful, irrelevant):
        marks = [{"repo": f"a/u{i}", "label": 1, "at": iso(NOON + timedelta(hours=i))} for i in range(useful)]
        marks += [{"repo": f"a/n{i}", "label": 0, "at": iso(NOON + timedelta(hours=useful + i))} for i in range(irrelevant)]
        return marks

    def assess(self, useful, irrelevant, lost=0, real=None, min_marks=100):
        joined = self.joined(useful, irrelevant)
        return self.learn.assess(real if real is not None else joined, joined, lost, min_marks)

    def test_it_is_ready_at_the_bar(self):
        report = self.assess(50, 50)
        self.assertTrue(report["ready"], report["reasons"])
        self.assertEqual((report["usable"], report["useful"], report["not_useful"], report["train"], report["test"]),
                         (100, 50, 50, 70, 30))

    def test_one_mark_short_of_the_bar_is_refused_with_the_number(self):
        report = self.assess(50, 49)
        self.assertFalse(report["ready"])
        self.assertIn("99 usable real marks", report["message"])
        self.assertIn("need 100", report["message"])

    def test_the_bar_follows_the_setting(self):
        self.assertTrue(self.assess(34, 34, min_marks=68)["ready"])
        self.assertFalse(self.assess(34, 33, min_marks=68)["ready"])

    def test_each_class_needs_25_even_with_enough_marks(self):
        report = self.assess(80, 24)
        self.assertFalse(report["ready"])
        self.assertIn("not useful 24 (need 25 of each)", report["message"])
        self.assertFalse(self.assess(24, 80)["ready"])
        self.assertTrue(self.assess(25, 75)["ready"])

    def test_the_held_back_slice_needs_20(self):
        # 66 usable at a bar of 50: the newest 30% is 20 marks, 65 would be 20 as well, 60 would be 18
        self.assertFalse(self.assess(30, 30, min_marks=50)["ready"])
        self.assertIn("unseen slice would hold 18", self.assess(30, 30, min_marks=50)["message"])
        self.assertTrue(self.assess(34, 34, min_marks=50)["ready"])

    def test_the_slice_is_the_newest_marks_and_never_overlaps_the_training_marks(self):
        report = self.learn.split(self.joined(50, 50))
        train, test = report
        self.assertEqual((len(train), len(test)), (70, 30))
        self.assertLess(max(m["at"] for m in train), min(m["at"] for m in test))
        self.assertEqual({m["repo"] for m in train} & {m["repo"] for m in test}, set())

    def test_a_bulk_write_is_refused_whatever_the_counts(self):
        real = [{"repo": f"b/r{i}", "label": 1, "at": iso(NOON + timedelta(seconds=i))} for i in range(10)]
        report = self.assess(50, 50, real=real + self.joined(50, 50))
        self.assertFalse(report["ready"])
        self.assertIn("bulk write", report["message"])

    def test_the_message_counts_marks_without_a_list_and_always_says_nothing_changed(self):
        report = self.assess(40, 31, lost=41, real=self.joined(40, 31) + [{"repo": f"c/{i}", "label": 1, "at": iso(NOON + timedelta(days=9, hours=i))} for i in range(41)])
        self.assertIn("Not enough to learn: 71 usable real marks (112 marks, 41 without a recorded list); need 100.", report["message"])
        self.assertTrue(report["message"].endswith("Nothing was changed."))

    def test_a_ready_report_has_no_refusal_message(self):
        self.assertEqual(self.assess(50, 50)["message"], "")


class StatusTests(LearnCase):
    def setUp(self):
        super().setUp()
        self.lists_dir()

    def test_status_shows_the_numbers_and_says_not_ready(self):
        fill(self, useful=48, irrelevant=23, lost=41)
        code, out, err = run_learn(self.settings, "status")
        self.assertEqual(code, 0, err)
        self.assertIn("Real marks: 112", out)
        self.assertIn("Usable (made from a list that was recorded or saved): 71", out)
        self.assertIn("Without a recorded list: 41", out)
        self.assertIn("Useful 48 / not useful 23", out)
        self.assertIn("Ready to train: no", out)
        self.assertIn("need 100", out)

    def test_status_json_is_the_same_numbers(self):
        fill(self, useful=48, irrelevant=23, lost=41)
        code, out, _ = run_learn(self.settings, "status", "--json")
        report = json.loads(out)
        self.assertEqual((report["real"], report["usable"], report["lost"], report["ready"]), (112, 71, 41, False))

    def test_status_with_no_marks_at_all(self):
        code, out, err = run_learn(self.settings, "status")
        self.assertEqual(code, 0, err)
        self.assertIn("Real marks: 0", out)
        self.assertIn("Ready to train: no", out)

    def test_status_reads_only_and_writes_nothing(self):
        fill(self, 5, 5)
        before = sorted(os.listdir(self.data_dir)), open(os.path.join(self.data_dir, "outcomes.json"), "rb").read()
        run_learn(self.settings, "status")
        after = sorted(os.listdir(self.data_dir)), open(os.path.join(self.data_dir, "outcomes.json"), "rb").read()
        self.assertEqual(before, after)
        self.assertEqual(sorted(os.listdir(self.learn_dir)), ["impressions.jsonl"])

    def test_status_makes_no_network_call(self):
        import urllib.request
        from unittest import mock
        fill(self, 5, 5)
        with mock.patch.object(urllib.request, "urlopen", side_effect=AssertionError("network")):
            self.assertEqual(run_learn(self.settings, "status")[0], 0)

    def test_status_ready_at_the_bar(self):
        fill(self, 50, 50)
        code, out, _ = run_learn(self.settings, "status")
        self.assertIn("Ready to train: yes", out)

    def test_an_unknown_command_is_refused_and_there_is_no_import(self):
        for word in ("import", "seed", "mark"):
            code, out, err = run_learn(self.settings, word)
            self.assertEqual(code, 2)
            self.assertIn("unknown command", err)


if __name__ == "__main__":
    unittest.main()
