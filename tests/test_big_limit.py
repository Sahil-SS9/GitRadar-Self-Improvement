"""Asking for many rows must not empty the pool of live rows.

With `-n 300`, the index half of the pool was sized to the rows asked for - so three
hundred index rows filled the pool and every live row was cut off the end. The
practice set hit it: each idea found nothing, while the same phrase found the repo
by hand. The pool is now `ranking.pool` rows wide, whatever the answer asks for; the
number asked for only decides how many of the pool are shown.
"""

import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from unittest import mock

from test_gitradar import ROOT, load_module

INDEX = "scripts/gitradar-index.py"


def item(name):
    owner, repo = name.split("/")
    return {"full_name": name, "name": repo, "owner": {"login": owner},
            "description": "a notes index", "html_url": f"https://github.com/{name}",
            "stargazers_count": 1, "topics": [], "archived": False,
            "pushed_at": "2026-01-01T00:00:00Z", "created_at": "2025-01-01T00:00:00Z",
            "fork": False}


class BigLimitTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="gitradar-biglimit-")
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.settings = os.path.join(self.folder, "settings.json")
        with open(ROOT / "config" / "settings.example.json", encoding="utf-8") as handle:
            settings = json.load(handle)
        settings["paths"] = {"data_dir": os.path.join(self.folder, "data"),
                             "output_dir": os.path.join(self.folder, "out")}
        settings["index"] = {"db_path": os.path.join(self.folder, "index.sqlite")}
        settings["meaning"] = {"enabled": True, "socket": "/nonexistent.sock",
                               "model": "fake-embed", "revision": "rev-1", "timeout": 2}
        settings["phrases"] = {"enabled": False}
        settings["web"] = {"enabled": False}
        json.dump(settings, open(self.settings, "w", encoding="utf-8"))
        os.makedirs(os.path.join(self.folder, "data"), exist_ok=True)
        with mock.patch.dict(os.environ, {"GITHUB_TOKEN": "invented-test-value"}):
            self.module = load_module("biglimit", INDEX, argv=["probe", "--settings", self.settings])
        self.module.write_index(os.path.join(self.folder, "index.sqlite"), {}, [], embedder=None)

    def run_main(self, limit):
        import sqlite3
        conn = sqlite3.connect(os.path.join(self.folder, "index.sqlite"))
        for number in range(350):
            key = f"acme/index-{number:03d}"
            conn.execute("INSERT OR REPLACE INTO repos (full_name, display_name, description,"
                         " topics, stars, sources) VALUES (?,?,?,?,?,?)",
                         (key, key, "a notes index", "", 1, "catalog"))
            conn.execute("INSERT INTO items_fts (kind, key, name, body) VALUES ('repo', ?, ?, ?)",
                         (key, key, "a notes index"))
        conn.commit()
        conn.close()

        def searcher(radar, query, per_page=30, token=None, timeout=None):
            return [item("acme/live-one")], {"state": "ok", "detail": ""}

        def labeller(name, at, token=None):
            return {"state": "active", "detail": ""}

        class Flat:
            """Every row the same distance from the idea: the votes decide."""

            dim = 2

            def encode(self, text):
                return [1.0, 0.0]

            def encode_query(self, text):
                return [1.0, 0.0]

            def describe(self):
                return {"model": "fake-embed", "revision": "rev-1", "dim": 2}

        out = io.StringIO()
        with ExitStack() as stack:
            stack.enter_context(mock.patch.object(self.module, "search_github", searcher))
            stack.enter_context(mock.patch.object(self.module, "open_embedder", return_value=Flat()))
            stack.enter_context(mock.patch.object(self.module, "label_one", labeller))
            stack.enter_context(mock.patch.object(sys, "argv",
                                                 [str(ROOT / INDEX), "--settings", self.settings]))
            stack.enter_context(redirect_stdout(out))
            stack.enter_context(redirect_stderr(io.StringIO()))
            code = self.module.main([str(ROOT / INDEX), "idea-check", "notes index", "--json",
                                     "-n", str(limit), "--settings", self.settings])
        self.assertEqual(code, 0)
        answer = json.loads(out.getvalue())
        return [row["full_name"] for bucket in ("exists", "dead", "unchecked")
                for row in answer["parts"][bucket]], answer

    def test_asking_for_a_large_answer_still_keeps_the_live_row(self):
        shown, answer = self.run_main(300)
        self.assertIn("acme/live-one", shown, shown[:5])
        # The pool is the ranking setting's three hundred rows, live row included -
        # not three hundred index rows with the live row cut off the end.
        self.assertEqual(len(shown), 300, len(shown))

    def test_a_small_answer_still_shows_only_what_was_asked_for(self):
        shown, answer = self.run_main(20)
        self.assertEqual(len(shown), 20, len(shown))


if __name__ == "__main__":
    unittest.main()
