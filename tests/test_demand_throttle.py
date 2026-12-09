"""Stage 4a: the issues search uses the radar's own search throttle (30 a minute).

The demand check and the daily radar draw on the same authenticated search
limit. Before every issues request (a retry included) the command asks the
radar's wait_for_rate_limit, so a check cannot burst past it. GraphQL
discussions have their own limit and are not throttled this way.
"""

import time
import unittest
import urllib.error
import socket
from unittest import mock

from demand_harness import CommandCase, good_discussions, good_issues


class ThrottleTests(CommandCase):
    def with_radar(self, prepare):
        real = self.module.load_radar_module
        calls = []

        def load(path=None):
            radar = real(path)
            original = radar.wait_for_rate_limit

            def counted():
                calls.append(1)
                return original()

            radar.wait_for_rate_limit = counted
            prepare(radar)
            return radar

        patcher = mock.patch.object(self.module, "load_radar_module", load)
        patcher.start()
        self.addCleanup(patcher.stop)
        return calls

    def test_every_issues_request_asks_the_radar_throttle_first(self):
        calls = self.with_radar(lambda radar: None)
        _, _, _, requests = self.command([good_issues()], idea='"alpha store", "beta store", "gamma store"')
        self.assertEqual(len(requests), 3)
        self.assertEqual(len(calls), 3)

    def test_a_retry_is_throttled_too(self):
        calls = self.with_radar(lambda radar: None)
        timeout = urllib.error.URLError(socket.timeout("timed out"))
        _, _, _, requests = self.command([timeout, good_issues()])
        self.assertEqual(len(requests), 2)
        self.assertEqual(len(calls), 2)

    def test_discussions_are_not_throttled_by_the_search_limit(self):
        calls = self.with_radar(lambda radar: None)
        self.write_settings(issues=False, discussions=True)
        self.command([good_discussions()])
        self.assertEqual(calls, [])

    def test_a_full_minute_makes_the_check_wait_before_the_request(self):
        def fill(radar):
            radar._search_call_timestamps = [time.time()] * radar.SEARCH_RATE_LIMIT
        self.with_radar(fill)
        sleeps = []
        _, _, _, requests = self.command([good_issues()], sleeps=sleeps)
        self.assertEqual(len(requests), 1)
        self.assertTrue(sleeps and sleeps[0] > 0, "a full minute of searches did not make the check wait")


if __name__ == "__main__":
    unittest.main()
