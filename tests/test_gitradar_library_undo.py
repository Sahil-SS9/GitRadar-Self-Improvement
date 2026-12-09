"""Stage 2: undo, the 20 / 200 / all ramp, the size ceiling and the command line."""

import contextlib
import io
import fcntl
import json
import os
import unittest
from unittest import mock

from library_support import (
    NOW, clean_page, git, glued_page, make_wiki, scratch_folder, snapshot,
)
from test_gitradar import load_module

LIBRARY = "scripts/gitradar-library.py"


class ToolBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lib = load_module("library_undo_under_test", LIBRARY)

    def build(self, count=3, extra=None):
        pages = {f"owner{n:03d}-repo.md": glued_page(f"owner{n:03d}/repo") for n in range(count)}
        pages["acme-gadget.md"] = clean_page("acme/gadget")
        pages.update(extra or {})
        self.wiki = make_wiki(self, pages)
        self.work = scratch_folder(self, "gitradar-undo-work-")
        self.backups = os.path.join(self.work, "backups")
        self.serial = 0

    def make_plan(self, limit=None, now=NOW):
        self.serial += 1
        out = os.path.join(self.work, f"plan{self.serial}")
        plan = self.lib.plan_changes(self.wiki, ["headers"], now=now, limit=limit)
        self.lib.write_plan(out, self.wiki, plan)
        return out, plan["plan_id"]

    def apply_new_plan(self, limit=None, now=NOW):
        out, plan_id = self.make_plan(limit=limit, now=now)
        self.lib.approve_plan(out, "Reviewer", now=now)
        self.lib.apply_plan(out, self.wiki, self.backups, now=now)
        return plan_id

    def refused(self, reason, call, *args, **kwargs):
        with self.assertRaises(self.lib.LibraryToolError) as caught:
            call(*args, **kwargs)
        self.assertEqual(caught.exception.reason, reason)

    def undo(self, plan_id, dry_run=False, now=NOW):
        return self.lib.undo_plan(plan_id, self.wiki, self.backups, now=now, dry_run=dry_run)


class UndoCase(ToolBase):
    def test_a_dry_run_lists_what_would_come_back_and_changes_nothing(self):
        self.build()
        plan_id = self.apply_new_plan()
        before = snapshot(self.wiki)
        head = git(self.wiki, "rev-parse", "HEAD")
        report = self.undo(plan_id, dry_run=True)
        self.assertEqual(report["restore"], ["repos/owner000-repo.md", "repos/owner001-repo.md", "repos/owner002-repo.md"])
        self.assertEqual(report["diverged"], [])
        self.assertEqual(snapshot(self.wiki), before)
        self.assertEqual(git(self.wiki, "rev-parse", "HEAD"), head)

    def test_undo_puts_the_old_pages_back_byte_for_byte_in_one_commit(self):
        self.build()
        original = snapshot(self.wiki)
        plan_id = self.apply_new_plan()
        head = git(self.wiki, "rev-parse", "HEAD")
        self.undo(plan_id)
        self.assertEqual(snapshot(self.wiki), original)
        self.assertEqual(git(self.wiki, "rev-list", "--count", f"{head}..HEAD"), "1")
        self.assertIn("library undo", git(self.wiki, "log", "-1", "--format=%s"))
        self.assertEqual(git(self.wiki, "status", "--porcelain"), "")

    def test_a_page_changed_since_is_listed_and_left_alone_the_rest_come_back(self):
        self.build()
        plan_id = self.apply_new_plan()
        with open(os.path.join(self.wiki, "repos", "owner001-repo.md"), "ab") as handle:
            handle.write(b"edited later\n")
        git(self.wiki, "commit", "-q", "-am", "later edit")
        report = self.undo(plan_id)
        self.assertEqual(report["diverged"], ["repos/owner001-repo.md"])
        self.assertEqual(report["restore"], ["repos/owner000-repo.md", "repos/owner002-repo.md"])
        with open(os.path.join(self.wiki, "repos", "owner001-repo.md"), "rb") as handle:
            self.assertTrue(handle.read().endswith(b"edited later\n"))

    def test_undo_twice_is_refused(self):
        self.build()
        plan_id = self.apply_new_plan()
        self.undo(plan_id)
        self.refused("already_undone", self.undo, plan_id)

    def test_undo_of_a_plan_that_was_never_applied_is_refused(self):
        self.build()
        self.refused("not_applied", self.undo, "f" * 64)

    def test_undo_outside_the_quiet_windows_changes_nothing(self):
        self.build()
        plan_id = self.apply_new_plan()
        before = snapshot(self.wiki)
        self.refused("outside_window", self.undo, plan_id, now=NOW.replace(hour=5, minute=0))
        self.assertEqual(snapshot(self.wiki), before)

    def test_undo_with_a_busy_lock_changes_nothing(self):
        self.build()
        plan_id = self.apply_new_plan()
        lock = open(os.path.join(self.wiki, ".git", "wiki-daily-sync.lock"), "a+")
        self.addCleanup(lock.close)
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        self.refused("busy", self.undo, plan_id)

    def test_after_undo_the_same_plan_can_be_made_again(self):
        self.build()
        first = self.apply_new_plan()
        self.undo(first)
        again = self.lib.plan_changes(self.wiki, ["headers"], now=NOW)
        self.assertEqual(len(again["entries"]), 3)


