"""The answer stays inside the time budget, however slow everything is.

The clock is faked, so 'slow' costs nothing: the chat model takes its whole
timeout, every search takes six seconds and every lookup a second. What is
asserted is the shape of the answer when that happens - searches cut short and
said so, rows not checked rather than guessed, and the whole thing inside a
minute.
"""

import io
import json
import os
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from unittest import mock

from test_gitradar import ROOT, load_module

INDEX = "scripts/gitradar-index.py"


class Clock:
    def __init__(self, start):
        self.start = start
        self.spent = 0.0

    def now(self):
        return self.start + timedelta(seconds=self.spent)

    def burn(self, seconds):
        self.spent += seconds


class FakeDateTime:
    clock = None

    @classmethod
    def now(cls, tz=None):
        return cls.clock.now()


class BudgetCase(unittest.TestCase):
    def setUp(self):
        import shutil
        import tempfile
        self.folder = tempfile.mkdtemp(prefix="gitradar-budget-")
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.settings = os.path.join(self.folder, "settings.json")
        with open(ROOT / "config" / "settings.example.json", encoding="utf-8") as handle:
            settings = json.load(handle)
        settings["paths"] = {"data_dir": os.path.join(self.folder, "data"),
                             "output_dir": os.path.join(self.folder, "out")}
        settings["index"] = {"db_path": os.path.join(self.folder, "index.sqlite")}
        settings["meaning"] = {"enabled": False}
        settings["phrases"] = {"enabled": True, "endpoint": "http://127.0.0.1:1/v1/chat/completions",
                               "model": "auto", "timeout": 20}
        json.dump(settings, open(self.settings, "w", encoding="utf-8"))
        os.makedirs(os.path.join(self.folder, "data"), exist_ok=True)
        self.clock = Clock(datetime(2026, 12, 7, 21, 0, tzinfo=timezone.utc))
        FakeDateTime.clock = self.clock
        with mock.patch.dict(os.environ, {"GITHUB_TOKEN": "invented-test-value"}):
            self.module = load_module("budget_probe", INDEX,
                                      argv=["probe", "--settings", self.settings])
        self.module.write_index(os.path.join(self.folder, "index.sqlite"), {}, [], embedder=None)

    def run_main(self, chat_seconds=20.0, search_seconds=6.0, lookup_seconds=1.0, rows=30):
        import sqlite3
        conn = sqlite3.connect(os.path.join(self.folder, "index.sqlite"))
        for number in range(rows):
            key = f"acme/tool-{number:02d}"
            body = "filesystem local notes memory recall store helper"
            conn.execute("INSERT INTO repos (full_name, display_name, description, topics, stars, sources)"
                         " VALUES (?,?,?,?,?,?)", (key, key, body, "", 5, "catalog"))
            conn.execute("INSERT INTO items_fts (kind, key, name, body) VALUES ('repo', ?, ?, ?)",
                         (key, key, body))
        conn.commit()
        conn.close()

        answers = [{"full_name": f"acme/tool-{number:02d}", "state": "active", "detail": "",
                    "description": "a filesystem for local notes", "stars": 5, "sources": "catalog"}
                   for number in range(rows)]
        clock, module = self.clock, self.module
        searches, lookups = [], []

        def fake_open(request, timeout=None):
            url = request.full_url if hasattr(request, "full_url") else str(request)
            clock.burn(chat_seconds)          # the model answers only at its timeout
            raise OSError("slow model")

        class Answer:
            def __init__(self, body):
                self.body = body

            def __enter__(self):
                return io.BytesIO(self.body)

            def __exit__(self, *rest):
                return None

        def opener(request, timeout=None):
            url = request.full_url if hasattr(request, "full_url") else str(request)
            clock.burn(chat_seconds)
            raise OSError("slow model")

        def searcher(radar, query, per_page=10, token=None, timeout=None):
            searches.append(query)
            clock.burn(min(search_seconds, timeout or search_seconds))
            return ([], {"state": "ok", "detail": ""})

        def labeller(name, at, token=None):
            lookups.append(name)
            clock.burn(lookup_seconds)
            return {"state": "active", "detail": "", "description": "a filesystem for local notes",
                    "stars": 5, "sources": "catalog"}

        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(self.module, "datetime", FakeDateTime), \
             mock.patch("urllib.request.urlopen", opener), \
             mock.patch.object(self.module, "search_github", searcher), \
             mock.patch.object(self.module, "label_one", labeller), \
             mock.patch.object(sys, "argv", [str(ROOT / INDEX), "--settings", self.settings]), \
             redirect_stdout(out), redirect_stderr(err):
            code = self.module.main([str(ROOT / INDEX), "idea-check",
                                     "filesystem local notes memory recall store", "--json",
                                     "--settings", self.settings])
        return code, json.loads(out.getvalue()) if code == 0 else {}, searches, lookups

    def test_a_slow_model_and_five_slow_searches_still_answer_inside_a_minute(self):
        code, answer, searches, lookups = self.run_main(search_seconds=8.0, lookup_seconds=5.0)
        self.assertEqual(code, 0)
        self.assertLessEqual(answer["budget"]["elapsed"], 60, answer["budget"])
        self.assertLess(len(searches), 5, "every search ran: the budget did not bite")

    def test_when_searches_are_cut_short_the_answer_says_so(self):
        code, answer, searches, lookups = self.run_main(search_seconds=8.0, lookup_seconds=5.0)
        self.assertEqual(answer["live"]["state"], "partial")
        self.assertIn("time budget", answer["live"]["detail"])

    def test_sixteen_terms_are_all_searched_inside_the_answer(self):
        """Ten keywords and six phrases at two seconds a call still fit the window."""
        clock = Clock(datetime(2026, 12, 8, 1, 0, tzinfo=timezone.utc))
        rows = [{"full_name": f"acme/tool-{number:02d}", "state": "active", "detail": "",
                 "description": "a filesystem for local notes", "stars": 1, "sources": "catalog"}
                for number in range(20)]
        terms = [f"term {number}" for number in range(16)]
        seen = []

        def searcher(query, timeout=None):
            seen.append(query)
            clock.burn(2.0)                     # the pace a search token buys
            return [], {"state": "ok", "detail": ""}

        def labeller(name, at, token=None):
            clock.burn(0.3)
            return {"state": "active", "detail": "", "description": "", "stars": 1,
                    "sources": "catalog"}

        answer = self.module.run_idea_check(
            "filesystem local notes memory recall", clock.now(), False, rows, [], searcher,
            labeller, clock=clock.now, queries=terms, limit=20)
        self.assertEqual(len(seen), 16, answer["budget"])
        self.assertLessEqual(answer["budget"]["elapsed"], 55, answer["budget"])

    def test_a_search_is_given_what_is_left_of_its_window_as_its_timeout(self):
        clock = Clock(datetime(2026, 12, 8, 1, 0, tzinfo=timezone.utc))
        seen = []

        def searcher(query, timeout=None):
            seen.append(timeout)
            clock.burn(min(8.0, timeout or 8.0))
            return [], {"state": "ok", "detail": ""}

        self.module.run_idea_check("filesystem local notes", clock.now(), False, [], [], searcher,
                                   lambda name, at, token=None: {"state": "active", "detail": ""},
                                   clock=clock.now, queries=[f"term {n}" for n in range(16)],
                                   limit=20)
        self.assertTrue(all(given is not None for given in seen), seen)
        self.assertLessEqual(max(seen), 30.0)

    def test_rows_that_run_out_of_time_are_not_checked_rather_than_invented(self):
        code, answer, searches, lookups = self.run_main(search_seconds=8.0, lookup_seconds=5.0, rows=30)
        self.assertLessEqual(answer["budget"]["elapsed"], 60)
        unchecked = answer["parts"]["unchecked"]
        self.assertTrue(unchecked, "no row was left unchecked")
        self.assertIn("time", unchecked[0]["state"] + unchecked[0].get("detail", ""))


