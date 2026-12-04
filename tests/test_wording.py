"""The public repo says "the production copy", never the nickname used in private.

A wording rule is easy to break by accident when text is copied across, so it is
a test: no file in the repo may contain the word. The word is built from two
halves so this file does not match its own check.
"""

import os
import re
import unittest

from test_gitradar import ROOT

WORD = "r" + "ig"
PATTERN = re.compile(rf"(?i)\b{WORD}\b")
SKIP_DIRS = {".git", "data", "output", "__pycache__"}


def text_files():
    for folder, dirs, files in os.walk(ROOT):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for name in files:
            path = os.path.join(folder, name)
            try:
                with open(path, encoding="utf-8") as handle:
                    yield path, handle.read()
            except (UnicodeDecodeError, OSError):
                continue  # not text


class WordingTests(unittest.TestCase):
    def test_no_file_uses_the_private_nickname(self):
        hits = []
        for path, text in text_files():
            for number, line in enumerate(text.split("\n"), 1):
                if PATTERN.search(line):
                    hits.append(f"{os.path.relpath(path, ROOT)}:{number}: {line.strip()[:90]}")
        self.assertEqual(hits, [], "the word is not used in this repo; say 'the production copy'")

    def test_the_check_finds_the_word_when_it_is_there(self):
        self.assertTrue(PATTERN.search(f"the {WORD}'s version"))
        self.assertTrue(PATTERN.search(f"The {WORD.upper()} copy"))
        self.assertFalse(PATTERN.search("a bright, original string"), "must not match inside other words")

    def test_the_check_walks_the_files_that_matter(self):
        names = {os.path.relpath(p, ROOT) for p, _ in text_files()}
        for expected in ("README.md", os.path.join("scripts", "gitradar-discover.py"), os.path.join("tests", "test_gitradar.py")):
            self.assertIn(expected, names)


if __name__ == "__main__":
    unittest.main()
