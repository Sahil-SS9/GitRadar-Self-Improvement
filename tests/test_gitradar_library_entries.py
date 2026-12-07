"""Stage 2: the `entries` command, which reads a day's kept list the tag-safe way.

All list text here is invented.
"""

import contextlib
import io
import json
import os
import unittest

from library_support import scratch_folder
from test_gitradar import load_module

LIBRARY = "scripts/gitradar-library.py"
INDEX = "scripts/gitradar-index.py"

LIST = (
    "**GitHub Radar** - header line\n"
    "3 repos\n"
    "\n"
    "---REPOS---\n"
    "[REPO] Plain/First | stars:10 | lang:Go | classification:ADOPT | score:90.5 | url:https://github.com/Plain/First\n"
    "[NEW FIND] [REPO] Tagged/Second | stars:20 | lang:Rust | classification:EXTRACT | score:80.0 | url:https://github.com/Tagged/Second\n"
    "  Description: Second's own words.\n"
    "  Why it matters: A reason.\n"
    "[REPO] Plain/Third | stars:30 | lang:C | classification:INSPIRATION | score:50.0 | url:https://github.com/Plain/Third\n"
    "  Description: Third's own words.\n"
    "[NEW ACTIVITY] [REPO] bad name | stars:1 | lang:C | classification:X | score:1 | url:u\n"
    "  Description: Belongs to nobody.\n"
)


class EntriesCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lib = load_module("library_entries_under_test", LIBRARY)
        cls.index = load_module("index_for_entries_test", INDEX)

    def entries(self, text=LIST):
        return self.lib.kept_entries(text)

    def test_an_entry_with_no_description_gets_none_not_the_one_below(self):
        first = self.entries()[0]
        self.assertEqual(first["name"], "Plain/First")
        self.assertEqual(first["description"], "")

    def test_a_tagged_entry_keeps_its_own_description(self):
        second = self.entries()[1]
        self.assertEqual(second["name"], "Tagged/Second")
        self.assertEqual(second["description"], "Second's own words.")

    def test_an_untagged_entry_after_a_tagged_one_keeps_its_own(self):
        self.assertEqual(self.entries()[2]["description"], "Third's own words.")

    def test_an_unreadable_name_is_skipped_and_takes_its_description_with_it(self):
        found = self.entries()
        self.assertEqual([e["name"] for e in found], ["Plain/First", "Tagged/Second", "Plain/Third"])
        self.assertNotIn("Belongs to nobody.", [e["description"] for e in found])

    def test_the_fields_come_from_the_entry_line(self):
        second = self.entries()[1]
        self.assertEqual(second["key"], "tagged/second")
        self.assertEqual(second["stars"], 20)
        self.assertEqual(second["language"], "Rust")
        self.assertEqual(second["classification"], "EXTRACT")
        self.assertEqual(second["score"], 80.0)
        self.assertEqual(second["url"], "https://github.com/Tagged/Second")

    def test_it_agrees_with_the_index_readers_blocks_one_for_one(self):
        blocks = self.index.kept_list_blocks(LIST)
        found = self.entries()
        self.assertEqual([b[0] for b in blocks], [e["key"] for e in found])
        self.assertEqual([b[1]["description"] for b in blocks], [e["description"] for e in found])

    def test_a_score_that_is_not_a_number_is_none(self):
        text = "[REPO] a/b | stars:1 | lang:C | classification:ADOPT | score:high | url:u\n"
        self.assertIsNone(self.entries(text)[0]["score"])

    def test_text_with_no_entries_gives_an_empty_list(self):
        self.assertEqual(self.entries("nothing here\n"), [])
        self.assertEqual(self.entries(""), [])


class EntriesCommandCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lib = load_module("library_entries_cli_under_test", LIBRARY)

    def run_main(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = self.lib.main(list(args))
        return code, out.getvalue(), err.getvalue()

    def list_file(self, text=LIST):
        path = os.path.join(scratch_folder(self, "gitradar-entries-"), "list.txt")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)
        return path

    def test_the_command_prints_the_entries_as_json(self):
        code, out, _ = self.run_main("entries", self.list_file())
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual([e["name"] for e in data], ["Plain/First", "Tagged/Second", "Plain/Third"])
        self.assertEqual(data[1]["description"], "Second's own words.")

    def test_a_missing_file_exits_two_and_says_which(self):
        code, out, err = self.run_main("entries", "/nonexistent/list.txt")
        self.assertEqual(code, 2)
        self.assertIn("/nonexistent/list.txt", err)

    def test_the_command_writes_nothing_beside_the_list(self):
        path = self.list_file()
        before = sorted(os.listdir(os.path.dirname(path)))
        self.run_main("entries", path)
        self.assertEqual(sorted(os.listdir(os.path.dirname(path))), before)

    def test_the_help_text_names_the_command(self):
        code, out, _ = self.run_main("--help")
        self.assertIn("entries", out)


if __name__ == "__main__":
    unittest.main()
