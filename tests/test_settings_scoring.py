"""Settings for the keyword scorer: the words, weights, bands and reason texts.

The keyword scorer reads what it cares about from the settings file, so the
words that describe one operator's projects never have to live in the code.
These tests pin the defaults (generic), that values reach the script, and
that a mistake is refused at start-up and not turned into a quiet change in
what gets recommended: a word that can never match (upper case), a word listed
twice (it would count double), a band order that makes a class unreachable.
"""

import unittest

from test_settings import SettingsCase

WORD_KEYS = (
    "scoring.relevance_words.high",
    "scoring.relevance_words.generic",
    "scoring.class_words.tooling",
    "scoring.class_words.product",
    "scoring.class_words.tool",
)
NUMBER_KEYS = (
    "scoring.weights.high",
    "scoring.weights.generic",
    "scoring.weights.signal_floor",
    "scoring.bands.high",
    "scoring.bands.extract",
    "scoring.bands.relevance_floor",
)
REASON_KEYS = ("scoring.reasons.tooling", "scoring.reasons.product", "scoring.reasons.tool")


def nest(dotted, value):
    """{'a.b.c': 1} -> {'a': {'b': {'c': 1}}}"""
    out = {}
    node = out
    parts = dotted.split(".")
    for part in parts[:-1]:
        node = node.setdefault(part, {})
    node[parts[-1]] = value
    return out


def merge(*docs):
    out = {}
    for doc in docs:
        for key, value in doc.items():
            if isinstance(value, dict):
                out[key] = merge(out.get(key, {}), value)
            else:
                out[key] = value
    return out


class ScoringDefaultsTests(SettingsCase):
    def setUp(self):
        self.module = self.load()

    def test_every_scoring_setting_has_a_default_and_a_constant(self):
        for key in WORD_KEYS + NUMBER_KEYS + REASON_KEYS:
            self.assertIn(key, self.module.SETTING_SPECS, key)
        for name in (
            "RELEVANCE_HIGH", "RELEVANCE_GENERIC", "RELEVANCE_HIGH_WEIGHT", "RELEVANCE_GENERIC_WEIGHT",
            "RELEVANCE_SIGNAL_FLOOR", "CLASSIFY_HIGH", "CLASSIFY_EXTRACT", "RELEVANCE_FLOOR",
            "CLASSIFY_TOOLING_WORDS", "CLASSIFY_PRODUCT_WORDS", "CLASSIFY_TOOL_WORDS",
            "CLASSIFY_REASON_TOOLING", "CLASSIFY_REASON_PRODUCT", "CLASSIFY_REASON_TOOL",
        ):
            self.assertTrue(hasattr(self.module, name), name)

    def test_default_word_lists_are_plain_lowercase_and_distinct(self):
        for key in WORD_KEYS:
            words = self.module.SETTING_SPECS[key].default
            self.assertTrue(words, f"{key} should have generic defaults")
            self.assertEqual(words, [w.strip().lower() for w in words], key)
            self.assertEqual(len(set(words)), len(words), key)

    def test_default_numbers_are_ordered_so_every_class_is_reachable(self):
        m = self.module
        self.assertGreaterEqual(m.CLASSIFY_HIGH, m.CLASSIFY_EXTRACT)
        self.assertGreater(m.CLASSIFY_EXTRACT, m.RELEVANCE_FLOOR)
        for key in NUMBER_KEYS:
            self.assertTrue(0 <= self.module.SETTING_SPECS[key].default <= 100, key)

    def test_default_reasons_are_non_empty_text(self):
        for key in REASON_KEYS:
            self.assertTrue(self.module.SETTING_SPECS[key].default.strip(), key)

    def test_constants_hold_the_defaults(self):
        m = self.module
        self.assertEqual(m.RELEVANCE_HIGH, m.SETTING_SPECS["scoring.relevance_words.high"].default)
        self.assertEqual(m.CLASSIFY_HIGH, m.SETTING_SPECS["scoring.bands.high"].default)
        self.assertEqual(m.CLASSIFY_REASON_TOOL, m.SETTING_SPECS["scoring.reasons.tool"].default)

    def test_changing_a_loaded_list_cannot_change_the_defaults(self):
        m = self.module
        before = list(m.SETTING_SPECS["scoring.relevance_words.high"].default)
        m.RELEVANCE_HIGH.append("sentinel-word")
        self.assertEqual(m.SETTING_SPECS["scoring.relevance_words.high"].default, before)


