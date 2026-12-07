"""Stage 2: approving and applying a library plan. Scratch git libraries only."""

import fcntl
import json
import os
import unittest

from library_support import (
    NOW, clean_page, git, glued_page, make_wiki, scratch_folder, snapshot,
)
from test_gitradar import load_module

LIBRARY = "scripts/gitradar-library.py"


class ApplyBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lib = load_module("library_apply_under_test", LIBRARY)

    def setUp(self):
        self.wiki = make_wiki(self, {
            "acme-widget.md": glued_page("acme/widget"),
            "acme-gadget.md": clean_page("acme/gadget"),
            "beta-tool.md": glued_page("beta/tool"),
        })
        self.work = scratch_folder(self, "gitradar-apply-work-")
        self.plan_dir = os.path.join(self.work, "plan")
        self.backups = os.path.join(self.work, "backups")
        plan = self.lib.plan_changes(self.wiki, ["headers"], now=NOW)
        self.plan_id = plan["plan_id"]
        self.lib.write_plan(self.plan_dir, self.wiki, plan)

    def approve(self, approver="Reviewer"):
        return self.lib.approve_plan(self.plan_dir, approver, now=NOW, note="test")

    def apply(self, now=NOW):
        return self.lib.apply_plan(self.plan_dir, self.wiki, self.backups, now=now)

    def refused(self, reason, now=NOW):
        with self.assertRaises(self.lib.LibraryToolError) as caught:
            self.apply(now=now)
        self.assertEqual(caught.exception.reason, reason)

    def page(self, name):
        with open(os.path.join(self.wiki, "repos", name), "rb") as handle:
            return handle.read()


class ApprovalCase(ApplyBase):
    def test_approving_records_the_plan_id_and_who_approved(self):
        self.approve("Sahil")
        with open(os.path.join(self.plan_dir, "approval.json"), encoding="utf-8") as handle:
            approval = json.load(handle)
        self.assertEqual(approval["plan_id"], self.plan_id)
        self.assertEqual(approval["approver"], "Sahil")

    def test_an_approval_with_no_name_is_refused(self):
        with self.assertRaises(self.lib.LibraryToolError):
            self.lib.approve_plan(self.plan_dir, "  ", now=NOW)
        self.assertFalse(os.path.exists(os.path.join(self.plan_dir, "approval.json")))

    def test_apply_without_an_approval_changes_nothing(self):
        before = snapshot(self.wiki)
        self.refused("not_approved")
        self.assertEqual(snapshot(self.wiki), before)

    def test_an_approval_for_another_plan_does_not_count(self):
        self.approve()
        path = os.path.join(self.plan_dir, "approval.json")
        with open(path, encoding="utf-8") as handle:
            approval = json.load(handle)
        approval["plan_id"] = "0" * 64
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(approval, handle)
        self.refused("not_approved")


