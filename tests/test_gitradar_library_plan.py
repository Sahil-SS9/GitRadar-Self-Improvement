"""Stage 2: the library tool's plan step. Invented pages, scratch folders only."""

import json
import os
import subprocess
import unittest
from datetime import timedelta

from library_support import (
    NOW, clean_page, git, glued_page, make_wiki, scratch_folder, snapshot,
)
from test_gitradar import load_module

LIBRARY = "scripts/gitradar-library.py"


class PlanCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lib = load_module("library_plan_under_test", LIBRARY)

    def wiki(self, **extra):
        pages = {
            "acme-widget.md": glued_page("acme/widget"),
            "acme-gadget.md": clean_page("acme/gadget"),
            "beta-tool.md": glued_page("beta/tool"),
        }
        pages.update(extra)
        return make_wiki(self, pages)

    def plan(self, wiki, **kwargs):
        kwargs.setdefault("transforms", ["headers"])
        return self.lib.plan_changes(wiki, now=NOW, **kwargs)

    def test_only_pages_that_would_change_are_in_the_plan(self):
        plan = self.plan(self.wiki())
        self.assertEqual([e["name"] for e in plan["entries"]], ["acme-widget.md", "beta-tool.md"])

    def test_each_entry_carries_the_before_and_after_hashes(self):
        wiki = self.wiki()
        entry = self.plan(wiki)["entries"][0]
        self.assertEqual(len(entry["before_sha256"]), 64)
        self.assertEqual(len(entry["after_sha256"]), 64)
        self.assertNotEqual(entry["before_sha256"], entry["after_sha256"])

    def test_a_page_created_in_the_last_two_days_is_left_alone_and_counted(self):
        young = (NOW - timedelta(days=1)).strftime("%Y-%m-%d")
        plan = self.plan(self.wiki(**{"new-page.md": glued_page("new/page", created=young)}))
        self.assertNotIn("new-page.md", [e["name"] for e in plan["entries"]])
        self.assertEqual(plan["skipped"]["too_new"], 1)

    def test_a_limit_keeps_the_first_pages_by_name_and_counts_the_rest(self):
        plan = self.plan(self.wiki(), limit=1)
        self.assertEqual([e["name"] for e in plan["entries"]], ["acme-widget.md"])
        self.assertEqual(plan["skipped"]["over_limit"], 1)

    def test_the_same_library_gives_the_same_plan_id(self):
        wiki = self.wiki()
        self.assertEqual(self.plan(wiki)["plan_id"], self.plan(wiki)["plan_id"])

    def test_a_different_change_gives_a_different_plan_id(self):
        first = self.plan(self.wiki())["plan_id"]
        second = self.plan(self.wiki(**{"gamma-x.md": glued_page("gamma/x")}))["plan_id"]
        self.assertNotEqual(first, second)

    def test_a_clean_library_gives_an_empty_plan(self):
        wiki = make_wiki(self, {"acme-gadget.md": clean_page("acme/gadget")})
        self.assertEqual(self.plan(wiki)["entries"], [])

    def test_an_unknown_transform_is_refused(self):
        with self.assertRaises(self.lib.LibraryToolError):
            self.plan(self.wiki(), transforms=["nonsense"])

    def test_planning_writes_nothing_into_the_library(self):
        wiki = self.wiki()
        before = snapshot(wiki)
        head = git(wiki, "rev-parse", "HEAD")
        self.plan(wiki)
        out = scratch_folder(self, "gitradar-plan-out-")
        self.lib.write_plan(os.path.join(out, "plan"), wiki, self.plan(wiki))
        self.assertEqual(snapshot(wiki), before)
        self.assertEqual(git(wiki, "rev-parse", "HEAD"), head)
        self.assertEqual(git(wiki, "status", "--porcelain"), "")

    def test_a_plan_folder_inside_the_library_is_refused(self):
        wiki = self.wiki()
        with self.assertRaises(self.lib.LibraryToolError):
            self.lib.write_plan(os.path.join(wiki, "plan"), wiki, self.plan(wiki))
        self.assertFalse(os.path.exists(os.path.join(wiki, "plan")))

    def test_the_plan_folder_holds_the_plan_the_diff_the_summary_and_the_new_pages(self):
        wiki = self.wiki()
        out = os.path.join(scratch_folder(self, "gitradar-plan-out-"), "plan")
        self.lib.write_plan(out, wiki, self.plan(wiki))
        self.assertEqual(
            sorted(os.listdir(out)), ["after", "diff.patch", "plan.json", "summary.txt"])
        self.assertEqual(sorted(os.listdir(os.path.join(out, "after", "repos"))),
                         ["acme-widget.md", "beta-tool.md"])
        with open(os.path.join(out, "summary.txt"), encoding="utf-8") as handle:
            summary = handle.read()
        self.assertIn("2 pages", summary)

    def test_the_diff_applies_to_the_library_with_git(self):
        wiki = self.wiki()
        out = os.path.join(scratch_folder(self, "gitradar-plan-out-"), "plan")
        self.lib.write_plan(out, wiki, self.plan(wiki))
        done = subprocess.run(
            ["git", "-C", wiki, "apply", "--check", os.path.join(out, "diff.patch")],
            capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_a_plan_loads_back_and_a_changed_new_page_is_caught(self):
        wiki = self.wiki()
        out = os.path.join(scratch_folder(self, "gitradar-plan-out-"), "plan")
        self.lib.write_plan(out, wiki, self.plan(wiki))
        loaded = self.lib.load_plan(out)
        self.assertEqual(loaded["plan_id"], self.plan(wiki)["plan_id"])
        with open(os.path.join(out, "after", "repos", "beta-tool.md"), "ab") as handle:
            handle.write(b"tampered\n")
        with self.assertRaises(self.lib.LibraryToolError):
            self.lib.load_plan(out)

    def test_a_plan_whose_id_was_edited_is_caught(self):
        wiki = self.wiki()
        out = os.path.join(scratch_folder(self, "gitradar-plan-out-"), "plan")
        self.lib.write_plan(out, wiki, self.plan(wiki))
        path = os.path.join(out, "plan.json")
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        data["entries"][0]["name"] = "other.md"
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(data, handle)
        with self.assertRaises(self.lib.LibraryToolError):
            self.lib.load_plan(out)

    def test_bytes_that_are_not_text_survive_the_plan_untouched(self):
        raw = glued_page("odd/page", body="caf\u00e9 \u2014 ok\n").replace(b"ok\n", b"ok \xff\xfe\n")
        wiki = self.wiki(**{"odd-page.md": raw})
        out = os.path.join(scratch_folder(self, "gitradar-plan-out-"), "plan")
        self.lib.write_plan(out, wiki, self.plan(wiki))
        with open(os.path.join(out, "after", "repos", "odd-page.md"), "rb") as handle:
            after = handle.read()
        self.assertTrue(after.endswith(b"ok \xff\xfe\n"))

    def test_the_plan_records_the_library_commit_it_was_made_from(self):
        wiki = self.wiki()
        self.assertEqual(self.plan(wiki)["base"], git(wiki, "rev-parse", "HEAD"))

    def test_the_plan_is_about_top_level_pages_only(self):
        wiki = self.wiki()
        os.makedirs(os.path.join(wiki, "repos", "sub"))
        with open(os.path.join(wiki, "repos", "sub", "deep.md"), "wb") as handle:
            handle.write(glued_page("deep/page"))
        self.assertNotIn("sub/deep.md", [e["name"] for e in self.plan(wiki)["entries"]])


if __name__ == "__main__":
    unittest.main()
