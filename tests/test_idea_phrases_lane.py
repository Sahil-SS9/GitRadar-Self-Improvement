"""The phrase model is a lane, and meaning says how many rows it added.

The void exam's answers fell back to word pairs because the local chat model was
down, and the only sign was a phrase inside the live block - easy to miss. A reader
must see the model's state next to every other lane. And a meaning search that
reads "ok" while contributing nothing is the same fault the lanes were built to
stop: it reports its rows, and none means empty.
"""

import io
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from unittest import mock

from test_gitradar import ROOT, load_module
from test_idea_meaning import FakeEmbedder

INDEX = "scripts/gitradar-index.py"


class PhrasesCase(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="gitradar-phrases-")
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.settings = os.path.join(self.folder, "settings.json")
        with open(ROOT / "config" / "settings.example.json", encoding="utf-8") as handle:
            settings = json.load(handle)
        settings["paths"] = {"data_dir": os.path.join(self.folder, "data"),
                             "output_dir": os.path.join(self.folder, "out")}
        settings["index"] = {"db_path": os.path.join(self.folder, "index.sqlite")}
        settings["meaning"] = {"enabled": False}
        settings["phrases"] = {"enabled": True, "endpoint": "http://127.0.0.1:8091/v1/chat/completions",
                               "model": "auto", "timeout": 5}
        settings["meaning"] = {"enabled": False}
        settings["web"] = {"enabled": False}
        json.dump(settings, open(self.settings, "w", encoding="utf-8"))
        os.makedirs(os.path.join(self.folder, "data"), exist_ok=True)
        with mock.patch.dict(os.environ, {"GITHUB_TOKEN": "invented-test-value"}):
            self.module = load_module("phrases_probe", INDEX,
                                      argv=["probe", "--settings", self.settings])
        self.module.write_index(os.path.join(self.folder, "index.sqlite"), {}, [],
                                embedder=FakeEmbedder() if settings["meaning"]["enabled"] else None)

    def settings_update(self, **changes):
        settings = json.load(open(self.settings, encoding="utf-8"))
        for key, value in changes.items():
            settings[key] = value
        json.dump(settings, open(self.settings, "w", encoding="utf-8"))
        with mock.patch.dict(os.environ, {"GITHUB_TOKEN": "invented-test-value"}):
            self.module = load_module("phrases_probe", INDEX,
                                      argv=["probe", "--settings", self.settings])

    def seed(self, rows, embedder=None):
        conn = sqlite3.connect(os.path.join(self.folder, "index.sqlite"))
        for name, body in rows:
            if embedder is not None:
                conn.execute("INSERT OR REPLACE INTO repo_vectors (key, vector) VALUES (?,?)",
                             (name, self.module.pack_vector(embedder.encode(body))))
            conn.execute("INSERT OR REPLACE INTO repos (full_name, display_name, description,"
                         " topics, stars, sources) VALUES (?,?,?,?,?,?)",
                         (name, name, body, "", 1, "catalog"))
            conn.execute("DELETE FROM items_fts WHERE key = ?", (name,))
            conn.execute("INSERT INTO items_fts (kind, key, name, body) VALUES ('repo', ?, ?, ?)",
                         (name, name, body))
        conn.commit()
        conn.close()

    def run_main(self, maker, idea="filesystem local notes memory recall", rows=(), embedder=None):
        self.seed(rows, embedder)
        searched = []

        def searcher(radar, query, per_page=10, token=None, timeout=None):
            searched.append(query)
            return [], {"state": "ok", "detail": ""}

        out = io.StringIO()
        with ExitStack() as stack:
            stack.enter_context(mock.patch.object(self.module, "search_github", searcher))
            stack.enter_context(mock.patch.object(self.module, "open_phrases", return_value=maker))
            stack.enter_context(mock.patch.object(sys, "argv",
                                                 [str(ROOT / INDEX), "--settings", self.settings]))
            stack.enter_context(redirect_stdout(out))
            stack.enter_context(redirect_stderr(io.StringIO()))
            code = self.module.main([str(ROOT / INDEX), "idea-check", idea, "--json",
                                     "--settings", self.settings])
        self.assertEqual(code, 0)
        self.searched = searched
        answer = json.loads(out.getvalue())
        return answer, {lane["lane"]: lane for lane in answer["lanes"]}


