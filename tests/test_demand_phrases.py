"""Stage 4a checkpoint 2: one honest state for a source with several phrases.

A source is searched once per phrase. One phrase that answered must not hide
one that was refused, a refused phrase must not make the answered one read
"nothing was read", and a phrase the budget never let us search must not read
as "no matches in the window". All checked through the command.
"""

import unittest

from demand_harness import CommandCase, good_issues, refusal


class PhraseTests(CommandCase):
    def test_a_failure_never_hides_a_phrase_that_did_answer(self):
        # Two phrases: the first answers, the second is refused. The source is
        # neither "ok" nor "nothing was read".
        code, out, _, _ = self.command([good_issues(), refusal(429)], idea='"alpha store", "beta store"')
        line = [l for l in out.splitlines() if l.startswith("github_issues:")][0]
        self.assertNotIn("nothing was read", line)
        self.assertNotIn(": ok", line)
        self.assertNotEqual(code, 0)
        states = {row["phrase"]: row["state"] for row in self.db_rows("coverage")}
        self.assertEqual(states, {"alpha store": "ok", "beta store": "refused"})

    def test_the_failed_phrase_is_named_and_the_answered_one_still_counts(self):
        code, out, _, _ = self.command([good_issues(), refusal(429)], idea='"alpha store", "beta store"')
        self.assertIn("partial (some_phrases_failed)", out)
        self.assertIn("1 posts, 1 people", out)
        self.assertIn("'beta store': refused (rate_limited)", out)
        self.assertNotIn("'alpha store': refused", out)

    def test_when_every_phrase_fails_the_source_says_the_failure_not_partial(self):
        code, out, _, _ = self.command([refusal(503)], idea='"alpha store", "beta store"')
        line = [l for l in out.splitlines() if l.startswith("github_issues:")][0]
        self.assertIn("failed (server_error)", line)
        self.assertNotEqual(code, 0)

    def test_a_check_the_budget_never_let_run_is_not_a_clean_empty_answer(self):
        self.write_settings(issues=True, discussions=False, per_day=1)
        self.command([good_issues()], idea="first idea")  # spends the day's one request
        code, out, _, requests = self.command([good_issues()], idea="second idea")
        self.assertEqual(requests, [])
        line = [l for l in out.splitlines() if l.startswith("github_issues:")][0]
        self.assertIn("refused (budget_spent)", line)
        self.assertNotIn("no matches", out)
        self.assertNotEqual(code, 0)

    def test_some_phrases_searched_and_some_skipped_is_partial(self):
        self.write_settings(issues=True, discussions=False, per_day=1)
        code, out, _, requests = self.command([good_issues()], idea='"alpha store", "beta store"')
        self.assertEqual(len(requests), 1)
        line = [l for l in out.splitlines() if l.startswith("github_issues:")][0]
        self.assertIn("partial (some_phrases_skipped)", line)
        self.assertIn("'beta store'", out)


if __name__ == "__main__":
    unittest.main()
