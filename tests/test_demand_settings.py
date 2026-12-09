"""Stage 4a checkpoint 2: the demand settings ride the same settings seam.

Every value here is neutral: no ``demand`` block in a settings file means no
source is switched on, no file is opened and nothing is fetched. A bad value is
refused by name, before anything is read.
"""

import io
import json
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stderr

from test_gitradar import load_module

DISCOVER = "scripts/gitradar-discover.py"


class DemandSettingsCase(unittest.TestCase):
    def write_settings(self, content):
        folder = tempfile.mkdtemp(prefix="gitradar-demand-settings-")
        self.addCleanup(shutil.rmtree, folder, True)
        path = os.path.join(folder, "settings.json")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(content if isinstance(content, str) else json.dumps(content))
        return path

    def load(self, *extra):
        return load_module("demand_settings_probe", DISCOVER, argv=["probe", *extra], testcase=self)

    def refused(self, settings_path):
        err = io.StringIO()
        with redirect_stderr(err):
            with self.assertRaises(SystemExit) as caught:
                self.load("--settings", settings_path)
        return caught.exception.code, err.getvalue()


class DemandDefaultsTests(DemandSettingsCase):
    def test_every_demand_key_has_a_neutral_default(self):
        module = self.load()
        settings = module.SETTINGS
        self.assertIsNone(settings["demand.db_path"])
        self.assertEqual(settings["demand.window_days"], 365)
        self.assertEqual(settings["demand.requests.per_phrase"], 2)
        self.assertEqual(settings["demand.requests.per_check"], 6)
        self.assertEqual(settings["demand.requests.per_day"], 40)
        self.assertIs(settings["demand.sources.github_issues"], False)
        self.assertIs(settings["demand.sources.github_discussions"], False)

    def test_a_settings_file_written_before_this_stage_still_loads(self):
        path = self.write_settings({"http": {"user_agent": "GitRadar/1.0"}})
        module = self.load("--settings", path)
        self.assertIsNone(module.SETTINGS["demand.db_path"])

    def test_the_window_is_fixed_at_365_days(self):
        path = self.write_settings({"demand": {"window_days": 365}})
        self.assertEqual(self.load("--settings", path).SETTINGS["demand.window_days"], 365)

    def test_any_other_window_is_refused_by_name(self):
        for value in (90, 0, 366, "365", True):
            with self.subTest(value=value):
                code, message = self.refused(self.write_settings({"demand": {"window_days": value}}))
                self.assertEqual(code, 2)
                self.assertIn("demand.window_days", message)
                self.assertIn("365", message)


class DemandValidationTests(DemandSettingsCase):
    def test_a_switch_that_is_not_true_or_false_is_refused_by_name(self):
        path = self.write_settings({"demand": {"sources": {"github_issues": "yes"}}})
        code, message = self.refused(path)
        self.assertEqual(code, 2)
        self.assertIn("demand.sources.github_issues", message)
        self.assertIn("true or false", message)

    def test_a_negative_budget_is_refused_by_name(self):
        path = self.write_settings({"demand": {"requests": {"per_day": -1}}})
        code, message = self.refused(path)
        self.assertEqual(code, 2)
        self.assertIn("demand.requests.per_day", message)

    def test_an_unknown_key_under_demand_is_refused(self):
        path = self.write_settings({"demand": {"sources": {"reddit": True}}})
        code, message = self.refused(path)
        self.assertEqual(code, 2)
        self.assertIn("demand.sources.reddit", message)

    def test_the_db_path_resolves_from_the_settings_file(self):
        path = self.write_settings({"demand": {"db_path": "../data/who-is-asking.sqlite"}})
        module = self.load("--settings", path)
        folder = os.path.dirname(os.path.abspath(path))
        self.assertEqual(
            module.SETTINGS["demand.db_path"],
            os.path.normpath(os.path.join(folder, "../data/who-is-asking.sqlite")),
        )
