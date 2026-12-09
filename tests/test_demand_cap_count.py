"""Stage 4a: the output says how many matches the one-page cap left unread.

Design section 3: "grouped, capped, with the count of rows dropped by the cap
stated". A search that matched 57 posts and returned 20 reads 20; the other
37 are reported, per source, never hidden. Checked through the command.
"""

import unittest

from demand_harness import CommandCase, page


def issues_page(returned, total):
    items = [{"html_url": f"https://github.com/o/r/issues/{n}", "title": "Wanted", "body": f"text {n}",
              "created_at": "2026-11-01T00:00:00Z", "user": {"login": f"user{n}"}} for n in range(returned)]
    return page({"total_count": total, "incomplete_results": False, "items": items})


def discussions_page(returned, total):
    nodes = [{"title": "Anyone?", "url": f"https://github.com/o/r/discussions/{n}", "createdAt": "2026-11-02T10:00:00Z",
              "author": {"login": f"user{n}"}, "body": f"text {n}"} for n in range(returned)]
    return page({"data": {"search": {"discussionCount": total, "nodes": nodes}}})


class CapCountTests(CommandCase):
    def test_issues_say_how_many_matches_were_not_read(self):
        _, out, _, _ = self.command([issues_page(3, 57)])
        self.assertIn("54 more matched and were not read", out)

    def test_discussions_say_it_too(self):
        self.write_settings(issues=False, discussions=True)
        _, out, _, _ = self.command([discussions_page(2, 12)])
        self.assertIn("10 more matched and were not read", out)

    def test_the_counts_of_several_phrases_add_up(self):
        _, out, _, _ = self.command([issues_page(3, 10), issues_page(2, 9)], idea='"alpha store", "beta store"')
        self.assertIn("14 more matched and were not read", out)

    def test_a_search_that_returned_everything_says_nothing_about_a_cap(self):
        _, out, _, _ = self.command([issues_page(3, 3)])
        self.assertNotIn("not read", out)

    def test_a_failed_source_does_not_invent_a_count(self):
        from demand_harness import refusal
        _, out, _, _ = self.command([refusal(503)])
        self.assertNotIn("more matched", out)


if __name__ == "__main__":
    unittest.main()
