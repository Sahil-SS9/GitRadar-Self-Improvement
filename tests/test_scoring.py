"""The keyword scorer: what score and class a repo gets, and which scorer runs.

Neither copy of the script had a test for ``score_repo`` itself, so these are
new. They use made-up words (alpha, beta, widget, shop, wrench) chosen in the
settings file, so they pin the rules and not anyone's real word lists.

Expected numbers are worked out by hand from the formula, with the dates left
blank so freshness and activity are both 50 and the clock cannot matter:

    score = 0.4 * stars + 0.3 * relevance + 0.2 * 50 + 0.1 * 50
    stars   = min(100, 20 + 80 * log10(stars + 1) / log10(2000))
    stars: 2000 -> 100, 100 -> 68.57, 0 -> 20
    relevance = min(100, 40 per high word + 10 per generic word)   (these settings)

    2000 stars, relevance 40 -> 40 + 12 + 15 = 67.0
    2000 stars, relevance 10 -> 40 +  3 + 15 = 58.0
    2000 stars, relevance  0 -> 40 +  0 + 15 = 55.0
     100 stars, relevance 40 -> 27.43 + 12 + 15 = 54.4
     100 stars, relevance 10 -> 27.43 +  3 + 15 = 45.4
       0 stars, relevance 10 ->  8    +  3 + 15 = 26.0
       0 stars, relevance  0 ->  8    +  0 + 15 = 23.0
"""

import contextlib
import io
import unittest
from unittest import mock

from test_settings import SettingsCase

SCORING = {
    "relevance_words": {"high": ["alpha", "gamma"], "generic": ["beta"]},
    "weights": {"high": 40, "generic": 10, "signal_floor": 30},
    "bands": {"high": 55, "extract": 45, "relevance_floor": 10},
    "class_words": {"tooling": ["widget"], "product": ["shop"], "tool": ["wrench"]},
    "reasons": {"tooling": "R-TOOLING", "product": "R-PRODUCT", "tool": "R-TOOL"},
}

ON_MISSION_HIGH = "On-mission high-signal repo: extract concept or pattern."
ON_MISSION_MID = "On-mission repo: worth extracting concepts or patterns."
OFF_MISSION_HIGH = "High score but off-mission: worth noting for future reference."
OFF_MISSION_MID = "Mid-score but off-mission: file for reference."
LOW_RELEVANT = "Low score but relevant: file for reference."
DEMOTED = "High-star but off-mission: demoted from higher classification."


def repo(stars, description="", topics=(), language=""):
    return {
        "full_name": "acme/example",
        "stargazers_count": stars,
        "description": description,
        "topics": list(topics),
        "language": language,
        "pushed_at": "",
        "created_at": "",
    }


class ScorerCase(SettingsCase):
    def scorer(self, scoring=None, engine=None):
        doc = {"scoring": dict(SCORING if scoring is None else scoring)}
        if engine is not None:
            doc["scoring"]["engine"] = engine
        return self.load("--settings", self.write_settings(doc))


