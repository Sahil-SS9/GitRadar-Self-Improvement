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
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from test_gitradar import ROOT, load_module

DISCOVER = "scripts/gitradar-discover.py"
INDEX = "scripts/gitradar-index.py"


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


class IndexScriptCase(unittest.TestCase):
    """Runs the index command line in a subprocess against temp folders."""

    def make_folder(self, prefix):
        folder = tempfile.mkdtemp(prefix=prefix)
        self.addCleanup(shutil.rmtree, folder, True)
        return folder

    def write(self, folder, name, text):
        path = os.path.join(folder, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)
        return path

    def run_index(self, *args, env_extra=None, cwd=None):
        env = dict(os.environ)
        if env_extra:
            env.update(env_extra)
        return subprocess.run(
            [sys.executable, str(ROOT / INDEX), *args],
            capture_output=True, text=True, env=env, timeout=120, cwd=cwd,
        )

    def index_settings(self, folder, **overrides):
        index = {
            "db_path": os.path.join(folder, "index.sqlite"),
            "library_dir": os.path.join(folder, "library"),
            "radar_lists_dir": os.path.join(folder, "lists"),
            "radar_state_dir": os.path.join(folder, "state"),
            "catalog_path": os.path.join(folder, "catalog.json"),
            "note_paths": [],
        }
        index.update(overrides)
        path = os.path.join(folder, "settings.json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump({"index": index}, handle)
        return path

    def dump_index(self, db_path):
        conn = sqlite3.connect(db_path)
        try:
            return (
                conn.execute("SELECT * FROM repos ORDER BY full_name").fetchall(),
                conn.execute("SELECT * FROM notes ORDER BY id").fetchall(),
                conn.execute("SELECT kind, key, name, body FROM items_fts ORDER BY kind, key").fetchall(),
            )
        finally:
            conn.close()


PAGE_WIDGET = """---
title: acme/widget-maker
type: repo
stars: 77
language: Python
classification: tool
adoption_status: kept
created: 2026-11-01
updated: 2026-11-20
upstream_last_checked: 2026-11-25
---

# acme/widget-maker

A widget maker kept in the library.
"""

PAGE_WIDGET_DUP = """---
title: ACME/Widget-Maker
stars: 77
created: 2026-10-15
updated: 2026-12-01---
"""

PAGE_NO_OWNER = """---
title: unknown/loose-thing
stars: 5
created: 2026-11-02
---

No owner recorded, so the library keeps the page but the index cannot key it.
"""

PAGE_PYTHON_TOOLKIT = """---
title: acme/python-toolkit
stars: 10
language: Python
created: 2026-11-01
---

A toolkit.
"""

PAGE_THING = """---
title: beta/thing
stars: 3
language: Python
created: 2026-11-01
---

A thing.
"""

PAGE_WHY = """---
title: acme/why-keeper
stars: 4
language: Python
tags: [keepers, shelves]
description: Keeps the why of a keeper.
why_it_matters: It matters because the why survives.
what_we_did: We shelved it beside the ledger.
created: 2026-11-01
---

Body paragraph that says nothing searchable.
"""

# r3 rule fixtures. Every page below is invented; none copies a real page.

PAGE_LABEL_ONLY = """---
title: acme/label-only
stars: 50
language: Python
created: 2026-11-01
---

# acme/label-only

**Classification:** TOOL | **Score:** 80.0 | **Stars:** 50
"""

PAGE_BULLET_ONLY = """---
title: acme/bullet-only
stars: 12
language: Go
created: 2026-11-01
---

# acme/bullet-only

- **Stars:** 12 · **Language:** Go
"""

PAGE_WHAT_IT_IS = """---
title: acme/what-is-page
stars: 30
created: 2026-11-01
---

# acme/what-is-page

**Classification:** TOOL | **Score:** 60.0

## What it is

A classifier that sorts the shed labels.
"""

PAGE_DESCRIPTION_HEADING = """---
title: acme/desc-heading-page
stars: 20
created: 2026-11-01
---

# acme/desc-heading-page

- **Stars:** 20 · **Language:** Go

## Description

A ledger kept under a description heading.
"""

PAGE_DESC_LABEL = """---
title: acme/desc-label
stars: 15
created: 2026-11-01
---

# acme/desc-label

**Classification:** TOOL | **Score:** 40.0

**Description:** A label that carries its own words.
"""

PAGE_DESC_LABEL_NEXT_LINE = """---
title: acme/desc-label-next
stars: 9
created: 2026-11-01
---

# acme/desc-label-next

**Description:**

A label whose words follow on the next line.
"""

PAGE_DESC_LABEL_THEN_LABEL = """---
title: acme/desc-label-then-label
stars: 7
created: 2026-11-01
---

# acme/desc-label-then-label

**Description:**

**Invented note:** Stand-in text for the second label on the page.
"""

PAGE_UNCLOSED = """---
title: acme/unclosed-page
stars: 7
created: 2026-11-01

# acme/unclosed-page

Prose that follows an unclosed header.
"""

TEMPLATE_SENTENCE = "Each page repeats the same sentence about widgets."
TEMPLATE_WHY = "The same why is repeated on every page."
TEMPLATE_DID = "The same action is recorded on every page."


def template_page(index, why="", did=""):
    """One invented page carrying the shared template sentence, index in the title."""
    fields = f"title: acme/template-{index:02d}\nstars: {index}\ncreated: 2026-11-01\n"
    if why:
        fields += f"why_it_matters: {why}\n"
    if did:
        fields += f"what_we_did: {did}\n"
    return f"---\n{fields}---\n\n# acme/template-{index:02d}\n\n{TEMPLATE_SENTENCE}\n"


# r4 rule fixtures. Every page below is invented; none copies a real page.

PAGE_SHARED = """---
title: acme/owner-a
stars: 3
language: Python
description: The shared fork sentence about widgets.
created: 2026-11-01
---

Body that says nothing searchable.
"""


def radar_list_with_shared(*owners):
    """A kept list where each named repo carries the shared fork sentence.

    The radar text carries no trailing full stop, so the R4-3 comparison has
    to normalise it to meet the library page's punctuated one.
    """
    lines = ["**GitHub Radar** · 01/12/2026 04:35 (DAILY)", "---REPOS---"]
    for position, owner in enumerate(owners):
        lines.append(
            f"[REPO] acme/{owner} | stars:{10 + position} | lang:Python | "
            f"classification:TOOL | score:{50 + position}.0 | url:https://github.com/acme/{owner}"
        )
        lines.append("  Description: The shared fork sentence about widgets")
    return "\n".join(lines) + "\n"


PAGE_PLACEHOLDER = """---
title: acme/placeholder-page
stars: 5
language: Python
created: 2026-11-01
---

(no description provided by the radar)
"""

PAGE_WHY_LABEL = """---
title: acme/why-label-page
stars: 6
language: Python
why_it_matters: The reason the keeper is kept.
created: 2026-11-01
---

Why it matters: a plain label repeating the field name.
"""

PAGE_BARE_LABEL = """---
title: acme/bare-label-page
stars: 7
language: Python
created: 2026-11-01
---

Note:
"""

PAGE_BRACKET_PREFIX = """---
title: acme/bracket-page
stars: 8
language: Python
created: 2026-11-01
---

[BETA] A tool that sorts the shed labels.
"""

PAGE_GLUED_HEADER = """---
title: acme/glued-header-page
stars: 9
language: Python
created: 2026-11-01---

A prose paragraph that follows a glued closing header.
"""


class LibraryIndexTests(IndexScriptCase):
    def build_library(self, pages):
        folder = self.make_folder("gitradar-index-lib-")
        library = os.path.join(folder, "library")
        os.makedirs(library)
        for name, text in pages:
            self.write(library, name, text)
        return folder

    def test_duplicate_pages_fold_into_one_record_listing_every_page(self):
        folder = self.build_library([
            ("a-widget-maker.md", PAGE_WIDGET),
            ("z-widget-maker-dup.md", PAGE_WIDGET_DUP),
            ("b-loose.md", PAGE_NO_OWNER),
        ])
        settings = self.index_settings(folder)
        proc = self.run_index("build", "--settings", settings)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        rows = self.dump_index(os.path.join(folder, "index.sqlite"))[0]
        self.assertEqual(len(rows), 1)
        full, display, _desc, _topics, stars, language, first, last, sources, pages = rows[0]
        self.assertEqual(full, "acme/widget-maker")
        self.assertEqual(display, "acme/widget-maker")
        self.assertEqual(stars, 77)
        self.assertEqual(language, "Python")
        self.assertEqual(first, "2026-10-15")
        self.assertEqual(last, "2026-12-01")
        self.assertEqual(json.loads(sources), ["library"])
        self.assertEqual(json.loads(pages), ["a-widget-maker.md", "z-widget-maker-dup.md"])

    def test_search_finds_a_repo_and_garbage_finds_nothing(self):
        folder = self.build_library([("a-widget-maker.md", PAGE_WIDGET)])
        settings = self.index_settings(folder)
        self.assertEqual(self.run_index("build", "--settings", settings).returncode, 0)
        proc = self.run_index("search", "widget", "maker", "--settings", settings)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("[repo] acme/widget-maker", proc.stdout)
        proc = self.run_index("search", "zzzznothing", "--settings", settings)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("no matches", proc.stdout)

    def test_a_name_match_ranks_above_a_passing_mention(self):
        folder = self.build_library([
            ("a-python-toolkit.md", PAGE_PYTHON_TOOLKIT),
            ("z-thing.md", PAGE_THING),
        ])
        settings = self.index_settings(folder)
        self.assertEqual(self.run_index("build", "--settings", settings).returncode, 0)
        proc = self.run_index("search", "python", "--settings", settings)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        first_line = proc.stdout.strip().splitlines()[0]
        self.assertIn("acme/python-toolkit", first_line)

    def test_tags_feed_topics_and_the_description_field_feeds_description(self):
        folder = self.build_library([("a-why-keeper.md", PAGE_WHY)])
        settings = self.index_settings(folder)
        self.assertEqual(self.run_index("build", "--settings", settings).returncode, 0)
        row = self.dump_index(os.path.join(folder, "index.sqlite"))[0][0]
        description, topics = row[2], row[3]
        self.assertEqual(description, "Keeps the why of a keeper.")
        self.assertEqual(topics, "keepers shelves")

    def test_plain_prose_first_paragraph_feeds_the_description(self):
        # replaces test_without_a_description_field_the_first_body_paragraph_feeds_it:
        # that test pinned "the first body paragraph feeds it" for any shape.
        # The r3 rule feeds only plain prose; label lines give nothing (see
        # LibraryTextRuleTests).
        folder = self.build_library([("a-widget-maker.md", PAGE_WIDGET)])
        settings = self.index_settings(folder)
        self.assertEqual(self.run_index("build", "--settings", settings).returncode, 0)
        row = self.dump_index(os.path.join(folder, "index.sqlite"))[0][0]
        self.assertEqual(row[2], "A widget maker kept in the library.")

    def test_why_it_matters_and_what_we_did_are_searchable(self):
        folder = self.build_library([("a-why-keeper.md", PAGE_WHY)])
        settings = self.index_settings(folder)
        self.assertEqual(self.run_index("build", "--settings", settings).returncode, 0)
        for word in ("survives", "shelved"):
            proc = self.run_index("search", word, "--settings", settings)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("[repo] acme/why-keeper", proc.stdout)


class LibraryTextRuleTests(IndexScriptCase):
    """The library text rules (r3, r4): real descriptions, no label lines,
    GitHub and catalogue text first, the library only filling gaps."""

    def build(self, pages, lists=None, catalog=None, state=None):
        folder = self.make_folder("gitradar-index-r3rules-")
        library = os.path.join(folder, "library")
        os.makedirs(library)
        for name, text in pages:
            self.write(library, name, text)
        if lists is not None:
            for rel, text in lists:
                self.write(folder, os.path.join("lists", rel), text)
        if state is not None:
            for rel, text in state:
                self.write(folder, os.path.join("state", rel), text)
        if catalog is not None:
            self.write(folder, "catalog.json", json.dumps({"entries": catalog}))
        settings = self.index_settings(folder)
        proc = self.run_index("build", "--settings", settings)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return folder, settings

    def row(self, folder, key):
        conn = sqlite3.connect(os.path.join(folder, "index.sqlite"))
        try:
            return conn.execute("SELECT * FROM repos WHERE full_name = ?", (key,)).fetchone()
        finally:
            conn.close()

    def body(self, folder, key):
        conn = sqlite3.connect(os.path.join(folder, "index.sqlite"))
        try:
            row = conn.execute(
                "SELECT body FROM items_fts WHERE kind = 'repo' AND key = ?", (key,)
            ).fetchone()
            return row[0] if row else ""
        finally:
            conn.close()

    def test_a_label_line_first_paragraph_gives_no_description(self):
        folder, _ = self.build([("a-label-only.md", PAGE_LABEL_ONLY)])
        self.assertEqual(self.row(folder, "acme/label-only")[2], "")

    def test_a_bullet_line_first_paragraph_gives_no_description(self):
        folder, _ = self.build([("a-bullet-only.md", PAGE_BULLET_ONLY)])
        self.assertEqual(self.row(folder, "acme/bullet-only")[2], "")

    def test_what_it_is_heading_feeds_the_description(self):
        folder, _ = self.build([("a-what-is.md", PAGE_WHAT_IT_IS)])
        self.assertEqual(self.row(folder, "acme/what-is-page")[2], "A classifier that sorts the shed labels.")

    def test_description_heading_feeds_the_description_in_any_case(self):
        folder, _ = self.build([("a-desc-heading.md", PAGE_DESCRIPTION_HEADING)])
        self.assertEqual(self.row(folder, "acme/desc-heading-page")[2], "A ledger kept under a description heading.")

    def test_a_description_label_feeds_the_description(self):
        folder, _ = self.build([("a-desc-label.md", PAGE_DESC_LABEL)])
        self.assertEqual(self.row(folder, "acme/desc-label")[2], "A label that carries its own words.")

    def test_a_description_label_with_its_text_on_the_next_line(self):
        folder, _ = self.build([("a-desc-label-next.md", PAGE_DESC_LABEL_NEXT_LINE)])
        self.assertEqual(
            self.row(folder, "acme/desc-label-next")[2], "A label whose words follow on the next line."
        )

    def test_an_empty_description_label_never_adopts_a_following_label_line(self):
        folder, _ = self.build([("a-desc-label-then-label.md", PAGE_DESC_LABEL_THEN_LABEL)])
        self.assertEqual(self.row(folder, "acme/desc-label-then-label")[2], "")

    def test_an_unclosed_header_never_feeds_the_description(self):
        folder, _ = self.build([("a-unclosed.md", PAGE_UNCLOSED)])
        self.assertEqual(self.row(folder, "acme/unclosed-page")[2], "")

    def test_a_description_on_twenty_pages_is_a_template_and_is_not_indexed(self):
        pages = [(f"p{i:02d}.md", template_page(i)) for i in range(20)]
        folder, settings = self.build(pages)
        for i in range(20):
            key = f"acme/template-{i:02d}"
            self.assertEqual(self.row(folder, key)[2], "")
            self.assertNotIn("repeats", self.body(folder, key))
        proc = self.run_index("search", "repeats", "--settings", settings)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("no matches", proc.stdout)

    def test_a_nineteen_page_description_is_not_a_template(self):
        pages = [(f"p{i:02d}.md", template_page(i)) for i in range(19)]
        folder, _ = self.build(pages)
        self.assertEqual(self.row(folder, "acme/template-00")[2], TEMPLATE_SENTENCE)
        self.assertIn("repeats", self.body(folder, "acme/template-00"))

    def test_a_why_it_matters_template_is_not_searchable_but_what_we_did_stays(self):
        pages = [
            (f"p{i:02d}.md", template_page(i, why=TEMPLATE_WHY, did=TEMPLATE_DID))
            for i in range(20)
        ]
        folder, _ = self.build(pages)
        body = self.body(folder, "acme/template-00")
        self.assertNotIn("repeated", body)
        self.assertIn("recorded", body)

    def test_github_text_is_shown_and_the_library_only_fills_gaps(self):
        # R4-1/R4-2: the radar's (GitHub's) description is the shown one, and
        # the library's prose is neither shown nor searchable when the radar gives one.
        list_text = (
            "**GitHub Radar** · 01/12/2026 04:35 (DAILY)\n"
            "---REPOS---\n"
            "[REPO] acme/widget-tool | stars:120 | lang:Python | classification:TOOL | score:80.0 | url:https://github.com/acme/widget-tool\n"
            "  Description: A radar tool for dashboards.\n"
        )
        folder, _ = self.build(
            [("a-widget-maker.md", PAGE_WIDGET.replace("acme/widget-maker", "acme/widget-tool"))],
            lists=[("2026-12-01/gitradar-repos.txt", list_text)],
        )
        row = self.row(folder, "acme/widget-tool")
        # R4-1: GitHub's own text decides what the repo is, not the library's
        self.assertEqual(row[2], "A radar tool for dashboards.")
        # R4-2: the library's description is not searchable when another source gives one
        body = self.body(folder, "acme/widget-tool")
        self.assertIn("dashboards", body)
        self.assertNotIn("widget maker kept in the library", body)

    def test_library_description_fills_the_gap_when_no_other_source_gives_one(self):
        # R4-2 guard: with no radar, state or catalogue text, the library's prose
        # is the shown description and stays searchable. Holds on the parent too.
        folder, _ = self.build([("a-widget-maker.md", PAGE_WIDGET)])
        self.assertEqual(self.row(folder, "acme/widget-maker")[2], "A widget maker kept in the library.")
        self.assertIn("widget maker kept in the library", self.body(folder, "acme/widget-maker"))

    def test_catalogue_description_comes_before_the_library(self):
        # R4-1: the catalogue's description is shown over the library's prose,
        # and the library's is then not searchable either.
        folder, _ = self.build(
            [("a-widget-tool.md", PAGE_WIDGET.replace("acme/widget-maker", "acme/widget-tool"))],
            catalog=[{"name": "widget-tool", "repo": "https://github.com/acme/widget-tool", "description": "Catalogue widget tool."}],
        )
        self.assertEqual(self.row(folder, "acme/widget-tool")[2], "Catalogue widget tool.")
        body = self.body(folder, "acme/widget-tool")
        self.assertIn("Catalogue widget tool", body)
        self.assertNotIn("widget maker kept in the library", body)

    def test_every_non_library_description_stays_searchable(self):
        # R4-2's rule in one pin, standing in for the coverage test
        # test_every_source_description_stays_searchable that f8aeccd removed:
        # the radar, state and catalogue descriptions all stay in the
        # searchable body while the library's own prose does not, and the
        # radar's text is the shown one. A guard: it holds on the parent.
        list_text = (
            "**GitHub Radar** · 01/12/2026 04:35 (DAILY)\n"
            "---REPOS---\n"
            "[REPO] acme/widget-tool | stars:120 | lang:Python | classification:TOOL | score:80.0 | url:https://github.com/acme/widget-tool\n"
            "  Description: The radar kept view of the tool.\n"
        )
        state = [
            ("discoveries.json", json.dumps({"repos": [
                {"full_name": "acme/widget-tool", "description": "The state filed view of the tool.",
                 "stars": 120, "created_at": "2026-10-01T00:00:00Z", "pushed_at": "2026-11-15T00:00:00Z"}
            ]})),
            ("cache.json", json.dumps({"seen": {"acme/widget-tool": {
                "first_seen": "2026-10-01", "last_checked": "2026-12-01", "last_pushed": "2026-11-15"}}})),
        ]
        folder, _ = self.build(
            [("a-widget-maker.md", PAGE_WIDGET.replace("acme/widget-maker", "acme/widget-tool"))],
            lists=[("2026-12-01/gitradar-repos.txt", list_text)],
            catalog=[{"name": "widget-tool", "repo": "https://github.com/acme/widget-tool",
                      "description": "The catalogue listed view of the tool."}],
            state=state,
        )
        row = self.row(folder, "acme/widget-tool")
        # The radar runs before the state and the catalogue, so its text shows.
        self.assertEqual(row[2], "The radar kept view of the tool.")
        body = self.body(folder, "acme/widget-tool")
        for phrase in ("radar kept view", "state filed view", "catalogue listed view"):
            self.assertIn(phrase, body)
        self.assertNotIn("widget maker kept in the library", body)

    def test_an_identical_description_from_two_sources_is_indexed_once(self):
        sentence = "The same twiceover sentence in both sources."
        list_text = (
            "**GitHub Radar** · 01/12/2026 04:35 (DAILY)\n"
            "---REPOS---\n"
            f"[REPO] acme/widget-tool | stars:120 | lang:Python | classification:TOOL | score:80.0 | url:https://github.com/acme/widget-tool\n"
            f"  Description: {sentence}\n"
        )
        page = PAGE_WIDGET.replace("A widget maker kept in the library.", sentence)
        folder, _ = self.build(
            [("a-widget-maker.md", page)],
            lists=[("2026-12-01/gitradar-repos.txt", list_text)],
        )
        self.assertEqual(self.row(folder, "acme/widget-tool")[2], sentence)
        self.assertEqual(self.body(folder, "acme/widget-tool").count("twiceover"), 1)

    def test_a_library_description_that_is_exactly_one_other_repos_is_dropped(self):
        # R4-3: the library's text normalises to acme/owner-b's radar text, so
        # it provably belongs to another repo and acme/owner-a shows none.
        folder, _ = self.build(
            [("owner-a.md", PAGE_SHARED)],
            lists=[("2026-12-01/gitradar-repos.txt", radar_list_with_shared("owner-b"))],
        )
        self.assertEqual(self.row(folder, "acme/owner-a")[2], "")
        self.assertNotIn("shared fork sentence", self.body(folder, "acme/owner-a"))

    def test_a_library_description_shared_by_two_other_repos_is_kept(self):
        # R4-3 guard: forks share one text. Two other repos own it, so
        # acme/owner-a keeps its library description and it stays searchable.
        folder, _ = self.build(
            [("owner-a.md", PAGE_SHARED)],
            lists=[("2026-12-01/gitradar-repos.txt", radar_list_with_shared("owner-b", "owner-c"))],
        )
        self.assertEqual(self.row(folder, "acme/owner-a")[2], "The shared fork sentence about widgets.")
        self.assertIn("shared fork sentence", self.body(folder, "acme/owner-a"))

    def test_a_wholly_bracketed_placeholder_is_never_a_library_description(self):
        # R4-4: "(no description ...)" is a placeholder, not a description,
        # whichever rule found it. Here the plain-prose rule found it.
        folder, _ = self.build([("a-placeholder.md", PAGE_PLACEHOLDER)])
        self.assertEqual(self.row(folder, "acme/placeholder-page")[2], "")
        self.assertNotIn("no description provided", self.body(folder, "acme/placeholder-page"))

    def test_a_plain_label_for_one_of_the_pages_own_fields_is_never_a_description(self):
        # R4-4: the body repeats the page's own why_it_matters field name.
        folder, _ = self.build([("a-why-label.md", PAGE_WHY_LABEL)])
        self.assertEqual(self.row(folder, "acme/why-label-page")[2], "")
        self.assertNotIn("plain label repeating", self.body(folder, "acme/why-label-page"))

    def test_a_bare_label_is_never_a_library_description(self):
        # R4-4: "Note:" ends with a colon and is one word.
        folder, _ = self.build([("a-bare-label.md", PAGE_BARE_LABEL)])
        self.assertEqual(self.row(folder, "acme/bare-label-page")[2], "")

    def test_a_bracket_prefix_before_prose_is_kept_as_the_description(self):
        # R4-4 guard: "[BETA] A tool ..." is prose with a prefix, not a
        # placeholder wholly wrapped in brackets. Holds on the parent too.
        folder, _ = self.build([("a-bracket.md", PAGE_BRACKET_PREFIX)])
        self.assertEqual(
            self.row(folder, "acme/bracket-page")[2],
            "[BETA] A tool that sorts the shed labels.",
        )
        self.assertIn("sorts the shed labels", self.body(folder, "acme/bracket-page"))

    def test_a_glued_closing_header_feeds_the_description(self):
        # R4-5: the closing --- glued onto the last field is a known end, so
        # rule (d) reads the prose paragraph after it as the description.
        folder, _ = self.build([("a-glued.md", PAGE_GLUED_HEADER)])
        self.assertEqual(
            self.row(folder, "acme/glued-header-page")[2],
            "A prose paragraph that follows a glued closing header.",
        )


class IndexBoundaryTests(IndexScriptCase):
    def test_rebuilding_gives_the_same_records(self):
        folder = self.build_library_pages()
        settings = self.index_settings(folder)
        db = os.path.join(folder, "index.sqlite")
        self.run_index("build", "--settings", settings)
        first = self.dump_index(db)
        self.run_index("build", "--settings", settings)
        self.assertEqual(self.dump_index(db), first)
        other = self.index_settings(folder, db_path=os.path.join(folder, "other.sqlite"))
        self.run_index("build", "--settings", other)
        self.assertEqual(self.dump_index(os.path.join(folder, "other.sqlite")), first)

    def build_library_pages(self):
        folder = self.make_folder("gitradar-index-det-")
        library = os.path.join(folder, "library")
        os.makedirs(library)
        self.write(library, "a-widget-maker.md", PAGE_WIDGET)
        self.write(library, "b-loose.md", PAGE_NO_OWNER)
        return folder

    def test_build_without_db_path_is_refused(self):
        folder = self.make_folder("gitradar-index-off-")
        path = os.path.join(folder, "settings.json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump({"index": {"library_dir": os.path.join(folder, "library")}}, handle)
        proc = self.run_index("build", "--settings", path)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("index.db_path", proc.stderr)

    def test_search_before_build_says_so(self):
        folder = self.make_folder("gitradar-index-nobuild-")
        settings = self.index_settings(folder)
        proc = self.run_index("search", "widget", "--settings", settings)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("build", proc.stderr)

    def test_a_missing_source_folder_is_warned_about_and_skipped(self):
        folder = self.make_folder("gitradar-index-empty-")
        settings = self.index_settings(folder, library_dir=os.path.join(folder, "no-such-folder"))
        proc = self.run_index("build", "--settings", settings)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("warning", proc.stderr)
        self.assertIn("does not exist", proc.stderr)
        self.assertEqual(self.dump_index(os.path.join(folder, "index.sqlite"))[0], [])
        proc = self.run_index("search", "anything", "--settings", settings)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("no matches", proc.stdout)

    def test_help_lists_both_commands(self):
        proc = self.run_index("--help")
        self.assertEqual(proc.returncode, 0)
        self.assertIn("build", proc.stdout)
        self.assertIn("search", proc.stdout)

    def test_dry_run_stops_before_anything(self):
        folder = self.make_folder("gitradar-index-dry-")
        settings = self.index_settings(folder)
        proc = self.run_index("build", "--settings", settings, env_extra={"DRY_RUN": "1"})
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout.strip(), "[DRY_RUN] gitradar-index.py")
        self.assertFalse(os.path.exists(os.path.join(folder, "index.sqlite")))

    def test_an_unknown_command_is_refused(self):
        proc = self.run_index("frobnicate")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("--help", proc.stderr)


class IndexParsingUnitTests(unittest.TestCase):
    def setUp(self):
        self.index = load_module("index_under_test", INDEX, argv=["probe"], testcase=self)

    def test_front_matter_reads_a_glued_closing_header(self):
        fields, closed = self.index.front_matter("---\ntitle: a/b\nupdated: 2026-12-01---\n")
        self.assertEqual(fields["title"], "a/b")
        self.assertEqual(fields["updated"], "2026-12-01")
        # R4-5: the glued closing --- is a known end, so the header is closed.
        self.assertTrue(closed)

    def test_front_matter_without_a_header(self):
        fields, closed = self.index.front_matter("# Just a page\n")
        self.assertEqual(fields, {})
        self.assertFalse(closed)

    def test_parse_day_takes_the_date_part_only(self):
        self.assertEqual(self.index.parse_day("2026-12-01T04:35:10Z"), "2026-12-01")
        self.assertEqual(self.index.parse_day("2026-12-01"), "2026-12-01")
        self.assertEqual(self.index.parse_day("garbage"), "")
        self.assertEqual(self.index.parse_day(None), "")

    def test_fts_escape_quotes_each_word(self):
        self.assertEqual(self.index.fts_escape('widget "maker tools'), '"widget" "maker" "tools"')

    def test_repo_key_lowercases_and_refuses_odd_shapes(self):
        self.assertEqual(self.index.repo_key("Acme/Widget.Maker"), "acme/widget.maker")
        self.assertEqual(self.index.repo_key("acme/widget.git"), "acme/widget")
        self.assertIsNone(self.index.repo_key("only-one-part"))
        self.assertIsNone(self.index.repo_key("a/b/c"))

    def test_catalogue_key_drops_sentence_final_dots_but_keeps_leading_ones(self):
        # a link at the end of a sentence carries its full stop; the dots
        # are punctuation, not part of the name. A leading dot is part of
        # the name (owner/.github), so only trailing dots are dropped.
        self.assertEqual(self.index.catalogue_key("c", "sentence-end."), "c/sentence-end")
        self.assertEqual(self.index.catalogue_key("owner", ".github"), "owner/.github")

    def test_library_page_falls_back_to_repo_full_name_and_slug(self):
        parsed = self.index.library_page(
            "x.md", "---\nrepo_full_name: other/thing\nupstream_url: https://github.com/other/thing\n---\n"
        )
        self.assertEqual(parsed[0], "other/thing")
        parsed = self.index.library_page("y.md", "---\nupstream_url: https://github.com/third/slug.git\n---\n")
        self.assertEqual(parsed[0], "third/slug")
        self.assertIsNone(self.index.library_page("z.md", "---\ntitle: unknown/loose\n---\n"))


KEPT_LIST = """**GitHub Radar** · 01/12/2026 04:35 (DAILY)
**Repos:** 2 kept of 40 scanned
**Cache:** 100 seen
---REPOS---
[REPO] acme/widget-tool | stars:120 | lang:Python | classification:TOOL | score:80.0 | url:https://github.com/acme/widget-tool
  Description: A tool for building widget dashboards.
  Why it matters: Widgets everywhere.
[REPO] beta/thing | stars:5 | lang:Go | classification:TOOL | score:40.0 | url:https://github.com/beta/thing
  Description: A thing with a passing widget mention.
"""

# R5-1: the radar marks some kept entries with tags in front of [REPO]. Each
# list below has one plain entry and then exactly one kind of line after it,
# so each test checks one rule.
KEPT_HEAD = "**GitHub Radar** · 02/12/2026 04:35 (WEEKLY)\n---REPOS---\n"
KEPT_ACME = (
    "[REPO] acme/widget-tool | stars:120 | lang:Python | classification:TOOL | score:80.0 | url:https://github.com/acme/widget-tool\n"
    "  Description: A tool for building widget dashboards.\n"
    "  Why it matters: Widgets everywhere.\n"
)
KEPT_TAGGED = (
    "[NEW FIND] [REPO] delta/gadget-kit | stars:7 | lang:Rust | classification:TOOL | score:60.0 | url:https://github.com/delta/gadget-kit\n"
    "  Description: A kit for wiring small gadgets together.\n"
    "  Why it matters: Gadgets need wiring.\n"
    "[NEW ACTIVITY] [REPO] beta/thing | stars:5 | lang:Go | classification:TOOL | score:40.0 | url:https://github.com/beta/thing\n"
    "  Description: A thing that woke up again this week.\n"
)
KEPT_UNKNOWN_TAG = (
    "[SOMETHING NEW] delta/gadget-kit | stars:7 | lang:Rust\n"
    "  Description: Words that belong to no kept entry.\n"
)
KEPT_UNREADABLE_NAME = (
    "[REPO] not-a-repo-name | stars:1 | lang:Go\n"
    "  Description: Words that belong to no readable repo.\n"
)
KEPT_END = "---END REPOS---\n"

DISCOVERIES = {
    "repos": [
        {
            "full_name": "gamma/state-repo",
            "description": "From state.",
            "stars": 9,
            "topics": ["alpha", "beta"],
            "language": "Rust",
            "created_at": "2026-10-01T00:00:00Z",
            "pushed_at": "2026-11-15T00:00:00Z",
        }
    ]
}

CACHE = {
    "seen": {
        "gamma/state-repo": {"first_seen": "2026-10-01", "last_checked": "2026-12-01", "last_pushed": "2026-11-15"}
    }
}


class RadarIndexTests(IndexScriptCase):
    def radar_folder(self, lists=None, state=None):
        folder = self.make_folder("gitradar-index-radar-")
        if lists is not None:
            os.makedirs(os.path.join(folder, "lists"), exist_ok=True)
            for rel, text in lists:
                self.write(folder, os.path.join("lists", rel), text)
        if state is not None:
            os.makedirs(os.path.join(folder, "state"), exist_ok=True)
            for rel, text in state:
                self.write(folder, os.path.join("state", rel), text)
        return folder

    def row(self, folder, key):
        conn = sqlite3.connect(os.path.join(folder, "index.sqlite"))
        try:
            return conn.execute("SELECT * FROM repos WHERE full_name = ?", (key,)).fetchone()
        finally:
            conn.close()

    def test_kept_lists_feed_repos_with_descriptions_stars_and_dates(self):
        folder = self.radar_folder(lists=[("2026-12-01/gitradar-repos.txt", KEPT_LIST)])
        settings = self.index_settings(folder)
        proc = self.run_index("build", "--settings", settings)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        row = self.row(folder, "acme/widget-tool")
        self.assertIsNotNone(row)
        _full, display, description, topics, stars, language, first, last, sources, pages = row
        self.assertEqual(display, "acme/widget-tool")
        self.assertEqual(description, "A tool for building widget dashboards.")
        self.assertEqual(topics, "")
        self.assertEqual(stars, 120)
        self.assertEqual(language, "Python")
        self.assertEqual(first, "2026-12-01")
        self.assertEqual(last, "2026-12-01")
        self.assertEqual(json.loads(sources), ["radar_lists"])
        self.assertEqual(json.loads(pages), [])

    def test_a_description_mention_ranks_below_a_name_match(self):
        folder = self.radar_folder(lists=[("2026-12-01/gitradar-repos.txt", KEPT_LIST)])
        settings = self.index_settings(folder)
        self.assertEqual(self.run_index("build", "--settings", settings).returncode, 0)
        proc = self.run_index("search", "widget", "--settings", settings)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("[repo] acme/widget-tool", proc.stdout)
        first_line = proc.stdout.strip().splitlines()[0]
        self.assertIn("acme/widget-tool", first_line)

    def test_state_files_merge_in(self):
        folder = self.radar_folder(
            state=[
                ("discoveries.json", json.dumps(DISCOVERIES)),
                ("cache.json", json.dumps(CACHE)),
            ]
        )
        settings = self.index_settings(folder)
        proc = self.run_index("build", "--settings", settings)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        row = self.row(folder, "gamma/state-repo")
        self.assertIsNotNone(row)
        _full, _display, description, topics, stars, language, first, last, sources, _pages = row
        self.assertEqual(description, "From state.")
        self.assertEqual(topics, "alpha beta")
        self.assertEqual(stars, 9)
        self.assertEqual(language, "Rust")
        self.assertEqual(first, "2026-10-01")
        self.assertEqual(last, "2026-12-01")
        self.assertEqual(json.loads(sources), ["radar_state"])

    def test_a_repo_seen_in_two_sources_lists_both(self):
        list_text = KEPT_LIST.replace("[REPO] acme/widget-tool", "[REPO] gamma/state-repo").replace("stars:120", "stars:1")
        folder = self.radar_folder(
            lists=[("2026-12-01/gitradar-repos.txt", list_text)],
            state=[("discoveries.json", json.dumps(DISCOVERIES))],
        )
        settings = self.index_settings(folder)
        self.assertEqual(self.run_index("build", "--settings", settings).returncode, 0)
        row = self.row(folder, "gamma/state-repo")
        self.assertIsNotNone(row)
        self.assertEqual(json.loads(row[8]), ["radar_lists", "radar_state"])
        self.assertEqual(row[4], 1)  # the list's star count arrives first and wins

    def test_a_missing_state_file_is_warned_about_and_skipped(self):
        folder = self.radar_folder(state=[])
        os.makedirs(os.path.join(folder, "library"), exist_ok=True)  # no library warning may mask the state one
        settings = self.index_settings(folder)
        proc = self.run_index("build", "--settings", settings)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("warning", proc.stderr)
        self.assertEqual(self.dump_index(os.path.join(folder, "index.sqlite"))[0], [])

    # R5-1: a tagged line starts an entry exactly as a plain one does. A
    # Description line belongs only to the entry directly above it, so no
    # description can land on another repo.

    def build_list(self, *parts):
        text = KEPT_HEAD + "".join(parts) + KEPT_END
        folder = self.radar_folder(lists=[("2026-12-02/gitradar-repos.txt", text)])
        proc = self.run_index("build", "--settings", self.index_settings(folder))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return folder

    def test_a_tagged_kept_entry_is_indexed_with_its_own_description(self):
        folder = self.build_list(KEPT_ACME, KEPT_TAGGED)
        row = self.row(folder, "delta/gadget-kit")
        self.assertIsNotNone(row)
        self.assertEqual(row[2], "A kit for wiring small gadgets together.")
        self.assertEqual((row[4], row[5]), (7, "Rust"))
        self.assertEqual(json.loads(row[8]), ["radar_lists"])
        row = self.row(folder, "beta/thing")
        self.assertIsNotNone(row)
        self.assertEqual(row[2], "A thing that woke up again this week.")

    def test_the_plain_entry_above_a_tagged_one_keeps_its_own_description(self):
        folder = self.build_list(KEPT_ACME, KEPT_TAGGED)
        self.assertEqual(self.row(folder, "acme/widget-tool")[2], "A tool for building widget dashboards.")

    def test_an_unknown_bracketed_line_never_lends_its_description_to_the_entry_above(self):
        folder = self.build_list(KEPT_ACME, KEPT_UNKNOWN_TAG)
        self.assertEqual(self.row(folder, "acme/widget-tool")[2], "A tool for building widget dashboards.")
        self.assertIsNone(self.row(folder, "delta/gadget-kit"))

    def test_a_kept_line_with_an_unreadable_name_never_lends_its_description(self):
        folder = self.build_list(KEPT_ACME, KEPT_UNREADABLE_NAME)
        self.assertEqual(self.row(folder, "acme/widget-tool")[2], "A tool for building widget dashboards.")


class IndexWriteTests(IndexScriptCase):
    def test_a_failed_write_leaves_the_old_index_unchanged_and_no_temp_file(self):
        index = load_module("index_write_probe", INDEX, argv=["probe"], testcase=self)
        folder = self.make_folder("gitradar-index-failed-write-")
        db_path = os.path.join(folder, "index.sqlite")
        repos = {"acme/one": index.new_repo_record()}
        index.write_index(db_path, repos, [])
        with open(db_path, "rb") as handle:
            before = handle.read()
        with mock.patch("os.replace", side_effect=OSError("simulated disk full")):
            with self.assertRaises(OSError):
                index.write_index(db_path, repos, [])
        with open(db_path, "rb") as handle:
            self.assertEqual(handle.read(), before)
        leftovers = [name for name in os.listdir(folder) if "rebuild-tmp" in name]
        self.assertEqual(leftovers, [])


CATALOGUE = {
    "entries": [
        {"name": "widget-tool", "repo": "https://github.com/acme/widget-tool", "description": "Catalogue widget tool."},
        {"name": "thing", "repo": "https://gitlab.com/beta/thing", "description": "Mirrored at https://github.com/beta/thing mirror."},
        {"name": "dup", "repo": "https://github.com/acme/widget-tool.git", "description": "Duplicate entry."},
        {"name": "dotted", "repo": "https://github.com/acme/dotted.", "description": "Trailing dot entry."},
        {"name": "dotted2", "repo": "https://github.com/acme/dotted", "description": "Plain entry."},
    ]
}


class CatalogueIndexTests(IndexScriptCase):
    def catalogue_folder(self, entries=None, write_file=True):
        folder = self.make_folder("gitradar-index-catalogue-")
        # sibling dirs exist and the state files are valid but empty, so no
        # other source warns and the catalog's own warning is the only one
        # under test
        for name in ("library", "lists", "state"):
            os.makedirs(os.path.join(folder, name), exist_ok=True)
        self.write(folder, os.path.join("state", "discoveries.json"), json.dumps({"repos": []}))
        self.write(folder, os.path.join("state", "cache.json"), json.dumps({"seen": {}}))
        if write_file:
            document = {"entries": CATALOGUE["entries"] if entries is None else entries}
            self.write(folder, "catalog.json", json.dumps(document))
        return folder

    def row(self, folder, key):
        conn = sqlite3.connect(os.path.join(folder, "index.sqlite"))
        try:
            return conn.execute("SELECT * FROM repos WHERE full_name = ?", (key,)).fetchone()
        finally:
            conn.close()

    def test_catalogue_entries_feed_repos_with_descriptions(self):
        folder = self.catalogue_folder()
        settings = self.index_settings(folder)
        proc = self.run_index("build", "--settings", settings)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        row = self.row(folder, "acme/widget-tool")
        self.assertIsNotNone(row)
        self.assertEqual(row[2], "Catalogue widget tool.")
        self.assertEqual(json.loads(row[8]), ["catalog"])
        # the gitlab repo field is not a key, but the link inside its
        # description is, so beta/thing is indexed; the description belongs
        # to the entry's own repo field only, so beta/thing carries none
        row = self.row(folder, "beta/thing")
        self.assertIsNotNone(row)
        self.assertEqual(row[2], "")

    def test_a_catalogue_file_that_is_not_an_object_warns_and_is_skipped(self):
        folder = self.catalogue_folder()
        with open(os.path.join(folder, "catalog.json"), "w", encoding="utf-8") as handle:
            handle.write('["not", "an", "object"]')
        settings = self.index_settings(folder)
        proc = self.run_index("build", "--settings", settings)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("catalog.json is not a JSON object; skipped", proc.stderr)
        self.assertEqual(self.dump_index(os.path.join(folder, "index.sqlite"))[0], [])

    def test_catalogue_duplicates_fold_into_one_record(self):
        folder = self.catalogue_folder()
        settings = self.index_settings(folder)
        self.assertEqual(self.run_index("build", "--settings", settings).returncode, 0)
        rows = [name for name, *_ in self.dump_index(os.path.join(folder, "index.sqlite"))[0]]
        # widget-tool twice (.git suffix) folds. A sentence-final dot in a
        # catalogue link is punctuation, not name, so acme/dotted. and
        # acme/dotted fold too (r3 rule: catalogue_key drops trailing dots)
        self.assertEqual(sorted(rows), ["acme/dotted", "acme/widget-tool", "beta/thing"])
        # the first entry to carry the key wins the description
        self.assertEqual(self.row(folder, "acme/dotted")[2], "Trailing dot entry.")

    def test_a_name_with_git_in_it_is_not_cut(self):
        # the coverage checker's unescaped-dot rule cut lazygit to laz;
        # the index uses repo_key, which only removes a real .git suffix
        folder = self.catalogue_folder(entries=[
            {"name": "lazygit", "repo": "https://github.com/evan/lazygit", "description": "Simple tui for git."},
        ])
        settings = self.index_settings(folder)
        proc = self.run_index("build", "--settings", settings)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIsNotNone(self.row(folder, "evan/lazygit"))
        self.assertIsNone(self.row(folder, "evan/laz"))

    def test_the_description_goes_only_to_the_entries_own_repo(self):
        folder = self.catalogue_folder(entries=[
            {
                "name": "primary",
                "repo": "https://github.com/acme/primary",
                "docs_url": "https://github.com/acme/secondary",
                "description": "Primary description.",
            },
        ])
        settings = self.index_settings(folder)
        proc = self.run_index("build", "--settings", settings)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.row(folder, "acme/primary")[2], "Primary description.")
        secondary = self.row(folder, "acme/secondary")
        self.assertIsNotNone(secondary)
        self.assertEqual(secondary[2], "")

    def test_only_github_hosts_count_as_repos(self):
        folder = self.catalogue_folder(entries=[
            {
                "name": "hosted",
                "repo": "https://www.github.com/acme/www-host",
                "description": "Hosted entry.",
                "api": "https://api.github.com/copilot_internal/user",
                "mirror": "https://gitlab.com/acme/mirror",
                "impostor": "https://notgithub.com/acme/impostor",
            },
        ])
        settings = self.index_settings(folder)
        proc = self.run_index("build", "--settings", settings)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIsNotNone(self.row(folder, "acme/www-host"))
        self.assertIsNone(self.row(folder, "copilot_internal/user"))
        self.assertIsNone(self.row(folder, "acme/mirror"))
        self.assertIsNone(self.row(folder, "acme/impostor"))

    def test_githubs_own_dashboard_paths_are_not_repos(self):
        folder = self.catalogue_folder(entries=[
            {
                "name": "dashboard",
                "repo": "https://github.com/acme/real-repo",
                "description": "Dashboard entry.",
                "sponsoring": "https://github.com/sponsors/acme",
                "attachment": "https://github.com/user-attachments/assets/abc123",
                "app": "https://github.com/apps/my-app",
                "marketplace": "https://github.com/marketplace/actions/x",
                "topics": "https://github.com/topics/agents",
                "settings": "https://github.com/settings/profile",
            },
        ])
        settings = self.index_settings(folder)
        proc = self.run_index("build", "--settings", settings)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.row(folder, "acme/real-repo")[2], "Dashboard entry.")
        for key in ("sponsors/acme", "user-attachments/assets", "apps/my-app",
                    "marketplace/actions", "topics/agents", "settings/profile"):
            self.assertIsNone(self.row(folder, key), key)

    def test_a_missing_catalog_file_is_warned_about_and_skipped(self):
        folder = self.catalogue_folder(write_file=False)
        settings = self.index_settings(folder)
        proc = self.run_index("build", "--settings", settings)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("warning", proc.stderr)
        self.assertEqual(self.dump_index(os.path.join(folder, "index.sqlite"))[0], [])


