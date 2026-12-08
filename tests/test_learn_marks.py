"""Stage 4b: only Sahil's own marks are ever labels.

Sahil's rule (07/12): real marks only. No seeding, no import, nothing inferred
from pages, plugins, notes or stars. The recorder also counts other callers, so
the filter is source == "idea-check" and a useful or not-useful state, and
nothing else. The marks here are fixtures written by the test into a temporary
file; no learning code writes to the outcomes file.
"""

import os
import unittest
from datetime import timedelta

from learn_harness import LearnCase, NOON, iso, load_learn


class RealMarksTests(LearnCase):
    def setUp(self):
        super().setUp()
        self.learn = load_learn(self)
        self.fixture = self.marks()

    def real(self):
        self.fixture.write()
        return self.learn.real_marks(self.fixture.radar)

    def test_only_idea_check_marks_in_a_useful_or_not_useful_state_count(self):
        at = NOON
        self.fixture.add("a/one", "useful", at)
        self.fixture.add("a/two", "irrelevant", at + timedelta(minutes=1))
        for source in ("local", "import", "seed", "stars", "plugin-catalogue", ""):
            self.fixture.add(f"x/{source or 'blank'}", "useful", at, source=source)
        for state in ("tried", "investigate", "already-known"):
            self.fixture.add(f"y/{state}", state, at)
        found = self.real()
        self.assertEqual([(m["repo"], m["label"]) for m in found], [("a/one", 1), ("a/two", 0)])

    def test_marks_come_out_oldest_first_with_the_time_of_the_first_mark(self):
        self.fixture.add("a/late", "useful", NOON + timedelta(days=2))
        self.fixture.add("a/early", "irrelevant", NOON)
        self.assertEqual([m["repo"] for m in self.real()], ["a/early", "a/late"])
        self.assertEqual(self.real()[0]["at"], iso(NOON))

    def test_no_marks_file_is_no_marks(self):
        self.assertEqual(self.learn.real_marks(self.fixture.radar), [])

    def test_the_learning_script_has_no_way_to_write_marks(self):
        self.fixture.add("a/one", "useful", NOON).write()
        before = open(self.fixture.radar.OUTCOMES_FILE, "rb").read()
        self.learn.real_marks(self.fixture.radar)
        self.assertEqual(open(self.fixture.radar.OUTCOMES_FILE, "rb").read(), before)
        with open(self.learn.__file__, encoding="utf-8") as handle:
            text = handle.read()
        for forbidden in ("record_outcome", "OUTCOMES_FILE, \"w\"", "urlopen", "import socket", "import requests"):
            self.assertNotIn(forbidden, text)


class BulkWriteTests(LearnCase):
    def setUp(self):
        super().setUp()
        self.learn = load_learn(self)

    def marks_every(self, seconds, count):
        return [{"repo": f"a/r{i}", "label": 1, "at": iso(NOON + timedelta(seconds=i * seconds))}
                for i in range(count)]

    def test_ten_marks_inside_ten_seconds_look_like_a_bulk_write(self):
        self.assertTrue(self.learn.looks_bulk_written(self.marks_every(1, 10)))

    def test_nine_marks_in_a_second_do_not(self):
        self.assertFalse(self.learn.looks_bulk_written(self.marks_every(0, 9)))

    def test_ten_marks_spread_over_a_minute_do_not(self):
        self.assertFalse(self.learn.looks_bulk_written(self.marks_every(7, 10)))

    def test_the_window_is_ten_seconds_edge_inclusive(self):
        def burst(last):
            marks = self.marks_every(0, 9)
            return marks + [{"repo": "a/last", "label": 1, "at": iso(NOON + timedelta(seconds=last))}]
        self.assertTrue(self.learn.looks_bulk_written(burst(10)))
        self.assertFalse(self.learn.looks_bulk_written(burst(11)))

    def test_a_burst_anywhere_in_the_history_is_found(self):
        marks = self.marks_every(60, 20) + [
            {"repo": f"b/r{i}", "label": 0, "at": iso(NOON + timedelta(days=1, seconds=i))} for i in range(10)]
        self.assertTrue(self.learn.looks_bulk_written(marks))


if __name__ == "__main__":
    unittest.main()
