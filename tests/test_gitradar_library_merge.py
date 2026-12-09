"""Stage 2 item 1: merging duplicate library pages. Invented pages, scratch libraries only."""

import contextlib
import io
import json
import os
import re
import unittest

from library_support import (
    NOW, git, make_wiki_files, repo_page, scratch_folder, snapshot,
)
from test_gitradar import load_module

LIBRARY = "scripts/gitradar-library.py"
INDEX = "scripts/gitradar-index.py"

REPOS_INDEX = (
    "# Repository Intelligence Index\n\nUpdated: 07/12/2026 05:36:00\n\n"
    "Total repository briefs: 1,234\n\n"
    "||| acme/widget | [[acme-widget]] | ADOPT | evaluated | Go | 10 | x\n"
    "||| acme/widget | [[widget]] | ADOPT | evaluated | Go | 5 | x\n"
    "||| other/thing | [[other-thing]] | ADOPT | evaluated | Go | 7 | x\n"
    "||| acme/gizmo | [[gizmo]] | ADOPT | evaluated | Go | 9 | x\n"
)
META_INDEX = (
    "# Repo Index\n\n> Total repository briefs: 1,234\n> Updated: 07/12/2026 05:36:00\n\n"
    "## Agents\n"
    "|||| acme/widget | [[widget]] | ADOPT | evaluated | Go | 10 | x\n"
    "|||| other/thing | [[other-thing]] | ADOPT | evaluated | Go | 7 | x\n"
)


def wiki_files(**extra):
    files = {
        "repos/acme-widget.md": repo_page("acme/widget", created="2026-08-10", updated="2026-08-10", stars=10),
        "repos/widget.md": repo_page("acme/widget", created="2026-07-01", updated="2026-09-15", stars=50,
                                     classification="EXTRACT"),
        "repos/other-thing.md": repo_page("other/thing"),
        "repos/index.md": REPOS_INDEX.encode(),
        "_meta/repo-index.md": META_INDEX.encode(),
        "concepts/note.md": b"Uses [[widget]] and [[acme-widget|the widget]] and [[repos/widget#top]].\n",
    }
    files.update(extra)
    return files


class MergeBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lib = load_module("library_merge_under_test", LIBRARY)
        cls.index = load_module("index_for_merge_test", INDEX)

    def make(self, **extra):
        self.wiki = make_wiki_files(self, wiki_files(**extra))
        self.work = scratch_folder(self, "gitradar-merge-work-")
        self.backups = os.path.join(self.work, "backups")
        self.serial = 0

    def plan(self, limit=None):
        return self.lib.plan_merge(self.wiki, now=NOW, limit=limit)

    def run_flow(self, limit=None):
        self.serial += 1
        plan = self.plan(limit)
        out = os.path.join(self.work, f"plan{self.serial}")
        self.lib.write_plan(out, self.wiki, plan)
        self.lib.approve_plan(out, "Reviewer", now=NOW)
        return plan, self.lib.apply_plan(out, self.wiki, self.backups, now=NOW)

    def read(self, rel):
        with open(os.path.join(self.wiki, rel), "r", encoding="utf-8") as handle:
            return handle.read()

    def exists(self, rel):
        return os.path.exists(os.path.join(self.wiki, rel))

    def review_reasons(self, plan):
        return sorted((r["key"], r["reason"]) for r in plan["review"])


