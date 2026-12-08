"""The practice set is twenty ideas, and half of them are small repositories.

The point of the set is to stand where a star sort would not look: a repo with sixty
stars is an answer, and a ranking that only surfaces the popular ones is the fault
being fixed. Ten of the twenty ideas must have an answer under two hundred stars, and
every answer must name the query that found it, so the whole set can be checked by
hand.
"""

import json
import unittest

from test_gitradar import ROOT

PRACTICE = ROOT / "build" / "s3" / "practice" / "ideas.json"
SMALL = 200


class PracticeSetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(PRACTICE, encoding="utf-8") as handle:
            cls.data = json.load(handle)
        cls.ideas = cls.data["ideas"]

    def test_twenty_ideas(self):
        self.assertEqual(len(self.ideas), 20)

    def test_each_idea_has_its_own_wording_and_a_unique_id(self):
        ids = [idea["id"] for idea in self.ideas]
        self.assertEqual(len(ids), len(set(ids)), "duplicate idea ids")
        self.assertTrue(all(len(idea["idea"].split()) >= 6 for idea in self.ideas))

    def test_every_answer_names_its_query_and_its_stars(self):
        for idea in self.ideas:
            self.assertTrue(idea["answers"], idea["id"])
            for answer in idea["answers"]:
                self.assertIn("found_by", answer, idea["id"])
                self.assertTrue(answer["found_by"].strip(), idea["id"])
                self.assertIn("stars", answer, idea["id"])
                self.assertTrue(answer["repo"].count("/") == 1, answer["repo"])

    def test_ten_of_the_twenty_ideas_have_an_answer_under_two_hundred_stars(self):
        small = [idea["id"] for idea in self.ideas
                 if any((answer.get("stars") or 0) < SMALL for answer in idea["answers"])]
        self.assertGreaterEqual(len(small), 10, small)

    def test_the_set_says_where_it_came_from(self):
        self.assertIn("source", self.data)
        self.assertTrue(self.data["source"])


if __name__ == "__main__":
    unittest.main()
