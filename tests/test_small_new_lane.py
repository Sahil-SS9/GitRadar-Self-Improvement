"""The small new repo lane (``lanes.small_new.*``).

Recent repositories on configured topics, below the normal star floor, found
before they grow - with a small, explicit cap on how many searches one run may
spend on them, so the lane can never crowd out the lanes that watch the wider
ecosystem.
"""

import json
import os
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from test_settings import SettingsCase


def item(name, created_days_ago=3, stars=12, topics=("mcp",)):
    created = (datetime.now(timezone.utc) - timedelta(days=created_days_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {
        "full_name": name, "description": "an agent tool", "stargazers_count": stars,
        "forks_count": 0, "language": "Python", "topics": list(topics),
        "created_at": created, "pushed_at": created,
        "open_issues_count": 0, "license": {"spdx_id": "MIT"},
        "html_url": f"https://github.com/{name}",
    }


class SmallNewCase(SettingsCase):
    def setUp(self):
        super().setUp()
        self.folder = tempfile.mkdtemp(prefix="gitradar-small-new-")
        self.addCleanup(shutil.rmtree, self.folder, True)

    def module_with(self, small_new, name="small_new_probe"):
        path = os.path.join(self.folder, "settings.json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump({"lanes": {"small_new": small_new}}, handle)
        from test_gitradar import load_module

        return load_module(name, "scripts/gitradar-discover.py",
                           argv=["probe", "--settings", path],
                           data_dir=os.path.join(self.folder, "data"), testcase=self)

    def collect(self, module, results=None):
        results = results or {}
        searches = []

        def search(query, sort="stars", order="desc", per_page=100, page=1):
            searches.append(query)
            found = results.get(query, []) if page == 1 else []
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


class SmallNewLaneTests(SmallNewCase):
    def test_with_the_lane_off_no_extra_search_is_made(self):
        module = self.module_with({"enabled": False, "topics": ["mcp"]})
        repos, extra, searches = self.collect(module)
        self.assertEqual(searches, ["stars:>100"])
        self.assertNotIn("small_new", extra, "a lane that is off must leave no record behind")

    def test_with_no_topics_the_lane_searches_for_nothing(self):
        module = self.module_with({"enabled": True, "topics": []})
        repos, extra, searches = self.collect(module)
        self.assertEqual(searches, ["stars:>100"])
        self.assertEqual(extra["small_new"]["searches"], 0)

    def test_the_query_names_a_topic_a_creation_window_and_the_lane_s_floor(self):
        module = self.module_with({"enabled": True, "topics": ["mcp"], "star_floor": 4,
                                   "created_days": 30})
        repos, extra, searches = self.collect(module)
        cutoff = (datetime.now(timezone.utc) - timedelta(days=30)).strftime("%Y-%m-%d")
        self.assertEqual(searches[-1], f"topic:mcp created:>{cutoff} stars:>4")

    def test_the_cap_limits_the_searches_one_run_may_spend(self):
        module = self.module_with({"enabled": True, "topics": ["mcp", "agents", "llm"],
                                   "max_searches": 2})
        repos, extra, searches = self.collect(module)
        self.assertEqual(extra["small_new"]["searches"], 2)
        small_new_searches = [q for q in searches if q.startswith("topic:")]
        self.assertEqual(len(small_new_searches), 2)

    def test_a_repo_created_before_the_window_is_not_listed(self):
        cutoff = (datetime.now(timezone.utc) - timedelta(days=30)).strftime("%Y-%m-%d")
        query = f"topic:mcp created:>{cutoff} stars:>5"
        old = item("acme/old", created_days_ago=200)
        new = item("acme/new", created_days_ago=2)
        module = self.module_with({"enabled": True, "topics": ["mcp"], "created_days": 30})
        repos, extra, searches = self.collect(module, {query: [old, new]})
        rows = [r for r in repos if r.get("source") == "small_new"]
        self.assertEqual([r["full_name"] for r in rows], ["acme/new"])
        self.assertEqual(extra["small_new"]["skipped"], 1)

    def test_a_row_with_no_creation_date_is_not_listed(self):
        """A repo with no creation date cannot be shown to be new, so it is not new."""
        cutoff = (datetime.now(timezone.utc) - timedelta(days=30)).strftime("%Y-%m-%d")
        query = f"topic:mcp created:>{cutoff} stars:>5"
        undated = item("acme/undated", created_days_ago=2)
        undated["created_at"] = ""
        module = self.module_with({"enabled": True, "topics": ["mcp"], "created_days": 30})
        repos, extra, searches = self.collect(module, {query: [undated]})
        self.assertEqual([r for r in repos if r.get("source") == "small_new"], [],
                         "a row with no creation date was listed as new")
        self.assertEqual(extra["small_new"]["skipped"], 1)

    def test_a_repo_already_found_by_the_main_lanes_is_not_listed_twice(self):
        cutoff = (datetime.now(timezone.utc) - timedelta(days=30)).strftime("%Y-%m-%d")
        query = f"topic:mcp created:>{cutoff} stars:>5"
        found = item("acme/new", created_days_ago=2)
        module = self.module_with({"enabled": True, "topics": ["mcp"], "created_days": 30})
        repos, extra, searches = self.collect(module, {"stars:>100": [found], query: [found]})
        self.assertEqual([r["full_name"] for r in repos].count("acme/new"), 1)
        self.assertEqual(extra["small_new"]["duplicates"], 1)


if __name__ == "__main__":
    unittest.main()