class SurvivorCase(MergeBase):
    def test_one_page_is_left_per_repo_at_the_canonical_name(self):
        self.make()
        self.run_flow()
        self.assertTrue(self.exists("repos/acme-widget.md"))
        self.assertFalse(self.exists("repos/widget.md"))
        self.assertTrue(self.exists("repos/other-thing.md"))

    def test_the_facts_come_from_the_page_updated_last_even_if_it_is_not_canonical(self):
        self.make()
        self.run_flow()
        fields, closed = self.index.front_matter(self.read("repos/acme-widget.md"))
        self.assertEqual(fields["stars"], "50")
        self.assertEqual(fields["classification"], "EXTRACT")
        self.assertTrue(closed)

    def test_created_is_the_earliest_of_the_pages(self):
        self.make()
        self.run_flow()
        fields, _ = self.index.front_matter(self.read("repos/acme-widget.md"))
        self.assertEqual(fields["created"], "2026-07-01")

    def test_merged_from_names_the_removed_files(self):
        self.make()
        self.run_flow()
        self.assertIn("merged_from: [widget.md]\n", self.read("repos/acme-widget.md"))

    def test_a_hand_written_what_we_did_on_the_older_page_is_kept(self):
        self.make(**{"repos/widget.md": repo_page("acme/widget", created="2026-07-01", updated="2026-09-15",
                                                  what="tried it in the July sprint")})
        self.run_flow()
        self.assertIn("what_we_did: tried it in the July sprint\n", self.read("repos/acme-widget.md"))

    def test_a_non_default_adoption_status_on_the_older_page_is_kept(self):
        self.make(**{"repos/acme-widget.md": repo_page("acme/widget", created="2026-08-10", updated="2026-08-10",
                                                       adoption="monitoring")})
        self.run_flow()
        self.assertIn("adoption_status: monitoring\n", self.read("repos/acme-widget.md"))

    def test_two_different_hand_written_values_put_the_group_on_the_review_list(self):
        self.make(**{
            "repos/acme-widget.md": repo_page("acme/widget", created="2026-08-10", what="used in project A"),
            "repos/widget.md": repo_page("acme/widget", created="2026-07-01", updated="2026-09-15",
                                         what="used in project B"),
        })
        before = snapshot(self.wiki)
        plan = self.plan()
        self.assertEqual(self.review_reasons(plan), [("acme/widget", "conflict_what_we_did")])
        self.assertEqual(plan["entries"], [])
        self.assertEqual(snapshot(self.wiki), before)

    def test_two_different_adoption_statuses_put_the_group_on_the_review_list(self):
        self.make(**{
            "repos/acme-widget.md": repo_page("acme/widget", created="2026-08-10", adoption="monitoring"),
            "repos/widget.md": repo_page("acme/widget", created="2026-07-01", updated="2026-09-15",
                                         adoption="archived"),
        })
        self.assertEqual(self.review_reasons(self.plan()), [("acme/widget", "conflict_adoption_status")])

    def test_a_glued_header_on_the_chosen_page_comes_out_closed(self):
        self.make(**{"repos/widget.md": repo_page("acme/widget", created="2026-07-01", updated="2026-09-15",
                                                  glued=True)})
        self.run_flow()
        _, closed = self.index.front_matter(self.read("repos/acme-widget.md"))
        self.assertTrue(closed)
        self.assertIn('what_we_did: ""\n', self.read("repos/acme-widget.md"))

    def test_a_group_with_no_canonical_name_goes_to_the_review_list(self):
        self.make(**{"repos/old-name.md": repo_page("zed/thing"), "repos/zed-thing-v2.md": repo_page("zed/thing")})
        plan = self.plan()
        self.assertIn(("zed/thing", "no_canonical"), self.review_reasons(plan))
        self.assertTrue(os.path.exists(os.path.join(self.wiki, "repos", "old-name.md")))

    def test_a_case_variant_of_the_canonical_name_is_the_survivor(self):
        self.make(**{"repos/Zed-Thing.md": repo_page("zed/thing", created="2026-06-01"),
                     "repos/thing.md": repo_page("zed/thing", created="2026-07-01")})
        self.run_flow()
        self.assertTrue(self.exists("repos/Zed-Thing.md"))
        self.assertFalse(self.exists("repos/thing.md"))

    def richer(self, **kw):
        # the canonical page is older and carries a hand-made section; the later page is the source
        self.make(**{"repos/acme-widget.md": repo_page(
            "acme/widget", created="2026-08-10", updated="2026-08-10",
            extra="## Our notes\n- A hand-made note worth keeping\n- [[ai-memory]] related", **kw)})

    def test_a_dropped_page_with_extra_body_text_is_joined_not_sent_to_review(self):
        self.richer()
        plan = self.plan()
        self.assertEqual(plan["review"], [])
        self.assertEqual(plan["groups"][0]["joined"], ["Earlier text of this page"])
        self.run_flow()
        text = self.read("repos/acme-widget.md")
        self.assertIn("## Earlier text of this page\n", text)
        self.assertNotIn("## Merged from acme-widget.md", text)
        for line in ("## Our notes", "- A hand-made note worth keeping", "- [[ai-memory]] related"):
            self.assertEqual(text.count(line), 1, line)

    def test_the_joined_lines_come_after_the_survivors_own_body_in_their_old_order(self):
        self.richer()
        self.run_flow()
        text = self.read("repos/acme-widget.md")
        self.assertLess(text.index("**Why it matters:**"), text.index("## Earlier text of this page"))
        self.assertLess(text.index("- A hand-made note"), text.index("- [[ai-memory]] related"))

    def test_two_dropped_pages_each_get_their_own_heading_and_a_shared_line_is_kept_once(self):
        self.make(**{
            "repos/acme-widget.md": repo_page("acme/widget", created="2026-08-10", updated="2026-08-10",
                                              extra="- shared note\n- only on canonical"),
            "repos/widget-old.md": repo_page("acme/widget", created="2026-07-02", updated="2026-07-02",
                                             extra="- shared note\n- only on old"),
        })
        self.run_flow()
        text = self.read("repos/acme-widget.md")
        self.assertEqual(text.count("- shared note"), 1)
        self.assertIn("## Earlier text of this page\n", text)  # the canonical's own old text
        self.assertIn("## Merged from widget-old.md\n", text)
        self.assertNotIn("## Merged from acme-widget.md", text)
        self.assertEqual(text.count("- only on old"), 1)
        self.assertEqual(text.count("- only on canonical"), 1)

    def test_a_differing_description_under_the_templates_what_it_is_heading_is_not_joined(self):
        self.make(**{"repos/acme-widget.md": repo_page(
            "acme/widget", created="2026-08-10", updated="2026-08-10",
            extra="## What it is\nAn older wording of the description.")})
        self.assertEqual(self.plan()["groups"][0]["joined"], [])
        self.run_flow()
        self.assertNotIn("## Merged from", self.read("repos/acme-widget.md"))

    def headings(self, rel):
        return re.findall(r"^## (Merged from .+|Earlier text of this page)$", self.read(rel), re.M)

    def test_the_heading_names_the_removed_page_when_the_survivor_is_the_older_canonical_page(self):
        # widget.md is updated last (the source) and is removed; the canonical page holds the extras
        self.richer()
        plan = self.plan()
        self.run_flow()
        self.assertEqual(self.headings("repos/acme-widget.md"), ["Earlier text of this page"])
        self.assertEqual(plan["groups"][0]["joined"], ["Earlier text of this page"])

    def test_a_case_variant_group_never_has_a_self_named_heading(self):
        self.make(**{"repos/zed-thing.md": repo_page("zed/thing", created="2026-07-01", updated="2026-08-01"),
                     "repos/Zed-Thing.md": repo_page("zed/thing", created="2026-06-01", updated="2026-06-01",
                                                     extra="- only on the variant")})
        self.run_flow()
        self.assertEqual(self.headings("repos/zed-thing.md"), ["Merged from Zed-Thing.md"])

    def test_a_short_name_group_names_the_short_page(self):
        self.make(**{"repos/zed-thing.md": repo_page("zed/thing", created="2026-07-01", updated="2026-08-01"),
                     "repos/thing.md": repo_page("zed/thing", created="2026-06-01", updated="2026-06-01",
                                                 extra="- only on the short page")})
        self.run_flow()
        self.assertEqual(self.headings("repos/zed-thing.md"), ["Merged from thing.md"])

    def test_no_heading_ever_names_its_own_page(self):
        self.richer()
        self.run_flow()
        for heading in self.headings("repos/acme-widget.md"):
            self.assertTrue(heading == "Earlier text of this page" or heading.startswith("Merged from "))
            self.assertNotIn("acme-widget.md", heading[len("Merged from "):].split(", "))

    def test_the_check_refuses_a_heading_that_names_its_own_page(self):
        self.richer()
        plan = self.plan()
        key = "repos/acme-widget.md"
        bad_text = plan["_after"][key].replace(b"## Earlier text of this page", b"## Merged from acme-widget.md")
        self.assertNotEqual(bad_text, plan["_after"][key])
        changes = {e["path"]: (None if e["action"] == "delete" else plan["_after"][e["path"]]) for e in plan["entries"]}
        changes[key] = bad_text
        bad = self.lib.make_plan(self.wiki, ["merge"], changes, plan["skipped"], units=plan["units"],
                                 groups=plan["groups"])
        out = os.path.join(self.work, "selfnamed")
        self.lib.write_plan(out, self.wiki, bad)
        self.lib.approve_plan(out, "Reviewer", now=NOW)
        before = snapshot(self.wiki)
        with self.assertRaises(self.lib.LibraryToolError) as caught:
            self.lib.apply_plan(out, self.wiki, self.backups, now=NOW)
        self.assertEqual(caught.exception.reason, "validation_failed")
        self.assertEqual(snapshot(self.wiki), before)

    def test_the_check_refuses_any_other_form_of_heading(self):
        self.richer()
        for odd in (b"## Merged from widget.md, widget.md2", b"## Earlier text of this page (copy)",
                    b"## Merged from nowhere.md"):
            plan = self.plan()
            key = "repos/acme-widget.md"
            bad_text = plan["_after"][key].replace(b"## Earlier text of this page", odd)
            changes = {e["path"]: (None if e["action"] == "delete" else plan["_after"][e["path"]])
                       for e in plan["entries"]}
            changes[key] = bad_text
            bad = self.lib.make_plan(self.wiki, ["merge"], changes, plan["skipped"], units=plan["units"],
                                     groups=plan["groups"])
            out = os.path.join(self.work, "odd%d" % len(odd))
            self.lib.write_plan(out, self.wiki, bad)
            self.lib.approve_plan(out, "Reviewer", now=NOW)
            with self.assertRaises(self.lib.LibraryToolError, msg=odd) as caught:
                self.lib.apply_plan(out, self.wiki, self.backups, now=NOW)
            self.assertEqual(caught.exception.reason, "validation_failed")

    def test_a_page_with_nothing_extra_gets_no_heading(self):
        self.make()
        self.run_flow()
        self.assertNotIn("## Merged from", self.read("repos/acme-widget.md"))

    def test_joined_links_to_removed_pages_are_rewritten_too(self):
        self.make(**{"repos/acme-widget.md": repo_page("acme/widget", created="2026-08-10", updated="2026-08-10",
                                                       extra="- see [[widget]] for more")})
        self.run_flow()
        self.assertIn("- see [[acme-widget]] for more", self.read("repos/acme-widget.md"))

    def test_after_joining_a_second_plan_is_empty_and_undo_restores_everything(self):
        self.richer()
        before = snapshot(self.wiki)
        plan, _ = self.run_flow()
        again = self.plan()
        self.assertEqual((again["entries"], again["review"]), ([], []))
        self.lib.undo_plan(plan["plan_id"], self.wiki, self.backups, now=NOW, dry_run=False)
        self.assertEqual(snapshot(self.wiki), before)

    def test_the_check_catches_a_join_that_dropped_a_line(self):
        self.richer()
        plan = self.plan()
        key = "repos/acme-widget.md"
        cut = plan["_after"][key].replace(b"- A hand-made note worth keeping\n", b"")
        changes = {e["path"]: (None if e["action"] == "delete" else plan["_after"][e["path"]]) for e in plan["entries"]}
        changes[key] = cut
        bad = self.lib.make_plan(self.wiki, ["merge"], changes, plan["skipped"], units=plan["units"],
                                 groups=plan["groups"])
        out = os.path.join(self.work, "cut")
        self.lib.write_plan(out, self.wiki, bad)
        self.lib.approve_plan(out, "Reviewer", now=NOW)
        before = snapshot(self.wiki)
        with self.assertRaises(self.lib.LibraryToolError) as caught:
            self.lib.apply_plan(out, self.wiki, self.backups, now=NOW)
        self.assertEqual(caught.exception.reason, "validation_failed")
        self.assertEqual(snapshot(self.wiki), before)

    def test_a_different_description_alone_does_not_block_the_merge(self):
        self.make(**{"repos/acme-widget.md": repo_page("acme/widget", created="2026-08-10", updated="2026-08-10",
                                                       desc="An older wording of the description.")})
        self.assertEqual(self.plan()["review"], [])

    def test_a_group_with_a_page_under_two_days_old_is_left_alone_and_counted(self):
        self.make(**{"repos/acme-widget.md": repo_page("acme/widget", created="2026-12-06")})
        plan = self.plan()
        self.assertEqual(plan["entries"], [])
        self.assertEqual(plan["skipped"]["too_new"], 1)

    def test_pages_of_other_repos_are_left_alone(self):
        self.make()
        before = snapshot(self.wiki)["repos/other-thing.md"]
        self.run_flow()
        self.assertEqual(snapshot(self.wiki)["repos/other-thing.md"], before)

    def test_a_library_with_no_duplicates_gives_an_empty_plan(self):
        self.make(**{"repos/widget.md": repo_page("acme/widget2", created="2026-07-01")})
        plan = self.plan()
        self.assertEqual(plan["entries"], [])
        self.assertEqual(plan["units"], 0)