class WorstCaseDirectTests(unittest.TestCase):
    """Every slow path at once: chat 20 s, five 8-second searches, five 8-second
    web searches and five-second lookups. The answer must still be under a minute."""

    def setUp(self):
        import shutil
        import tempfile
        self.folder = tempfile.mkdtemp(prefix="gitradar-worst-")
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.settings = os.path.join(self.folder, "settings.json")
        with open(ROOT / "config" / "settings.example.json", encoding="utf-8") as handle:
            settings = json.load(handle)
        settings["paths"] = {"data_dir": os.path.join(self.folder, "data"),
                             "output_dir": os.path.join(self.folder, "out")}
        settings["index"] = {"db_path": os.path.join(self.folder, "index.sqlite")}
        settings["meaning"] = {"enabled": False}
        settings["phrases"] = {"enabled": False}
        settings["meaning"] = {"enabled": False}
        settings["web"] = {"enabled": True, "url": "http://127.0.0.1:8088/mcp",
                           "token_env": "WORST_CASE_TOKEN", "timeout": 8,
                           "max_searches": 5, "limit": 10}
        json.dump(settings, open(self.settings, "w", encoding="utf-8"))
        os.makedirs(os.path.join(self.folder, "data"), exist_ok=True)
        with mock.patch.dict(os.environ, {"GITHUB_TOKEN": "invented-test-value"}):
            self.module = load_module("worst_probe", INDEX,
                                      argv=["probe", "--settings", self.settings])

    def test_everything_slow_at_once_is_still_under_a_minute(self):
        clock = Clock(datetime(2026, 12, 8, 1, 0, tzinfo=timezone.utc))
        now = clock.now()
        rows = [{"full_name": f"acme/tool-{number:02d}", "state": "active", "detail": "",
                 "description": "a filesystem for local notes", "stars": 1, "sources": "catalog"}
                for number in range(20)]

        def searcher(query, timeout=None):
            clock.burn(min(8.0, timeout or 8.0))
            return [], {"state": "ok", "detail": ""}

        def web_searcher(query, timeout=None):
            clock.burn(min(28.0, timeout or 28.0))   # a call that hangs to its timeout
            return [], {"state": "ok", "detail": ""}

        def labeller(name, at, token=None):
            clock.burn(5.0)
            return {"state": "active", "detail": "", "description": "", "stars": 1, "sources": "catalog"}

        answer = self.module.run_idea_check(
            "filesystem local notes memory recall", now, False, rows, [], searcher, labeller,
            clock=clock.now, queries=["a", "b", "c", "d", "e"], limit=20,
            web_searcher=web_searcher, web_queries=["a", "b", "c", "d", "e"], web_max=5)
        self.assertLessEqual(answer["budget"]["elapsed"], 60, answer["budget"])
        self.assertGreater(answer["budget"]["searches_cut_short"], 0, answer["budget"])
        lanes = {lane["lane"]: lane for lane in answer["lanes"]}
        self.assertLess(lanes["web"]["searches"], 5, lanes["web"])


if __name__ == "__main__":
    unittest.main()
