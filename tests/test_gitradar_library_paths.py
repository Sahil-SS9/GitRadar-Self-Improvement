"""Stage 2: plans that edit files outside repos/, delete pages, and count merge groups.

Scratch libraries and invented text only. The change set is built by hand and
planned under a test-only transform name, so the generic machinery is tested
apart from the merge that will use it.
"""

import json
import os
import unittest
from unittest import mock

from library_support import NOW, clean_page, git, make_wiki, scratch_folder, snapshot
from test_gitradar import load_module

LIBRARY = "scripts/gitradar-library.py"
TRANSFORM = "testchange"


class MultiFileBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lib = load_module("library_paths_under_test", LIBRARY)

    def setUp(self):
        self.wiki = make_wiki(self, {
            "acme-widget.md": clean_page("acme/widget"),
            "widget.md": clean_page("acme/widget"),
            "index.md": b"# Index\n\nTotal: 3\n[[widget]]\n",
        })
        os.makedirs(os.path.join(self.wiki, "concepts"))
        with open(os.path.join(self.wiki, "concepts", "idea.md"), "wb") as handle:
            handle.write(b"See [[widget]].\n")
        git(self.wiki, "add", "-A")
        git(self.wiki, "commit", "-q", "-m", "concepts")
        self.work = scratch_folder(self, "gitradar-paths-work-")
        self.backups = os.path.join(self.work, "backups")
        patcher = mock.patch.dict(self.lib.PLAN_CHECKS, {TRANSFORM: lambda plan, wiki, originals: None})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.changes = {
            "repos/widget.md": None,
            "repos/index.md": b"# Index\n\nTotal: 2\n[[acme-widget]]\n",
            "concepts/idea.md": b"See [[acme-widget]].\n",
        }

    def plan(self, changes=None, units=None):
        return self.lib.make_plan(self.wiki, [TRANSFORM], self.changes if changes is None else changes,
                                  skipped={"too_new": 0, "over_limit": 0}, units=units)

    def apply_it(self, plan, now=NOW):
        plan_dir = os.path.join(self.work, f"plan-{len(os.listdir(self.work))}")
        self.lib.write_plan(plan_dir, self.wiki, plan)
        self.lib.approve_plan(plan_dir, "Reviewer", now=now)
        return plan_dir, self.lib.apply_plan(plan_dir, self.wiki, self.backups, now=now)

    def read(self, rel):
        with open(os.path.join(self.wiki, rel), "rb") as handle:
            return handle.read()