class LinkCase(MergeBase):
    def test_fenced_examples_are_not_links_or_index_rows(self):
        targets = {"old": "kept"}
        example = "~~~~ text\n- [entry](old.md)\n[[old|sample]]\n~~~\n- [entry](kept.md)\n~~~~\n"
        outside = "- [entry](../repos/old.md#part)\n"
        self.assertEqual(self.lib._rewrite_links(example + outside, targets),
                         (example + outside.replace("old.md", "kept.md"), 1))
        self.assertEqual(self.lib._fix_index_rows(example + outside, targets), example + outside)

    def test_links_to_a_removed_page_point_at_the_survivor_keeping_alias_and_heading(self):
        self.make()
        self.run_flow()
        self.assertEqual(self.read("concepts/note.md"),
                         "Uses [[acme-widget]] and [[acme-widget|the widget]] and [[repos/acme-widget#top]].\n")

    def test_links_to_other_pages_are_left_alone(self):
        self.make(**{"concepts/other.md": b"See [[other-thing]] and [[nowhere]].\n"})
        self.run_flow()
        self.assertEqual(self.read("concepts/other.md"), "See [[other-thing]] and [[nowhere]].\n")

    def test_link_case_does_not_matter(self):
        self.make(**{"concepts/shout.md": b"See [[Widget]].\n"})
        self.run_flow()
        self.assertEqual(self.read("concepts/shout.md"), "See [[acme-widget]].\n")

    def test_a_case_variant_group_merges_and_its_links_take_the_survivors_spelling(self):
        self.make(**{"repos/Zed-Thing.md": repo_page("zed/thing", created="2026-06-01"),
                     "repos/zed-thing.md": repo_page("zed/thing", created="2026-07-01"),
                     "concepts/z.md": b"See [[zed-thing]] and [[Zed-Thing]].\n"})
        plan = self.plan()
        self.assertEqual(plan["review"], [])
        self.run_flow()
        self.assertEqual(self.read("concepts/z.md"), "See [[zed-thing]] and [[zed-thing]].\n")

    def test_a_removed_stem_that_another_page_also_uses_puts_the_group_on_review(self):
        self.make(**{"concepts/widget.md": b"A concept called widget.\n"})
        plan = self.plan()
        self.assertEqual(self.review_reasons(plan), [("acme/widget", "link_collision")])
        self.assertEqual(plan["entries"], [])

    def test_a_page_whose_own_group_falls_outside_the_limit_still_counts_as_staying(self):
        # zed/thing's copy Widget.md answers to [[widget]] too. Its group sorts after acme/widget, so with a
        # limit of 1 Widget.md stays, and acme/widget removing widget.md would repoint zed/thing's links.
        self.make(**{"repos/Widget.md": repo_page("zed/thing", created="2026-06-01"),
                     "repos/zed-thing.md": repo_page("zed/thing", created="2026-07-01"),
                     "concepts/z.md": b"See [[Widget]].\n"})
        plan = self.plan(limit=1)
        self.assertIn(("acme/widget", "link_collision"), self.review_reasons(plan))
        self.assertNotIn("concepts/z.md", {e["path"] for e in plan["entries"]})

    def test_two_groups_whose_removed_pages_share_a_name_are_not_merged_together(self):
        self.make(**{"repos/Widget.md": repo_page("zed/thing", created="2026-06-01"),
                     "repos/zed-thing.md": repo_page("zed/thing", created="2026-07-01")})
        plan = self.plan()
        reasons = self.review_reasons(plan)
        self.assertTrue({("acme/widget", "link_collision"), ("zed/thing", "link_collision")} & set(reasons),
                        reasons)
        removed = {e["path"] for e in plan["entries"] if e["action"] == "delete"}
        self.assertFalse({"repos/widget.md", "repos/Widget.md"} <= removed, removed)

    def test_a_link_with_another_folder_prefix_is_not_taken_for_a_repo_link(self):
        self.make(**{"concepts/ui.md": b"See [[vendor/widget]] for the vendor's own.\n"})
        self.run_flow()
        self.assertEqual(self.read("concepts/ui.md"), "See [[vendor/widget]] for the vendor's own.\n")

    def test_markdown_links_to_a_removed_page_point_at_the_survivor(self):
        self.make(**{"concepts/md.md": (b"See [one](repos/widget.md), [two](../repos/Widget.md#top) "
                                        b"and [three](widget.md).\n")})
        self.run_flow()
        self.assertEqual(self.read("concepts/md.md"),
                         "See [one](repos/acme-widget.md), [two](../repos/acme-widget.md#top) "
                         "and [three](acme-widget.md).\n")

    def test_markdown_links_to_other_pages_folders_and_websites_are_left_alone(self):
        text = (b"See [a](repos/other-thing.md), [b](vendor/widget.md), "
                b"[c](https://example.com/widget.md) and [d](concepts/widget-notes.md).\n")
        self.make(**{"concepts/md.md": text})
        self.run_flow()
        self.assertEqual(self.read("concepts/md.md"), text.decode())

    def test_the_check_refuses_a_markdown_link_left_on_a_removed_page(self):
        self.make(**{"concepts/md.md": b"See [one](repos/widget.md).\n"})
        plan = self.plan()
        changes = {e["path"]: (None if e["action"] == "delete" else plan["_after"][e["path"]])
                   for e in plan["entries"]}
        changes["concepts/md.md"] = b"See [one](repos/widget.md).\n"
        bad = self.lib.make_plan(self.wiki, ["merge"], changes, plan["skipped"], units=plan["units"],
                                 groups=plan["groups"])
        out = os.path.join(self.work, "stale-md")
        self.lib.write_plan(out, self.wiki, bad)
        self.lib.approve_plan(out, "Reviewer", now=NOW)
        before = snapshot(self.wiki)
        with self.assertRaises(self.lib.LibraryToolError) as caught:
            self.lib.apply_plan(out, self.wiki, self.backups, now=NOW)
        self.assertEqual(caught.exception.reason, "validation_failed")
        self.assertEqual(snapshot(self.wiki), before)

    def test_no_link_to_a_missing_page_is_added(self):
        self.make()
        def dangling():
            stems = {os.path.splitext(n)[0].lower() for _, _, files in os.walk(self.wiki)
                     for n in files if n.endswith(".md")}
            found = set()
            for root, dirs, files in os.walk(self.wiki):
                dirs[:] = [d for d in dirs if d != ".git"]
                for n in files:
                    if n.endswith(".md"):
                        text = open(os.path.join(root, n), encoding="utf-8").read()
                        found |= {m.split("|")[0].split("#")[0].split("/")[-1].lower()
                                  for m in re.findall(r"\[\[([^\]]+)\]\]", text)}
            return found - stems
        before = dangling()
        self.run_flow()
        self.assertLessEqual(dangling(), before)


