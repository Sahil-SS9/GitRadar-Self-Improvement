"""The matching lane (``lanes.match.*``).

Plugin and skill repositories are found by what their name, description and
topics say, not only by one topic tag. Each configured word costs one search
at the lane's own low floor; a result that does not actually carry the word
is dropped, because a search engine's idea of a match is wider than ours.
"""

import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from test_settings import SettingsCase


def item(name, description="", topics=(), stars=40):
    return {
        "full_name": name, "description": description, "stargazers_count": stars,
        "forks_count": 1, "language": "Python", "topics": list(topics),
        "created_at": "2026-10-01T00:00:00Z", "pushed_at": "2026-11-20T00:00:00Z",
        "open_issues_count": 0, "license": {"spdx_id": "MIT"},
        "html_url": f"https://github.com/{name}",
    }


class MatchingCase(SettingsCase):
    def setUp(self):
        super().setUp()
        self.folder = tempfile.mkdtemp(prefix="gitradar-match-")
        self.addCleanup(shutil.rmtree, self.folder, True)

    def module_with(self, match, name="match_probe"):
        path = os.path.join(self.folder, "settings.json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump({"lanes": {"match": match}}, handle)
        from test_gitradar import load_module

        return load_module(name, "scripts/gitradar-discover.py",
                           argv=["probe", "--settings", path],
                           data_dir=os.path.join(self.folder, "data"), testcase=self)

    def collect(self, module, results):
        """Run collect_daily; ``results`` maps each search query to its items."""
        searches = []

        def search(query, sort="stars", order="desc", per_page=100, page=1):
            searches.append(query)
            if page > 1:
                return [], 0
            found = results.get(query, [])
            return list(found), len(found)

        with mock.patch.object(module, "gh_auth_token", return_value=""), \
             mock.patch.object(module, "wait_for_rate_limit"), \
             mock.patch.object(module, "github_search", side_effect=search), \
             mock.patch.object(module, "scrape_all_trending", return_value=[]), \
             mock.patch.object(module, "enrich_trending_metadata", side_effect=lambda repos: list(repos)):
            repos, extra = module.collect_daily([
                {"q": "stars:>100", "sort": "stars", "order": "desc"},
            ])
        return repos, extra, searches


class MatchingLaneTests(MatchingCase):
    def test_with_the_lane_off_no_extra_search_is_made(self):
        module = self.module_with({"enabled": False, "terms": ["acme"], "star_floor": 5})
        repos, extra, searches = self.collect(module, {})
        self.assertEqual(searches, ["stars:>100"])
        self.assertNotIn("match", extra, "a lane that is off must leave no record behind")

    def test_with_no_terms_configured_the_lane_searches_for_nothing(self):
        module = self.module_with({"enabled": True, "terms": []})
        repos, extra, searches = self.collect(module, {})
        self.assertEqual(searches, ["stars:>100"])
        self.assertEqual(extra["match"]["searches"], 0)

    def test_each_term_costs_one_search_at_the_lane_s_own_floor(self):
        module = self.module_with({"enabled": True, "terms": ["acme"], "star_floor": 5})
        repos, extra, searches = self.collect(module, {})
        self.assertIn("acme in:name,description stars:>5", searches)
        self.assertEqual(extra["match"]["searches"], 1)

    def test_a_result_that_carries_the_word_is_kept_and_tagged(self):
        query = "acme in:name,description stars:>5"
        found = item("acme/plugin-one", "an acme plugin for agents")
        module = self.module_with({"enabled": True, "terms": ["acme"], "star_floor": 5})
        repos, extra, searches = self.collect(module, {query: [found]})
        rows = [r for r in repos if r.get("source") == "match"]
        self.assertEqual([r["full_name"] for r in rows], ["acme/plugin-one"])
        self.assertEqual(rows[0]["matched_term"], "acme")
        self.assertEqual(extra["match"]["listed"], 1)

    def test_a_result_that_does_not_carry_the_word_is_dropped(self):
        query = "acme in:name,description stars:>5"
        # A search engine will return this for a loose match; the lane must not.
        found = item("other/thing", "unrelated tool")
        module = self.module_with({"enabled": True, "terms": ["acme"], "star_floor": 5})
        repos, extra, searches = self.collect(module, {query: [found]})
        self.assertEqual([r for r in repos if r.get("source") == "match"], [])
        self.assertEqual(extra["match"]["dropped"], 1)

    def test_a_topic_carrying_the_word_counts_as_a_match(self):
        query = "acme in:name,description stars:>5"
        found = item("someone/tool", "generic description", topics=["acme"])
        module = self.module_with({"enabled": True, "terms": ["acme"], "star_floor": 5})
        repos, extra, searches = self.collect(module, {query: [found]})
        self.assertEqual([r["full_name"] for r in repos if r.get("source") == "match"],
                         ["someone/tool"])

    def test_a_repo_already_found_by_the_main_lanes_is_not_listed_twice(self):
        query = "acme in:name,description stars:>5"
        duplicate = item("acme/plugin-one", "an acme plugin")
        module = self.module_with({"enabled": True, "terms": ["acme"], "star_floor": 5})
        repos, extra, searches = self.collect(module, {"stars:>100": [duplicate], query: [duplicate]})
        names = [r["full_name"] for r in repos]
        self.assertEqual(names.count("acme/plugin-one"), 1)
        self.assertEqual(extra["match"]["listed"], 0)
        self.assertEqual(extra["match"]["duplicates"], 1)


if __name__ == "__main__":
    unittest.main()
