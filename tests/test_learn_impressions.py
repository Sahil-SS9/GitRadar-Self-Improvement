"""Stage 4b: what an idea check showed is recorded locally, only when asked.

An impression is the list an idea check showed, in the order it showed it, kept
so a later mark can be tested against the list it came from. It is a private
file (mode 600, the idea text is Sahil's own), bounded, pruned atomically and
never read except by the learning commands. A failure to write it never
changes what the idea check found.
"""

import json
import os
import re
import stat
import unittest
from datetime import timedelta

from learn_harness import LearnCase, NOON, iso, load_learn


class RecordingTests(LearnCase):
    def setUp(self):
        super().setUp()
        self.repos([f"acme/memory-{i}" for i in range(25)], stars=50)

    @property
    def path(self):
        return os.path.join(self.learn_dir, "impressions.jsonl")

    def lines(self):
        with open(self.path, encoding="utf-8") as handle:
            return [json.loads(line) for line in handle if line.strip()]

    def test_off_writes_nothing_and_makes_no_folder(self):
        answer, _ = self.answer("memory store")
        self.assertTrue(self.shown(answer))
        self.assertFalse(os.path.exists(self.learn_dir))

    def test_on_records_the_idea_and_the_list_in_the_order_shown(self):
        self.learning(record_impressions=True)
        answer, _ = self.answer("memory store")
        record, = self.lines()
        self.assertEqual(record["idea"], "memory store")
        self.assertEqual(record["kind"], "idea-check")
        shown = self.shown(answer)
        self.assertEqual([c["repo"] for c in record["candidates"]], [name.lower() for name in shown[:20]])
        self.assertEqual([c["pos"] for c in record["candidates"]], list(range(len(record["candidates"]))))

    def test_at_most_twenty_candidates_are_kept(self):
        self.learning(record_impressions=True)
        self.answer("memory store")
        self.assertLessEqual(len(self.lines()[0]["candidates"]), 20)

    def test_each_candidate_carries_the_features_known_when_it_was_shown(self):
        self.learning(record_impressions=True)
        self.repos(["acme/memory-store"], stars=500, sources="library; radar_lists")
        self.answer("memory store")
        candidate = self.lines()[0]["candidates"][0]
        self.assertEqual(candidate["f"], ["name_match", "source:library", "source:radar_lists", "stars:100-999"])

    def test_the_file_and_folder_are_private(self):
        self.learning(record_impressions=True)
        self.answer("memory store")
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(self.learn_dir).st_mode) & 0o077, 0)

    def test_two_checks_append_in_order(self):
        self.learning(record_impressions=True)
        self.answer("memory store")
        self.answer("store memory")
        self.assertEqual([r["idea"] for r in self.lines()], ["memory store", "store memory"])

    def test_recording_does_not_change_the_answer(self):
        _, off, _, _ = self.run_main("memory store")
        self.learning(record_impressions=True)
        _, on, _, _ = self.run_main("memory store")
        self.assertEqual(on, off)

    def test_a_failed_write_never_changes_or_breaks_the_check(self):
        _, off, _, _ = self.run_main("memory store")
        self.learning(record_impressions=True)
        os.makedirs(self.data_dir, exist_ok=True)
        with open(self.learn_dir, "w", encoding="utf-8") as handle:  # a file where the folder should be
            handle.write("in the way")
        code, on, err, _ = self.run_main("memory store")
        self.assertEqual((code, on), (0, off), err)

    def test_an_empty_list_is_not_recorded(self):
        self.learning(record_impressions=True)
        self.run_main("zzz nothing matches this")
        self.assertFalse(os.path.exists(self.path))


class BoundsTests(LearnCase):
    def setUp(self):
        super().setUp()
        self.learn = load_learn(self)
        self.radar_module = self.radar()
        os.makedirs(self.learn_dir, exist_ok=True)

    @property
    def path(self):
        return os.path.join(self.learn_dir, "impressions.jsonl")

    def seed(self, ages_days, now=NOON):
        with open(self.path, "w", encoding="utf-8") as handle:
            for number, age in enumerate(ages_days):
                handle.write(json.dumps({"v": 1, "kind": "idea-check", "at": iso(now - timedelta(days=age)),
                                         "idea": f"idea {number}", "candidates": []}) + "\n")

    def append(self, idea="new idea", now=NOON):
        self.learn.record_impression(self.radar_module, idea, [{"full_name": "a/b", "sources": "", "stars": 1}], now)

    def ideas(self):
        with open(self.path, encoding="utf-8") as handle:
            return [json.loads(line)["idea"] for line in handle if line.strip()]

    def test_entries_older_than_180_days_are_dropped_on_the_next_write(self):
        self.seed([200, 181, 180, 10])
        self.append()
        self.assertEqual(self.ideas(), ["idea 2", "idea 3", "new idea"])

    def test_the_file_never_holds_more_than_5000_lines(self):
        self.seed([1] * 5000)
        self.append("newest")
        ideas = self.ideas()
        self.assertEqual(len(ideas), 5000)
        self.assertEqual(ideas[-1], "newest")
        self.assertEqual(ideas[0], "idea 1")

    def test_pruning_leaves_no_temporary_file_and_keeps_the_mode(self):
        self.seed([300, 1])
        self.append()
        self.assertEqual(sorted(os.listdir(self.learn_dir)), ["impressions.jsonl"])
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o600)

    def test_the_script_itself_swallows_a_failed_write(self):
        os.rmdir(self.learn_dir)
        with open(self.learn_dir, "w", encoding="utf-8") as handle:
            handle.write("in the way")
        self.radar_module.SETTINGS["learning.record_impressions"] = True
        answer = {"parts": {"exists": [{"full_name": "a/b", "sources": "", "stars": 1}]}}
        self.assertIsNone(self.learn.on_idea_check(self.radar_module, "idea", answer, NOON))

    def test_a_damaged_line_is_skipped_not_fatal(self):
        self.seed([1])
        with open(self.path, "a", encoding="utf-8") as handle:
            handle.write("{not json\n")
        self.append()
        self.assertEqual(self.ideas()[-1], "new idea")


if __name__ == "__main__":
    unittest.main()
