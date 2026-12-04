"""The Trending step and the recheck both go through the capped lookup.

The public script used to look up every Trending repo with no limit. It now
uses the capped lookup everywhere, so one run makes a bounded number of
requests. These tests pin the wiring: the old unbounded functions are gone,
the collectors and the recheck call the capped ones, and the setting is what
sets the bound. No request is ever made: urlopen is replaced in each test and
the test fails if anything reaches it.
"""

import contextlib
import urllib.request
from unittest import mock

from test_settings import SettingsCase

ROWS = [
    {"full_name": "acme/one", "stars": None, "language": "", "description": ""},
    {"full_name": "acme/two", "stars": None, "language": "", "description": ""},
]


@contextlib.contextmanager
def no_network():
    """Fail on any request; yield the list of attempts (must stay empty)."""
    attempts = []

    def refuse(request, *args, **kwargs):
        attempts.append(getattr(request, "full_url", request))
        raise AssertionError(f"a request was attempted: {attempts[-1]}")

    with mock.patch.object(urllib.request, "urlopen", refuse):
        yield attempts


class TrendingWiringTests(SettingsCase):
    def test_the_old_unbounded_lookups_are_gone(self):
        module = self.load()
        for name in ("enrich_trending_repos", "_repo_metadata"):
            self.assertFalse(hasattr(module, name), f"{name} should have been removed")

    def collect(self, module, method, rows):
        recorded = []

        def capped(batch, *args, **kwargs):
            recorded.append([row["full_name"] for row in batch])
            return list(batch)

        with no_network() as attempts, mock.patch.object(
            module, "load_cache_v2", return_value=(set(), {})
        ), mock.patch.object(module, "save_cache_v2"), mock.patch.object(
            module, "scrape_all_trending", return_value=list(rows)
        ), mock.patch.object(module, "enrich_trending_metadata", side_effect=capped), mock.patch.object(
            module, "github_search", return_value=([], 0)
        ):
            getattr(module, method)([{"q": "q", "sort": "stars", "order": "desc"}])
        self.assertEqual(attempts, [])
        return recorded

    def test_the_daily_collector_enriches_trending_through_the_capped_function(self):
        self.assertEqual(self.collect(self.load(), "collect_daily", ROWS), [["acme/one", "acme/two"]])

    def test_the_weekly_collector_enriches_trending_through_the_capped_function(self):
        self.assertEqual(self.collect(self.load(), "collect_weekly", ROWS), [["acme/one", "acme/two"]])

    def test_the_recheck_looks_repos_up_through_the_capped_lookup_by_default(self):
        module = self.load()
        asked = []

        def lookup(name, timeout=10):
            asked.append(name)
            return {"pushed_at": "2026-11-22T00:00:00Z"}

        with no_network() as attempts, mock.patch.object(
            module, "load_cache_v2", return_value=(set(), {})
        ), mock.patch.object(module, "github_repo_metadata", side_effect=lookup):
            module.run_rechecks(["acme/one"], budget=1)
        self.assertEqual(attempts, [])
        self.assertEqual(asked, ["acme/one"])


class TrendingCapSettingTests(SettingsCase):
    """The setting is what bounds a run; the function's own limit argument is a test seam."""

    def lookups_for(self, settings, count):
        module = self.load("--settings", self.write_settings(settings))
        rows = [{"full_name": f"acme/r{i}", "stars": None} for i in range(count)]
        asked = []

        def lookup(name, timeout=10):
            asked.append(name)
            return {"stargazers_count": 7}

        with no_network() as attempts, mock.patch.object(module, "github_repo_metadata", side_effect=lookup):
            module.enrich_trending_metadata(rows)
        self.assertEqual(attempts, [])
        return asked

    def test_the_default_cap_bounds_a_run(self):
        self.assertEqual(len(self.lookups_for({}, 12)), 5)

    def test_a_configured_cap_bounds_a_run(self):
        self.assertEqual(self.lookups_for({"trending": {"enrich_limit": 2}}, 12), ["acme/r0", "acme/r1"])

    def test_zero_makes_no_lookups_at_all(self):
        self.assertEqual(self.lookups_for({"trending": {"enrich_limit": 0}}, 12), [])


if __name__ == "__main__":
    import unittest

    unittest.main()
