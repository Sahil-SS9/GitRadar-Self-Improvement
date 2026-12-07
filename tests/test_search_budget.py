"""The per-run search budget (``search.cap_per_run``).

Every search counts against the cap. At the cap the run stops searching,
finishes with what it has, and says so in its stats, its run record and its
post - so a short list can never be read as a quiet day. The cap is off by
default (0), which is what a settings file written before the switch means.
"""

import contextlib
import io
import json
import unittest
from unittest import mock

from test_settings import SettingsCase


class Opener:
    """A urlopen stand-in answering one search page and then an empty one."""

    def __init__(self, items=()):
        self.pages = [list(items), []]
        self.calls = 0

    def __call__(self, request, *args, **kwargs):
        index = self.calls
        self.calls += 1
        items = self.pages[index] if index < len(self.pages) else []
        body = {"items": items, "total_count": len(self.pages[0])}
        handle = mock.MagicMock()
        handle.read.return_value = json.dumps(body).encode()
        handle.__enter__.return_value = handle
        handle.__exit__.return_value = False
        return handle


def one_page(items=()):
    return Opener(items)


class BudgetUnitTests(SettingsCase):
    def module_with(self, document, name="budget_probe"):
        return self.load("--settings", self.write_settings(document), name=name)

    def test_no_cap_by_default(self):
        module = self.module_with({})
        self.assertEqual(module.SEARCH_CAP, 0)
        self.assertFalse(module.search_budget()["reached"])

    def test_at_the_cap_a_search_makes_no_request_and_is_not_counted(self):
        module = self.module_with({"search": {"cap_per_run": 2}})
        opener = one_page()
        with mock.patch.object(module, "gh_auth_token", return_value="tok"), \
             mock.patch.object(module, "wait_for_rate_limit"), \
             mock.patch.object(module.urllib.request, "urlopen", side_effect=opener):
            for _ in range(2):
                module.github_search("topic:a")
            calls_before = opener.calls
            items, total = module.github_search("topic:b")

        self.assertEqual(opener.calls, calls_before, "the capped search still made a request")
        self.assertEqual((items, total), ([], 0))
        budget = module.search_budget()
        self.assertEqual(budget, {"cap": 2, "used": 2, "reached": True})

    def test_a_new_run_starts_with_an_unspent_budget(self):
        module = self.module_with({"search": {"cap_per_run": 1}})
        module._search_uses["used"] = 1
        self.assertTrue(module.search_budget()["reached"])
        module.reset_search_budget()
        self.assertFalse(module.search_budget()["reached"])


class CollectorBudgetTests(SettingsCase):
    def module_with(self, name):
        return self.load("--settings", self.write_settings({"search": {"cap_per_run": 1}}), name=name)

    def test_collect_daily_stops_issuing_queries_at_the_cap(self):
        module = self.module_with("budget_daily")
        opener = one_page()
        queries = [
            {"q": "stars:>100", "sort": "stars", "order": "desc"},
            {"q": "language:python stars:>50", "sort": "stars", "order": "desc"},
            {"q": "topic:mcp stars:>10", "sort": "stars", "order": "desc"},
        ]
        with mock.patch.object(module, "gh_auth_token", return_value="tok"), \
             mock.patch.object(module, "wait_for_rate_limit"), \
             mock.patch.object(module.urllib.request, "urlopen", side_effect=opener), \
             mock.patch.object(module, "scrape_all_trending", return_value=[]), \
             mock.patch.object(module, "enrich_trending_metadata", side_effect=lambda repos: list(repos)), \
             mock.patch.object(module, "save_cache_v2", return_value=True), \
             contextlib.redirect_stderr(io.StringIO()):
            module.collect_daily(queries)

        # One search is allowed; the other two queries are never sent.
        self.assertEqual(opener.calls, 1)
        self.assertEqual(module.search_budget()["used"], 1)

    def test_collect_weekly_honours_the_same_cap(self):
        module = self.module_with("budget_weekly")
        opener = one_page()
        queries = [
            {"q": "stars:>100", "sort": "stars", "order": "desc"},
            {"q": "language:go stars:>50", "sort": "stars", "order": "desc"},
        ]
        with mock.patch.object(module, "gh_auth_token", return_value="tok"), \
             mock.patch.object(module, "wait_for_rate_limit"), \
             mock.patch.object(module.urllib.request, "urlopen", side_effect=opener), \
             mock.patch.object(module, "scrape_all_trending", return_value=[]), \
             mock.patch.object(module, "enrich_trending_metadata", side_effect=lambda repos: list(repos)), \
             mock.patch.object(module, "save_cache_v2", return_value=True), \
             mock.patch.object(module, "recheck_tracked", return_value={"enabled": False}), \
             contextlib.redirect_stderr(io.StringIO()):
            module.collect_weekly(queries)

        self.assertEqual(opener.calls, 1)


