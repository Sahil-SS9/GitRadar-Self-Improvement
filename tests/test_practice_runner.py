"""The practice runner's arithmetic, on a fabricated answer.

The number that matters is the difference between "found somewhere in the reranked
pool" and "found in the twenty a reader sees". Getting that wrong would let a
finding that never reaches the reader look like a finding.
"""

import importlib.util
import os
import unittest

from test_gitradar import ROOT

RUNNER = os.path.join(ROOT, "build", "tools", "s3_practice_run.py")


def load_runner():
    spec = importlib.util.spec_from_file_location("practice_runner", RUNNER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


RUN = load_runner()


class MeasureTests(unittest.TestCase):
    def test_a_repo_in_the_first_twenty_counts_in_both(self):
        pool, top, ranks = RUN.measure(["acme/a", "acme/target"], ["acme/target"])
        self.assertEqual(pool, ["acme/target"])
        self.assertEqual(top, ["acme/target"])
        self.assertEqual(ranks, {"acme/target": 2})

    def test_a_repo_past_the_twentieth_is_in_the_pool_but_not_in_the_answer(self):
        order = [f"acme/filler-{number}" for number in range(25)] + ["acme/late"]
        pool, top, ranks = RUN.measure(order, ["acme/late"])
        self.assertEqual(pool, ["acme/late"])
        self.assertEqual(top, [])
        self.assertEqual(ranks, {"acme/late": 26})

    def test_a_repo_the_run_never_saw_counts_nowhere(self):
        pool, top, ranks = RUN.measure(["acme/other"], ["acme/missing"])
        self.assertEqual((pool, top, ranks), ([], [], {}))

    def test_case_is_not_a_reason_to_miss_a_repo(self):
        pool, _top, _ranks = RUN.measure(["acme/Target"], ["acme/target"])
        self.assertEqual(pool, ["acme/target"])


if __name__ == "__main__":
    unittest.main()
