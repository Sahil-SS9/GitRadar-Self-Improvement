"""Stage 4a: a spent quota stops the source's remaining phrases.

Matches Stage 1's stop rule: once GitHub says the quota is spent, asking again
for the next phrase only burns budget and risks a secondary limit. The phrases
not asked are named, nothing is reserved for them, and the day's budget equals
the requests actually made. Other failures (a 503) do not stop the source.
"""

import unittest

from demand_harness import CommandCase, good_issues, refusal


class StopOnLimitTests(CommandCase):
    IDEA = '"alpha store", "beta store", "gamma store"'

    def line(self, out):
        return [l for l in out.splitlines() if l.startswith("github_issues:")][0]

    def test_a_429_stops_the_phrases_after_it_and_names_them(self):
        code, out, _, requests = self.command([good_issues(), refusal(429), good_issues()], idea=self.IDEA)
        self.assertEqual(len(requests), 2, "a request was made after the quota was spent")
        self.assertIn("'gamma store'", out)
        self.assertIn("stopped after a rate limit", out)
        self.assertIn("partial", self.line(out))
        self.assertNotEqual(code, 0)

    def test_nothing_is_reserved_for_the_phrases_not_asked(self):
        self.command([good_issues(), refusal(429), good_issues()], idea=self.IDEA)
        self.assertEqual(self.db_rows("budget")[0]["used"], 2)
        states = {row["phrase"]: row["state"] for row in self.db_rows("coverage")}
        self.assertEqual(states, {"alpha store": "ok", "beta store": "refused"})

    def test_a_graphql_quota_error_stops_discussions_too(self):
        from demand_harness import page
        self.write_settings(issues=False, discussions=True)
        limited = page({"data": None, "errors": [{"type": "RATE_LIMITED", "message": "limit"}]})
        _, out, _, requests = self.command([limited, limited], idea=self.IDEA)
        self.assertEqual(len(requests), 1)
        self.assertIn("stopped after a rate limit", out)

    def test_the_stop_is_per_source(self):
        from demand_harness import good_discussions
        self.write_settings(issues=True, discussions=True)
        _, out, _, requests = self.command([refusal(429), good_discussions(), good_discussions()],
                                           idea='"alpha store", "beta store"')
        self.assertEqual(len(requests), 3)  # issues stopped after 1; discussions ran both phrases
        self.assertIn("github_discussions: ok", out)

    def test_a_503_does_not_stop_the_source(self):
        _, _, _, requests = self.command([refusal(503), good_issues(), good_issues()], idea=self.IDEA)
        self.assertEqual(len(requests), 3)


if __name__ == "__main__":
    unittest.main()