class IndexFileCase(MergeBase):
    def test_a_row_for_a_removed_page_goes_when_the_survivor_already_has_a_row(self):
        self.make()
        self.run_flow()
        text = self.read("repos/index.md")
        self.assertNotIn("[[widget]]", text)
        self.assertEqual(text.count("[[acme-widget]]"), 1)

    def test_a_row_for_a_removed_page_points_at_the_survivor_when_it_has_no_row(self):
        self.make()
        self.run_flow()
        self.assertIn("|||| acme/widget | [[acme-widget]] |", self.read("_meta/repo-index.md"))

    def test_a_list_line_for_a_removed_page_goes_when_the_survivor_already_has_one(self):
        listing = REPOS_INDEX + "\n## Recent\n- [acme/widget](repos/acme-widget.md)\n- [acme/widget](repos/widget.md)\n"
        self.make(**{"repos/index.md": listing.encode()})
        self.run_flow()
        text = self.read("repos/index.md")
        self.assertNotIn("](repos/widget.md)", text)
        self.assertEqual(text.count("- [acme/widget](repos/acme-widget.md)\n"), 1)

    def test_a_list_line_for_a_removed_page_points_at_the_survivor_when_it_has_none(self):
        listing = META_INDEX + "\n## Recent\n- [acme/widget](repos/widget.md)\n"
        self.make(**{"_meta/repo-index.md": listing.encode()})
        self.run_flow()
        self.assertIn("- [acme/widget](repos/acme-widget.md)\n", self.read("_meta/repo-index.md"))

    def test_a_case_variant_row_points_at_the_survivor_when_the_survivor_has_no_row(self):
        listing = META_INDEX + "|||| zed/thing | [[Zed-Thing]] | ADOPT | evaluated | Go | 1 | x\n"
        self.make(**{"repos/Zed-Thing.md": repo_page("zed/thing", created="2026-06-01"),
                     "repos/zed-thing.md": repo_page("zed/thing", created="2026-07-01"),
                     "_meta/repo-index.md": listing.encode()})
        self.run_flow()
        self.assertIn("|||| zed/thing | [[zed-thing]] |", self.read("_meta/repo-index.md"))

    def test_the_totals_in_both_files_are_the_pages_left(self):
        self.make()
        self.run_flow()
        count = len([n for n in os.listdir(os.path.join(self.wiki, "repos")) if n.endswith(".md")])
        self.assertEqual(count, 3)
        self.assertIn("Total repository briefs: 3\n", self.read("repos/index.md"))
        self.assertIn("> Total repository briefs: 3\n", self.read("_meta/repo-index.md"))

    def test_every_other_line_of_the_index_files_is_unchanged(self):
        self.make()
        self.run_flow()
        kept = [l for l in REPOS_INDEX.splitlines(True) if "[[widget]]" not in l and "Total" not in l]
        after = self.read("repos/index.md")
        for line in kept:
            self.assertIn(line, after)

    def test_the_totals_use_a_thousands_comma_like_the_originals(self):
        pages = {f"repos/p{n}.md": repo_page(f"o/p{n}") for n in range(1100)}
        pages["repos/pp0.md"] = repo_page("o/p0")
        self.make(**pages)
        self.run_flow()
        self.assertIn("Total repository briefs: 1,104\n", self.read("repos/index.md"))


