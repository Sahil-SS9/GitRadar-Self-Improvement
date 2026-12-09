"""The learning features read a repo's sources in the form the real index stores them.

The index writes a repo's sources as a JSON list (json.dumps(sorted(sources))),
and the idea check adds "; live search" when a live search also found it. The
other learning tests build rows by hand as "library; radar_lists", a form the
real index never produces, so on real rows every source feature was off and
every row read "source:other". These tests use the real forms.
"""

import json
import unittest

from learn_harness import load_learn


class SourceFeatureTests(unittest.TestCase):
    def setUp(self):
        self.learn = load_learn(self)

    def features(self, sources):
        return self.learn.features_of({"full_name": "acme/invented-tool", "stars": 5, "sources": sources},
                                      "an invented idea")

    def test_a_json_list_from_the_index_turns_its_sources_on(self):
        on = self.features(json.dumps(["library", "radar_lists"]))
        self.assertIn("source:library", on)
        self.assertIn("source:radar_lists", on)
        self.assertNotIn("source:other", on)

    def test_a_json_list_followed_by_live_search_keeps_its_sources(self):
        on = self.features(json.dumps(["catalog", "radar_state"]) + "; live search")
        self.assertIn("source:catalog", on)
        self.assertIn("source:radar_state", on)
        self.assertNotIn("source:other", on)

    def test_a_row_found_only_by_live_search_is_other(self):
        on = self.features("live search")
        self.assertIn("source:other", on)
        self.assertFalse([name for name in on if name.startswith("source:") and name != "source:other"])

    def test_the_plain_form_still_works(self):
        on = self.features("library; catalog")
        self.assertIn("source:library", on)
        self.assertIn("source:catalog", on)

    def test_a_broken_list_is_other_rather_than_a_crash(self):
        on = self.features('["library", ; live search')
        self.assertIn("source:other", on)


if __name__ == "__main__":
    unittest.main()
