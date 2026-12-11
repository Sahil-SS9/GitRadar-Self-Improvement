"""The query writer: the idea rewritten as the words a repository author would use.

Measured on a sealed set before it was built (the research behind this release): a model asked, from
the idea text only, for eight one-to-three-word author keywords and four behaviour phrases reached
answers that the older phrase prompt never did, on the same GitHub endpoint. These tests hold the
prompt to that measured shape, and the parser to the lists it asks for.
"""

import json
import unittest

from test_gitradar import load_module

MEANING = "scripts/gitradar-meaning.py"


class PromptTests(unittest.TestCase):
    def setUp(self):
        self.system = load_module("writer", MEANING, argv=["probe"]).Phrases.SYSTEM.lower()

    def test_it_writes_for_someone_who_knows_no_project_names(self):
        self.assertIn("does not know any project names", self.system)

    def test_it_asks_for_the_words_an_author_puts_in_a_name_description_or_topics(self):
        self.assertIn("name, description or topics", self.system)
        for kind in ("concrete nouns", "file formats", "protocols", "abbreviations", "domain words"):
            self.assertIn(kind, self.system)

    def test_it_asks_for_eight_keywords_and_four_behaviour_phrases(self):
        self.assertIn("8 queries of 1 to 3", self.system)
        self.assertIn("4 queries of 3 to 5", self.system)
        self.assertIn("behaviour", self.system)

    def test_it_rules_out_brands_and_filler(self):
        self.assertIn("no brand names", self.system)
        self.assertIn("tool, app or simple", self.system)

    def test_it_still_says_why_short_terms_win(self):
        self.assertIn("every word", self.system)


class ParserTests(unittest.TestCase):
    def setUp(self):
        self.module = load_module("writer_parse", MEANING, argv=["probe"])

    def test_eight_keywords_and_four_phrases_are_kept(self):
        terms = self.module.clean_terms(json.dumps({
            "keywords": [f"word{n}" for n in range(12)],
            "phrases": [f"watch a folder {n}" for n in range(7)]}))
        self.assertEqual(len(terms["keywords"]), 8)
        self.assertEqual(len(terms["phrases"]), 4)

    def test_a_five_word_behaviour_phrase_is_kept(self):
        terms = self.module.clean_terms(json.dumps({
            "keywords": [], "phrases": ["back up a watched folder", "one two three four five six"]}))
        self.assertEqual(terms["phrases"], ["back up a watched folder"])

    def test_a_two_word_phrase_from_a_model_that_ran_short_is_still_used(self):
        terms = self.module.clean_terms(json.dumps({"keywords": [], "phrases": ["folder backup"]}))
        self.assertEqual(terms["phrases"], ["folder backup"])


if __name__ == "__main__":
    unittest.main()