class FlowCase(MergeBase):
    def test_apply_makes_one_commit_and_undo_restores_everything_byte_for_byte(self):
        self.make()
        before = snapshot(self.wiki)
        head = git(self.wiki, "rev-parse", "HEAD")
        plan, result = self.run_flow()
        self.assertEqual(git(self.wiki, "rev-list", "--count", f"{head}..HEAD"), "1")
        self.assertEqual(git(self.wiki, "status", "--porcelain"), "")
        self.lib.undo_plan(plan["plan_id"], self.wiki, self.backups, now=NOW, dry_run=False)
        self.assertEqual(snapshot(self.wiki), before)

    def test_a_second_plan_after_the_merge_is_empty(self):
        self.make()
        self.run_flow()
        again = self.plan()
        self.assertEqual(again["entries"], [])
        self.assertEqual(again["review"], [])

    def test_the_index_reader_sees_the_same_repos_before_and_after(self):
        self.make()
        def keys():
            found = {}
            for n in sorted(os.listdir(os.path.join(self.wiki, "repos"))):
                rec = self.index.library_page(n, self.read("repos/" + n))
                if rec:
                    found[rec[0]] = rec[1]["stars"]
            return found
        before = keys()
        self.run_flow()
        after = keys()
        self.assertEqual(sorted(before), sorted(after))
        self.assertEqual(after["acme/widget"], 50)

    def test_units_count_groups_not_files(self):
        self.make()
        plan = self.plan()
        self.assertEqual(plan["units"], 1)
        self.assertGreater(len(plan["entries"]), 3)

    def test_a_limit_keeps_the_first_groups_by_repo_and_counts_the_rest(self):
        files = {}
        for n in range(3):
            files[f"repos/o{n}-r.md"] = repo_page(f"o{n}/r")
            files[f"repos/r{n}.md"] = repo_page(f"o{n}/r")
        self.make(**files)
        plan = self.plan(limit=2)
        self.assertEqual(plan["units"], 2)
        self.assertEqual(plan["skipped"]["over_limit"], 2)

    def test_the_first_batch_is_held_to_twenty_groups(self):
        files = {}
        for n in range(25):
            files[f"repos/o{n:02d}-r.md"] = repo_page(f"o{n:02d}/r")
            files[f"repos/r{n:02d}.md"] = repo_page(f"o{n:02d}/r")
        self.make(**files)
        out = os.path.join(self.work, "big")
        self.lib.write_plan(out, self.wiki, self.plan(limit=21))
        self.lib.approve_plan(out, "Reviewer", now=NOW)
        with self.assertRaises(self.lib.LibraryToolError) as caught:
            self.lib.apply_plan(out, self.wiki, self.backups, now=NOW)
        self.assertEqual(caught.exception.reason, "over_ramp")

    def test_the_check_catches_a_link_left_pointing_at_a_removed_page(self):
        self.make()
        plan = self.plan()
        out = os.path.join(self.work, "p")
        self.lib.write_plan(out, self.wiki, plan)
        # Plan a bad rewrite by hand: same plan, but the note keeps its old link.
        bad = self.lib.make_plan(
            self.wiki, ["merge"],
            {e["path"]: (None if e["action"] == "delete" else plan["_after"][e["path"]])
             for e in plan["entries"] if e["path"] != "concepts/note.md"},
            plan["skipped"], units=plan["units"], groups=plan["groups"])
        out2 = os.path.join(self.work, "p2")
        self.lib.write_plan(out2, self.wiki, bad)
        self.lib.approve_plan(out2, "Reviewer", now=NOW)
        before = snapshot(self.wiki)
        with self.assertRaises(self.lib.LibraryToolError) as caught:
            self.lib.apply_plan(out2, self.wiki, self.backups, now=NOW)
        self.assertEqual(caught.exception.reason, "validation_failed")
        self.assertEqual(snapshot(self.wiki), before)

    def test_the_check_catches_a_total_that_was_not_fixed(self):
        self.make()
        plan = self.plan()
        bad = self.lib.make_plan(
            self.wiki, ["merge"],
            {e["path"]: (None if e["action"] == "delete" else plan["_after"][e["path"]])
             for e in plan["entries"] if e["path"] != "_meta/repo-index.md"},
            plan["skipped"], units=plan["units"], groups=plan["groups"])
        out = os.path.join(self.work, "p3")
        self.lib.write_plan(out, self.wiki, bad)
        self.lib.approve_plan(out, "Reviewer", now=NOW)
        with self.assertRaises(self.lib.LibraryToolError) as caught:
            self.lib.apply_plan(out, self.wiki, self.backups, now=NOW)
        self.assertEqual(caught.exception.reason, "validation_failed")

    def test_the_groups_are_part_of_the_plan_id(self):
        self.make()
        plan = self.plan()
        out = os.path.join(self.work, "p4")
        self.lib.write_plan(out, self.wiki, plan)
        path = os.path.join(out, "plan.json")
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        data["groups"][0]["removed"] = []
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(data, handle)
        with self.assertRaises(self.lib.LibraryToolError):
            self.lib.load_plan(out)


