"""The searches spend the rate limit GitHub actually has, not a guessed pace.

GitHub puts the number it will still accept in every reply's headers. Sixteen calls at
once against a limit with five left is eleven refusals and an answer that says "partial"
for a reason that was knowable before the first of them was sent. So the reply's
remaining count is read, the searches are planned against it, and the lane says how
many of the planned ones were dropped and why.
"""

import io
import json
import unittest
from unittest import mock

from test_gitradar import ROOT, load_module

INDEX = "scripts/gitradar-index.py"


class Reply:
    def __init__(self, payload, headers=None):
        self.body = json.dumps(payload).encode("utf-8")
        self.headers = headers or {}

    def read(self):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *rest):
        return None


class Radar:
    def _refusal_outcome(self, error):
        return "the rate limit"


def payload(count=1):
    return {"items": [{"full_name": f"acme/tool-{number}", "stargazers_count": 3,
                       "description": "a tool", "topics": [], "html_url":
                       f"https://github.com/acme/tool-{number}", "pushed_at": None}
                      for number in range(count)], "total_count": count}


class RateLimitTests(unittest.TestCase):
    def setUp(self):
        self.module = load_module("limit_probe", INDEX, argv=["probe"])

    def answer_with(self, remaining, reset=1_800_000_000):
        return mock.Mock(return_value=Reply(payload(), {
            "X-RateLimit-Remaining": str(remaining),
            "X-RateLimit-Reset": str(reset)}))

    def test_the_replys_remaining_count_is_read_and_kept(self):
        search = self.module.Search(Radar(), token="search-token")
        with mock.patch("urllib.request.urlopen", self.answer_with(17)):
            search("notes index")
        self.assertEqual(search.remaining, 17)

    def test_a_refusal_also_carries_the_remaining_count(self):
        import urllib.error
        search = self.module.Search(Radar(), token="search-token")
        error = urllib.error.HTTPError("https://api.github.com", 403, "refused", 
                                       {"X-RateLimit-Remaining": "0",
                                        "X-RateLimit-Reset": "1800000000"}, io.BytesIO(b""))
        with mock.patch("urllib.request.urlopen", mock.Mock(side_effect=error)):
            search("notes index")
        self.assertEqual(search.remaining, 0)
        self.assertEqual(search.reset, 1_800_000_000)

    def test_five_left_means_five_searches_not_sixteen(self):
        search = self.module.Search(Radar(), token="search-token")
        search.remaining = 5
        queries = [f"term {number}" for number in range(16)]
        planned, note = search.plan(queries)
        self.assertEqual(len(planned), 5)
        self.assertIn("5 of 16", note)

    def test_the_lane_says_how_many_were_dropped_and_why(self):
        search = self.module.Search(Radar(), token="search-token")
        search.remaining = 5
        planned, note = search.plan([f"term {number}" for number in range(16)])
        lane = search.lane()
        self.assertEqual(lane["state"], "reduced")
        self.assertIn("5 of 16", lane["detail"])

    def test_an_unknown_limit_sends_everything(self):
        search = self.module.Search(Radar(), token="search-token")
        planned, note = search.plan([f"term {number}" for number in range(16)])
        self.assertEqual(len(planned), 16)
        self.assertEqual(note, "")

    def test_nothing_is_waited_for_when_the_limit_is_spent(self):
        """No sleeping for a reset: the answer has a minute and the reset has an hour."""
        search = self.module.Search(Radar(), token="search-token")
        search.remaining, search.reset = 0, 10 ** 10
        slept = []
        search.sleep = slept.append
        rows, outcome = search("notes index")
        self.assertEqual(rows, [])
        self.assertEqual(outcome["state"], "stopped")
        self.assertEqual(slept, [])


if __name__ == "__main__":
    unittest.main()
