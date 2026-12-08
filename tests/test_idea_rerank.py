"""Rerank the fused candidates before showing them.

The reranker is faked and scores by a table, so the assertions are about order,
batching and honesty (never about a real model).
"""

import io
import json
import os
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

from test_gitradar import ROOT, load_module

INDEX = "scripts/gitradar-index.py"


class FakeReranker:
    """Higher is better; the score is read from the repo's number."""

    error_type = RuntimeError

    def __init__(self, scores=None, fail=False, max_texts=100):
        self.scores = scores or {}
        self.fail = fail
        self.max_texts = max_texts
        self.batches = []

    def rerank(self, query, texts):
        if self.fail:
            raise self.module_error("rerank refused")
        self.batches.append(list(texts))
        scores = []
        for text in texts:
            number = int("".join(ch for ch in text.split("/")[-1] if ch.isdigit()) or 0)
            scores.append(self.scores.get(number, 0.0))
        return scores

    def module_error(self, message):
        # The case puts the module's own error type here before use.
        return self.error_type(message)


class RerankCase(unittest.TestCase):
    def setUp(self):
        import shutil
        import tempfile
        self.folder = tempfile.mkdtemp(prefix="gitradar-rerank-")
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.settings = os.path.join(self.folder, "settings.json")
        with open(ROOT / "config" / "settings.example.json", encoding="utf-8") as handle:
            settings = json.load(handle)
        settings["paths"] = {"data_dir": os.path.join(self.folder, "data"),
                             "output_dir": os.path.join(self.folder, "out")}
        settings["index"] = {"db_path": os.path.join(self.folder, "index.sqlite")}
        settings["meaning"] = {"enabled": False}
        settings["phrases"] = {"enabled": False}
        settings["rerank"] = {"enabled": True, "socket": "/nonexistent.sock", "timeout": 2,
                              "max_texts": 100, "candidates": 100}
        json.dump(settings, open(self.settings, "w", encoding="utf-8"))
        os.makedirs(os.path.join(self.folder, "data"), exist_ok=True)
        with mock.patch.dict(os.environ, {"GITHUB_TOKEN": "invented-test-value"}):
            self.module = load_module("rerank_probe", INDEX,
                                      argv=["probe", "--settings", self.settings])
        self.module.write_index(os.path.join(self.folder, "index.sqlite"), {}, [], embedder=None)

    def seed(self, rows):
        import sqlite3
        conn = sqlite3.connect(os.path.join(self.folder, "index.sqlite"))
        for number in range(rows):
            key = f"acme/tool-{number:03d}"
            body = "semantic view of local files and folders"
            conn.execute("INSERT INTO repos (full_name, display_name, description, topics, stars, sources)"
                         " VALUES (?,?,?,?,?,?)", (key, key, body, "", 1, "catalog"))
            conn.execute("INSERT INTO items_fts (kind, key, name, body) VALUES ('repo', ?, ?, ?)",
                         (key, key, body))
        conn.commit()
        conn.close()

    def run_main(self, reranker, args=(), rows=30, patch_reranker=True):
        self.seed(rows)
        looked = []

        class Module:
            pass

        def labeller(name, at, token=None):
            looked.append(name)
            return {"state": "active", "detail": "", "description": "", "stars": 1, "sources": "catalog"}

        def searcher(radar, query, per_page=10):
            return ([], {"state": "ok", "detail": ""})

        reranker.error_type = self.module.MeaningUnavailable
        out, err = io.StringIO(), io.StringIO()
        patches = [mock.patch.object(self.module, "search_github", searcher),
                   mock.patch.object(self.module, "label_one", labeller)]
        if patch_reranker:
            patches.insert(0, mock.patch.object(self.module, "open_reranker", return_value=reranker))
        from contextlib import ExitStack
        with ExitStack() as stack:
            stack.enter_context(mock.patch.object(sys, "argv",
                                                  [str(ROOT / INDEX), "--settings", self.settings]))
            stack.enter_context(redirect_stdout(out))
            stack.enter_context(redirect_stderr(err))
            for context in patches:
                stack.enter_context(context)
            code = self.module.main([str(ROOT / INDEX), "idea-check",
                                     "semantic view of local files", "--json",
                                     *args, "--settings", self.settings])
        self.assertEqual(code, 0, err.getvalue())
        self.looked = looked
        return json.loads(out.getvalue())


