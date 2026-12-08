"""A repo found only by a live search must be able to reach the answer.

The exam's rows were all index-sourced: a hundred index rows filled the candidate
pool, so live hits sat past it and were never ranked or shown. These tests put a
live-only repo against a full index and check it is shown - ranked on meaning, and
with the meaning pass off.
"""

import io
import json
import os
import sys
import unittest
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from unittest import mock

from test_gitradar import ROOT, load_module

INDEX = "scripts/gitradar-index.py"


class LiveReachCase(unittest.TestCase):
    def setUp(self):
        import shutil
        import tempfile
        self.folder = tempfile.mkdtemp(prefix="gitradar-reach-")
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.settings = os.path.join(self.folder, "settings.json")
        with open(ROOT / "config" / "settings.example.json", encoding="utf-8") as handle:
            settings = json.load(handle)
        settings["paths"] = {"data_dir": os.path.join(self.folder, "data"),
                             "output_dir": os.path.join(self.folder, "out")}
        settings["index"] = {"db_path": os.path.join(self.folder, "index.sqlite")}
        settings["meaning"] = {"enabled": True, "socket": "/nonexistent.sock",
                               "model": "fake-embed", "revision": "rev-1", "timeout": 1}
        settings["phrases"] = {"enabled": False}
        settings["web"] = {"enabled": False}
        json.dump(settings, open(self.settings, "w", encoding="utf-8"))
        os.makedirs(os.path.join(self.folder, "data"), exist_ok=True)
        with mock.patch.dict(os.environ, {"GITHUB_TOKEN": "invented-test-value"}):
            self.module = load_module("reach_probe", INDEX, argv=["probe", "--settings", self.settings])
        self.module.write_index(os.path.join(self.folder, "index.sqlite"), {}, [], embedder=None)

    def seed(self, rows=120):
        import sqlite3
        conn = sqlite3.connect(os.path.join(self.folder, "index.sqlite"))
        for number in range(rows):
            key = f"acme/index-{number:03d}"
            body = "filesystem local notes memory recall store"
            conn.execute("INSERT INTO repos (full_name, display_name, description, topics, stars, sources)"
                         " VALUES (?,?,?,?,?,?)", (key, key, body, "", 1, "catalog"))
            conn.execute("INSERT INTO items_fts (kind, key, name, body) VALUES ('repo', ?, ?, ?)",
                         (key, key, body))
        conn.commit()
        conn.close()

    def run_main(self, ranker, live_rows, args=()):
        self.seed()
        if ranker is None:
            settings = json.load(open(self.settings, encoding="utf-8"))
            settings["meaning"]["enabled"] = False
            json.dump(settings, open(self.settings, "w", encoding="utf-8"))
            # Reload before patching, so the patches land in the module main() uses.
            with mock.patch.dict(os.environ, {"GITHUB_TOKEN": "invented-test-value"}):
                self.module = load_module("reach_probe2", INDEX,
                                          argv=["probe", "--settings", self.settings])
        looked = []

        def searcher(radar, query, per_page=10, token=None, timeout=None):
            return (list(live_rows), {"state": "ok", "detail": ""}) if query == "filesystem local" else ([], {"state": "ok", "detail": ""})

        def labeller(name, at, token=None):
            looked.append(name)
            return {"state": "active", "detail": "", "description": "", "stars": 1, "sources": "catalog"}

        out, err = io.StringIO(), io.StringIO()
        with ExitStack() as stack:
            stack.enter_context(mock.patch.object(self.module, "search_github", searcher))
            stack.enter_context(mock.patch.object(self.module, "label_one", labeller))
            if ranker is not None:
                stack.enter_context(mock.patch.object(self.module, "open_embedder", return_value=ranker))
            stack.enter_context(mock.patch.object(sys, "argv",
                                                 [str(ROOT / INDEX), "--settings", self.settings]))
            stack.enter_context(redirect_stdout(out))
            stack.enter_context(redirect_stderr(err))
            code = self.module.main([str(ROOT / INDEX), "idea-check", "filesystem local", "--json",
                                     *args, "--settings", self.settings])
        self.assertEqual(code, 0, err.getvalue())
        self.looked = looked
        return json.loads(out.getvalue())


class Scored:
    """Prefers the live repo, and says so in a way no index row can match."""

    dim = 2

    def encode(self, text):
        return [1.0, 1.0] if "fresh" in text else [0.0, 1.0]

    def encode_query(self, text):
        return [1.0, 0.0]

    def describe(self):
        return {"model": "fake-embed", "revision": "rev-1", "dim": 2}


def live(full_name):
    return {"full_name": full_name, "state": "active", "detail": "", "description": "fresh find",
            "stars": 3, "sources": "live search"}


class LiveReachTests(LiveReachCase):
    def test_a_live_only_repo_is_ranked_and_shown(self):
        answer = self.run_main(Scored(), [live("acme/fresh-tool")])
        shown = [row["full_name"] for row in answer["parts"]["exists"]]
        self.assertIn("acme/fresh-tool", shown, shown[:5])
        self.assertIn("acme/fresh-tool", self.looked)

    def test_the_live_row_is_not_pushed_out_by_a_full_index_pool(self):
        answer = self.run_main(Scored(), [live("acme/fresh-tool")])
        self.assertEqual(answer["ranking"]["candidates"], 121)   # every index row the search returned, plus the live one
        self.assertEqual(len(answer["parts"]["exists"]) + len(answer["parts"]["dead"]), 20)

    def test_without_the_meaning_pass_a_live_row_still_reaches_the_answer(self):
        answer = self.run_main(None, [live("acme/fresh-tool")])
        shown = [row["full_name"] for row in answer["parts"]["exists"]]
        self.assertIn("acme/fresh-tool", shown, shown)

    def test_a_live_row_that_is_also_in_the_index_stays_one_row(self):
        answer = self.run_main(Scored(), [live("acme/index-007")])
        names = [row["full_name"] for row in answer["parts"]["exists"]]
        self.assertEqual(names.count("acme/index-007"), 1, names[:10])


if __name__ == "__main__":
    unittest.main()
