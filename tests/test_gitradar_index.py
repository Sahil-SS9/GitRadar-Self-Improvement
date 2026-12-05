"""Stage 3 (idea check): the index settings, then the index script itself.

The settings half checks that the new ``index.*`` keys load through the same
``--settings`` seam as everything else, that path values resolve from the
settings file's own folder, that a bad list is refused with the family's
message, and that the whole feature stays off until an operator sets it.
"""

import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest

from test_gitradar import ROOT, load_module

DISCOVER = "scripts/gitradar-discover.py"


class IndexSettingsCase(unittest.TestCase):
    def write_settings(self, content):
        folder = tempfile.mkdtemp(prefix="gitradar-index-settings-")
        self.addCleanup(shutil.rmtree, folder, True)
        path = os.path.join(folder, "settings.json")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(content if isinstance(content, str) else json.dumps(content))
        return path, folder

    def load(self, *extra, name="index_settings_probe"):
        return load_module(name, DISCOVER, argv=["probe", *extra], testcase=self)

    def refused(self, settings_path):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            with self.assertRaises(SystemExit) as caught:
                self.load("--settings", settings_path)
        return caught.exception.code, err.getvalue()


class IndexSettingLoadingTests(IndexSettingsCase):
    FULL = {
        "index": {
            "db_path": "../data/idea-index.sqlite",
            "library_dir": "../wiki/repos",
            "radar_lists_dir": "../runbooks/radar",
            "radar_state_dir": "../data/radar",
            "catalog_path": "../cache/plugin-catalog.json",
            "note_paths": ["../notes/ideas/*.md", "../notes/reviews/*.html"],
        }
    }

    def test_the_index_keys_load(self):
        path, _ = self.write_settings(self.FULL)
        module = self.load("--settings", path)
        folder = os.path.dirname(os.path.abspath(path))
        self.assertEqual(
            module.SETTINGS["index.db_path"], os.path.normpath(os.path.join(folder, "../data/idea-index.sqlite"))
        )
        self.assertEqual(
            module.SETTINGS["index.library_dir"], os.path.normpath(os.path.join(folder, "../wiki/repos"))
        )
        self.assertEqual(
            module.SETTINGS["index.radar_lists_dir"], os.path.normpath(os.path.join(folder, "../runbooks/radar"))
        )
        self.assertEqual(
            module.SETTINGS["index.radar_state_dir"], os.path.normpath(os.path.join(folder, "../data/radar"))
        )
        self.assertEqual(
            module.SETTINGS["index.catalog_path"], os.path.normpath(os.path.join(folder, "../cache/plugin-catalog.json"))
        )
        self.assertEqual(module.SETTINGS["index.note_paths"], ["../notes/ideas/*.md", "../notes/reviews/*.html"])

    def test_the_index_settings_are_off_by_default(self):
        module = self.load()
        self.assertIsNone(module.SETTINGS["index.db_path"])
        self.assertIsNone(module.SETTINGS["index.library_dir"])
        self.assertIsNone(module.SETTINGS["index.radar_lists_dir"])
        self.assertIsNone(module.SETTINGS["index.radar_state_dir"])
        self.assertIsNone(module.SETTINGS["index.catalog_path"])
        self.assertEqual(module.SETTINGS["index.note_paths"], [])

    def test_a_note_paths_that_is_not_a_list_of_paths_is_refused(self):
        for bad in ("one string", ["ok", ""], ["ok", 7], {"ideas": "x.md"}):
            path, _ = self.write_settings({"index": {"note_paths": bad}})
            code, message = self.refused(path)
            self.assertNotEqual(code, 0)
            self.assertIn("index.note_paths", message)
            self.assertIn("list of file, folder or glob paths", message)

    def test_an_unknown_key_inside_the_index_section_is_refused_by_name(self):
        path, _ = self.write_settings({"index": {"nope": 1}})
        code, message = self.refused(path)
        self.assertNotEqual(code, 0)
        self.assertIn("index.nope", message)


if __name__ == "__main__":
    unittest.main()