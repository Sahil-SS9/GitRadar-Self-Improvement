"""The minute is a wall, not a hope: no call may finish after it.

Every outbound call - a GitHub search, the chat model at the front, the embedding
socket during ranking, the core API for each shown row - is given its own timeout that
ends at or before the answer's deadline, computed from the time that is actually left.
A call that starts late is not given a fresh thirty seconds to spend.

The clock here is faked, so 'slow' costs nothing, and what is asserted is when each call
was allowed to end and what the answer says when they all hang at once.
"""

import io
import json
import os
import threading
import unittest
from datetime import datetime, timezone
from unittest import mock

from test_gitradar import ROOT, load_module

INDEX = "scripts/gitradar-index.py"
NOW = datetime(2026, 12, 8, 1, 0, tzinfo=timezone.utc)
WALL = 55.0


class Stopwatch:
    def __init__(self):
        self.now = 0.0
        self.lock = threading.Lock()

    def __call__(self):
        with self.lock:
            return self.now

    def burn(self, seconds):
        with self.lock:
            self.now = max(self.now, 0.0) + max(0.0, seconds)


class SlowEmbedder:
    """The Qwen socket at its timeout every time; it records when it was allowed to end."""

    def __init__(self, clock, dim=4):
        self.clock, self.dim, self.ends = clock, dim, []

    def describe(self):
        return {"model": "test", "revision": "test", "dim": self.dim}

    def encode_query(self, text, timeout=None):
        return self.encode(text, timeout=timeout)

    def encode(self, text, timeout=None):
        self.ends.append(self.clock() + (timeout if timeout is not None else 60.0))
        self.clock.burn(timeout if timeout is not None else 1.0)
        return [1.0, 0.0, 0.0, 0.0]


class WallCase(unittest.TestCase):
    def setUp(self):
        self.module = load_module("wall_case", INDEX, argv=["probe"])
        self.clock = Stopwatch()
        self.rows = [{"full_name": f"acme/tool-{number:02d}", "state": "unchecked",
                      "detail": "", "description": "a tool", "stars": 1, "sources": "catalog"}
                     for number in range(20)]

    def run_check(self, searcher, **rest):
        return self.module.run_idea_check(
            "a filesystem for local notes", NOW, False, self.rows, [], searcher,
            rest.pop("labeller", lambda name, at, token=None, timeout=None:
                     {"state": "active", "detail": "", "description": "", "stars": 1,
                      "sources": "catalog"}),
            stopwatch=self.clock, queries=[f"term {number}" for number in range(16)],
            limit=20, **rest)

    def test_a_search_that_never_answers_cannot_hold_the_answer(self):
        def searcher(query, timeout=None):
            self.clock.burn(timeout or 60.0)          # the call that never comes back
            return [], {"state": "failed", "detail": "timed out"}

        answer = self.run_check(searcher)
        self.assertLessEqual(answer["budget"]["elapsed"], 58, answer["budget"])
        lanes = {lane["lane"]: lane for lane in answer["lanes"]}
        self.assertNotEqual(lanes["github"]["state"], "ok")

    def test_no_call_is_allowed_to_end_after_the_wall(self):
        ends = []

        def searcher(query, timeout=None):
            ends.append(self.clock() + (timeout or 60.0))
            self.clock.burn(timeout or 60.0)
            return [], {"state": "ok", "detail": ""}

        def labeller(name, at, token=None, timeout=None):
            ends.append(self.clock() + (timeout or 60.0))
            self.clock.burn(timeout or 60.0)
            return {"state": "active", "detail": "", "description": "", "stars": 1,
                    "sources": "catalog"}

        self.run_check(searcher, labeller=labeller, embedder=SlowEmbedder(self.clock))
        self.assertTrue(ends, "no call was given a timeout at all")
        self.assertLessEqual(max(ends), WALL + 0.01, ends)

    def test_everything_slow_at_once_still_answers_inside_the_wall(self):
        def searcher(query, timeout=None):
            self.clock.burn(timeout or 60.0)
            return [], {"state": "ok", "detail": ""}

        def web_searcher(query, timeout=None):
            self.clock.burn(timeout or 60.0)
            return [], {"state": "ok", "detail": ""}

        def labeller(name, at, token=None, timeout=None):
            self.clock.burn(timeout or 60.0)
            return {"state": "active", "detail": "", "description": "", "stars": 1,
                    "sources": "catalog"}

        answer = self.run_check(searcher, labeller=labeller, embedder=SlowEmbedder(self.clock),
                                web_searcher=web_searcher,
                                web_queries=["a", "b"], web_max=2)
        self.assertLessEqual(answer["budget"]["elapsed"], 58, answer["budget"])
        phases = answer["budget"]["phases"]
        for phase in ("searches", "ranking", "lookups"):
            self.assertIn(phase, phases)
        lanes = {lane["lane"]: lane for lane in answer["lanes"]}
        self.assertIn(lanes["github"]["state"], ("partial", "failed", "reduced", "empty"))
        self.assertTrue(answer["budget"]["rows_left_unchecked"] >= 0)

    def test_the_shown_rows_are_checked_when_there_is_time_for_them(self):
        """Twelve seconds of searching leaves time for the twenty checks."""
        def searcher(query, timeout=None):
            self.clock.burn(0.75)                     # sixteen calls, eight at once
            return [], {"state": "ok", "detail": ""}

        checked = []

        def labeller(name, at, token=None, timeout=None):
            checked.append(name)
            self.clock.burn(0.2)
            return {"state": "active", "detail": "", "description": "", "stars": 1,
                    "sources": "catalog"}

        answer = self.run_check(searcher, labeller=labeller)
        self.assertEqual(len(checked), 20, answer["budget"])
        self.assertEqual(answer["budget"]["rows_left_unchecked"], 0, answer["budget"])
        self.assertEqual(answer["budget"]["phases"]["lookups"] > 0, True)


if __name__ == "__main__":
    unittest.main()
