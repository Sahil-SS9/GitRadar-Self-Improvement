"""Stage 2 (library clean-up): the plan / approve / apply / undo tool.

Every page text in these tests is invented. Nothing here reads or writes a
real library: each test builds its own scratch wiki folder.
"""

import unittest

from test_gitradar import load_module

LIBRARY = "scripts/gitradar-library.py"
INDEX = "scripts/gitradar-index.py"

GLUED = (
    "---\n"
    "title: acme/widget\n"
    "created: 2026-08-16\n"
    "updated: 2026-08-16\n"
    "type: repo\n"
    "tags: [repo, tools]\n"
    "stars: 12\n"
    "adoption_status: evaluated\n"
    "why_it_matters: A reason: with a colon.\n"
    "what_we_did: ---\n"
    "# acme/widget\n"
    "\n"
    "Body line one.\n"
)

CLEAN = (
    "---\n"
    "title: acme/gadget\n"
    "created: 2026-08-16\n"
    "what_we_did: \"\"\n"
    "---\n"
    "\n"
    "# acme/gadget\n"
)


class HeaderRepairCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lib = load_module("library_under_test", LIBRARY)
        cls.index = load_module("index_for_library_test", INDEX)

    def test_a_glued_closing_line_moves_to_its_own_line(self):
        fixed = self.lib.repair_header(GLUED)
        lines = fixed.splitlines()
        self.assertIn("what_we_did: \"\"", lines)
        self.assertEqual(lines[lines.index("what_we_did: \"\"") + 1], "---")

    def test_the_body_is_byte_identical(self):
        fixed = self.lib.repair_header(GLUED)
        self.assertTrue(fixed.endswith("# acme/widget\n\nBody line one.\n"))

    def test_the_header_reads_the_same_before_and_after_and_now_closes(self):
        before_fields, before_closed = self.index.front_matter(GLUED)
        after_fields, after_closed = self.index.front_matter(self.lib.repair_header(GLUED))
        self.assertEqual(before_fields, after_fields)
        self.assertTrue(after_closed)

    def test_a_glued_value_that_is_not_empty_is_kept(self):
        text = GLUED.replace("what_we_did: ---", "what_we_did: tried it---")
        fixed = self.lib.repair_header(text)
        self.assertIn("what_we_did: tried it\n---\n# acme/widget", fixed)

    def test_a_normal_header_comes_back_unchanged(self):
        self.assertEqual(self.lib.repair_header(CLEAN), CLEAN)

    def test_a_page_with_no_header_comes_back_unchanged(self):
        text = "# just a note\n\nno header here ---\n"
        self.assertEqual(self.lib.repair_header(text), text)

    def test_a_bare_marker_line_is_not_mistaken_for_a_glued_field(self):
        text = "---\ntitle: a/b\n---END REPOS---\n"
        self.assertEqual(self.lib.repair_header(text), text)

    def test_repairing_twice_changes_nothing(self):
        once = self.lib.repair_header(GLUED)
        self.assertEqual(self.lib.repair_header(once), once)

    def test_a_dash_run_inside_the_body_is_left_alone(self):
        text = CLEAN + "\nSee the table ---\n"
        self.assertEqual(self.lib.repair_header(text), text)


class NewHeaderFieldsCase(unittest.TestCase):
    """The fields Stage 2 adds must not upset the reader or the repair.

    These are guard tests: they pass on the current reader and say so, so a
    future change that makes the reader strict fails here first.
    """

    PAGE = (
        "---\n"
        "title: acme/widget\n"
        "created: 2026-08-16\n"
        "stars: 12\n"
        "upstream_state: renamed\n"
        "renamed_to: acme/widget-next\n"
        "merged_from: [acme-widget.md, widget.md]\n"
        "what_we_did: ---\n"
        "# acme/widget\n"
    )

    @classmethod
    def setUpClass(cls):
        cls.lib = load_module("library_fields_under_test", LIBRARY)
        cls.index = load_module("index_for_fields_test", INDEX)

    def test_the_index_reads_a_page_that_carries_the_new_fields(self):
        fixed = self.lib.repair_header(self.PAGE)
        key, fields, name, days = self.index.library_page("acme-widget.md", fixed)
        self.assertEqual(key, "acme/widget")
        self.assertEqual(fields["stars"], 12)

    def test_repairing_keeps_the_new_fields_where_they_were(self):
        fixed = self.lib.repair_header(self.PAGE)
        self.assertIn("renamed_to: acme/widget-next\n", fixed)
        self.assertIn("merged_from: [acme-widget.md, widget.md]\n", fixed)


if __name__ == "__main__":
    unittest.main()
