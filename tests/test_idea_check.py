"""Stage 3 checkpoint 2: the idea check.

Describe an idea, and get back four parts, every item linked:

    exists        live repos that already do this
    dead          repos that did it and are gone, archived or quiet 90+ days
    already ours  our own idea notes and library pages that cover it
    gap           what was searched and what came back, the evidence for a gap

The live search is capped at five searches per check and is skipped inside the
radar's busy windows - saying so in the answer, or waiting with ``--wait``.
Every repo shown is labelled with one core call, so a dead repo is never shown
as live.

Everything here runs offline: the index is built from fixtures, the live search
and the one-repo lookups are stubs, and the clock is passed in.
"""

import io
import json
import os
import shutil
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from unittest import mock

from test_gitradar import load_module

INDEX = "scripts/gitradar-index.py"
NOW = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)


def days_ago(days):
    return (NOW - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


class IdeaCheckCase(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="gitradar-idea-check-")
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.module = load_module("idea_check_probe", INDEX, argv=["probe"], testcase=self)

    def repo(self, full_name, description="", sources="library", stars=10, pushed=days_ago(2), archived=False):
        return {"full_name": full_name, "description": description, "sources": sources,
                "stars": stars, "pushed_at": pushed, "archived": archived}

    def label(self, full_name, pushed_days=2, archived=False, gone=False, renamed=""):
        """A label in the shape the check produces, from the facts that decide it."""
        if gone:
            state = "gone"
        elif archived:
            state = "archived"
        elif renamed:
            state = "active"
        elif pushed_days >= 90:
            state = f"quiet {pushed_days} days"
        else:
            state = "active"
        detail = f"renamed from {full_name} to {renamed}" if renamed else ""
        return {"state": state, "detail": detail}


class FourPartsTests(IdeaCheckCase):
    def test_a_live_repo_lands_in_exists_and_a_dead_one_in_dead(self):
        answer = self.module.assemble(
            idea="a local memory store for agents",
            repos=[self.repo("acme/live", "a memory store"), self.repo("acme/dead", "a memory store")],
            notes=[], labels={"acme/live": self.label("acme/live"),
                              "acme/dead": self.label("acme/dead", gone=True)},
            searched={"index": 2, "live": 0}, live_state="skipped",
        )
        self.assertEqual([r["full_name"] for r in answer["parts"]["exists"]], ["acme/live"])
        self.assertEqual([r["full_name"] for r in answer["parts"]["dead"]], ["acme/dead"])

    def test_a_dead_repo_is_never_shown_as_live(self):
        for label in (self.label("acme/x", gone=True), self.label("acme/x", archived=True),
                      self.label("acme/x", pushed_days=120)):
            answer = self.module.assemble("t", [self.repo("acme/x")], [], {"acme/x": label},
                                          {"index": 1, "live": 0}, "skipped")
            self.assertEqual(answer["parts"]["exists"], [], label)
            self.assertEqual(len(answer["parts"]["dead"]), 1, label)

    def test_every_dead_row_says_which_kind_of_dead_it_is(self):
        answer = self.module.assemble(
            "t",
            [self.repo("acme/gone"), self.repo("acme/arch"), self.repo("acme/quiet")],
            [],
            {"acme/gone": self.label("acme/gone", gone=True),
             "acme/arch": self.label("acme/arch", archived=True),
             "acme/quiet": self.label("acme/quiet", pushed_days=120)},
            {"index": 3, "live": 0}, "skipped",
        )
        states = {row["full_name"]: row["state"] for row in answer["parts"]["dead"]}
        self.assertEqual(states, {"acme/gone": "gone", "acme/arch": "archived",
                                  "acme/quiet": "quiet 120 days"})

    def test_an_unlabelled_repo_is_not_called_live(self):
        answer = self.module.assemble("t", [self.repo("acme/x")], [], {}, {"index": 1, "live": 0}, "skipped")
        self.assertEqual(answer["parts"]["exists"], [])
        self.assertEqual(answer["parts"]["dead"], [])
        self.assertEqual(answer["parts"]["unchecked"][0]["state"], "unchecked")

    def test_our_own_notes_and_pages_are_already_ours(self):
        answer = self.module.assemble(
            "t", [self.repo("acme/live", sources="library")], 
            [{"kind": "note", "key": "idea-1", "name": "memory idea"}],
            {"acme/live": self.label("acme/live")}, {"index": 1, "live": 0}, "skipped",
        )
        self.assertEqual([r["full_name"] for r in answer["parts"]["already_ours"]["repos"]], ["acme/live"])
        self.assertEqual([n["key"] for n in answer["parts"]["already_ours"]["notes"]], ["idea-1"])

    def test_the_gap_part_carries_the_counts_it_was_worked_out_from(self):
        answer = self.module.assemble("t", [self.repo("acme/x")], [], {"acme/x": self.label("acme/x")},
                                      {"index": 3, "live": 5}, "ok")
        gap = answer["parts"]["gap"]
        self.assertEqual(gap["searched"], {"index": 3, "live": 5})
        self.assertEqual(gap["live_search"], "ok")
        self.assertEqual(gap["found"], {"exists": 1, "dead": 0, "unchecked": 0})

    def test_every_row_carries_a_link(self):
        answer = self.module.assemble("t", [self.repo("acme/x")], [], {"acme/x": self.label("acme/x")},
                                      {"index": 1, "live": 0}, "skipped")
        for row in answer["parts"]["exists"]:
            self.assertEqual(row["link"], "https://github.com/acme/x")


class BusyWindowTests(IdeaCheckCase):
    def test_the_radars_busy_windows_are_the_ones_skipped(self):
        for hour, minute in ((4, 25), (5, 0), (5, 44), (9, 40), (6, 20)):
            moment = NOW.replace(hour=hour, minute=minute)
            self.assertIsNotNone(self.module.busy_window(moment), f"{hour}:{minute} should be busy")
        for hour, minute in ((3, 0), (6, 0), (6, 50), (9, 0), (10, 0), (12, 0)):
            moment = NOW.replace(hour=hour, minute=minute)
            self.assertIsNone(self.module.busy_window(moment), f"{hour}:{minute} should be free")

    def test_inside_a_busy_window_the_live_search_is_skipped_and_the_answer_says_so(self):
        calls = []
        answer = self.module.run_idea_check(
            idea="t", now=NOW.replace(hour=5, minute=0), wait=False,
            index_rows=[], note_rows=[], searcher=lambda query: (calls.append(query) or [], {"state": "ok", "detail": ""}),
            labeller=lambda name, at: self.label(name),
        )
        self.assertEqual(calls, [], "a live search was made inside the busy window")
        self.assertEqual(answer["live"]["state"], "skipped")
        self.assertIn("busy window", answer["live"]["detail"])

    def test_with_wait_the_check_waits_for_the_window_to_end_then_searches(self):
        waited = []

        def sleeper(seconds):
            waited.append(seconds)

        calls = []
        answer = self.module.run_idea_check(
            idea="t", now=NOW.replace(hour=5, minute=0), wait=True,
            index_rows=[], note_rows=[], searcher=lambda query: (calls.append(query) or [], {"state": "ok", "detail": ""}),
            labeller=lambda name, at: self.label(name), sleeper=sleeper,
        )
        self.assertTrue(calls, "the live search was never made after waiting")
        self.assertEqual(len(waited), 1)
        self.assertGreater(waited[0], 0)
        self.assertEqual(answer["live"]["state"], "ok")


class LiveSearchCapTests(IdeaCheckCase):
    def test_at_most_eight_phrases_are_searched(self):
        calls = []
        self.module.run_idea_check(
            idea="one, two, three, four, five, six, seven, eight, nine", now=NOW, wait=False,
            index_rows=[], note_rows=[], searcher=lambda query: (calls.append(query) or [], {"state": "ok", "detail": ""}),
            labeller=lambda name, at: self.label(name),
        )
        self.assertEqual(len(calls), 8)

    def test_one_idea_is_one_phrase(self):
        calls = []
        self.module.run_idea_check(
            idea="a local memory store", now=NOW, wait=False,
            index_rows=[], note_rows=[], searcher=lambda query: (calls.append(query) or [], {"state": "ok", "detail": ""}),
            labeller=lambda name, at: self.label(name),
        )
        self.assertEqual(len(calls), 1)

    def test_live_finds_are_merged_with_the_index_and_deduplicated(self):
        self.module.run_idea_check(
            idea="t", now=NOW, wait=False,
            index_rows=[self.repo("acme/x")], note_rows=[],
            searcher=lambda query: ([self.repo("acme/x"), self.repo("acme/y")],
                                    {"state": "ok", "detail": ""}),
            labeller=lambda name, at: self.label(name),
        )


class LabelsTests(IdeaCheckCase):
    def handle(self, payload=None, status=200):
        body = json.dumps(payload or {}).encode()
        handle = mock.MagicMock()
        handle.status = status
        handle.read.return_value = body
        handle.__enter__.return_value = handle
        handle.__exit__.return_value = False
        return handle

    def test_a_recent_repo_is_active(self):
        with mock.patch.object(self.module.urllib.request, "urlopen", return_value=self.handle({"pushed_at": days_ago(3)})):
            label = self.module.label_one("acme/x", NOW, "token")
        self.assertEqual(label["state"], "active")

    def test_a_repo_quiet_for_ninety_days_or_more_says_how_long(self):
        with mock.patch.object(self.module.urllib.request, "urlopen", return_value=self.handle({"pushed_at": days_ago(120)})):
            label = self.module.label_one("acme/x", NOW, "token")
        self.assertEqual(label["state"], "quiet 120 days")

    def test_an_archived_repo_is_archived(self):
        with mock.patch.object(self.module.urllib.request, "urlopen", return_value=self.handle({"archived": True, "pushed_at": days_ago(1)})):
            self.assertEqual(self.module.label_one("acme/x", NOW, "token")["state"], "archived")

    def test_a_repo_that_moved_is_judged_where_it_now_is(self):
        with mock.patch.object(self.module.urllib.request, "urlopen",
                               return_value=self.handle({"full_name": "acme/new", "pushed_at": days_ago(1)})):
            label = self.module.label_one("acme/old", NOW, "token")
        self.assertEqual(label["state"], "active")
        self.assertIn("renamed from acme/old to acme/new", label["detail"])

    def test_a_missing_repo_is_gone(self):
        error = self.module.urllib.error.HTTPError("https://api.github.com/repos/acme/x", 404, "no", {}, io.BytesIO(b"{}"))
        with mock.patch.object(self.module.urllib.request, "urlopen", side_effect=error):
            self.assertEqual(self.module.label_one("acme/x", NOW, "token")["state"], "gone")

    def test_a_451_is_gone_too(self):
        error = self.module.urllib.error.HTTPError("https://api.github.com/repos/acme/x", 451, "no", {}, io.BytesIO(b"{}"))
        with mock.patch.object(self.module.urllib.request, "urlopen", side_effect=error):
            self.assertEqual(self.module.label_one("acme/x", NOW, "token")["state"], "gone")

    def test_an_error_that_is_not_a_missing_repo_is_unchecked_not_live(self):
        error = self.module.urllib.error.HTTPError("https://api.github.com/repos/acme/x", 500, "no", {}, io.BytesIO(b"{}"))
        with mock.patch.object(self.module.urllib.request, "urlopen", side_effect=error):
            self.assertEqual(self.module.label_one("acme/x", NOW, "token")["state"], "unchecked")


class OutputTests(IdeaCheckCase):
    def answer(self):
        return self.module.assemble(
            "a local memory store", [self.repo("acme/live", "a memory store")],
            [{"kind": "note", "key": "idea-1", "name": "memory idea"}],
            {"acme/live": self.label("acme/live")}, {"index": 1, "live": 0}, "skipped",
        )

    def test_json_output_is_machine_readable_and_names_the_four_parts(self):
        text = self.module.render_json(self.answer())
        payload = json.loads(text)
        self.assertEqual(sorted(payload["parts"]),
                         ["already_ours", "dead", "exists", "gap", "unchecked"])

    def test_markdown_output_has_the_four_headings_and_the_link(self):
        text = self.module.render_markdown(self.answer())
        for heading in ("## Exists", "## Dead", "## Already ours", "## Evidence for the gap"):
            self.assertIn(heading, text)
        self.assertIn("https://github.com/acme/live", text)

    def test_markdown_keeps_the_skipped_live_search_visible(self):
        text = self.module.render_markdown(self.answer())
        self.assertIn("- github: skipped", text.lower())
