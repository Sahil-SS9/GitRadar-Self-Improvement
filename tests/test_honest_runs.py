"""Honest runs: refusal labels, stop-after-refusal, and the partial warning.

A refused search used to look like a quiet day. Three behaviours make it
visible, and each has a switch so the default can stay exactly as it is:

* a 403 that says it is a limit is ``rate_limited``; any other 403 is
  ``permission_denied``;
* with ``runs.stop_after_refusal`` on (the public tool's own behaviour), the
  first refused search ends the searching and the run finishes with what it
  has;
* with ``runs.honest_partial`` on, such a run says ``partial run`` with the
  counts in its post and exits non-zero.
"""

import contextlib
import email.message
import io
import json
import unittest
import urllib.error
from unittest import mock

from test_settings import SettingsCase


def http_error(code, body="", headers=None):
    message = email.message.Message()
    for key, value in (headers or {}).items():
        message[key] = value
    return urllib.error.HTTPError(
        "https://api.github.com/search/repositories", code, "refused", message,
        io.BytesIO(body.encode()),
    )


class RefusalLabelTests(SettingsCase):
    def search_with(self, error, document=None):
        module = self.load("--settings", self.write_settings(document or {}), name="label_probe")
        with mock.patch.object(module, "gh_auth_token", return_value="tok"), \
             mock.patch.object(module, "wait_for_rate_limit"), \
             mock.patch.object(module.urllib.request, "urlopen", side_effect=error):
            items, total = module.github_search("stars:>100")
        return module, items, total

    def label(self, module):
        counts = module.acquisition_status()["counts"]
        self.assertEqual(sum(counts.values()), 1, counts)
        return next(iter(counts))

    def test_a_429_is_a_rate_limit(self):
        module, items, total = self.search_with(http_error(429))
        self.assertEqual(self.label(module), "rate_limited")
        self.assertEqual((items, total), ([], -1))

    def test_a_403_that_says_the_quota_is_spent_is_a_rate_limit(self):
        module, _, _ = self.search_with(http_error(403, headers={"X-RateLimit-Remaining": "0"}))
        self.assertEqual(self.label(module), "rate_limited")

    def test_a_403_that_says_secondary_rate_limit_is_a_rate_limit(self):
        module, _, _ = self.search_with(http_error(403, body='{"message":"You have exceeded a secondary rate limit"}'))
        self.assertEqual(self.label(module), "rate_limited")

    def test_any_other_403_is_a_permission_problem(self):
        module, _, _ = self.search_with(http_error(403, body='{"message":"Resource not accessible by integration"}'))
        self.assertEqual(self.label(module), "permission_denied")

    def test_with_stop_after_refusal_off_a_refusal_is_not_a_sentinel(self):
        module, items, total = self.search_with(http_error(429),
                                                {"runs": {"stop_after_refusal": False}})
        self.assertEqual(self.label(module), "rate_limited")
        self.assertEqual((items, total), ([], 0))