class Maker:
    def __init__(self, phrases=(), error=""):
        self.phrases = list(phrases)
        self.error = error

    def ask(self, idea):
        return {"keywords": [], "phrases": self.phrases}


class PhrasesLaneTests(PhrasesCase):
    def test_a_model_that_answers_is_a_lane_that_says_so(self):
        answer, lanes = self.run_main(Maker(["local notes index", "file memory store"]))
        self.assertEqual(lanes["phrases"]["state"], "ok", lanes["phrases"])
        self.assertIn("0 keywords and 2 phrases", lanes["phrases"]["detail"])
        self.assertEqual([query.split(" in:")[0] for query in self.searched[:2]],
                         ["local notes index", "file memory store"])

    def test_a_model_that_cannot_answer_is_unavailable_with_its_reason(self):
        answer, lanes = self.run_main(Maker([], error="HTTP Error 503: Service Unavailable"))
        self.assertEqual(lanes["phrases"]["state"], "unavailable", lanes["phrases"])
        self.assertIn("503", lanes["phrases"]["detail"])
        self.assertTrue(self.searched, "the word pairs should still be searched")

    def test_phrases_off_reads_off(self):
        self.settings_update(phrases={"enabled": False})
        answer, lanes = self.run_main(None)
        self.assertEqual(lanes["phrases"]["state"], "off", lanes["phrases"])

    def test_the_markdown_carries_the_phrases_line(self):
        answer, _lanes = self.run_main(Maker([], error="connection refused"))
        out = io.StringIO()
        with redirect_stdout(out):
            print(self.module.render_markdown(answer))
        self.assertIn("- phrases: unavailable", out.getvalue())

    def enable_meaning(self):
        self.settings_update(meaning={"enabled": True, "socket": "/nonexistent.sock",
                                      "model": "fake-embed", "revision": "rev-1", "timeout": 1})
        embedder = FakeEmbedder()
        self.module.write_index(os.path.join(self.folder, "index.sqlite"), [], [], embedder=embedder)
        return embedder

    def test_a_meaning_search_that_adds_no_rows_is_empty(self):
        embedder = self.enable_meaning()
        with mock.patch.object(self.module, "open_embedder", return_value=embedder):
            answer, lanes = self.run_main(Maker(["local notes index"]),
                                         rows=[("acme/memory-tool", "local memory store")])
        self.assertLessEqual(lanes["meaning"]["rows"], 1)
        # The one repo is found by the words too, so meaning added nothing new.
        self.assertEqual(lanes["meaning"]["state"], "empty", lanes["meaning"])

    def test_a_meaning_search_that_adds_a_row_reports_it(self):
        embedder = self.enable_meaning()
        with mock.patch.object(self.module, "open_embedder", return_value=embedder):
            # Word search needs every word; this row carries only the meaning half.
            answer, lanes = self.run_main(Maker(["memory"]),
                                         rows=[("acme/recall-thing", "recall")], embedder=embedder)
        self.assertEqual(lanes["meaning"]["state"], "ok", lanes["meaning"])
        self.assertGreaterEqual(lanes["meaning"]["rows"], 1, lanes["meaning"])
        self.assertLessEqual(lanes["meaning"]["rows"], 20, lanes["meaning"])

    def test_meaning_counts_rows_in_the_answer_not_the_pool_it_searched(self):
        embedder = self.enable_meaning()
        pool = [(f"acme/recall-{number:02d}", "recall") for number in range(30)]
        with mock.patch.object(self.module, "open_embedder", return_value=embedder):
            answer, lanes = self.run_main(Maker(["memory"]), idea="memory", rows=pool,
                                         embedder=embedder)
        shown = sum(len(answer["parts"][bucket]) for bucket in ("exists", "dead", "unchecked"))
        self.assertEqual(shown, 20, shown)
        self.assertEqual(lanes["meaning"]["rows"], shown, lanes["meaning"])


if __name__ == "__main__":
    unittest.main()
