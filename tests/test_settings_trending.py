"""The ``trending.enrich_limit`` setting: how many Trending repos one run looks up."""

import unittest

from test_settings import SettingsCase


class TrendingLimitSettingTests(SettingsCase):
    def test_default_cap_is_five(self):
        self.assertEqual(self.load().TRENDING_ENRICH_LIMIT, 5)

    def test_cap_comes_from_the_settings_file(self):
        path = self.write_settings({"trending": {"enrich_limit": 3}})
        self.assertEqual(self.load("--settings", path).TRENDING_ENRICH_LIMIT, 3)

    def test_zero_turns_the_lookups_off(self):
        path = self.write_settings({"trending": {"enrich_limit": 0}})
        self.assertEqual(self.load("--settings", path).TRENDING_ENRICH_LIMIT, 0)

    def test_bad_caps_are_refused(self):
        for bad in (-1, 1.5, "5", True, None):
            with self.subTest(value=bad):
                code, message = self.refused(self.write_settings({"trending": {"enrich_limit": bad}}))
                self.assertNotEqual(code, 0)
                self.assertIn("trending.enrich_limit", message)


if __name__ == "__main__":
    unittest.main()
