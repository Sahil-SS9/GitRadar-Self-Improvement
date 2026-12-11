"""The query writer: the idea as the kind of project plus its subjects, in an author's words.

Measured on a sealed set: eight queries of three to five words, each a kind of project joined to the
idea's concrete subjects, returned a known answer for 19 of 34 ideas, where the older prompt's lone
words only returned the popular repos sharing a word. These tests hold the prompt to that shape, and
the parser to the list it asks for. The older keyword-and-phrase shape still parses.
"""

import json
import unittest

from test_gitradar import load_module

MEANING = "scripts/gitradar-meaning.py"


class PromptTests(unittest.TestCase):
    def setUp(self):
        self.system = load_module("writer", MEANING, argv=["probe"]).Phrases.SYSTEM.lower()

    def test_it_writes_for_someone_who_knows_no_project_names(self):
        self.assertIn("knows no project names", self.system)

    def test_it_asks_for_the_kind_of_project_in_authors_words(self):
        self.assertIn("kind", self.system)
        for kind in ("mcp server", "agent skill", "cli", "browser extension", "self-hosted"):
            self.assertIn(kind, self.system)

    def test_it_asks_for_concrete_subjects(self):
        self.assertIn("subject", self.system)
        self.assertIn("file formats", self.system)

    def test_it_asks_for_eight_queries_of_three_to_five_words_never_one(self):
        self.assertIn("8 queries", self.system)
        self.assertIn("3 to 5 lowercase words", self.system)
        self.assertIn("never a single word", self.system)

    def test_it_rules_out_brands_and_filler(self):
        self.assertIn("no brand names", self.system)
        self.assertIn("tool, app", self.system)

    def test_it_still_says_why_exact_words_matter(self):
        self.assertIn("every word", self.system)


class ParserTests(unittest.TestCase):
    def setUp(self):
        self.module = load_module("writer_parse", MEANING, argv=["probe"])

    def test_queries_are_kept_up_to_eight_as_phrases(self):
        terms = self.module.clean_terms(json.dumps({
            "kind": ["mcp server"], "subjects": ["calendar"],
            "queries": [f"mcp server calendar {n}" for n in range(12)]}))
        self.assertEqual(terms["keywords"], [])
        self.assertEqual(len(terms["phrases"]), 8)

    def test_a_lone_word_query_is_dropped(self):
        terms = self.module.clean_terms(json.dumps({"queries": ["calendar", "calendar free slots"]}))
        self.assertEqual(terms["phrases"], ["calendar free slots"])

    def test_a_six_word_query_is_dropped(self):
        terms = self.module.clean_terms(json.dumps({
            "queries": ["one two three four five six", "mcp server calendar"]}))
        self.assertEqual(terms["phrases"], ["mcp server calendar"])

    def test_the_older_shape_still_reads(self):
        terms = self.module.clean_terms(json.dumps({"keywords": ["notes"],
                                                    "phrases": ["search local notes"]}))
        self.assertEqual(terms, {"keywords": ["notes"], "phrases": ["search local notes"]})


if __name__ == "__main__":
    unittest.main()
