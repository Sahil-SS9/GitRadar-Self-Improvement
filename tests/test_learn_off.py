"""Stage 4b: learning is off, inert, and never read when off.

With learning off the idea check must not read the learning script at all. A
broken or missing gitradar-learn.py must leave the answer, JSON and Markdown,
byte for byte what it was. The settings are neutral by default and refused by
name when wrong.
"""

import io
import json
import os
import unittest
from contextlib import redirect_stderr
from unittest import mock

from learn_harness import LearnCase
from test_gitradar import load_module

DISCOVER = "scripts/gitradar-discover.py"


class SettingsTests(LearnCase):
    def test_the_defaults_are_off_and_the_bar_is_100(self):
        radar = load_module("learn_settings_probe", DISCOVER, argv=["probe"], testcase=self)
        self.assertIs(radar.SETTINGS["learning.enabled"], False)
        self.assertIs(radar.SETTINGS["learning.record_impressions"], False)
        self.assertEqual(radar.SETTINGS["learning.min_marks"], 100)

    def refused(self, block):
        with open(self.settings, encoding="utf-8") as handle:
            settings = json.load(handle)
        settings["learning"] = block
        with open(self.settings, "w", encoding="utf-8") as handle:
            json.dump(settings, handle)
        err = io.StringIO()
        with redirect_stderr(err), self.assertRaises(SystemExit) as caught:
            load_module("learn_settings_bad", DISCOVER, argv=["probe", "--settings", self.settings], testcase=self)
        return caught.exception.code, err.getvalue()

    def test_a_flag_must_be_true_or_false(self):
        for key in ("enabled", "record_impressions"):
            for value in ("yes", 1, None):
                with self.subTest(key=key, value=value):
                    code, message = self.refused({key: value})
                    self.assertEqual(code, 2)
                    self.assertIn(f"learning.{key}", message)

    def test_the_bar_cannot_go_below_50(self):
        for value in (49, 0, -1, "100", True, 100.5):
            with self.subTest(value=value):
                code, message = self.refused({"min_marks": value})
                self.assertEqual(code, 2)
                self.assertIn("learning.min_marks", message)
        load_module("learn_settings_ok", DISCOVER, argv=["probe"], testcase=self)


class NeverReadWhenOffTests(LearnCase):
    def setUp(self):
        super().setUp()
        self.repos(["acme/one", "acme/two"])

    def point_at(self, path):
        patcher = mock.patch.object(self.module, "_LEARN_SCRIPT", path)
        patcher.start()
        self.addCleanup(patcher.stop)

    def broken(self):
        path = os.path.join(self.folder, "broken-learn.py")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(f"open({self.sentinel!r}, 'w').close()\n"
                         "raise RuntimeError('the learning script was read')\n")
        return path

    @property
    def sentinel(self):
        return os.path.join(self.folder, "learn-script-was-read")

    def both(self):
        return [self.run_main(as_json=flag)[:3] for flag in (True, False)]

    def assert_unchanged(self, settings):
        self.learning(**settings)
        before = self.both()
        for path in (self.broken(), os.path.join(self.folder, "no-such-learn.py")):
            self.point_at(path)
            after = self.both()
            self.assertEqual(after, before)
            self.assertEqual(after[0][0], 0, after[0][2])
            # The hook swallows a failing script, so the output alone cannot show
            # that it was read: the broken script leaves a mark when it runs.
            self.assertFalse(os.path.exists(self.sentinel), "the learning script was read while off")

    def test_default_settings_never_read_the_script(self):
        self.assert_unchanged({})

    def test_explicit_off_never_reads_the_script(self):
        self.assert_unchanged({"enabled": False, "record_impressions": False})

    def test_the_guard_is_real_switching_either_on_does_read_it(self):
        for key in ("enabled", "record_impressions"):
            with self.subTest(key=key):
                self.learning(**{"enabled": False, "record_impressions": False, key: True})
                self.point_at(self.broken())
                answer, _ = self.answer()
                if key == "enabled":
                    self.assertEqual(answer["learning"]["state"], "unavailable")
                    self.assertIn("was read", answer["learning"]["reason"])
                else:
                    self.assertNotIn("learning", answer)  # recording is invisible, a failure never shows


if __name__ == "__main__":
    unittest.main()
