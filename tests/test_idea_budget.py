"""The answer stays inside the time budget, however slow everything is.

Time is faked, so 'slow' costs nothing: the chat model takes its whole timeout, each
search takes eight seconds, each lookup five. What is asserted is the shape of the
answer when that happens - searches cut short and said so, rows not checked rather
than guessed, and the whole thing inside a minute.

The searches go eight at a time, so a call of eight seconds costs eight seconds of
wall time for each eight of them: sixteen such calls are sixteen seconds, not a
hundred and twenty-eight.
"""

import io
import json
import os
import sys
import threading
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from unittest import mock

from test_gitradar import ROOT, load_module

INDEX = "scripts/gitradar-index.py"
NOW = datetime(2026, 12, 8, 1, 0, tzinfo=timezone.utc)


class Stopwatch:
    """The seconds the code believes have passed; the fakes spend them."""

    def __init__(self):
        self.now = 0.0
        self.lock = threading.Lock()

    def __call__(self):
        with self.lock:
            return self.now

    def burn(self, seconds):
        with self.lock:
            self.now += seconds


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
        self.clock = Stopwatch()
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

        clock, module = self.clock, self.module
        searches, lookups = [], []
        lanes = 8          # github.search_workers: a call's cost is shared by the pool

        def opener(request, timeout=None):
            clock.burn(chat_seconds)          # the model answers only at its timeout
            raise OSError("slow model")

        def searcher(radar, query, per_page=10, token=None, timeout=None):
            searches.append(query)
            clock.burn(min(search_seconds, timeout or search_seconds) / lanes)
            return ([], {"state": "ok", "detail": ""})

        def labeller(name, at, token=None):
            lookups.append(name)
            clock.burn(lookup_seconds)
            return {"state": "active", "detail": "", "description": "a filesystem for local notes",
                    "stars": 5, "sources": "catalog"}

        out, err = io.StringIO(), io.StringIO()
        with mock.patch("urllib.request.urlopen", opener), \
             mock.patch.object(self.module.time, "monotonic", clock), \
             mock.patch.object(self.module, "search_github", searcher), \
             mock.patch.object(self.module, "label_one", labeller), \
             mock.patch.object(sys, "argv", [str(ROOT / INDEX), "--settings", self.settings]), \
             redirect_stdout(out), redirect_stderr(err):
            code = self.module.main([str(ROOT / INDEX), "idea-check",
                                     "filesystem local notes memory recall store", "--json",
                                     "--settings", self.settings])
        return code, json.loads(out.getvalue()) if code == 0 else {}, searches, lookups

    def test_a_slow_model_and_slow_searches_still_answer_inside_a_minute(self):
        code, answer, searches, lookups = self.run_main(search_seconds=8.0, lookup_seconds=5.0)
        self.assertEqual(code, 0)
        self.assertLessEqual(answer["budget"]["elapsed"], 55, answer["budget"])
        self.assertTrue(searches, "no search ran at all")

    def test_every_term_is_asked_when_the_pool_has_room(self):
        """Sixteen terms at eight seconds, eight at a time: sixteen seconds, not 128."""
        asked = []

        def searcher(query, timeout=None):
            asked.append(query)
            self.clock.burn(min(8.0, timeout or 8.0) / 8)
            return [], {"state": "ok", "detail": ""}

        answer = self.module.run_idea_check(
            "filesystem local notes", NOW, False, [], [], searcher,
            lambda name, at, token=None: {"state": "active", "detail": ""},
            stopwatch=self.clock, queries=[f"term {n}" for n in range(16)], limit=20)
        self.assertEqual(len(asked), 16, answer["budget"])
        self.assertEqual(answer["budget"]["searches_cut_short"], 0, answer["budget"])
        self.assertLessEqual(answer["budget"]["elapsed"], 55, answer["budget"])

    def test_a_search_is_given_what_is_left_of_its_window_as_its_timeout(self):
        seen = []

        def searcher(query, timeout=None):
            seen.append(timeout)
            self.clock.burn(min(2.0, timeout or 2.0) / 8)
            return [], {"state": "ok", "detail": ""}

        self.module.run_idea_check(
            "filesystem local notes", NOW, False, [], [], searcher,
            lambda name, at, token=None: {"state": "active", "detail": ""},
            stopwatch=self.clock, queries=[f"term {n}" for n in range(16)], limit=20)
        self.assertTrue(all(given is not None for given in seen), seen)
        self.assertLessEqual(max(seen), 30.0)

    def test_the_whole_answer_including_the_phrase_model_stays_inside_the_budget(self):
        """The deadlines count from when the command started, not from after the phrase model:
        a 20-second model call must leave the searches and checks less time, not push the answer
        past its minute (a sealed-exam answer took 63 s this way)."""
        code, answer, searches, lookups = self.run_main(chat_seconds=20.0, search_seconds=8.0,
                                                        lookup_seconds=5.0, rows=30)
        self.assertEqual(code, 0)
        self.assertLessEqual(answer["budget"]["phases"]["total"], 56, answer["budget"])

    def test_rows_that_run_out_of_time_are_not_checked_rather_than_invented(self):
        code, answer, searches, lookups = self.run_main(search_seconds=8.0, lookup_seconds=5.0,
                                                        rows=30)
        self.assertLessEqual(answer["budget"]["elapsed"], 55, answer["budget"])
        unchecked = answer["parts"]["unchecked"]
        self.assertTrue(unchecked, "no row was left unchecked")
        self.assertIn("time", unchecked[0]["state"] + unchecked[0].get("detail", ""))


