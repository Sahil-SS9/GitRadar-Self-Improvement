"""Stage 4a checkpoint 2: a retry is a request, so it is reserved like one."""

import socket
import unittest
import urllib.error

from demand_harness import CommandCase, NOW, WINDOW_START, good_issues, good_discussions, page, refusal


class RetryBudgetTests(CommandCase):
    def test_a_retry_is_reserved_like_any_other_request(self):
        # per_day 2, per_phrase 2: one phrase, answered by timeouts. The first
        # request and its one retry are two requests; the second phrase must
        # then find the day's budget spent and make no request at all.
        self.write_settings(issues=True, discussions=False, per_phrase=2, per_day=2)
        timeout = urllib.error.URLError(socket.timeout("timed out"))
        code, out, _, requests = self.command([timeout, timeout, good_issues()],
                                              idea='"alpha store", "beta store"')
        self.assertEqual(len(requests), 2, "a request was made that the day's budget had not reserved")
        used = self.db_rows("budget")[0]["used"]
        self.assertEqual(used, 2)
        self.assertIn("beta store", out)
        self.assertIn("budget is spent", out)