class LaneOrderTests(SettingsCase):
    def test_a_budget_spent_on_the_original_lanes_leaves_the_new_lanes_nothing(self):
        """The original lanes come first, so a small budget cannot starve them."""
        settings = self.write_settings({
            "search": {"cap_per_run": 1},
            "lanes": {"match": {"enabled": True, "terms": ["acme"], "star_floor": 5}},
        })
        module = self.load("--settings", settings, name="budget_order")
        opener = one_page()
        # The real search runs: the cap lives inside it, so stubbing it would
        # remove the very thing this test is about.
        with mock.patch.object(module, "gh_auth_token", return_value="tok"), \
             mock.patch.object(module, "wait_for_rate_limit"), \
             mock.patch.object(module.urllib.request, "urlopen", side_effect=opener), \
             mock.patch.object(module, "scrape_all_trending", return_value=[]), \
             mock.patch.object(module, "enrich_trending_metadata", side_effect=lambda repos: list(repos)), \
             contextlib.redirect_stderr(io.StringIO()):
            repos, extra = module.collect_daily([
                {"q": "stars:>100", "sort": "stars", "order": "desc"},
                {"q": "language:go stars:>50", "sort": "stars", "order": "desc"},
            ])

        self.assertEqual(opener.calls, 1, "more than one search reached the network")
        self.assertEqual(extra["match"]["searches"], 0, "the new lane searched after the budget was spent")


class CappedRunReportTests(SettingsCase):
    def test_a_capped_run_says_so_in_its_stats_its_record_and_its_post(self):
        settings = self.write_settings({"search": {"cap_per_run": 1}, "output": {"stdout_format": "text"}})
        module = self.load("--settings", settings, name="budget_main")
        item = {
            "full_name": "acme/widget", "description": "agent tooling mcp server",
            "stargazers_count": 500, "forks_count": 1, "language": "Python",
            "topics": ["llm", "mcp"], "created_at": "2026-11-01T00:00:00Z",
            "pushed_at": "2026-11-20T00:00:00Z", "open_issues_count": 0,
            "license": {"spdx_id": "MIT"}, "html_url": "https://github.com/acme/widget",
        }
        opener = one_page([item])
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(module, "gh_auth_token", return_value="tok"), \
             mock.patch.object(module, "wait_for_rate_limit"), \
             mock.patch.object(module.urllib.request, "urlopen", side_effect=opener), \
             mock.patch.object(module, "scrape_all_trending", return_value=[]), \
             mock.patch.object(module, "enrich_trending_metadata", side_effect=lambda repos: list(repos)), \
             contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            module.main()

        with open(module.MANIFEST_FILE, encoding="utf-8") as handle:
            manifest = json.load(handle)
        with open(module.DISCOVERIES_MODE_FILE, encoding="utf-8") as handle:
            discoveries = json.load(handle)
        self.assertEqual(manifest["search_budget"], {"cap": 1, "used": 1, "reached": True})
        self.assertEqual(discoveries["stats"]["search_budget"]["reached"], True)
        self.assertIn("Search budget reached", out.getvalue())


if __name__ == "__main__":
    unittest.main()