class KeywordScorerTests(ScorerCase):
    def setUp(self):
        self.m = self.scorer()

    def rate(self, *args, **kwargs):
        return self.m.score_repo(repo(*args, **kwargs))

    # the high band: score at or above bands.high
    def test_a_tooling_word_wins_over_product_and_tool_words(self):
        self.assertEqual(self.rate(2000, "alpha widget shop wrench"), (67.0, "PLUGIN/SKILL", "R-TOOLING"))

    def test_a_product_word_wins_over_a_tool_word(self):
        self.assertEqual(self.rate(2000, "alpha shop wrench"), (67.0, "FORK/PRODUCT", "R-PRODUCT"))

    def test_a_tool_word_alone_is_adopt(self):
        self.assertEqual(self.rate(2000, "alpha wrench"), (67.0, "ADOPT", "R-TOOL"))

    def test_on_mission_with_no_class_word_is_extract(self):
        self.assertEqual(self.rate(2000, "alpha"), (67.0, "EXTRACT", ON_MISSION_HIGH))

    def test_off_mission_in_the_high_band_is_inspiration(self):
        self.assertEqual(self.rate(2000, "beta"), (58.0, "INSPIRATION", OFF_MISSION_HIGH))

    # the middle band: score at or above bands.extract
    def test_in_the_middle_band_a_tooling_word_still_classifies(self):
        self.assertEqual(self.rate(100, "alpha widget"), (54.4, "PLUGIN/SKILL", "R-TOOLING"))

    def test_in_the_middle_band_product_and_tool_words_do_not_classify(self):
        self.assertEqual(self.rate(100, "alpha shop"), (54.4, "EXTRACT", ON_MISSION_MID))
        self.assertEqual(self.rate(100, "alpha wrench"), (54.4, "EXTRACT", ON_MISSION_MID))

    def test_off_mission_in_the_middle_band_is_inspiration(self):
        self.assertEqual(self.rate(100, "beta"), (45.4, "INSPIRATION", OFF_MISSION_MID))

    # below both bands
    def test_a_low_score_with_some_relevance_is_inspiration(self):
        self.assertEqual(self.rate(0, "beta"), (26.0, "INSPIRATION", LOW_RELEVANT))

    # on mission needs both a description and enough relevance
    def test_an_empty_description_is_never_on_mission(self):
        # relevance 40 comes from a topic; the description is blank.
        self.assertEqual(self.rate(2000, "", topics=["alpha"]), (67.0, "INSPIRATION", OFF_MISSION_HIGH))

    def test_relevance_below_the_signal_floor_is_off_mission(self):
        # one generic word is relevance 10, below the floor of 30.
        self.assertEqual(self.rate(2000, "beta")[1:], ("INSPIRATION", OFF_MISSION_HIGH))

    # the relevance floor
    def test_below_the_relevance_floor_even_a_tooling_word_is_demoted(self):
        # relevance 0 is under the floor of 10: the tooling class is taken away.
        self.assertEqual(self.rate(2000, "widget"), (55.0, "INSPIRATION", DEMOTED))

    def test_known_defect_the_demotion_text_says_high_star_for_any_star_count(self):
        """Defect, characterised not fixed: a repo with no stars and nothing relevant is told it was a
        "high-star" repo that was demoted. It was never in a higher class. Label and score are right;
        only the reason text is wrong."""
        self.assertEqual(self.rate(0, "nothing here"), (23.0, "INSPIRATION", DEMOTED))

    # what is searched, and how hits are counted
    def test_topics_and_language_are_searched_as_well_as_the_description(self):
        self.assertEqual(self.rate(2000, "", topics=["alpha"])[0], 67.0)
        self.assertEqual(self.rate(2000, "", language="beta")[0], 58.0)

    def test_matching_ignores_case(self):
        self.assertEqual(self.rate(2000, "ALPHA Widget"), (67.0, "PLUGIN/SKILL", "R-TOOLING"))
        self.assertEqual(self.rate(2000, "", language="BETA")[0], 58.0)

    def test_a_word_counts_once_however_often_it_appears(self):
        self.assertEqual(self.rate(2000, "alpha alpha alpha")[0], self.rate(2000, "alpha")[0])

    def test_a_word_inside_a_longer_word_still_matches(self):
        # substring matching, as the other copy does: "alphabet" contains "alpha".
        self.assertEqual(self.rate(2000, "alphabet")[0], 67.0)

    def test_relevance_is_capped_at_100(self):
        m = self.scorer({**SCORING, "relevance_words": {"high": ["alpha", "gamma", "delta"], "generic": ["beta"]}})
        # three high words would be 120; the cap is 100: 40 + 30 + 15 = 85.0
        self.assertEqual(m.score_repo(repo(2000, "alpha gamma delta"))[0], 85.0)

    def test_stars_and_missing_fields_do_not_crash(self):
        for stars in (0, 1, 10**7):
            score, label, why = self.rate(stars, "alpha")
            self.assertTrue(0 <= score <= 100 and label and why)
        self.assertEqual(self.m.score_repo({"full_name": "acme/bare"})[1], "INSPIRATION")

    # the cut-offs are inclusive
    def test_the_high_band_starts_exactly_at_its_cut_off(self):
        at = self.scorer({**SCORING, "bands": {**SCORING["bands"], "high": 67}})
        above = self.scorer({**SCORING, "bands": {**SCORING["bands"], "high": 68}})
        # 67.0 with a tool word: ADOPT in the high band, EXTRACT in the middle band.
        self.assertEqual(at.score_repo(repo(2000, "alpha wrench"))[1], "ADOPT")
        self.assertEqual(above.score_repo(repo(2000, "alpha wrench"))[1], "EXTRACT")

    def test_the_middle_band_starts_exactly_at_its_cut_off(self):
        # 45.4 with relevance 10 and the extract band at 45 is the middle band; at 46 it is not.
        at = self.scorer({**SCORING, "bands": {**SCORING["bands"], "extract": 45}})
        above = self.scorer({**SCORING, "bands": {**SCORING["bands"], "extract": 46}})
        self.assertEqual(at.score_repo(repo(100, "beta"))[2], OFF_MISSION_MID)
        self.assertEqual(above.score_repo(repo(100, "beta"))[2], LOW_RELEVANT)


