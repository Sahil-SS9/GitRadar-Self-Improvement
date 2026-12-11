"""Two kinds of search term from one model call.

GitHub matches every word of a query and does not stem, so a four-word phrase asks a
narrow question and a one-to-three-word keyword asks a wide one. The research measured
short author keywords at 8-9 ideas of ten against 4-7 for phrases alone. One call
returns both: the keywords to cast wide, the phrases to cast at an angle.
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

MEANING = "scripts/gitradar-meaning.py"
INDEX = "scripts/gitradar-index.py"

REPLY = {
    "keywords": ["notes index", "full-text search", "markdown notes", "sqlite fts",
                 "note taking", "markdown", "notes", "search", "index", "cli", "extra"],
    "phrases": ["search local notes", "index markdown folder", "notes index", "sqlite fts",
                "a very long phrase that nobody would type", "command line notes"],
}


class TermTests(unittest.TestCase):
    def setUp(self):
        self.module = load_module("terms", MEANING, argv=["probe"])

    def test_the_reply_is_split_into_keywords_and_phrases_with_the_caps(self):
        terms = self.module.clean_terms(json.dumps(REPLY))
        self.assertEqual(len(terms["keywords"]), 8)
        self.assertEqual(terms["phrases"], ["search local notes", "index markdown folder",
                                            "command line notes"])

    def test_a_keyword_is_one_to_three_words_and_a_phrase_two_to_five(self):
        terms = self.module.clean_terms(json.dumps({
            "keywords": ["notes", "one two three", "one two three four"],
            "phrases": ["one", "one two", "one two three four five", "one two three four five six"]}))
        self.assertEqual(terms["keywords"], ["notes", "one two three"])
        self.assertEqual(terms["phrases"], ["one two", "one two three four five"])

    def test_a_term_appears_once_across_both_lists(self):
        terms = self.module.clean_terms(json.dumps({
            "keywords": ["notes index", "sqlite fts"],
            "phrases": ["notes index", "sqlite fts", "markdown folder"]}))
        self.assertEqual(terms["keywords"], ["notes index", "sqlite fts"])
        self.assertEqual(terms["phrases"], ["markdown folder"])

    def test_the_system_prompt_asks_for_kind_subjects_and_queries_and_why(self):
        system = self.module.Phrases.SYSTEM.lower()
        for field in ("kind", "subjects", "queries"):
            self.assertIn(field, system)
        self.assertIn("every word", system)

    def test_a_reply_that_is_only_an_array_still_works_as_phrases(self):
        terms = self.module.clean_terms('["notes index", "full text"]')
        self.assertEqual(terms["keywords"], [])
        self.assertEqual(terms["phrases"], ["notes index", "full text"])


class AskTests(unittest.TestCase):
    """One call, not two: a recorder stands in for the model, so no socket is involved."""

    def setUp(self):
        self.bodies = []

    def opener(self, request, timeout=None):
        self.bodies.append(json.loads(request.data))
        payload = json.dumps({"choices": [{"message": {"content": json.dumps(REPLY)}}]}).encode()
        return io.BytesIO(payload)

    def test_one_call_returns_both_lists(self):
        module = load_module("terms_ask", MEANING, argv=["probe"])
        maker = module.Phrases("http://127.0.0.1:1/v1/chat/completions", model="auto",
                               timeout=5, opener=self.opener)
        terms = maker.ask("index my notes")
        self.assertEqual(len(self.bodies), 1, maker.error)
        self.assertEqual(self.bodies[0]["chat_template_kwargs"], {"enable_thinking": False})
        self.assertTrue(terms["keywords"])
        self.assertTrue(terms["phrases"])


class IndexTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="gitradar-terms-")
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.settings = os.path.join(self.folder, "settings.json")
        with open(ROOT / "config" / "settings.example.json", encoding="utf-8") as handle:
            settings = json.load(handle)
        settings["paths"] = {"data_dir": os.path.join(self.folder, "data"),
                             "output_dir": os.path.join(self.folder, "out")}
        settings["index"] = {"db_path": os.path.join(self.folder, "index.sqlite")}
        settings["meaning"] = {"enabled": False}
        settings["phrases"] = {"enabled": True, "endpoint": "http://127.0.0.1:9/v1/chat/completions",
                               "model": "auto", "timeout": 1}
        settings["meaning"] = {"enabled": False}
        settings["web"] = {"enabled": False}
        json.dump(settings, open(self.settings, "w", encoding="utf-8"))
        os.makedirs(os.path.join(self.folder, "data"), exist_ok=True)
        with mock.patch.dict(os.environ, {"GITHUB_TOKEN": "invented-test-value"}):
            self.module = load_module("terms_index", INDEX, argv=["probe", "--settings", self.settings])
        self.module.write_index(os.path.join(self.folder, "index.sqlite"), {}, [], embedder=None)

    def run_main(self, model_reply):
        seen = []

        def searcher(radar, query, per_page=100, token=None, timeout=None):
            seen.append(query)
            return [], {"state": "ok", "detail": ""}

        maker = mock.MagicMock()
        maker.ask.return_value = model_reply
        maker.error = ""
        out = io.StringIO()
        with ExitStack() as stack:
            stack.enter_context(mock.patch.object(self.module, "search_github", searcher))
            stack.enter_context(mock.patch.object(self.module, "open_phrases", return_value=maker))
            stack.enter_context(mock.patch.object(sys, "argv",
                                                 [str(ROOT / INDEX), "--settings", self.settings]))
            stack.enter_context(redirect_stdout(out))
            stack.enter_context(redirect_stderr(io.StringIO()))
            code = self.module.main([str(ROOT / INDEX), "idea-check", "index my notes", "--json",
                                     "--settings", self.settings])
        self.assertEqual(code, 0, out.getvalue()[:500])
        self.seen = seen
        return json.loads(out.getvalue())

    def test_every_keyword_and_phrase_is_searched(self):
        answer = self.run_main({"keywords": ["notes index", "sqlite fts"],
                                "phrases": ["search local notes"]})
        # The order is the model's; the shape a query is asked in is another item's business.
        # The two kinds alternate, so neither queues behind the other, and they go at
        # once - so what is pinned is which terms were asked, not who went first.
        self.assertEqual(sorted(self.seen), sorted(["notes index", "search local notes", "sqlite fts"]))
        self.assertEqual(answer["live"]["phrases"], ["notes index", "search local notes", "sqlite fts"])
        self.assertEqual(answer["live"]["phrase_method"], "model")

    def test_the_lane_counts_both_kinds(self):
        answer = self.run_main({"keywords": ["notes index", "sqlite fts"],
                                "phrases": ["search local notes"]})
        phrases = [lane for lane in answer["lanes"] if lane["lane"] == "phrases"][0]
        self.assertEqual(phrases["state"], "ok")
        self.assertIn("2 keywords", phrases["detail"])
        self.assertIn("1 phrase", phrases["detail"])

    def test_no_model_answer_falls_back_to_the_idea_words_and_says_so(self):
        answer = self.run_main({"keywords": [], "phrases": []})
        self.assertTrue(self.seen)
        self.assertEqual(answer["live"]["phrase_method"], "words")
        phrases = [lane for lane in answer["lanes"] if lane["lane"] == "phrases"][0]
        self.assertEqual(phrases["state"], "unavailable")


if __name__ == "__main__":
    unittest.main()