class RerankTests(RerankCase):
    def test_the_shown_order_follows_the_reranker_not_the_fused_order(self):
        reranker = FakeReranker(scores={7: 9.0, 3: 8.0})
        answer = self.run_main(reranker)
        shown = [row["full_name"] for row in answer["parts"]["exists"]]
        self.assertEqual(shown[:2], ["acme/tool-007", "acme/tool-003"])
        self.assertEqual(answer["rerank"]["state"], "ok")

    def test_twenty_rows_by_default_and_twenty_lookups(self):
        answer = self.run_main(FakeReranker(), rows=40)
        shown = sum(len(answer["parts"][bucket]) for bucket in ("exists", "dead", "unchecked"))
        self.assertEqual(shown, 20)
        self.assertEqual(len(self.looked), 20)

    def test_more_candidates_than_the_cap_are_reranked_in_batches(self):
        reranker = FakeReranker(max_texts=100)
        self.run_main(reranker, rows=140)
        sizes = [len(batch) for batch in reranker.batches]
        self.assertTrue(sizes, "the reranker was never called")
        self.assertTrue(all(size <= 100 for size in sizes), sizes)
        self.assertGreaterEqual(sum(sizes), 100)

    def test_when_rerank_is_unavailable_the_answer_says_so_and_keeps_the_fused_order(self):
        answer = self.run_main(FakeReranker(fail=True))
        self.assertEqual(answer["rerank"]["state"], "unavailable")
        self.assertIn("rerank unavailable", answer["rerank"]["detail"])
        self.assertTrue(answer["parts"]["exists"], "the answer lost its rows")

    def test_the_rerank_reports_how_many_rows_it_actually_put_in_the_answer(self):
        answer = self.run_main(FakeReranker(), rows=40)
        shown = sum(len(answer["parts"][bucket]) for bucket in ("exists", "dead", "unchecked"))
        self.assertEqual(answer["rerank"]["shown"], shown, answer["rerank"])
        self.assertEqual(answer["rerank"]["shown"], 20, answer["rerank"])

    def test_the_shown_order_is_the_rerank_order(self):
        scores = {number: float(40 - number) for number in range(40)}
        scores[35] = 99.0
        reranker = FakeReranker(scores=scores)
        answer = self.run_main(reranker, rows=40)
        shown = [row["full_name"] for row in answer["parts"]["exists"]]
        best = sorted(scores.items(), key=lambda item: -item[1])[:5]
        expected = [f"acme/tool-{number:03d}" for number, _score in best]
        self.assertEqual(shown[:5], expected, f"shown {shown[:5]} expected {expected}")
        self.assertGreater(answer["rerank"]["top_score"], 90.0, answer["rerank"])

    def test_with_rerank_off_nothing_is_asked_of_it(self):
        settings = json.load(open(self.settings, encoding="utf-8"))
        settings["rerank"]["enabled"] = False
        json.dump(settings, open(self.settings, "w", encoding="utf-8"))
        with mock.patch.dict(os.environ, {"GITHUB_TOKEN": "invented-test-value"}):
            self.module = load_module("rerank_probe2", INDEX,
                                      argv=["probe", "--settings", self.settings])
        reranker = FakeReranker()
        answer = self.run_main(reranker, patch_reranker=False)
        self.assertEqual(answer["rerank"]["state"], "off")
        self.assertEqual(reranker.batches, [])


if __name__ == "__main__":
    unittest.main()
