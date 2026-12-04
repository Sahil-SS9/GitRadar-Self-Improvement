"""Where the script reads and writes: folders, dated names and the file prefix.

Defaults keep the repo self-contained (data/ and output/ beside scripts/).
Settings move both folders and rename the dated files, so one install can
write wherever its operator wants without touching the code.
"""

import datetime
import os
import shutil
import tempfile
import unittest

from test_gitradar import ROOT, STATE_PATH_NAMES
from test_settings import SettingsCase

SCRIPTS = os.path.join(str(ROOT), "scripts")


def default(*parts):
    return os.path.normpath(os.path.join(SCRIPTS, "..", *parts))


class DefaultLayoutTests(SettingsCase):
    def setUp(self):
        self.module = self.load()
        self.real = {k: os.path.normpath(v) for k, v in self.module._real_state_paths.items()}

    def test_data_and_output_folders_sit_beside_scripts(self):
        self.assertEqual(self.real["DATA_DIR"], default("data"))
        self.assertEqual(self.real["OUTPUT_DIR"], default("output"))

    def test_state_files_live_in_the_data_folder(self):
        for name, leaf in (
            ("CACHE_FILE", "cache.json"),
            ("OUTPUT_FILE", "discoveries.json"),
            ("METRICS_FILE", "metrics.json"),
            ("THRESHOLDS_FILE", "thresholds.json"),
            ("CACHE_STATS_FILE", "cache-stats.json"),
        ):
            self.assertEqual(self.real[name], default("data", leaf), name)

    def test_dated_files_live_in_a_folder_named_for_the_day(self):
        today = self.module.DATE_STR
        self.assertEqual(self.real["OUTPUT_TODAY"], default("output", today))
        for name in ("HTML_FILE", "REPOS_TXT_FILE", "REPOS_TXT_MODE_FILE", "MANIFEST_FILE", "COMMIT_FILE", "ATTEMPT_FILE"):
            self.assertEqual(os.path.dirname(self.real[name]), self.real["OUTPUT_TODAY"], name)

    def test_dated_names_use_the_default_prefix_and_the_mode(self):
        names = {k: os.path.basename(v) for k, v in self.real.items()}
        today, stamp = self.module.DATE_STR, self.module.TIME_STR
        self.assertEqual(names["HTML_FILE"], f"gitradar-{today}-{stamp}.html")
        self.assertEqual(names["REPOS_TXT_FILE"], "gitradar-repos.txt")
        self.assertEqual(names["REPOS_TXT_MODE_FILE"], "gitradar-repos-daily.txt")
        self.assertEqual(names["MANIFEST_FILE"], "gitradar-manifest-daily.json")
        self.assertEqual(names["COMMIT_FILE"], "gitradar-commit-daily.json")
        self.assertEqual(names["ATTEMPT_FILE"], "gitradar-attempt-daily.json")
        self.assertEqual(names["DISCOVERIES_MODE_FILE"], "discoveries-daily.json")

    def test_weekly_mode_owns_its_own_names(self):
        weekly = self.load("--mode", "weekly", name="paths_weekly")
        names = {k: os.path.basename(v) for k, v in weekly._real_state_paths.items()}
        self.assertEqual(names["REPOS_TXT_MODE_FILE"], "gitradar-repos-weekly.txt")
        self.assertEqual(names["COMMIT_FILE"], "gitradar-commit-weekly.json")
        self.assertEqual(names["DISCOVERIES_MODE_FILE"], "discoveries-weekly.json")
        self.assertEqual(names["REPOS_TXT_FILE"], "gitradar-repos.txt", "the shared legacy name carries no mode")

    def test_time_stamp_is_four_digits_and_the_day_label_is_day_first(self):
        self.assertRegex(self.module.TIME_STR, r"^\d{4}$")
        self.assertRegex(self.module.DAY_LABEL, r"^\d{2}/\d{2}/\d{4}$")
        self.assertEqual(self.module.TODAY_ISO, self.module.DATE_STR)
        datetime.date.fromisoformat(self.module.TODAY_ISO)