class ApplyCase(ApplyBase):
    def test_apply_repairs_the_pages_and_makes_one_commit(self):
        self.approve()
        head = git(self.wiki, "rev-parse", "HEAD")
        result = self.apply()
        self.assertEqual(result["pages"], 2)
        self.assertNotEqual(git(self.wiki, "rev-parse", "HEAD"), head)
        self.assertEqual(git(self.wiki, "rev-list", "--count", f"{head}..HEAD"), "1")
        self.assertIn("library cleanup", git(self.wiki, "log", "-1", "--format=%s"))
        self.assertIn(b"what_we_did: \"\"\n---\n", self.page("acme-widget.md"))
        self.assertEqual(git(self.wiki, "status", "--porcelain"), "")

    def test_the_old_pages_are_backed_up_outside_the_library(self):
        self.approve()
        original = self.page("acme-widget.md")
        self.apply()
        backup = os.path.join(self.backups, self.plan_id, "backup", "repos", "acme-widget.md")
        with open(backup, "rb") as handle:
            self.assertEqual(handle.read(), original)
        self.assertTrue(os.path.exists(os.path.join(self.backups, self.plan_id, "apply.json")))

    def test_pages_not_in_the_plan_are_untouched(self):
        self.approve()
        untouched = self.page("acme-gadget.md")
        self.apply()
        self.assertEqual(self.page("acme-gadget.md"), untouched)

    def test_another_writers_loose_files_are_left_alone_and_uncommitted(self):
        self.approve()
        with open(os.path.join(self.wiki, "repos", "brand-new.md"), "wb") as handle:
            handle.write(b"filed this morning\n")
        with open(os.path.join(self.wiki, "repos", "acme-gadget.md"), "ab") as handle:
            handle.write(b"edited by another job\n")
        self.apply()
        status = git(self.wiki, "status", "--porcelain").splitlines()
        self.assertEqual(sorted(line.split()[-1] for line in status),
                         ["repos/acme-gadget.md", "repos/brand-new.md"])
        self.assertEqual(self.page("brand-new.md"), b"filed this morning\n")

    def test_the_same_plan_cannot_be_applied_twice(self):
        self.approve()
        self.apply()
        self.refused("already_applied")

    def test_a_second_plan_after_apply_is_empty(self):
        self.approve()
        self.apply()
        again = self.lib.plan_changes(self.wiki, ["headers"], now=NOW)
        self.assertEqual(again["entries"], [])

    def test_a_page_changed_since_planning_stops_the_whole_apply(self):
        self.approve()
        with open(os.path.join(self.wiki, "repos", "beta-tool.md"), "ab") as handle:
            handle.write(b"edited after the plan\n")
        git(self.wiki, "commit", "-q", "-am", "someone else")
        before = snapshot(self.wiki)
        head = git(self.wiki, "rev-parse", "HEAD")
        self.refused("page_changed")
        self.assertEqual(snapshot(self.wiki), before)
        self.assertEqual(git(self.wiki, "rev-parse", "HEAD"), head)

    def test_a_missing_page_stops_the_apply(self):
        self.approve()
        os.remove(os.path.join(self.wiki, "repos", "beta-tool.md"))
        git(self.wiki, "commit", "-q", "-am", "removed")
        self.refused("page_changed")

    def test_a_busy_library_lock_stops_the_apply_without_waiting(self):
        self.approve()
        lock = open(os.path.join(self.wiki, ".git", "wiki-daily-sync.lock"), "a+")
        self.addCleanup(lock.close)
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        before = snapshot(self.wiki)
        self.refused("busy")
        self.assertEqual(snapshot(self.wiki), before)

    def test_the_lock_is_free_again_after_an_apply(self):
        self.approve()
        self.apply()
        lock = open(os.path.join(self.wiki, ".git", "wiki-daily-sync.lock"), "a+")
        self.addCleanup(lock.close)
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

    def test_a_failed_check_after_writing_puts_every_page_back(self):
        self.approve()
        before = snapshot(self.wiki)
        head = git(self.wiki, "rev-parse", "HEAD")
        original = self.lib.INVARIANTS["headers"]
        self.lib.INVARIANTS["headers"] = lambda before_text, after_text: False
        self.addCleanup(self.lib.INVARIANTS.__setitem__, "headers", original)
        self.refused("validation_failed")
        self.assertEqual(snapshot(self.wiki), before)
        self.assertEqual(git(self.wiki, "rev-parse", "HEAD"), head)
        self.assertEqual(git(self.wiki, "status", "--porcelain"), "")


class WindowCase(ApplyBase):
    def at(self, hour, minute):
        return NOW.replace(hour=hour, minute=minute)

    def test_writing_is_allowed_only_in_the_quiet_windows(self):
        allowed = [(6, 45), (9, 29), (10, 0), (13, 29)]
        refused = [(0, 0), (4, 30), (5, 50), (6, 44), (9, 30), (9, 45), (9, 59), (13, 30), (17, 45), (23, 0)]
        for hour, minute in allowed:
            self.assertTrue(self.lib.in_write_window(self.at(hour, minute)), (hour, minute))
        for hour, minute in refused:
            self.assertFalse(self.lib.in_write_window(self.at(hour, minute)), (hour, minute))

    def test_apply_outside_a_window_changes_nothing(self):
        self.approve()
        before = snapshot(self.wiki)
        self.refused("outside_window", now=self.at(5, 0))
        self.assertEqual(snapshot(self.wiki), before)
        self.assertFalse(os.path.exists(self.backups))


if __name__ == "__main__":
    unittest.main()
