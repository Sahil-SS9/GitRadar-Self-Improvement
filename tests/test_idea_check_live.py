"""The live half of the idea check, driven end to end through ``main()``.

Everything here runs the real command line, the real radar module and the real
labeller; only ``urllib.request.urlopen`` is replaced by a fake GitHub that
records every URL it is asked for and answers with invented bodies. No network,
no token beyond an invented value in the environment.
"""

import io
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
import urllib.error
import urllib.parse
import urllib.request
from contextlib import redirect_stderr, redirect_stdout
from email.message import Message
from unittest import mock

from test_gitradar import ROOT, load_module

INDEX = "scripts/gitradar-index.py"
FRESH = "2026-12-01T00:00:00Z"


class Answer(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return None


class FakeGitHub:
    """Records every URL; answers searches and one-repo lookups from fixtures."""

    def __init__(self, search=(200, {"items": [], "total_count": 0}), repo=None):
        self.search = search
        self.responses = search if isinstance(search, list) else None
        self.repo = repo or (lambda url: (200, {"full_name": url.split("/repos/")[1],
                                                "pushed_at": FRESH, "archived": False}))
        self.urls = []

    def search_urls(self):
        return [u for u in self.urls if "/search/repositories" in u]

    def queries(self):
        return [urllib.parse.parse_qs(urllib.parse.urlsplit(u).query)["q"][0]
                for u in self.search_urls()]

    def __call__(self, request, timeout=None):
        url = request.full_url if hasattr(request, "full_url") else request
        self.urls.append(url)
        if "/search/repositories" in url:
            if self.responses is not None:
                index = len(self.search_urls()) - 1
                status, body = self.responses[min(index, len(self.responses) - 1)]
            else:
                status, body = self.search
        else:
            status, body = self.repo(url)
        if status != 200:
            headers = Message()
            headers["x-ratelimit-remaining"] = "0" if status in (403, 429) else "10"
            raise urllib.error.HTTPError(url, status, "fake", headers, io.BytesIO(b"{}"))
        return Answer(json.dumps(body).encode())


def item(full_name, description="memory", stars=10, **extra):
    body = {"full_name": full_name, "description": description, "stargazers_count": stars}
    body.update(extra)
    return body


class LiveCase(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="gitradar-idea-live-")
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.settings = os.path.join(self.folder, "settings.json")
        with open(ROOT / "config" / "settings.example.json", encoding="utf-8") as handle:
            settings = json.load(handle)
        settings["paths"] = {"data_dir": os.path.join(self.folder, "data"),
                             "output_dir": os.path.join(self.folder, "out")}
        settings["index"]["db_path"] = os.path.join(self.folder, "index.sqlite")
        with open(self.settings, "w", encoding="utf-8") as handle:
            json.dump(settings, handle)
        os.makedirs(os.path.join(self.folder, "data"), exist_ok=True)
        with mock.patch.dict(os.environ, {"GITHUB_TOKEN": "invented-test-value"}):
            self.module = load_module("live_probe", INDEX,
                                      argv=["probe", "--settings", self.settings], testcase=self)
        self.make_index([])

    def make_index(self, repos):
        conn = sqlite3.connect(os.path.join(self.folder, "index.sqlite"))
        if not getattr(self, "_schema_made", False):
            conn.executescript(self.module.SCHEMA)
            self._schema_made = True
        for repo in repos:
            key = repo["full_name"].lower()
            conn.execute("DELETE FROM repos WHERE full_name = ?", (key,))
            conn.execute("DELETE FROM items_fts WHERE key = ?", (key,))
            conn.execute("INSERT INTO repos (full_name, display_name, description, topics, stars,"
                         " sources) VALUES (?, ?, ?, ?, ?, ?)",
                         (key, repo["full_name"], repo.get("description", ""), "",
                          repo.get("stars"), repo.get("sources", "radar_lists")))
            conn.execute("INSERT INTO items_fts (kind, key, name, body) VALUES ('repo', ?, ?, ?)",
                         (key, key, repo.get("description", "")))
        conn.commit()
        conn.close()

    def run_main(self, idea="local memory store", extra=(), github=None, as_json=True):
        github = github or FakeGitHub()
        flags = ["--json"] if as_json else []
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(urllib.request, "urlopen", github), \
             mock.patch.object(sys, "argv", [str(ROOT / INDEX), "--settings", self.settings]), \
             mock.patch.dict(os.environ, {"GITHUB_TOKEN": "invented-test-value",
                                          "GITRADAR_GITHUB_TOKEN": "invented-search-value"}), \
             redirect_stdout(out), redirect_stderr(err):
            code = self.module.main([str(ROOT / INDEX), "idea-check", idea, *flags,
                                     "--settings", self.settings, *extra])
        return code, out.getvalue(), err.getvalue(), github

    def answer(self, idea="local memory store", extra=(), github=None):
        code, out, err, github = self.run_main(idea, extra, github)
        self.assertEqual(code, 0, err)
        return json.loads(out), github


class PlainSearchTests(LiveCase):
    def test_the_live_search_asks_github_without_a_date_window(self):
        answer, github = self.answer()
        self.assertTrue(github.queries(), "no live search was made")
        for query in github.queries():
            self.assertNotIn("pushed:", query, query)
            self.assertNotIn("created:", query, query)
        # One call per phrase, on the default fields.
        self.assertEqual(github.queries(), ["local memory store"])

    def test_an_old_repo_is_still_found_live(self):
        github = FakeGitHub(search=(200, {"items": [item("acme/old-crate", created_at="2019-03-02T00:00:00Z")],
                                          "total_count": 1}))
        answer, _ = self.answer(github=github)
        names = [row["full_name"] for row in answer["parts"]["exists"]]
        self.assertEqual(names, ["acme/old-crate"])

    def test_the_fallback_search_is_capped_at_eight_words(self):
        answer, github = self.answer(idea="one, two, three, four, five, six, seven, eight, nine, ten")
        words = ["one", "two", "three", "four", "five", "six", "seven", "eight"]
        self.assertEqual(len(github.queries()), self.module.LIVE_SEARCH_CAP)
        self.assertEqual(sorted(github.queries()), sorted(words))


class TypedOutcomeTests(LiveCase):
    """A search that was refused or failed is never reported as a clean one."""

    def test_a_refused_search_is_reported_as_refused(self):
        answer, _ = self.answer(github=FakeGitHub(search=(403, {"message": "API rate limit exceeded"})))
        self.assertEqual(answer["live"]["state"], "refused")
        self.assertIn("rate_limited", answer["live"]["detail"])
        self.assertEqual(answer["parts"]["gap"]["live_search"], "refused")

    def test_a_failed_search_is_reported_as_failed(self):
        answer, _ = self.answer(github=FakeGitHub(search=(500, {})))
        self.assertEqual(answer["live"]["state"], "failed")
        self.assertIn("500", answer["live"]["detail"])
        self.assertEqual(answer["parts"]["gap"]["live_search"], "failed")

    def test_one_refusal_among_answers_is_partial_not_ok(self):
        github = FakeGitHub(search=[(200, {"items": [item("acme/one")], "total_count": 1}),
                                    (403, {"message": "secondary rate limit"})])
        answer, _ = self.answer(idea="one, two", github=github)
        self.assertEqual(answer["live"]["state"], "partial")
        self.assertIn("1 of 2", answer["live"]["detail"])
        self.assertIn("refused", answer["live"]["detail"])

    def test_the_answer_never_calls_a_failed_search_ok(self):
        for status in (401, 403, 429, 500, 503):
            answer, _ = self.answer(github=FakeGitHub(search=(status, {})))
            self.assertNotEqual(answer["live"]["state"], "ok", status)
            self.assertNotEqual(answer["parts"]["gap"]["live_search"], "ok", status)

    def test_the_markdown_says_the_live_search_was_refused(self):
        github = FakeGitHub(search=(403, {"message": "rate limit"}))
        out = self.run_main(github=github, as_json=False)[1]
        self.assertIn("- github: refused", out)
        self.assertIn("rate_limited", out)


class UncheckedAndRenamedTests(LiveCase):
    """"Not looked at" is its own answer, and a moved repo is judged where it is."""

    def test_a_lookup_that_failed_lands_in_not_checked_not_dead(self):
        def repo(url):
            name = url.split("/repos/")[1]
            return (500, {}) if name == "acme/flaky" else (200, {"full_name": name,
                                                                "pushed_at": FRESH, "archived": False})
        github = FakeGitHub(search=(200, {"items": [item("acme/flaky")], "total_count": 1}), repo=repo)
        answer, _ = self.answer(github=github)
        self.assertEqual([r["full_name"] for r in answer["parts"]["unchecked"]], ["acme/flaky"])
        self.assertEqual(answer["parts"]["dead"], [])
        self.assertEqual(answer["parts"]["gap"]["found"]["unchecked"], 1)
        self.assertEqual(answer["parts"]["gap"]["found"]["dead"], 0)

    def test_a_renamed_repo_that_is_active_is_shown_as_live(self):
        def repo(url):
            return (200, {"full_name": "acme/new-home", "pushed_at": FRESH, "archived": False})
        github = FakeGitHub(search=(200, {"items": [item("acme/moved")], "total_count": 1}), repo=repo)
        answer, _ = self.answer(github=github)
        rows = answer["parts"]["exists"]
        self.assertEqual([r["full_name"] for r in rows], ["acme/moved"])
        self.assertIn("renamed from acme/moved", rows[0]["detail"])
        self.assertIn("acme/new-home", rows[0]["detail"])
        self.assertEqual(answer["parts"]["dead"], [])

    def test_a_renamed_repo_that_is_archived_is_dead_as_archived(self):
        def repo(url):
            return (200, {"full_name": "acme/new-home", "pushed_at": FRESH, "archived": True})
        github = FakeGitHub(search=(200, {"items": [item("acme/moved")], "total_count": 1}), repo=repo)
        answer, _ = self.answer(github=github)
        self.assertEqual([(r["full_name"], r["state"]) for r in answer["parts"]["dead"]],
                         [("acme/moved", "archived")])

    def test_the_markdown_has_a_not_checked_section(self):
        def repo(url):
            return (500, {})
        out = self.run_main(github=FakeGitHub(search=(200, {"items": [item("acme/flaky")]}), repo=repo),
                            as_json=False)[1]
        self.assertIn("## Not checked", out)
        self.assertIn("acme/flaky", out.split("## Not checked")[1].split("##")[0])


class MatchLiveToIndexTests(LiveCase):
    """A repo we already hold is recognised even when the live search found it."""

    def setUp(self):
        super().setUp()
        # Held in the library, but its text does not match the idea, so it is
        # not among the index's own hits - only the live search can surface it.
        self.make_index([{"full_name": "acme/mem", "description": "unrelated words",
                          "sources": "library"}])

    def test_a_live_hit_we_hold_a_library_page_for_is_already_ours(self):
        github = FakeGitHub(search=(200, {"items": [item("Acme/Mem")], "total_count": 1}))
        answer, _ = self.answer(github=github)
        ours = [row["full_name"].lower() for row in answer["parts"]["already_ours"]["repos"]]
        self.assertEqual(ours, ["acme/mem"])

    def test_a_repo_found_both_ways_is_listed_once_and_looked_up_once(self):
        self.make_index([{"full_name": "acme/mem", "description": "local memory store",
                          "sources": "library"}])
        github = FakeGitHub(search=(200, {"items": [item("Acme/Mem", stars=900)], "total_count": 1}))
        answer, _ = self.answer(github=github)
        names = [row["full_name"].lower() for row in answer["parts"]["exists"]]
        self.assertEqual(names, ["acme/mem"])
        lookups = [u for u in github.urls if "/repos/" in u]
        self.assertEqual(len(lookups), 1, lookups)

    def test_the_index_row_decides_what_we_hold_about_it(self):
        github = FakeGitHub(search=(200, {"items": [item("Acme/Mem", description="live text")],
                                          "total_count": 1}))
        answer, _ = self.answer(github=github)
        row = answer["parts"]["exists"][0]
        self.assertIn("library", row["sources"])
        self.assertIn("live search", row["sources"])


class StarCountTests(LiveCase):
    def test_a_live_row_carries_its_star_count(self):
        github = FakeGitHub(search=(200, {"items": [item("acme/tool", stars=4321)], "total_count": 1}))
        answer, _ = self.answer(github=github)
        self.assertEqual(answer["parts"]["exists"][0]["stars"], 4321)


class WaitClockTests(LiveCase):
    def test_after_waiting_the_labels_use_the_time_after_the_wait(self):
        from datetime import datetime, timezone
        from test_idea_check import NOW
        later = NOW.replace(hour=6, minute=50)
        seen = []
        self.module.run_idea_check(
            idea="t", now=NOW.replace(hour=6, minute=20), wait=True,
            index_rows=[{"full_name": "acme/x", "description": "", "sources": "", "stars": 1}], note_rows=[],
            searcher=lambda query: ([], {"state": "ok", "detail": ""}),
            labeller=lambda name, at: seen.append(at) or {"state": "active", "detail": ""},
            sleeper=lambda seconds: None, clock=lambda: later,
        )
        self.assertEqual(seen, [later])


class EmptyIndexTests(LiveCase):
    """The reviewer's probe hands over an index file that was never built."""

    def test_a_live_hit_with_an_unbuilt_index_file_still_answers(self):
        with open(os.path.join(self.folder, "index.sqlite"), "w", encoding="utf-8"):
            pass  # a zero-byte file, as the probe leaves it
        self.module.idea_rows = lambda db, query, limit, *rest: ([], [])
        github = FakeGitHub(search=(200, {"items": [item("acme/tool", stars=7)], "total_count": 1}))
        code, out, err, _ = self.run_main(github=github)
        self.assertEqual(code, 0, err)
        payload = json.loads(out)
        self.assertEqual([r["full_name"] for r in payload["parts"]["exists"]], ["acme/tool"])


class MergeSourceDuplicationTests(LiveCase):
    """Two searches returning the same unheld repo must not repeat its source."""

    def test_the_same_unheld_repo_from_two_searches_says_live_search_once(self):
        github = FakeGitHub(search=[(200, {"items": [item("acme/tool")], "total_count": 1}),
                                    (200, {"items": [item("acme/tool")], "total_count": 1})])
        answer, _ = self.answer(idea="one, two", github=github)
        self.assertEqual([r["full_name"] for r in answer["parts"]["exists"]], ["acme/tool"])
        self.assertEqual(answer["parts"]["exists"][0]["sources"], "live search")


class RowCapTests(LiveCase):
    """The answer shows -n rows, and only those rows are looked up."""

    def test_twenty_live_hits_make_ten_rows_and_ten_lookups(self):
        items = [item(f"acme/tool-{number:02d}") for number in range(20)]
        github = FakeGitHub(search=(200, {"items": items, "total_count": 20}))
        answer, _ = self.answer(extra=("-n", "10"), github=github)
        shown = sum(len(answer["parts"][bucket]) for bucket in ("exists", "dead", "unchecked"))
        self.assertEqual(shown, 10)
        self.assertEqual(len([url for url in github.urls if "/repos/" in url]), 10)