class PathPlanCase(MultiFileBase):
    def test_entries_carry_their_path_and_action(self):
        entries = {e["path"]: e for e in self.plan()["entries"]}
        self.assertEqual(sorted(entries), ["concepts/idea.md", "repos/index.md", "repos/widget.md"])
        self.assertEqual(entries["repos/widget.md"]["action"], "delete")
        self.assertIsNone(entries["repos/widget.md"]["after_sha256"])
        self.assertEqual(entries["concepts/idea.md"]["action"], "edit")
        self.assertEqual(entries["concepts/idea.md"]["name"], "idea.md")

    def test_the_plan_folder_mirrors_the_library_paths_and_keeps_no_copy_of_a_delete(self):
        out = os.path.join(self.work, "plan")
        self.lib.write_plan(out, self.wiki, self.plan())
        self.assertTrue(os.path.exists(os.path.join(out, "after", "concepts", "idea.md")))
        self.assertTrue(os.path.exists(os.path.join(out, "after", "repos", "index.md")))
        self.assertFalse(os.path.exists(os.path.join(out, "after", "repos", "widget.md")))
        self.lib.load_plan(out)

    def test_the_diff_shows_the_deleted_page(self):
        out = os.path.join(self.work, "plan")
        self.lib.write_plan(out, self.wiki, self.plan())
        with open(os.path.join(out, "diff.patch"), encoding="utf-8") as handle:
            self.assertIn("a/repos/widget.md", handle.read())

    def test_a_path_that_leaves_the_library_is_refused_when_the_plan_is_made(self):
        for bad in ("../outside.md", "/etc/passwd.md", ".git/config.md", "repos/../../x.md", "repos/notes.txt"):
            with self.assertRaises(self.lib.LibraryToolError, msg=bad):
                self.plan({bad: b"x"})

    def test_a_file_that_exists_outside_the_library_cannot_be_planned_for_deletion(self):
        outside = os.path.join(os.path.dirname(self.wiki), "outside-" + os.path.basename(self.wiki) + ".md")
        with open(outside, "wb") as handle:
            handle.write(b"not ours\n")
        self.addCleanup(lambda: os.path.exists(outside) and os.remove(outside))
        rel = "../" + os.path.basename(outside)
        with self.assertRaises(self.lib.LibraryToolError) as caught:
            self.plan({rel: None})
        self.assertEqual(caught.exception.reason, "bad_path")
        self.assertTrue(os.path.exists(outside))

    def test_a_plan_edited_to_name_a_path_outside_the_library_is_refused_on_load(self):
        out = os.path.join(self.work, "plan")
        self.lib.write_plan(out, self.wiki, self.plan())
        path = os.path.join(out, "plan.json")
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        data["entries"][0]["path"] = "../escape.md"
        data["plan_id"] = self.lib._plan_id(data["base"], data["transforms"], data["entries"], data["units"])
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(data, handle)
        with self.assertRaises(self.lib.LibraryToolError):
            self.lib.load_plan(out)

    def test_a_change_to_a_page_that_does_not_exist_is_refused(self):
        with self.assertRaises(self.lib.LibraryToolError):
            self.plan({"repos/missing.md": b"x"})

    def test_an_unchanged_file_is_left_out_of_the_plan(self):
        same = self.read("concepts/idea.md")
        entries = self.plan({"concepts/idea.md": same, "repos/widget.md": None})["entries"]
        self.assertEqual([e["path"] for e in entries], ["repos/widget.md"])

    def test_units_default_to_the_number_of_entries_and_can_be_set(self):
        self.assertEqual(self.plan()["units"], 3)
        self.assertEqual(self.plan(units=1)["units"], 1)

    def test_the_units_are_part_of_the_plan_id_so_the_ramp_cannot_be_edited(self):
        out = os.path.join(self.work, "plan")
        self.lib.write_plan(out, self.wiki, self.plan(units=3))
        path = os.path.join(out, "plan.json")
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        data["units"] = 1
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(data, handle)
        with self.assertRaises(self.lib.LibraryToolError):
            self.lib.load_plan(out)


