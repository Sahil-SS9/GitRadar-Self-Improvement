"""Stage 4a checkpoint 2: one idea's check never counts another idea's people (P12).

The evidence file keeps what earlier checks found (that is what keep-last-good
needs), so a count must say which phrases it is counting. Checked through the
command: a second, unrelated idea reports only its own posts and people.
"""

import unittest

from demand_harness import CommandCase, good_issues


class IsolationTests(CommandCase):
    def line(self, out):
        return [l for l in out.splitlines() if l.startswith("github_issues:")][0]

    def test_a_second_idea_does_not_count_the_first_ideas_people(self):
        self.command([good_issues("https://github.com/a/tool/issues/1", "ana", "alpha text one")], idea="alpha store")
        self.command([good_issues("https://github.com/a/tool/issues/2", "bo", "alpha text two")], idea="alpha store")
        _, out, _, _ = self.command([good_issues("https://github.com/b/tool/issues/9", "cy", "beta text")],
                                    idea="beta store")
        self.assertIn("1 posts, 1 people", self.line(out), out)
        for row in self.db_rows("coverage"):
            if row["phrase"] == "beta store":
                self.assertEqual((row["rows"], row["people"]), (1, 1))

    def test_the_same_idea_asked_again_keeps_its_own_evidence_after_a_failure(self):
        self.command([good_issues("https://github.com/a/tool/issues/1", "ana", "alpha text")], idea="alpha store")
        self.command([good_issues("https://github.com/b/tool/issues/9", "cy", "beta text")], idea="beta store")
        from demand_harness import refusal
        _, out, _, _ = self.command([refusal(503)], idea="alpha store")
        self.assertIn("showing last good evidence: 1 posts, 1 people", out)

    def test_one_post_found_by_two_phrases_counts_for_each_idea(self):
        same = ("https://github.com/a/tool/issues/1", "ana", "a post both ideas find")
        self.command([good_issues(*same)], idea="alpha store")
        _, out, _, _ = self.command([good_issues(*same)], idea="beta store")
        self.assertIn("1 posts, 1 people", self.line(out), out)
        self.assertEqual(len(self.db_rows("evidence")), 1, "the same text was stored twice")


if __name__ == "__main__":
    unittest.main()