class RampCase(ToolBase):
    def test_the_first_batch_may_not_be_bigger_than_twenty(self):
        self.build(count=25)
        out, _ = self.make_plan(limit=21)
        self.lib.approve_plan(out, "Reviewer", now=NOW)
        self.refused("over_ramp", self.lib.apply_plan, out, self.wiki, self.backups, NOW)

    def test_after_twenty_clean_pages_up_to_two_hundred_are_allowed(self):
        self.build(count=250)
        self.apply_new_plan(limit=20)
        self.apply_new_plan(limit=200)

    def test_after_two_hundred_clean_pages_the_rest_goes_in_one_batch(self):
        self.build(count=250)
        self.apply_new_plan(limit=20)
        self.apply_new_plan(limit=200)
        self.apply_new_plan()
        self.assertEqual(self.lib.plan_changes(self.wiki, ["headers"], now=NOW)["entries"], [])

    def test_a_small_clean_batch_does_not_unlock_the_next_size(self):
        self.build(count=40)
        self.apply_new_plan(limit=10)
        out, _ = self.make_plan(limit=21)
        self.lib.approve_plan(out, "Reviewer", now=NOW)
        self.refused("over_ramp", self.lib.apply_plan, out, self.wiki, self.backups, NOW)

    def test_the_rest_is_refused_while_only_twenty_are_proven(self):
        self.build(count=250)
        self.apply_new_plan(limit=20)
        out, _ = self.make_plan()
        self.lib.approve_plan(out, "Reviewer", now=NOW)
        self.refused("over_ramp", self.lib.apply_plan, out, self.wiki, self.backups, NOW)

    def test_an_undone_batch_no_longer_counts_toward_the_ramp(self):
        self.build(count=250)
        first = self.apply_new_plan(limit=20)
        self.undo(first)
        out, _ = self.make_plan(limit=21)
        self.lib.approve_plan(out, "Reviewer", now=NOW)
        self.refused("over_ramp", self.lib.apply_plan, out, self.wiki, self.backups, NOW)


class CeilingCase(ToolBase):
    def test_a_limit_above_the_hard_ceiling_is_refused(self):
        self.build()
        with self.assertRaises(self.lib.LibraryToolError):
            self.lib.plan_changes(self.wiki, ["headers"], now=NOW, limit=self.lib.HARD_CEILING + 1)

    def test_with_no_limit_the_plan_still_stops_at_the_ceiling(self):
        self.build(count=7)
        with mock.patch.object(self.lib, "HARD_CEILING", 5):
            plan = self.lib.plan_changes(self.wiki, ["headers"], now=NOW)
        self.assertEqual(len(plan["entries"]), 5)
        self.assertEqual(plan["skipped"]["over_limit"], 2)


class CommandLineCase(ToolBase):
    def run_main(self, *args, env=None):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                mock.patch.dict(os.environ, env or {}, clear=False):
            code = self.lib.main(list(args), now=NOW)
        return code, out.getvalue(), err.getvalue()

    def test_plan_approve_apply_then_a_second_plan_is_empty(self):
        self.build()
        plan_dir = os.path.join(self.work, "cli-plan")
        code, out, _ = self.run_main("plan", "--wiki", self.wiki, "--out", plan_dir, "--transforms", "headers")
        self.assertEqual(code, 0)
        self.assertIn("3 pages change", out)
        code, out, _ = self.run_main("approve", plan_dir, "--by", "Reviewer")
        self.assertEqual(code, 0)
        code, out, _ = self.run_main("apply", plan_dir, "--wiki", self.wiki, "--backups", self.backups)
        self.assertEqual(code, 0)
        self.assertIn("applied 3 pages", out)
        code, out, _ = self.run_main("plan", "--wiki", self.wiki, "--out", plan_dir + "2", "--transforms", "headers")
        self.assertEqual(code, 0)
        self.assertIn("0 pages change", out)

    def test_a_refusal_prints_its_reason_and_exits_three(self):
        self.build()
        plan_dir = os.path.join(self.work, "cli-plan")
        self.run_main("plan", "--wiki", self.wiki, "--out", plan_dir, "--transforms", "headers")
        code, out, err = self.run_main("apply", plan_dir, "--wiki", self.wiki, "--backups", self.backups)
        self.assertEqual(code, 3)
        self.assertIn("not_approved", err)

    def test_undo_is_a_dry_run_unless_told_otherwise(self):
        self.build()
        plan_id = self.apply_new_plan()
        before = snapshot(self.wiki)
        code, out, _ = self.run_main("undo", plan_id, "--wiki", self.wiki, "--backups", self.backups)
        self.assertEqual(code, 0)
        self.assertIn("dry run", out)
        self.assertEqual(snapshot(self.wiki), before)
        code, out, _ = self.run_main("undo", plan_id, "--wiki", self.wiki, "--backups", self.backups, "--yes")
        self.assertEqual(code, 0)
        self.assertIn("restored 3 pages", out)

    def test_dry_run_env_prints_one_line_and_does_nothing(self):
        self.build()
        before = snapshot(self.wiki)
        plan_dir = os.path.join(self.work, "cli-plan")
        code, out, _ = self.run_main("plan", "--wiki", self.wiki, "--out", plan_dir,
                                     "--transforms", "headers", env={"DRY_RUN": "1"})
        self.assertEqual(code, 0)
        self.assertEqual(len(out.strip().splitlines()), 1)
        self.assertFalse(os.path.exists(plan_dir))
        self.assertEqual(snapshot(self.wiki), before)

    def test_a_bad_command_line_exits_two_with_the_usage(self):
        code, out, err = self.run_main("frobnicate")
        self.assertEqual(code, 2)
        self.assertIn("usage", err.lower())

    def test_the_help_text_names_every_command(self):
        code, out, _ = self.run_main("--help")
        self.assertEqual(code, 0)
        for word in ("plan", "approve", "apply", "undo"):
            self.assertIn(word, out)


if __name__ == "__main__":
    unittest.main()