class LookupCase(MergeBase):
    """Review decision 2: the merged page is still found by the approval lookup contract.

    Contract (the approval handler's new page lookup): match the canonical owner-name stem or
    the page's title; never a substring; refuse when two pages match.
    """

    def test_the_merged_page_is_found_by_owner_and_name(self):
        self.make()
        self.run_flow()
        found = self.lib.find_page(os.path.join(self.wiki, "repos"), "acme/widget")
        self.assertEqual(os.path.basename(found), "acme-widget.md")

    def test_a_legacy_short_name_no_longer_finds_the_wrong_repo(self):
        self.make(**{"repos/widget-pro.md": repo_page("zed/widget-pro", created="2026-07-01")})
        self.run_flow()
        self.assertIsNone(self.lib.find_page(os.path.join(self.wiki, "repos"), "acme/wid"))

    def test_two_matching_pages_are_refused_not_guessed(self):
        self.make()
        with self.assertRaises(self.lib.LibraryToolError) as caught:
            self.lib.find_page(os.path.join(self.wiki, "repos"), "acme/widget")
        self.assertEqual(caught.exception.reason, "ambiguous")

    def test_the_lookup_is_case_insensitive_on_the_name(self):
        self.make()
        self.run_flow()
        found = self.lib.find_page(os.path.join(self.wiki, "repos"), "ACME/Widget")
        self.assertEqual(os.path.basename(found), "acme-widget.md")