NOTE_MD = "# Widget Idea\n\nA short idea about widget dashboards.\n"
NOTE_HTML = "<html><head><title>Thing Note</title></head><body><p>Notes about widget plumbing.</p></body></html>"


class NoteIndexTests(IndexScriptCase):
    def test_note_files_become_searchable_notes(self):
        parent = self.make_folder("gitradar-index-notes-")
        folder = os.path.join(parent, "notes")
        os.makedirs(folder)
        self.write(folder, "01-idea.md", NOTE_MD)
        self.write(folder, "note.html", NOTE_HTML)
        settings = self.index_settings(parent, note_paths=[folder])
        proc = self.run_index("build", "--settings", settings)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        db = os.path.join(parent, "index.sqlite")
        rows = self.dump_index(db)[1]
        self.assertEqual(len(rows), 2)
        titles = sorted(row[2] for row in rows)
        self.assertEqual(titles, ["Thing Note", "Widget Idea"])
        proc = self.run_index("search", "widget", "--settings", settings)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(len([line for line in proc.stdout.splitlines() if "[note]" in line]), 2)

    def test_note_globs_expand_and_dedupe(self):
        parent = self.make_folder("gitradar-index-notes-")
        folder = os.path.join(parent, "notes")
        os.makedirs(folder)
        self.write(folder, "01-idea.md", NOTE_MD)
        self.write(folder, "note.html", NOTE_HTML)
        # the folder itself and a glob over the same file: the file counts once
        settings = self.index_settings(parent, note_paths=[folder, os.path.join(folder, "*.md")])
        proc = self.run_index("build", "--settings", settings)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        rows = self.dump_index(os.path.join(parent, "index.sqlite"))[1]
        self.assertEqual(len(rows), 2)

    def test_a_missing_note_path_is_warned_about_and_skipped(self):
        parent = self.make_folder("gitradar-index-notes-")
        # sibling dirs exist and the state files are valid but empty, so no
        # other source warns and the note path's warning is the only one
        for name in ("library", "lists", "state"):
            os.makedirs(os.path.join(parent, name), exist_ok=True)
        self.write(parent, os.path.join("state", "discoveries.json"), json.dumps({"repos": []}))
        self.write(parent, os.path.join("state", "cache.json"), json.dumps({"seen": {}}))
        self.write(parent, "catalog.json", json.dumps({"entries": []}))
        settings = self.index_settings(parent, note_paths=[os.path.join(parent, "nope-*.md")])
        proc = self.run_index("build", "--settings", settings)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("warning", proc.stderr)
        self.assertEqual(self.dump_index(os.path.join(parent, "index.sqlite"))[1], [])

    def test_notes_search_alongside_repos(self):
        parent = self.make_folder("gitradar-index-notes-")
        folder = os.path.join(parent, "notes")
        os.makedirs(folder)
        # a realistic-length brief that mentions "widget" once in passing;
        # the repo whose NAME holds the words must still rank above it
        self.write(
            folder,
            "01-idea.md",
            "# Dashboard Idea\n\n"
            "A longer idea brief that mentions the word widget exactly once in passing,\n"
            "among many other words about dashboards, plumbing, telemetry, panels, gauges,\n"
            "thresholds, alerts, rollups, retention, exporters, scrapers, and on-call\n"
            "routines for a small operations team that runs several services.\n",
        )
        lists = os.path.join(parent, "lists", "2026-12-01")
        os.makedirs(lists)
        self.write(parent, os.path.join("lists", "2026-12-01", "gitradar-repos.txt"), KEPT_LIST)
        settings = self.index_settings(parent, note_paths=[folder])
        proc = self.run_index("build", "--settings", settings)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        proc = self.run_index("search", "widget", "--settings", settings)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        lines = proc.stdout.strip().splitlines()
        self.assertIn("[repo] acme/widget-tool", lines[0])  # the name match ranks first
        self.assertEqual(len([line for line in lines if "[note]" in line]), 1)


