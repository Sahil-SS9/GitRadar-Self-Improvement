"""One hundred rows a call, default fields, at the pace the credential buys.

The measured best is a wide cast: GitHub's own relevance order, every word of a short
term, a hundred rows from each. A search-only token is read from the environment
variable the settings name and used for nothing else; without it the searches still
run, anonymously, at a third of the pace, and the lane says so rather than reading ok.
"""

import io
import json
import os
import shutil
import tempfile
import unittest
import urllib.parse
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from types import SimpleNamespace
from unittest import mock

from test_gitradar import ROOT, load_module

INDEX = "scripts/gitradar-index.py"
DISCOVER = "scripts/gitradar-discover.py"


def item(name, stars=1, topics=()):
    return {"full_name": name, "description": "an invented description",
            "topics": list(topics), "stargazers_count": stars}


class Radar:
    def __init__(self, token="core-token"):
        self.token = token

    def gh_auth_token(self):
        return self.token

    def wait_for_rate_limit(self):
        return None


class SearchTests(unittest.TestCase):
    def setUp(self):
        self.module = load_module("search_rows", INDEX, argv=["probe"])
        self.seen = []

    def answer(self, items=()):
        def fake(request, timeout=None):
            self.seen.append(request)
            body = json.dumps({"total_count": len(items), "items": list(items)}).encode()
            return io.BytesIO(body)
        return fake

    def test_one_call_asks_for_one_hundred_rows_on_the_default_fields(self):
        search = self.module.Search(Radar(), token="search-token", sleep=lambda seconds: None)
        with mock.patch("urllib.request.urlopen", self.answer([item("a/b")])):
            rows, outcome = search("notes index")
        self.assertEqual(outcome["state"], "ok")
        self.assertEqual(rows[0]["full_name"], "a/b")
        query = urllib.parse.parse_qs(urllib.parse.urlparse(self.seen[0].full_url).query)
        self.assertEqual(query["per_page"], ["100"])
        self.assertEqual(query["q"], ["notes index"])
        self.assertNotIn("sort", query)
        self.assertNotIn("in:readme", self.seen[0].full_url)

    def test_the_authorisation_header_carries_the_search_token_only(self):
        search = self.module.Search(Radar(token="core-token"), token="search-token",
                                    sleep=lambda seconds: None)
        with mock.patch("urllib.request.urlopen", self.answer()):
            search("notes index")
        self.assertEqual(self.seen[0].get_header("Authorization"), "Bearer search-token")

    def test_without_a_search_token_the_call_is_anonymous_and_slower(self):
        search = self.module.Search(Radar(), token=None)
        self.assertTrue(search.reduced)
        with mock.patch("urllib.request.urlopen", self.answer()):
            search("notes index")
            search("notes index")
        self.assertIsNone(self.seen[0].get_header("Authorization"))
        self.assertEqual(search.gap, 6.0)                  # ten calls a minute, not thirty

    def test_a_token_buys_two_seconds_between_calls(self):
        slept, now = [], [100.0]
        with mock.patch("urllib.request.urlopen", self.answer()):
            self.module.search_github(Radar(), "one", token="search-token",
                                      clock=lambda: now[0], sleep=slept.append)
            now[0] += 0.5                      # the first call cost half a second
            self.module.search_github(Radar(), "two", token="search-token",
                                      clock=lambda: now[0], sleep=slept.append)
        self.assertEqual(len(slept), 1)
        self.assertAlmostEqual(slept[0], 1.5, places=6)

    def test_the_search_window_closes_on_the_clock(self):
        now = [100.0]
        search = self.module.Search(Radar(), token="search-token",
                                    clock=lambda: now[0], deadline=lambda: 110.0)
        with mock.patch("urllib.request.urlopen", self.answer()):
            now[0] = 111.0
            rows, outcome = search("notes index")
        self.assertEqual(rows, [])
        self.assertEqual(outcome["state"], "stopped")

    def test_the_token_never_reaches_the_answer(self):
        search = self.module.Search(Radar(), token="search-token-xyz")
        self.assertNotIn("search-token-xyz", json.dumps(search.lane()["detail"]))
        self.assertNotIn("search-token-xyz", json.dumps(search.lane()))


class SearchSettingTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="gitradar-search-")
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.settings = os.path.join(self.folder, "settings.json")
        with open(os.path.join("config", "settings.example.json"), encoding="utf-8") as handle:
            self.settings_data = json.load(handle)

    def write(self, data):
        json.dump(data, open(self.settings, "w", encoding="utf-8"))

    def test_the_search_token_env_is_a_setting_and_defaults_to_its_own_name(self):
        self.write(self.settings_data)
        discover = load_module("search_settings", DISCOVER, argv=["probe"])
        settings = discover.load_settings(self.settings)
        self.assertEqual(settings["github.search_token_env"], "GITRADAR_GITHUB_TOKEN")

    def test_the_search_token_is_read_from_that_variable_and_not_the_core_one(self):
        self.settings_data["github"] = {"search_token_env": "GITRADAR_SEARCH_TOKEN"}
        self.write(self.settings_data)
        module = load_module("search_settings_env", INDEX, argv=["probe", "--settings", self.settings])
        settings = load_module("search_settings_env_d", DISCOVER,
                               argv=["probe"]).load_settings(self.settings)
        with mock.patch.dict(os.environ, {"GITRADAR_SEARCH_TOKEN": "from-the-search-variable",
                                          "GITHUB_TOKEN": "core-value"}):
            self.assertEqual(module.search_token(settings), "from-the-search-variable")
        with mock.patch.dict(os.environ, {"GITHUB_TOKEN": "core-value"}, clear=True):
            self.assertIsNone(module.search_token(settings))


class LaneTests(unittest.TestCase):
    def setUp(self):
        self.module = load_module("search_lane", INDEX, argv=["probe"])

    def test_an_anonymous_session_reads_reduced_with_the_reason(self):
        search = self.module.Search(Radar(), token=None, sleep=lambda seconds: None)
        lane = search.lane()
        self.assertEqual(lane["state"], "reduced")
        self.assertIn("GITRADAR_GITHUB_TOKEN", lane["detail"])
        self.assertIn("10", lane["detail"])

    def test_a_token_session_reads_ok(self):
        search = self.module.Search(Radar(), token="search-token", sleep=lambda seconds: None)
        self.assertEqual(search.lane()["state"], "ok")


if __name__ == "__main__":
    unittest.main()