class StopAfterRefusalTests(SettingsCase):
    def collect(self, module, search):
        with mock.patch.object(module, "gh_auth_token", return_value=""), \
             mock.patch.object(module, "wait_for_rate_limit"), \
             mock.patch.object(module, "github_search", side_effect=search), \
             mock.patch.object(module, "scrape_all_trending", return_value=[]), \
             mock.patch.object(module, "enrich_trending_metadata", side_effect=lambda repos: list(repos)), \
             mock.patch.object(module, "load_cache_v2", return_value=(set(), {})), \
             mock.patch.object(module, "save_cache_v2", return_value=True):
            return module.collect_daily([
                {"q": "language:python stars:>50", "sort": "stars", "order": "desc"},
                {"q": "language:typescript stars:>50", "sort": "stars", "order": "desc"},
            ])

    def test_the_sentinel_stops_daily_after_the_first_refused_search(self):
        module = self.load(name="stop_daily")
        calls = []

        def search(query, sort="stars", order="desc", per_page=100, page=1):
            calls.append(query)
            return [], -1

        repos, _ = self.collect(module, search)
        self.assertEqual(repos, [])
        self.assertEqual(calls, ["language:python stars:>50"])

    def test_with_the_rule_off_every_query_is_still_tried(self):
        module = self.load("--settings", self.write_settings(
            {"runs": {"stop_after_refusal": False}}), name="stop_off")
        calls = []

        def search(query, sort="stars", order="desc", per_page=100, page=1):
            calls.append(query)
            return [], 0

        repos, _ = self.collect(module, search)
        self.assertEqual(repos, [])
        self.assertEqual(calls, ["language:python stars:>50", "language:typescript stars:>50"])

    def test_the_sentinel_stops_weekly_after_the_first_refused_search(self):
        module = self.load(name="stop_weekly")
        calls = []

        def search(query, sort="stars", order="desc", per_page=100, page=1):
            calls.append(query)
            return [], -1

        with mock.patch.object(module, "recheck_tracked", return_value={"enabled": False}), \
             mock.patch.object(module, "gh_auth_token", return_value=""), \
             mock.patch.object(module, "wait_for_rate_limit"), \
             mock.patch.object(module, "github_search", side_effect=search), \
             mock.patch.object(module, "scrape_all_trending", return_value=[]), \
             mock.patch.object(module, "enrich_trending_metadata", side_effect=lambda repos: list(repos)), \
             mock.patch.object(module, "load_cache_v2", return_value=(set(), {})), \
             mock.patch.object(module, "save_cache_v2", return_value=True):
            repos, _stats = module.collect_weekly([
                {"q": "language:python stars:>50", "sort": "stars", "order": "desc"},
                {"q": "language:go stars:>50", "sort": "stars", "order": "desc"},
            ])
        self.assertEqual(repos, [])
        self.assertEqual(calls, ["language:python stars:>50"])


class HonestPartialTests(SettingsCase):
    def run_main(self, document, error):
        module = self.load("--settings", self.write_settings(document), name="honest_probe")
        out = io.StringIO()
        with mock.patch.object(module, "gh_auth_token", return_value="tok"), \
             mock.patch.object(module, "wait_for_rate_limit"), \
             mock.patch.object(module.urllib.request, "urlopen", side_effect=error), \
             mock.patch.object(module, "scrape_all_trending", return_value=[]), \
             contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = module.main()
        return module, code, out.getvalue()

    def test_off_a_refused_search_still_reads_as_an_ordinary_run(self):
        module, code, shown = self.run_main({"output": {"stdout_format": "text"}}, http_error(429))
        self.assertEqual(code, 0)
        self.assertNotIn("partial run", shown.lower())

    def test_on_a_refused_search_says_partial_run_with_the_counts_and_exits_non_zero(self):
        module, code, shown = self.run_main(
            {"output": {"stdout_format": "text"}, "runs": {"honest_partial": True}},
            http_error(429),
        )
        self.assertNotEqual(code, 0)
        self.assertIn("partial run", shown.lower())
        self.assertIn("rate_limited", shown)

    def test_on_a_complete_run_exits_zero_without_a_warning(self):
        page = {"items": [], "total_count": 0}
        handle = mock.MagicMock()
        handle.read.return_value = json.dumps(page).encode()
        handle.__enter__.return_value = handle
        handle.__exit__.return_value = False
        module = self.load("--settings", self.write_settings(
            {"output": {"stdout_format": "text"}, "runs": {"honest_partial": True}}),
            name="honest_clean")
        out = io.StringIO()
        with mock.patch.object(module, "gh_auth_token", return_value="tok"), \
             mock.patch.object(module, "wait_for_rate_limit"), \
             mock.patch.object(module.urllib.request, "urlopen", return_value=handle), \
             mock.patch.object(module, "scrape_all_trending", return_value=[]), \
             contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = module.main()
        self.assertEqual(code, 0)
        self.assertNotIn("partial run", out.getvalue().lower())


if __name__ == "__main__":
    unittest.main()
