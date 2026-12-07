"""Stage 4a: a post that has gone from a complete answer is withdrawn, never counted (P09).

The check never re-reads a post on its own (no enrichment requests), so
deletion is seen the one honest way: a later answer that holds every match
(ok, not cut by the page cap, nothing unreadable) no longer holds a post the
same phrase found inside the window. That post is marked withdrawn and drops
out of every count, but the stored text stays for the record. If it comes
back it counts again. A capped, partial or failed answer withdraws nothing,
because a post missing from a page is not a post that is gone.
"""

import unittest

from demand_harness import CommandCase, page, refusal


def item(n, body=None, author=None):
    return {"html_url": f"https://github.com/o/r/issues/{n}", "title": "Wanted", "body": body or f"text {n}",
            "created_at": "2026-11-01T00:00:00Z", "user": {"login": author or f"user{n}"}}


def answer(items, total=None, incomplete=False):
    return page({"total_count": len(items) if total is None else total,
                 "incomplete_results": incomplete, "items": items})


class WithdrawalTests(CommandCase):
    def line(self, out):
        return [l for l in out.splitlines() if l.startswith("github_issues:")][0]

    def withdrawn(self):
        return sorted(row["raw_sha256"][:6] for row in self.db_rows("found") if row["withdrawn"])

    def test_a_post_gone_from_a_complete_answer_is_withdrawn_and_not_counted(self):
        self.command([answer([item(1), item(2)])])
        _, out, _, _ = self.command([answer([item(1)])])
        self.assertIn("1 posts, 1 people", self.line(out))
        self.assertIn("1 withdrawn since the last check", out)
        self.assertEqual(len(self.withdrawn()), 1)
        self.assertEqual(len(self.db_rows("evidence")), 2, "the stored text must stay for the record")

    def test_a_withdrawn_post_that_comes_back_counts_again(self):
        self.command([answer([item(1), item(2)])])
        self.command([answer([item(1)])])
        _, out, _, _ = self.command([answer([item(1), item(2)])])
        self.assertIn("2 posts, 2 people", self.line(out))
        self.assertEqual(self.withdrawn(), [])

    def test_a_page_cut_by_the_cap_withdraws_nothing(self):
        self.command([answer([item(1), item(2)])])
        _, out, _, _ = self.command([answer([item(1)], total=40)])
        self.assertEqual(self.withdrawn(), [])
        self.assertNotIn("withdrawn", out)

    def test_an_incomplete_or_failed_answer_withdraws_nothing(self):
        self.command([answer([item(1), item(2)])])
        self.command([answer([item(1)], incomplete=True)])
        self.command([refusal(503), refusal(503)])
        self.assertEqual(self.withdrawn(), [])

    def test_an_edited_post_is_one_post_not_two(self):
        self.command([answer([item(1, body="first words")])])
        _, out, _, _ = self.command([answer([item(1, body="edited words")])])
        self.assertIn("1 posts, 1 people", self.line(out))
        self.assertEqual(len(self.withdrawn()), 1)

    def test_another_ideas_posts_are_not_withdrawn_by_this_ideas_answer(self):
        self.command([answer([item(1)])], idea="alpha store")
        self.command([answer([item(9)])], idea="beta store")
        self.assertEqual(self.withdrawn(), [])


if __name__ == "__main__":
    unittest.main()