class StateShapeTests(IndexScriptCase):
    """Review fix 1: a wrongly shaped radar state file warns and is skipped.

    The family rule from Stage 0 is that every wrong shape gives an empty
    result for that file, never a crash and never a lost build.
    """

    def state_folder(self, discoveries, cache=None):
        folder = self.make_folder("gitradar-index-state-")
        os.makedirs(os.path.join(folder, "state"), exist_ok=True)
        self.write(folder, os.path.join("state", "discoveries.json"), discoveries)
        if cache is not None:
            self.write(folder, os.path.join("state", "cache.json"), cache)
        return folder

    def build(self, folder):
        settings = self.index_settings(folder)
        return self.run_index("build", "--settings", settings)

    def row(self, folder, key):
        conn = sqlite3.connect(os.path.join(folder, "index.sqlite"))
        try:
            return conn.execute("SELECT * FROM repos WHERE full_name = ?", (key,)).fetchone()
        finally:
            conn.close()

    def test_discoveries_that_is_a_list_warns_and_is_skipped(self):
        folder = self.state_folder(json.dumps([{"full_name": "acme/widget-tool"}]))
        proc = self.build(folder)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("discoveries.json is not a JSON object", proc.stderr)

    def test_repos_holding_a_number_warns_and_is_skipped(self):
        folder = self.state_folder(json.dumps({"repos": 7}))
        proc = self.build(folder)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("repos is not a list", proc.stderr)

    def test_repos_holding_an_object_warns_and_is_skipped(self):
        folder = self.state_folder(json.dumps({"repos": {"acme/widget-tool": {}}}))
        proc = self.build(folder)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("repos is not a list", proc.stderr)

    def test_a_repos_entry_that_is_not_an_object_warns_and_the_rest_still_index(self):
        folder = self.state_folder(json.dumps({"repos": ["nope", {"full_name": "gamma/ok"}]}))
        proc = self.build(folder)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("repos entries are not objects", proc.stderr)
        row = self.row(folder, "gamma/ok")
        self.assertIsNotNone(row)

    def test_cache_seen_that_is_a_list_warns_and_is_skipped(self):
        folder = self.state_folder(json.dumps({"repos": []}), cache=json.dumps({"seen": ["acme/widget-tool"]}))
        proc = self.build(folder)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("seen is not an object", proc.stderr)

    def test_a_seen_value_that_is_text_warns_and_keeps_the_repo(self):
        folder = self.state_folder(json.dumps({"repos": []}), cache=json.dumps({"seen": {"acme/widget-tool": "text"}}))
        proc = self.build(folder)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("seen entries are not objects", proc.stderr)
        row = self.row(folder, "acme/widget-tool")
        self.assertIsNotNone(row)
        self.assertIn("radar_state", row[8])

    def test_numeric_fields_are_ignored_with_a_warning_and_the_repo_still_indexes(self):
        folder = self.state_folder(json.dumps({"repos": [
            {"full_name": "acme/widget-tool", "description": 42, "language": 7, "topics": "not-a-list", "stars": "many"},
        ]}))
        proc = self.build(folder)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("description values are not the expected type", proc.stderr)
        self.assertIn("language values are not the expected type", proc.stderr)
        row = self.row(folder, "acme/widget-tool")
        self.assertIsNotNone(row)
        _full, display, description, topics, stars, language, first, last, sources, pages = row
        self.assertEqual(description, "")
        self.assertEqual(topics, "")
        self.assertEqual(language, "")
        self.assertIsNone(stars)