class ChoosingTheScorerTests(ScorerCase):
    def score_all(self, module, rows):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            return module.score_all(rows), err.getvalue()

    def test_the_stack_scorer_is_the_default(self):
        self.assertEqual(self.load().SCORING_ENGINE, "stack")

    def test_the_keyword_scorer_is_chosen_by_a_setting(self):
        self.assertEqual(self.scorer(engine="keywords").SCORING_ENGINE, "keywords")

    def test_keywords_mode_scores_with_the_keyword_rules_and_never_loads_the_stack_scorer(self):
        m = self.scorer(engine="keywords")
        rows = [repo(100, "alpha"), repo(2000, "alpha widget")]
        with mock.patch.object(m, "_load_score_module", side_effect=AssertionError("stack scorer loaded")):
            scored, _ = self.score_all(m, rows)
        self.assertEqual([r["classification"] for r in scored], ["PLUGIN/SKILL", "EXTRACT"])
        self.assertEqual([r["score"] for r in scored], [67.0, 54.4])

    def test_keywords_mode_adds_no_fields_beyond_the_keyword_scorers_own(self):
        m = self.scorer(engine="keywords")
        scored, _ = self.score_all(m, [repo(100, "alpha")])
        self.assertEqual(sorted(set(scored[0]) - set(repo(100))), ["classification", "score", "why"])
        self.assertEqual(scored[0]["why"], ON_MISSION_MID, "the reason text carries no score suffix")

    def test_keywords_mode_matches_classify_all_exactly(self):
        m = self.scorer(engine="keywords")
        via_all, _ = self.score_all(m, [repo(100, "alpha"), repo(2000, "beta")])
        direct = m.classify_all([repo(100, "alpha"), repo(2000, "beta")])
        self.assertEqual(via_all, direct)

    def test_stack_mode_falls_back_to_the_keyword_scorer_when_the_stack_scorer_cannot_load(self):
        """This path raised NameError in the public script before (difference F6)."""
        m = self.scorer(engine="stack")
        with mock.patch.object(m, "_load_score_module", return_value=None):
            scored, log = self.score_all(m, [repo(2000, "alpha widget")])
        row = scored[0]
        self.assertEqual((row["score"], row["classification"]), (67.0, "PLUGIN/SKILL"))
        self.assertEqual(row["score_source"], "builtin-keywords")
        self.assertEqual(row["why"], "R-TOOLING (score 67.0, PLUGIN/SKILL)")
        self.assertIn("builtin keywords only", log)

    def test_an_unknown_engine_is_refused(self):
        for bad in ("Keywords", "both", "", "stack ", 7, None, ["stack"]):
            with self.subTest(engine=bad):
                code, message = self.refused(self.write_settings({"scoring": {"engine": bad}}))
                self.assertNotEqual(code, 0)
                self.assertIn("scoring.engine", message)
                self.assertIn("stack", message)
                self.assertIn("keywords", message)


class RetiredBandingTests(SettingsCase):
    """The public script's old fallback banding had no caller and is gone (decision Q3)."""

    def test_the_old_banding_function_is_removed(self):
        self.assertFalse(hasattr(self.load(), "classify_score"), "classify_score should have been removed")

    def test_the_stack_scorers_reason_table_is_still_there(self):
        # CLASSIFICATION_REASONS belongs to the stack scorer's labels and stays.
        m = self.load()
        self.assertTrue(m.CLASSIFICATION_REASONS)
        for label in m.CLASSIFICATION_REASONS:
            self.assertTrue(m.CLASSIFICATION_REASONS[label].strip(), label)


if __name__ == "__main__":
    unittest.main()