class PathApplyCase(MultiFileBase):
    def test_apply_edits_other_folders_deletes_the_page_and_makes_one_commit(self):
        head = git(self.wiki, "rev-parse", "HEAD")
        plan_dir, result = self.apply_it(self.plan())
        self.assertEqual(result["pages"], 3)
        self.assertFalse(os.path.exists(os.path.join(self.wiki, "repos", "widget.md")))
        self.assertEqual(self.read("concepts/idea.md"), b"See [[acme-widget]].\n")
        self.assertEqual(git(self.wiki, "rev-list", "--count", f"{head}..HEAD"), "1")
        self.assertEqual(git(self.wiki, "status", "--porcelain"), "")

    def test_undo_brings_the_deleted_page_and_the_old_edits_back_byte_for_byte(self):
        before = snapshot(self.wiki)
        plan = self.plan()
        self.apply_it(plan)
        self.lib.undo_plan(plan["plan_id"], self.wiki, self.backups, now=NOW, dry_run=False)
        self.assertEqual(snapshot(self.wiki), before)
        self.assertEqual(git(self.wiki, "status", "--porcelain"), "")

    def test_undo_of_a_delete_whose_page_was_recreated_leaves_it_alone(self):
        plan = self.plan()
        self.apply_it(plan)
        with open(os.path.join(self.wiki, "repos", "widget.md"), "wb") as handle:
            handle.write(b"someone filed this again\n")
        git(self.wiki, "add", "-A")
        git(self.wiki, "commit", "-q", "-m", "refiled")
        report = self.lib.undo_plan(plan["plan_id"], self.wiki, self.backups, now=NOW, dry_run=True)
        self.assertEqual(report["diverged"], ["repos/widget.md"])

    def test_a_file_changed_since_planning_stops_the_apply_whatever_its_folder(self):
        plan = self.plan()
        with open(os.path.join(self.wiki, "concepts", "idea.md"), "ab") as handle:
            handle.write(b"edited later\n")
        git(self.wiki, "commit", "-q", "-a", "-m", "edited later")
        before = snapshot(self.wiki)
        with self.assertRaises(self.lib.LibraryToolError) as caught:
            self.apply_it(plan)
        self.assertEqual(caught.exception.reason, "page_changed")
        self.assertEqual(snapshot(self.wiki), before)

    def test_a_planned_file_with_uncommitted_edits_stops_the_apply_before_any_write(self):
        plan = self.plan()
        with open(os.path.join(self.wiki, "repos", "index.md"), "ab") as handle:
            handle.write(b"[[widget]] added by another writer\n")
        # the plan was made from the edited file, so it still matches by hash
        plan = self.plan()
        before = snapshot(self.wiki)
        with self.assertRaises(self.lib.LibraryToolError) as caught:
            self.apply_it(plan)
        self.assertEqual(caught.exception.reason, "page_dirty")
        self.assertIn("repos/index.md", str(caught.exception))
        self.assertEqual(snapshot(self.wiki), before)

    def test_uncommitted_files_the_plan_does_not_touch_do_not_stop_it(self):
        with open(os.path.join(self.wiki, "elsewhere.md"), "wb") as handle:
            handle.write(b"another writer's new file\n")
        _, result = self.apply_it(self.plan())
        self.assertEqual(result["pages"], 3)
        self.assertEqual(git(self.wiki, "status", "--porcelain"), "?? elsewhere.md")

    def test_a_failed_check_restores_the_deleted_page_too(self):
        before = snapshot(self.wiki)
        def fail(plan, wiki, originals):
            raise self.lib.LibraryToolError("planted", "validation_failed")
        with mock.patch.dict(self.lib.PLAN_CHECKS, {TRANSFORM: fail}):
            with self.assertRaises(self.lib.LibraryToolError):
                self.apply_it(self.plan())
        self.assertEqual(snapshot(self.wiki), before)
        self.assertEqual(git(self.wiki, "status", "--porcelain"), "")

    def test_a_deleted_page_that_is_still_there_after_writing_fails_the_check(self):
        before = snapshot(self.wiki)
        with mock.patch.object(self.lib.os, "remove", lambda path: None):
            with self.assertRaises(self.lib.LibraryToolError) as caught:
                self.apply_it(self.plan())
        self.assertEqual(caught.exception.reason, "validation_failed")
        self.assertEqual(snapshot(self.wiki), before)

    def test_the_page_count_after_a_delete_is_checked_against_the_plan(self):
        plan = self.plan()
        plan_dir, result = self.apply_it(plan)
        self.assertEqual(len(self.lib.library_pages(self.wiki)), 2)

    def test_the_ramp_counts_units_not_files(self):
        many = {f"repos/p{n}.md": None for n in range(25)}
        wiki = make_wiki(self, {f"p{n}.md": clean_page(f"o/p{n}") for n in range(25)})
        self.wiki = wiki
        plan = self.plan(many, units=5)
        self.assertEqual(len(plan["entries"]), 25)
        self.apply_it(plan)

    def test_units_over_the_ramp_are_refused_even_with_few_files(self):
        wiki = make_wiki(self, {f"p{n}.md": clean_page(f"o/p{n}") for n in range(3)})
        self.wiki = wiki
        plan = self.plan({"repos/p0.md": None}, units=21)
        plan_dir = os.path.join(self.work, "plan-big")
        self.lib.write_plan(plan_dir, self.wiki, plan)
        self.lib.approve_plan(plan_dir, "Reviewer", now=NOW)
        with self.assertRaises(self.lib.LibraryToolError) as caught:
            self.lib.apply_plan(plan_dir, self.wiki, self.backups, now=NOW)
        self.assertEqual(caught.exception.reason, "over_ramp")


if __name__ == "__main__":
    unittest.main()