class NotePathResolutionTests(IndexScriptCase):
    """Review fix 2: note paths resolve from the settings file's folder.

    Every other path setting follows the settings file. Relative note paths
    and ~ must do the same, wherever the build is run from.
    """

    def test_relative_note_paths_resolve_from_the_settings_folder(self):
        settings_folder = self.make_folder("gitradar-index-settings-")
        run_folder = self.make_folder("gitradar-index-run-")
        self.write(settings_folder, os.path.join("notes", "01-idea.md"), NOTE_MD)
        settings = self.index_settings(settings_folder, note_paths=["notes/*.md"])
        proc = self.run_index("build", "--settings", settings, cwd=run_folder)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        _repos, notes, _fts = self.dump_index(os.path.join(settings_folder, "index.sqlite"))
        self.assertEqual(len(notes), 1)
        self.assertIn("widget", notes[0][3])

    def test_tilde_note_paths_expand_under_home(self):
        home = self.make_folder("gitradar-index-home-")
        settings_folder = self.make_folder("gitradar-index-settings-")
        self.write(home, os.path.join("notes", "01-idea.md"), NOTE_MD)
        settings = self.index_settings(settings_folder, note_paths=["~/notes/*.md"])
        proc = self.run_index(
            "build", "--settings", settings, env_extra={"HOME": home}, cwd=settings_folder
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        _repos, notes, _fts = self.dump_index(os.path.join(settings_folder, "index.sqlite"))
        self.assertEqual(len(notes), 1)
        self.assertIn("widget", notes[0][3])


if __name__ == "__main__":
    unittest.main()