class WallTests(unittest.TestCase):
    """Every slow path at once, and one search that never answers."""

    def setUp(self):
        import shutil
        import tempfile
        self.folder = tempfile.mkdtemp(prefix="gitradar-wall-")
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.settings = os.path.join(self.folder, "settings.json")
        with open(ROOT / "config" / "settings.example.json", encoding="utf-8") as handle:
            settings = json.load(handle)
        settings["paths"] = {"data_dir": os.path.join(self.folder, "data"),
                             "output_dir": os.path.join(self.folder, "out")}
        settings["index"] = {"db_path": os.path.join(self.folder, "index.sqlite")}
        settings["meaning"] = {"enabled": False}
        settings["phrases"] = {"enabled": False}
        settings["web"] = {"enabled": True, "url": "http://127.0.0.1:8088/mcp",
                           "token_env": "WORST_CASE_TOKEN", "timeout": 8,
                           "max_searches": 5, "limit": 10}
        json.dump(settings, open(self.settings, "w", encoding="utf-8"))
        os.makedirs(os.path.join(self.folder, "data"), exist_ok=True)
        with mock.patch.dict(os.environ, {"GITHUB_TOKEN": "invented-test-value"}):
            self.module = load_module("wall_probe", INDEX,
                                      argv=["probe", "--settings", self.settings])
        self.clock = Stopwatch()

    def test_everything_slow_and_one_search_that_never_answers_still_fits_a_minute(self):
        clock = self.clock
        rows = [{"full_name": f"acme/tool-{number:02d}", "state": "active", "detail": "",
                 "description": "a filesystem for local notes", "stars": 1, "sources": "catalog"}
                for number in range(20)]

        def searcher(query, timeout=None):
            if query == "never":
                clock.burn(timeout or 60.0)     # the call that never answers
                return [], {"state": "failed", "detail": "timed out"}
            clock.burn(min(8.0, timeout or 8.0) / 8)
            return [], {"state": "ok", "detail": ""}

        def web_searcher(query, timeout=None):
            clock.burn(min(8.0, timeout or 8.0))
            return [], {"state": "ok", "detail": ""}

        def labeller(name, at, token=None):
            clock.burn(5.0)
            return {"state": "active", "detail": "", "description": "", "stars": 1,
                    "sources": "catalog"}

        answer = self.module.run_idea_check(
            "filesystem local notes memory recall", NOW, False, rows, [], searcher, labeller,
            stopwatch=clock, queries=["a", "b", "c", "never", "d"], limit=20,
            web_searcher=web_searcher, web_queries=["a", "b", "c", "d", "e"], web_max=5)
        self.assertLessEqual(answer["budget"]["elapsed"], 58, answer["budget"])
        lanes = {lane["lane"]: lane for lane in answer["lanes"]}
        self.assertNotEqual(lanes["github"]["state"], "ok", lanes["github"])
        self.assertLessEqual(lanes["web"]["searches"], 5, lanes["web"])


if __name__ == "__main__":
    unittest.main()