class MergeCommandCase(MergeBase):
    def run_main(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = self.lib.main(list(args), now=NOW)
        return code, out.getvalue(), err.getvalue()

    def test_plan_with_the_merge_transform_prints_the_groups_and_the_review_list(self):
        self.make()
        code, out, _ = self.run_main("plan", "--wiki", self.wiki, "--out", os.path.join(self.work, "cli"),
                                     "--transforms", "merge")
        self.assertEqual(code, 0)
        self.assertIn("1 groups merge", out)
        self.assertIn("0 groups need review", out)
        self.assertTrue(os.path.exists(os.path.join(self.work, "cli", "review.json")))

    def test_merge_cannot_be_mixed_with_other_transforms(self):
        self.make()
        code, out, err = self.run_main("plan", "--wiki", self.wiki, "--out", os.path.join(self.work, "cli2"),
                                       "--transforms", "merge,headers")
        self.assertEqual(code, 3)
        self.assertIn("merge", err)

    def test_the_command_line_flow_merges_and_a_second_plan_is_empty(self):
        self.make()
        plan_dir = os.path.join(self.work, "cli3")
        self.run_main("plan", "--wiki", self.wiki, "--out", plan_dir, "--transforms", "merge")
        self.run_main("approve", plan_dir, "--by", "Reviewer")
        code, out, _ = self.run_main("apply", plan_dir, "--wiki", self.wiki, "--backups", self.backups)
        self.assertEqual(code, 0)
        code, out, _ = self.run_main("plan", "--wiki", self.wiki, "--out", plan_dir + "b", "--transforms", "merge")
        self.assertIn("0 groups merge", out)


if __name__ == "__main__":
    unittest.main()
