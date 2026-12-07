"""Stage 3 checkpoint 2: marks — record what a repo was worth, and read it back.

A mark is the one thing here that is written, so it goes through the outcome
recorder the radar already has (``record_outcome``, ``read_outcomes``,
``outcome_summary`` and ``outcomes.json``) rather than a second store beside
it. Three words a person types map onto the recorder's own states:

    useful      -> useful
    not-useful  -> irrelevant
    tried       -> tried

These tests run the real command line in a subprocess against a temporary data
folder, so what is checked is what a person would get.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

from test_gitradar import ROOT

INDEX = "scripts/gitradar-index.py"


class MarkCase(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="gitradar-marks-")
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.data = os.path.join(self.folder, "data")
        self.out = os.path.join(self.folder, "out")
        self.settings = os.path.join(self.folder, "settings.json")
        with open(self.settings, "w", encoding="utf-8") as handle:
            json.dump({"paths": {"data_dir": self.data, "output_dir": self.out}}, handle)

    def run_index(self, *args):
        env = dict(os.environ)
        env.pop("GITHUB_TOKEN", None)
        env.pop("GH_TOKEN", None)
        return subprocess.run(
            [sys.executable, str(ROOT / INDEX), *args, "--settings", self.settings],
            capture_output=True, text=True, env=env, timeout=120,
        )

    def outcomes(self):
        path = os.path.join(self.data, "outcomes.json")
        if not os.path.exists(path):
            return {"schema": 1, "events": {}}
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)

    def event(self, finding, state):
        return self.outcomes()["events"].get(f"{finding}|{state}")


class MarkRecordingTests(MarkCase):
    def test_a_useful_mark_is_recorded_through_the_recorder(self):
        done = self.run_index("mark", "Acme/Tool", "useful")
        self.assertEqual(done.returncode, 0, done.stderr)
        event = self.event("acme/tool", "useful")
        self.assertIsNotNone(event, "the mark did not reach outcomes.json")
        self.assertEqual(event["count"], 1)
        self.assertEqual(event["finding"], "acme/tool")
        self.assertIn("acme/tool", done.stdout)
        self.assertIn("useful", done.stdout)

    def test_the_three_words_map_onto_the_recorders_own_states(self):
        self.run_index("mark", "acme/one", "useful")
        self.run_index("mark", "acme/two", "not-useful")
        self.run_index("mark", "acme/three", "tried")
        self.assertIsNotNone(self.event("acme/one", "useful"))
        self.assertIsNotNone(self.event("acme/two", "irrelevant"))
        self.assertIsNotNone(self.event("acme/three", "tried"))

    def test_a_mark_with_a_note_keeps_the_note(self):
        self.run_index("mark", "acme/tool", "useful", "--note", "the proxy we wanted")
        self.assertEqual(self.event("acme/tool", "useful")["note"], "the proxy we wanted")

    def test_marking_again_counts_it_and_updates_the_note(self):
        self.run_index("mark", "acme/tool", "useful", "--note", "first look")
        self.run_index("mark", "acme/tool", "useful", "--note", "second look")
        event = self.event("acme/tool", "useful")
        self.assertEqual(event["count"], 2)
        self.assertEqual(event["note"], "second look")

    def test_a_mark_needs_no_index(self):
        # Marking must work on the day it ships, before any index is built.
        done = self.run_index("mark", "acme/tool", "tried")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.folder, "index.sqlite")))

    def test_an_unknown_mark_is_refused_by_name_and_nothing_is_written(self):
        done = self.run_index("mark", "acme/tool", "brilliant")
        self.assertEqual(done.returncode, 2)
        self.assertIn("brilliant", done.stderr)
        self.assertIn("useful, not-useful, tried", done.stderr)
        self.assertEqual(self.outcomes()["events"], {})

    def test_a_mark_without_a_repo_is_refused(self):
        done = self.run_index("mark", "useful")
        self.assertEqual(done.returncode, 2)
        self.assertIn("owner/name", done.stderr)

    def test_a_repo_name_that_is_not_owner_slash_name_is_refused(self):
        done = self.run_index("mark", "not-a-repo", "useful")
        self.assertEqual(done.returncode, 2)
        self.assertIn("owner/name", done.stderr)


class MarksListingTests(MarkCase):
    def test_marks_lists_each_mark_newest_first_with_its_note(self):
        self.run_index("mark", "acme/one", "useful", "--note", "older")
        self.run_index("mark", "acme/two", "tried", "--note", "newer")
        done = self.run_index("marks")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("acme/one", done.stdout)
        self.assertIn("acme/two", done.stdout)
        self.assertIn("older", done.stdout)
        self.assertLess(done.stdout.index("acme/two"), done.stdout.index("acme/one"))

    def test_marks_summarises_the_counts(self):
        self.run_index("mark", "acme/one", "useful")
        self.run_index("mark", "acme/two", "not-useful")
        self.run_index("mark", "acme/two", "not-useful")
        done = self.run_index("marks")
        self.assertIn("summary:", done.stdout)
        self.assertIn("useful 1", done.stdout)
        self.assertIn("irrelevant 2", done.stdout)

    def test_marks_can_be_filtered_by_state(self):
        self.run_index("mark", "acme/one", "useful")
        self.run_index("mark", "acme/two", "tried")
        done = self.run_index("marks", "--state", "tried")
        self.assertIn("acme/two", done.stdout)
        self.assertNotIn("acme/one", done.stdout)

    def test_marks_with_no_marks_says_so_without_failing(self):
        done = self.run_index("marks")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("no marks", done.stdout)

    def test_marks_json_is_machine_readable_and_carries_the_summary(self):
        self.run_index("mark", "acme/one", "useful", "--note", "keep")
        done = self.run_index("marks", "--json")
        payload = json.loads(done.stdout)
        self.assertEqual(payload["events"][0]["finding"], "acme/one")
        self.assertEqual(payload["events"][0]["state"], "useful")
        self.assertEqual(payload["events"][0]["note"], "keep")
        self.assertEqual(payload["summary"]["useful"], 1)
