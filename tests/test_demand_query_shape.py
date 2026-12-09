"""Stage 4a checkpoint 2: the shape of the issue search, as the approved design fixes it.

Design section 3: one issues search per phrase, ``is:issue`` (GitHub refuses a search without it), created inside the
window, sorted by comments, no paging beyond the first page. Sorting by
comments puts the most-discussed asks in the one page we read, instead of
whichever twenty happen to be newest. Checked through the command.
"""

import unittest
from urllib.parse import parse_qs, urlsplit

from demand_harness import CommandCase, good_issues


class QueryShapeTests(CommandCase):
    def test_the_issues_search_asks_for_the_most_discussed_first_and_one_page(self):
        _, _, _, requests = self.command([good_issues()])
        params = parse_qs(urlsplit(requests[0][0]).query)
        self.assertEqual(params["sort"], ["comments"])
        self.assertEqual(params["order"], ["desc"])
        self.assertEqual(params["per_page"], ["20"])
        self.assertNotIn("page", params)
        # GitHub refuses (422) an issue search that does not say is:issue or
        # is:pull-request; "-is:pr" alone is no longer accepted.
        self.assertIn("is:issue", params["q"][0].split())
        self.assertNotIn("-is:pr", params["q"][0])

    def test_one_request_per_phrase_when_nothing_goes_wrong(self):
        _, _, _, requests = self.command([good_issues()], idea='"alpha store", "beta store", "gamma store"')
        self.assertEqual(len(requests), 3)


if __name__ == "__main__":
    unittest.main()
