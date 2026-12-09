"""Sixteen searches at once, and the same answer as sixteen in a row.

One search costs about four seconds - GitHub's latency, not ours - so asking them
one after another spends the whole minute on eight of them. The pool asks eight at a
time and merges the replies in the order the terms were written, because the votes
must not depend on which call happened to come back first.
"""

import sys
import time
import unittest
from datetime import datetime, timezone

from test_gitradar import load_module

INDEX = "scripts/gitradar-index.py"


def load(argv=None):
    if "parallel_probe" in sys.modules:
        del sys.modules["parallel_probe"]
    return load_module("parallel_probe", INDEX, argv=argv or ["probe"])


class ParallelSearchTests(unittest.TestCase):
    def setUp(self):
        self.module = load()
        self.rows = [{"full_name": "acme/tool", "stars": 1}]

    def slow_searcher(self, seconds):
        def searcher(query, timeout=None):
            time.sleep(seconds)
            return self.rows, {"state": "ok", "detail": ""}
        return searcher

    def test_sixteen_searches_of_a_second_finish_in_a_fraction_of_the_wait(self):
        searcher = self.slow_searcher(1.0)
        queries = [f"term {number}" for number in range(16)]
        started = time.monotonic()
        results, _ = self.module.run_searches(searcher, queries, workers=8,
                                              stopwatch=time.monotonic, deadline=60.0)
        took = time.monotonic() - started
        self.assertEqual(len(results), 16)
        # Eight at a time: two rounds of a second. One at a time would be sixteen.
        self.assertLess(took, 6.0)

    def test_the_sixteenth_still_runs_when_eight_are_in_flight(self):
        searcher = self.slow_searcher(0.05)
        results, _ = self.module.run_searches(searcher, [f"q{number}" for number in range(16)],
                                              workers=8, stopwatch=time.monotonic,
                                              deadline=60.0)
        self.assertEqual([query for query, _, _ in results], [f"q{number}" for number in range(16)])
        self.assertTrue(all(outcome["state"] == "ok" for _, _, outcome in results))

    def test_the_replies_merge_in_the_order_the_terms_were_written(self):
        # The later terms answer first and the earlier ones last; the merged list
        # must still read like the list of terms.
        def searcher(query, timeout=None):
            time.sleep(0.02 * (16 - int(query.split("-")[1])))
            return [{"full_name": f"acme/{query}"}], {"state": "ok", "detail": ""}

        queries = [f"term-{number}" for number in range(16)]
        results, _ = self.module.run_searches(searcher, queries, workers=8,
                                              stopwatch=time.monotonic, deadline=60.0)
        self.assertEqual([query for query, _, _ in results], queries)
        self.assertEqual([[row["full_name"] for row in rows] for _, rows, _ in results],
                         [[f"acme/{query}"] for query in queries])

    def test_the_same_order_as_one_at_a_time(self):
        def searcher(query, timeout=None):
            return [{"full_name": f"acme/{query}"}], {"state": "ok", "detail": ""}

        queries = [f"q{number}" for number in range(16)]
        one_by_one = [searcher(query) for query in queries]
        together, _ = self.module.run_searches(searcher, queries, workers=8,
                                               stopwatch=time.monotonic, deadline=60.0)
        self.assertEqual([outcome for _, _, outcome in together],
                         [outcome for _, outcome in one_by_one])
        self.assertEqual([[row for row in rows] for _, rows, _ in together],
                         [[row for row in rows] for rows, _ in one_by_one])

    def test_the_settings_say_how_many_at_once(self):
        """Eight by default, and the number is in the settings file's spec."""
        discover = load_module("parallel_discover", "scripts/gitradar-discover.py", argv=["probe"])
        self.assertEqual(discover.SETTING_SPECS["github.search_workers"].default, 8)
        self.assertEqual(self.module.SEARCH_WORKERS, 8)

    def test_a_search_that_cannot_finish_before_the_wall_is_not_started(self):
        searcher = self.slow_searcher(0.01)
        results, skipped = self.module.run_searches(searcher, ["a", "b", "c"], workers=2,
                                                    stopwatch=time.monotonic, deadline=0.0)
        self.assertEqual(skipped, 3)
        self.assertEqual([outcome["state"] for _, _, outcome in results],
                         ["stopped", "stopped", "stopped"])

    def test_no_search_outlives_the_wall(self):
        # A search that never answers is only allowed the time that is left.
        def searcher(query, timeout=None):
            time.sleep(min(timeout or 60.0, 60.0))
            return [], {"state": "failed", "detail": "timed out"}

        started = time.monotonic()
        self.module.run_searches(searcher, ["never"], workers=1, stopwatch=time.monotonic,
                                 deadline=1.0)
        self.assertLess(time.monotonic() - started, 2.5)


if __name__ == "__main__":
    unittest.main()
