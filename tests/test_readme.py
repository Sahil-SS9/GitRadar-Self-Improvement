"""The documentation says what the code does.

Documentation that has drifted is worse than none, so these check it against the
code: every setting is documented, a documented default is the real default,
every script and config file it names exists, every link resolves, and the one
change a user would not guess (a refused search no longer stops the run) is
stated in plain words. The README is the front page: it must say what GitRadar
is in its first lines, show how the parts connect, and stay short enough to read.
"""

import json
import re
import unittest

from test_gitradar import ROOT
from test_settings import SettingsCase

README = (ROOT / "README.md").read_text(encoding="utf-8")
SETTINGS_DOC = (ROOT / "docs" / "settings.md").read_text(encoding="utf-8")
PAGES = {path: path.read_text(encoding="utf-8")
         for path in [ROOT / "README.md", ROOT / "CHANGELOG.md", *sorted((ROOT / "docs").glob("*.md"))]}
DOCS = "\n".join(PAGES.values())


def settings_rows():
    """{key: the table row that documents it} for rows of the form | `key` | default | meaning |."""
    return {m.group(1): m.group(0) for m in re.finditer(r"(?m)^\| `([a-z_.]+)` \|.*\|$", SETTINGS_DOC)}


class ReadmeSettingsTests(SettingsCase):
    def setUp(self):
        self.specs = self.load().SETTING_SPECS
        self.rows = settings_rows()

    def test_every_setting_has_a_row(self):
        self.assertEqual(sorted(set(self.specs) - set(self.rows)), [])

    def test_no_row_documents_a_setting_that_does_not_exist(self):
        self.assertEqual(sorted(set(self.rows) - set(self.specs)), [])

    def test_a_single_value_default_is_shown_as_it_is_in_the_code(self):
        for key, spec in self.specs.items():
            if isinstance(spec.default, (str, int)) and not isinstance(spec.default, bool):
                self.assertIn(f"`{json.dumps(spec.default)}`", self.rows[key], f"{key}: the default shown is not the real one")

    def test_a_setting_with_no_default_says_so(self):
        for key, spec in self.specs.items():
            if spec.default is None:
                self.assertIn("not set", self.rows[key], key)

    def test_word_lists_point_at_the_example_file_instead_of_repeating_it(self):
        for key, spec in self.specs.items():
            if isinstance(spec.default, list):
                self.assertIn("settings.example.json", self.rows[key], key)

    def test_each_row_has_a_meaning(self):
        for key, row in self.rows.items():
            self.assertGreater(len(row.split("|")[3].strip()), 15, f"{key}: no real description")


class ReadmeClaimsTests(unittest.TestCase):
    def test_every_script_it_names_exists(self):
        named = set(re.findall(r"scripts/([\w.-]+\.(?:py|sh))", DOCS))
        self.assertTrue(named)
        self.assertEqual(sorted(n for n in named if not (ROOT / "scripts" / n).exists()), [])

    def test_every_config_file_it_names_exists_or_is_one_the_reader_is_told_to_create(self):
        named = set(re.findall(r"config/([\w.-]+\.(?:json|example))", DOCS))
        # settings.json is the reader's own copy of settings.example.json, so it is not in the repo.
        missing = sorted(n for n in named if not (ROOT / "config" / n).exists() and n != "settings.json")
        self.assertEqual(missing, [])
        self.assertIn("copy config/settings.example.json", README, "the README names settings.json without saying where it comes from")

    def test_every_relative_link_resolves(self):
        broken = []
        for path, text in PAGES.items():
            for target in re.findall(r"\]\(([^)#\s]+)(?:#[^)]*)?\)", text):
                if target.startswith(("http://", "https://", "mailto:")):
                    continue
                if not (path.parent / target).exists():
                    broken.append(f"{path.relative_to(ROOT)} -> {target}")
        self.assertEqual(broken, [])

    def test_the_refusal_change_is_stated_plainly(self):
        flat = " ".join(DOCS.split()).lower()
        self.assertIn("a refused search no longer stops the run", flat)

    def test_the_refusal_change_says_when_stopping_comes_back_in_words_a_user_can_use(self):
        flat = " ".join(DOCS.split()).lower()
        self.assertIn("until stopping returns in a later release", flat)

    def test_the_docs_use_no_words_from_the_project_plan(self):
        """A user cannot know what 'the next stage' or a checkpoint code means."""
        hits = re.findall(r"(?i)\b(stages?|checkpoints?|cp\d|s[0-9]-cp\d|milestone)\b", DOCS)
        self.assertEqual(hits, [])

    def test_dry_run_and_the_settings_flag_are_documented(self):
        self.assertIn("DRY_RUN=1", README)
        self.assertIn("--settings", README)

    def test_the_python_claim_is_one_that_was_tested(self):
        self.assertNotIn("3.8", DOCS, "the suite has never run on 3.8")
        self.assertRegex(README, r"Python 3\.11")

    def test_the_example_output_shows_the_per_mode_files(self):
        for needle in ("discoveries-daily.json", "-commit-", "-manifest-", "-repos-"):
            self.assertIn(needle, DOCS, needle)


class FrontPageTests(unittest.TestCase):
    def test_it_says_what_gitradar_is_before_anything_else(self):
        opening = README.split("## ")[0].lower()
        for needle in ("github", "idea", "already exist"):
            self.assertIn(needle, opening, needle)

    def test_it_shows_how_the_parts_connect(self):
        self.assertIn("```mermaid", README)
        self.assertIn("## How it works", README)

    def test_it_says_how_to_set_it_up(self):
        self.assertIn("## Quick start", README)
        self.assertIn("git clone", README)

    def test_it_points_at_every_guide(self):
        for page in sorted((ROOT / "docs").glob("*.md")):
            self.assertIn(f"docs/{page.name}", README, page.name)

    def test_it_stays_short_enough_to_read(self):
        self.assertLess(len(README.splitlines()), 260)


if __name__ == "__main__":
    unittest.main()