class SettingsLayoutTests(SettingsCase):
    def test_folders_and_prefix_come_from_the_settings_file(self):
        folder = tempfile.mkdtemp(prefix="gitradar-layout-")
        self.addCleanup(shutil.rmtree, folder, True)
        elsewhere = os.path.join(folder, "elsewhere")
        path = self.write_settings(
            {
                "paths": {"data_dir": os.path.join(elsewhere, "state"), "output_dir": os.path.join(elsewhere, "reports")},
                "output": {"file_prefix": "example"},
            },
            folder=folder,
        )
        module = self.load("--settings", path)
        real = {k: os.path.normpath(v) for k, v in module._real_state_paths.items()}
        self.assertEqual(real["DATA_DIR"], os.path.join(elsewhere, "state"))
        self.assertEqual(real["OUTPUT_DIR"], os.path.join(elsewhere, "reports"))
        self.assertEqual(os.path.basename(real["COMMIT_FILE"]), "example-commit-daily.json")
        self.assertEqual(os.path.basename(real["REPOS_TXT_FILE"]), "example-repos.txt")
        self.assertRegex(os.path.basename(real["HTML_FILE"]), r"^example-\d{4}-\d{2}-\d{2}-\d{4}\.html$")

    def test_relative_folders_resolve_against_the_settings_file(self):
        path = self.write_settings({"paths": {"data_dir": "../elsewhere/state", "output_dir": "out"}})
        module = self.load("--settings", path)
        real = {k: os.path.normpath(v) for k, v in module._real_state_paths.items()}
        here = os.path.dirname(path)
        self.assertEqual(real["DATA_DIR"], os.path.normpath(os.path.join(here, "..", "elsewhere", "state")))
        self.assertEqual(real["OUTPUT_DIR"], os.path.join(here, "out"))

    def test_a_blank_folder_is_refused(self):
        code, message = self.refused(self.write_settings({"paths": {"data_dir": " "}}))
        self.assertNotEqual(code, 0)
        self.assertIn("paths.data_dir", message)

    def test_a_prefix_that_could_escape_the_folder_is_refused(self):
        for bad in ("../x", "a/b", "a b", "", "x*"):
            with self.subTest(prefix=bad):
                code, message = self.refused(self.write_settings({"output": {"file_prefix": bad}}))
                self.assertNotEqual(code, 0)
                self.assertIn("output.file_prefix", message)


class IsolationTests(SettingsCase):
    def test_every_state_path_is_inside_the_test_folder(self):
        module = self.load()
        inside = os.path.realpath(module._isolated_data_dir)
        for name in STATE_PATH_NAMES:
            if hasattr(module, name):
                value = os.path.realpath(getattr(module, name))
                self.assertEqual(os.path.commonpath([inside, value]), inside, name)

    def test_no_path_constant_is_left_pointing_at_the_real_tree(self):
        """A new path constant not listed in STATE_PATH_NAMES would write into the checkout."""
        module = self.load()
        roots = [
            os.path.normpath(module._real_state_paths[key])
            for key in ("DATA_DIR", "OUTPUT_DIR")
            if key in module._real_state_paths
        ]
        leaks = [
            name
            for name, value in vars(module).items()
            if isinstance(value, str)
            and not name.startswith("__")
            and any(os.path.normpath(value) == root or os.path.normpath(value).startswith(root + os.sep) for root in roots)
        ]
        self.assertEqual(leaks, [])

    def test_the_state_path_list_names_every_dated_and_state_file(self):
        needed = {
            "CACHE_STATS_FILE", "OUTPUT_DIR", "OUTPUT_TODAY", "HTML_FILE", "REPOS_TXT_FILE",
            "REPOS_TXT_MODE_FILE", "DISCOVERIES_MODE_FILE", "MANIFEST_FILE", "COMMIT_FILE", "ATTEMPT_FILE",
        }
        self.assertEqual(needed - set(STATE_PATH_NAMES), set())


if __name__ == "__main__":
    unittest.main()
