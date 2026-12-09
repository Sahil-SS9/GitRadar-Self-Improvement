"""The time the pool saves is spent on the rows, not left on the table.

Before the searches went out together, every answer's twenty rows read "unchecked: no
time left" because the searches had eaten the minute one call at a time. With the
searches done in about ten seconds, the checks have forty to work in - and when they do
not, the rows that never got checked still say so rather than borrow a state.
"""

import threading
import unittest
from datetime import datetime, timezone

from test_gitradar import load_module

INDEX = "scripts/gitradar-index.py"
NOW = datetime(2026, 12, 9, 1, 0, tzinfo=timezone.utc)


class Stopwatch:
    def __init__(self):
        self.now = 0.0
        self.lock = threading.Lock()

    def __call__(self):
        with self.lock:
            return self.now

    def burn(self, seconds):
        with self.lock:
            self.now += max(0.0, seconds)


class LookupWindowTests(unittest.TestCase):
    def setUp(self):
        self.module = load_module("lookup_probe", INDEX, argv=["probe"])
        self.clock = Stopwatch()
        self.rows = [{"full_name": f"acme/tool-{number:02d}", "state": "unchecked",
                      "detail": "", "description": "a tool", "stars": 1,
                      "sources": "catalog"} for number in range(20)]

    def check(self, searcher, labeller):
        return self.module.run_idea_check(
            "a filesystem for local notes", NOW, False, self.rows, [], searcher, labeller,
            stopwatch=self.clock, queries=[f"term {number}" for number in range(16)],
            limit=20)

    def test_all_twenty_rows_are_checked_when_the_searches_leave_time(self):
        def searcher(query, timeout=None):
            self.clock.burn(0.75)                  # sixteen calls, eight at a time
            return [], {"state": "ok", "detail": ""}

        checked = []

        def labeller(name, at, token=None, timeout=None):
            checked.append(name)
            self.clock.burn(0.2)
            return {"state": "active", "detail": "", "description": "", "stars": 1,
                    "sources": "catalog"}

        answer = self.check(searcher, labeller)
        self.assertEqual(len(checked), 20)
        self.assertEqual(answer["budget"]["rows_left_unchecked"], 0)
        self.assertGreater(answer["budget"]["phases"]["lookups"], 0)
        parts = answer["parts"]
        self.assertEqual(len(parts["exists"]), 20, parts)
        self.assertEqual(parts["unchecked"], [])

    def test_a_search_that_eats_the_minute_leaves_the_rows_saying_so(self):
        def searcher(query, timeout=None):
            self.clock.burn(timeout or 60.0)       # every call hangs to its own limit
            return [], {"state": "ok", "detail": ""}

        checked = []

        def labeller(name, at, token=None, timeout=None):
            checked.append(name)
            self.clock.burn(1.0)
            return {"state": "active", "detail": "", "description": "", "stars": 1,
                    "sources": "catalog"}

        answer = self.check(searcher, labeller)
        # The searches take the minute, so the checks get what is left and no more:
        # those they reached are checked, the rest say so.
        self.assertLess(len(checked), 20, checked)
        self.assertEqual(len(checked), 20 - answer["budget"]["rows_left_unchecked"])
        self.assertTrue(answer["parts"]["unchecked"])
        self.assertTrue(all(row["state"] == "unchecked"
                            for row in answer["parts"]["unchecked"]))
        self.assertTrue(all("time" in row["detail"] for row in answer["parts"]["unchecked"]))

    def test_only_the_shown_rows_are_checked(self):
        """Three of thirty shown means three checks, not thirty."""
        def searcher(query, timeout=None):
            self.clock.burn(1.0)
            return [], {"state": "ok", "detail": ""}

        checked = []

        def labeller(name, at, token=None, timeout=None):
            checked.append(name)
            self.clock.burn(0.2)
            return {"state": "active", "detail": "", "description": "", "stars": 1,
                    "sources": "catalog"}

        self.module.run_idea_check(
            "a filesystem for local notes", NOW, False, self.rows, [], searcher, labeller,
            stopwatch=self.clock, queries=["a", "b"], limit=3)
        self.assertEqual(len(checked), 3, checked)

    def test_the_phases_are_all_reported_whatever_happens(self):
        def searcher(query, timeout=None):
            self.clock.burn(1.0)
            return [], {"state": "ok", "detail": ""}

        answer = self.check(searcher, lambda name, at, token=None, timeout=None:
                            {"state": "active", "detail": "", "description": "",
                             "stars": 1, "sources": "catalog"})
        for phase in ("searches", "ranking", "lookups"):
            self.assertIn(phase, answer["budget"]["phases"])


if __name__ == "__main__":
    unittest.main()
