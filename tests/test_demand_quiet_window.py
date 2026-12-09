"""Stage 4a: the demand command keeps out of the radar's quiet windows.

04:25-05:45, 06:10-06:45 and 09:35-09:50 UTC are when the scheduled radar
runs. A hand run of the command inside one makes no request and says so, or
with --wait sleeps to the window's end and then searches. The windows are the
idea check's own (one definition), checked through the command.
"""

import os
import unittest
from datetime import datetime, timezone

from demand_harness import CommandCase, good_issues


def at(hour, minute):
    return datetime(2026, 12, 7, hour, minute, tzinfo=timezone.utc)


class QuietWindowTests(CommandCase):
    def test_inside_each_window_nothing_is_searched_and_the_answer_says_so(self):
        for hour, minute, end in ((4, 25, "05:45"), (5, 44, "05:45"), (6, 10, "06:45"),
                                  (6, 44, "06:45"), (9, 35, "09:50"), (9, 49, "09:50")):
            with self.subTest(at=f"{hour:02}:{minute:02}"):
                code, out, _, requests = self.command([good_issues()], at=[at(hour, minute)])
                self.assertEqual(requests, [])
                self.assertEqual(code, 4)
                self.assertIn("quiet window", out)
                self.assertIn(f"until {end} UTC", out)
                self.assertNotIn(": ok", out)
                self.assertFalse(os.path.exists(self.db), "a skipped run opened the store")

    def test_just_outside_each_window_the_search_runs(self):
        for hour, minute in ((4, 24), (5, 45), (6, 9), (6, 45), (9, 34), (9, 50), (12, 0)):
            with self.subTest(at=f"{hour:02}:{minute:02}"):
                self.reset_store()
                code, _, _, requests = self.command([good_issues()], at=[at(hour, minute)])
                self.assertEqual(code, 0)
                self.assertEqual(len(requests), 1)

    def test_wait_sleeps_to_the_end_of_the_window_then_searches(self):
        sleeps = []
        code, out, _, requests = self.command([good_issues()], at=[at(4, 30), at(5, 45)],
                                              extra=["--wait"], sleeps=sleeps)
        self.assertEqual(sleeps, [75 * 60])
        self.assertEqual(code, 0)
        self.assertEqual(len(requests), 1)
        self.assertIn("2026-12-07", out)

    def test_wait_outside_a_window_does_not_sleep(self):
        sleeps = []
        self.command([good_issues()], extra=["--wait"], sleeps=sleeps)
        self.assertEqual(sleeps, [])

    def reset_store(self):
        for suffix in ("", "-journal", "-wal", "-shm"):
            if os.path.exists(self.db + suffix):
                os.remove(self.db + suffix)


if __name__ == "__main__":
    unittest.main()