class ScoringLoadingTests(SettingsCase):
    def test_values_in_the_file_reach_the_constants(self):
        doc = merge(
            nest("scoring.relevance_words.high", ["alpha", "beta"]),
            nest("scoring.relevance_words.generic", ["gamma"]),
            nest("scoring.weights.high", 11), nest("scoring.weights.generic", 3), nest("scoring.weights.signal_floor", 9),
            nest("scoring.bands.high", 70), nest("scoring.bands.extract", 55), nest("scoring.bands.relevance_floor", 5),
            nest("scoring.class_words.tooling", ["widget"]),
            nest("scoring.class_words.product", ["shop"]),
            nest("scoring.class_words.tool", ["wrench"]),
            nest("scoring.reasons.tooling", "Tooling text."),
            nest("scoring.reasons.product", "Product text."),
            nest("scoring.reasons.tool", "Tool text."),
        )
        m = self.load("--settings", self.write_settings(doc))
        self.assertEqual((m.RELEVANCE_HIGH, m.RELEVANCE_GENERIC), (["alpha", "beta"], ["gamma"]))
        self.assertEqual((m.RELEVANCE_HIGH_WEIGHT, m.RELEVANCE_GENERIC_WEIGHT, m.RELEVANCE_SIGNAL_FLOOR), (11, 3, 9))
        self.assertEqual((m.CLASSIFY_HIGH, m.CLASSIFY_EXTRACT, m.RELEVANCE_FLOOR), (70, 55, 5))
        self.assertEqual((m.CLASSIFY_TOOLING_WORDS, m.CLASSIFY_PRODUCT_WORDS, m.CLASSIFY_TOOL_WORDS), (["widget"], ["shop"], ["wrench"]))
        self.assertEqual((m.CLASSIFY_REASON_TOOLING, m.CLASSIFY_REASON_PRODUCT, m.CLASSIFY_REASON_TOOL), ("Tooling text.", "Product text.", "Tool text."))

    def test_an_empty_word_list_is_allowed(self):
        m = self.load("--settings", self.write_settings(nest("scoring.relevance_words.high", [])))
        self.assertEqual(m.RELEVANCE_HIGH, [])

    def test_equal_bands_are_allowed(self):
        doc = merge(nest("scoring.bands.high", 60), nest("scoring.bands.extract", 60))
        self.assertEqual(self.load("--settings", self.write_settings(doc)).CLASSIFY_HIGH, 60)


class ScoringRefusalTests(SettingsCase):
    def refuse(self, dotted, value):
        code, message = self.refused(self.write_settings(nest(dotted, value)))
        self.assertNotEqual(code, 0)
        self.assertIn(dotted, message)
        return message

    def test_bad_word_lists_are_refused(self):
        bad = ("alpha", ["Alpha"], [" alpha"], [""], [7], ["alpha", "alpha"], None, {"a": 1})
        for key in WORD_KEYS:
            for value in bad:
                with self.subTest(key=key, value=value):
                    self.refuse(key, value)

    def test_the_refusal_for_a_capital_letter_says_why(self):
        self.assertIn("lowercase", self.refuse("scoring.relevance_words.high", ["MCP"]))

    def test_the_refusal_for_a_repeat_says_why(self):
        self.assertIn("distinct", self.refuse("scoring.relevance_words.generic", ["cli", "cli"]))

    def test_bad_numbers_are_refused(self):
        for key in NUMBER_KEYS:
            for value in (-1, 101, 1.5, "20", True, None):
                with self.subTest(key=key, value=value):
                    self.refuse(key, value)

    def test_bad_reasons_are_refused(self):
        for key in REASON_KEYS:
            for value in ("", "   ", 7, None, ["x"]):
                with self.subTest(key=key, value=value):
                    self.refuse(key, value)

    def test_a_high_band_below_the_extract_band_is_refused(self):
        doc = merge(nest("scoring.bands.high", 50), nest("scoring.bands.extract", 60))
        code, message = self.refused(self.write_settings(doc))
        self.assertNotEqual(code, 0)
        self.assertIn("scoring.bands.high", message)
        self.assertIn("scoring.bands.extract", message)

    def test_a_misspelt_scoring_key_gets_a_suggestion(self):
        code, message = self.refused(self.write_settings(nest("scoring.bands.hgih", 70)))
        self.assertNotEqual(code, 0)
        self.assertIn('did you mean "scoring.bands.high"', message)

    def test_a_band_error_is_not_also_reported_as_an_order_error(self):
        doc = merge(nest("scoring.bands.high", 500), nest("scoring.bands.extract", 60))
        _, message = self.refused(self.write_settings(doc))
        self.assertIn("1 problem(s)", message)


if __name__ == "__main__":
    unittest.main()
