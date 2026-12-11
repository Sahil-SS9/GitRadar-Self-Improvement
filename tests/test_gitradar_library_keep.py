"""Merging two library pages a person chose between (plan --keep): the kept page survives under its
own name and its values win where the pages disagree. Invented pages, scratch libraries only."""

import contextlib
import io
import os
import unittest

from library_support import NOW, make_wiki_files, repo_page, scratch_folder
from test_gitradar import load_module

LIBRARY = "scripts/gitradar-library.py"
INDEX = "scripts/gitradar-index.py"


def wiki(**extra):
    files = {
        # Names that differ only in capitals, and disagree on status: the tool alone leaves these to a person.
        "repos/Acme-Widget.md": repo_page("Acme/Widget", created="2026-07-01", updated="2026-08-01",
                                          adoption="installed", desc="The older page.",
                                          extra="## Notes\n\nA hand-written note worth keeping.\n"),
        "repos/acme-widget.md": repo_page("acme/widget", created="2026-08-10", updated="2026-09-15",
                                          adoption="monitoring", desc="The newer page."),
        "repos/other-thing.md": repo_page("other/thing"),
        "concepts/note.md": b"Uses [[Acme-Widget]] and [[acme-widget]].\n",
    }
    files.update(extra)
    return files


class KeepCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lib = load_module("library_keep_under_test", LIBRARY)
        cls.index = load_module("index_for_keep_test", INDEX)

    def setUp(self):
        self.wiki = make_wiki_files(self, wiki())
        self.work = scratch_folder(self, "gitradar-keep-work-")
        self.backups = os.path.join(self.work, "backups")

    def flow(self, keep):
        plan = self.lib.plan_merge(self.wiki, now=NOW, keep=keep)
        out = os.path.join(self.work, "plan")
        self.lib.write_plan(out, self.wiki, plan)
        self.lib.approve_plan(out, "Owner", now=NOW)
        return plan, self.lib.apply_plan(out, self.wiki, self.backups, now=NOW)

    def read(self, rel):
        with open(os.path.join(self.wiki, rel), encoding="utf-8") as handle:
            return handle.read()

    def test_without_a_person_the_disagreement_goes_to_review(self):
        plan = self.lib.plan_merge(self.wiki, now=NOW)
        self.assertEqual(plan["groups"], [])
        self.assertEqual([r["reason"] for r in plan["review"]], ["conflict_adoption_status"])

    def test_the_kept_page_survives_under_its_own_name_with_its_own_status(self):
        plan, _ = self.flow("Acme-Widget.md")
        self.assertTrue(os.path.exists(os.path.join(self.wiki, "repos/Acme-Widget.md")))
        self.assertFalse(os.path.exists(os.path.join(self.wiki, "repos/acme-widget.md")))
        fields, closed = self.index.front_matter(self.read("repos/Acme-Widget.md"))
        self.assertTrue(closed)
        self.assertEqual(fields["adoption_status"], "installed")
        self.assertIn("merged_from: [acme-widget.md]", self.read("repos/Acme-Widget.md"))
        self.assertTrue(plan["groups"][0]["kept_by_person"])

    def test_choosing_the_other_page_keeps_the_other_status(self):
        self.flow("acme-widget.md")
        fields, _ = self.index.front_matter(self.read("repos/acme-widget.md"))
        self.assertEqual(fields["adoption_status"], "monitoring")

    def test_what_a_person_wrote_on_the_dropped_page_is_kept_and_links_follow(self):
        self.flow("acme-widget.md")
        self.assertIn("A hand-written note worth keeping.", self.read("repos/acme-widget.md"))
        self.assertNotIn("[[Acme-Widget]]", self.read("concepts/note.md"))

    def test_only_the_chosen_group_is_planned(self):
        plan = self.lib.plan_merge(self.wiki, now=NOW, keep="Acme-Widget.md")
        self.assertEqual([g["key"] for g in plan["groups"]], ["acme/widget"])

    def test_a_page_that_is_not_there_is_refused(self):
        with self.assertRaises(self.lib.LibraryToolError):
            self.lib.plan_merge(self.wiki, now=NOW, keep="nope.md")

    def test_keep_on_the_command_line_goes_with_merge_only(self):
        out = os.path.join(self.work, "cli")
        with contextlib.redirect_stderr(io.StringIO()) as err:
            code = self.lib.main(["plan", "--wiki", self.wiki, "--out", out, "--transforms", "headers",
                                  "--keep", "Acme-Widget.md"], now=NOW)
        self.assertEqual(code, 3)
        self.assertIn("--keep goes with the merge plan only", err.getvalue())
        with contextlib.redirect_stdout(io.StringIO()) as said:
            code = self.lib.main(["plan", "--wiki", self.wiki, "--out", out, "--transforms", "merge",
                                  "--keep", "Acme-Widget.md"], now=NOW)
        self.assertEqual(code, 0)
        self.assertIn("1 groups merge", said.getvalue())


if __name__ == "__main__":
    unittest.main()
