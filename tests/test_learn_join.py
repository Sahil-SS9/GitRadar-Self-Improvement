"""Stage 4b: a mark is joined to the list it was made from.

A mark says "useful", not "it came seventh". Sahil marks from two places: an
idea check he ran, and the daily radar list. So a mark joins whichever of the
two lists most recently showed that repo, before the mark and within 30 days:
the recorded impressions, or the daily lists already saved under the radar's
lists folder, where position is the line order in the file. A mark with no
list to join is not usable and is counted as such.
"""

import os
import unittest
from datetime import timedelta

from learn_harness import LearnCase, NOON, iso, load_learn, write_daily, write_impressions


class JoinCase(LearnCase):
    def setUp(self):
        super().setUp()
        self.learn = load_learn(self)
        self.lists = self.lists_dir()
        self.fixture = self.marks()

    def join(self, marks=None):
        self.fixture.write()
        radar = self.fixture.radar
        marks = marks if marks is not None else self.learn.real_marks(radar)
        return self.learn.join_marks(radar, radar.SETTINGS, marks)

    def impressions(self, *entries):
        write_impressions(self.learn_dir, entries)


class ImpressionJoinTests(JoinCase):
    def test_a_mark_joins_the_check_that_showed_the_repo_at_its_position(self):
        self.impressions((NOON, "memory store", ["a/one", "a/two", "a/three"]))
        self.fixture.add("a/three", "useful", NOON + timedelta(minutes=5))
        joined, lost = self.join()
        self.assertEqual(lost, 0)
        self.assertEqual([(j["repo"], j["position"], j["list"]["kind"]) for j in joined], [("a/three", 2, "idea-check")])
        self.assertEqual(joined[0]["list"]["idea"], "memory store")
        self.assertEqual([c["repo"] for c in joined[0]["list"]["candidates"]], ["a/one", "a/two", "a/three"])

    def test_a_repo_that_was_never_shown_cannot_be_joined(self):
        self.impressions((NOON, "x", ["a/one"]))
        self.fixture.add("a/other", "useful", NOON + timedelta(minutes=5))
        self.assertEqual(self.join(), ([], 1))

    def test_a_list_after_the_mark_is_not_the_list_it_came_from(self):
        self.impressions((NOON + timedelta(hours=1), "x", ["a/one"]))
        self.fixture.add("a/one", "useful", NOON)
        self.assertEqual(self.join(), ([], 1))

    def test_a_list_more_than_30_days_before_the_mark_is_too_old(self):
        self.impressions((NOON, "x", ["a/one"]))
        self.fixture.add("a/one", "useful", NOON + timedelta(days=30, seconds=1))
        self.assertEqual(self.join(), ([], 1))
        self.fixture.add("a/one", "useful", NOON + timedelta(days=30))
        self.assertEqual(len(self.join()[0]), 1)

    def test_the_most_recent_list_that_showed_it_wins(self):
        self.impressions((NOON, "old", ["a/one", "a/x"]), (NOON + timedelta(days=2), "new", ["a/x", "a/y", "a/one"]))
        self.fixture.add("a/one", "irrelevant", NOON + timedelta(days=3))
        joined, _ = self.join()
        self.assertEqual((joined[0]["list"]["idea"], joined[0]["position"]), ("new", 2))

    def test_the_label_travels_with_the_join(self):
        self.impressions((NOON, "x", ["a/one", "a/two"]))
        self.fixture.add("a/one", "useful", NOON + timedelta(minutes=1))
        self.fixture.add("a/two", "irrelevant", NOON + timedelta(minutes=2))
        self.assertEqual([(j["repo"], j["label"]) for j in self.join()[0]], [("a/one", 1), ("a/two", 0)])

    def test_no_impressions_file_means_nothing_joins(self):
        self.fixture.add("a/one", "useful", NOON)
        self.assertEqual(self.join(), ([], 1))


class DailyListJoinTests(JoinCase):
    def test_position_is_the_line_order_in_the_saved_daily_list(self):
        write_daily(self.lists, "2026-12-05", ["a/zero", "b/one", "c/two", "d/three"], stars=250)
        self.fixture.add("c/two", "useful", NOON)
        joined, lost = self.join()
        self.assertEqual(lost, 0)
        row, = joined
        self.assertEqual((row["position"], row["list"]["kind"], row["list"]["day"]), (2, "daily-list", "2026-12-05"))
        self.assertEqual([c["repo"] for c in row["list"]["candidates"]], ["a/zero", "b/one", "c/two", "d/three"])
        self.assertEqual(row["list"]["candidates"][2]["f"], ["source:radar_lists", "stars:100-999"])

    def test_repo_names_join_whatever_their_case(self):
        write_daily(self.lists, "2026-12-05", ["Acme/Mixed-Case"])
        self.fixture.add("acme/mixed-case", "useful", NOON)
        self.assertEqual(len(self.join()[0]), 1)

    def test_only_the_top_fifty_lines_are_the_candidates(self):
        names = [f"a/r{i}" for i in range(60)]
        write_daily(self.lists, "2026-12-05", names)
        self.fixture.add("a/r49", "useful", NOON)
        self.fixture.add("a/r50", "useful", NOON + timedelta(minutes=1))
        joined, lost = self.join()
        self.assertEqual(([j["repo"] for j in joined], lost), (["a/r49"], 1))

    def test_a_list_dated_after_the_mark_day_is_ignored(self):
        write_daily(self.lists, "2026-12-09", ["a/one"])
        self.fixture.add("a/one", "useful", NOON)
        self.assertEqual(self.join(), ([], 1))

    def test_the_list_of_the_mark_day_counts(self):
        write_daily(self.lists, "2026-12-07", ["a/one"])
        self.fixture.add("a/one", "useful", NOON)
        self.assertEqual(len(self.join()[0]), 1)

    def test_a_list_more_than_30_days_old_is_ignored(self):
        write_daily(self.lists, "2026-11-05", ["a/one"])
        self.fixture.add("a/one", "useful", NOON)
        self.assertEqual(self.join(), ([], 1))

    def test_the_daily_file_is_preferred_to_the_plain_one(self):
        write_daily(self.lists, "2026-12-05", ["a/plain", "a/one"], daily=False)
        write_daily(self.lists, "2026-12-05", ["a/one"], daily=True)
        self.fixture.add("a/one", "useful", NOON)
        self.assertEqual(self.join()[0][0]["position"], 0)

    def test_the_plain_file_is_used_when_there_is_no_daily_one(self):
        write_daily(self.lists, "2026-12-05", ["a/plain", "a/one"], daily=False)
        self.fixture.add("a/one", "useful", NOON)
        self.assertEqual(self.join()[0][0]["position"], 1)

    def test_description_lines_and_unreadable_lines_never_count_as_positions(self):
        path = write_daily(self.lists, "2026-12-05", ["a/zero"])
        with open(path, "a", encoding="utf-8") as handle:
            handle.write("[REPO] not a repo line\n[NOTE] something | else\n" + "  Description: [REPO] fake/inside | stars:1\n")
            handle.write("[REPO] a/one | stars:5 | lang:Go | classification:X | score:1 | url:u\n")
        self.fixture.add("a/one", "useful", NOON)
        self.assertEqual(self.join()[0][0]["position"], 1)

    def test_no_lists_folder_in_the_settings_is_not_an_error(self):
        self.impressions((NOON, "x", ["a/one"]))
        self.fixture.add("a/one", "useful", NOON + timedelta(minutes=1))
        self.fixture.write()
        radar = self.fixture.radar
        saved = radar.SETTINGS["index.radar_lists_dir"]
        radar.SETTINGS["index.radar_lists_dir"] = None
        joined, _ = self.learn.join_marks(radar, radar.SETTINGS, self.learn.real_marks(radar))
        self.assertEqual(len(joined), 1)
        radar.SETTINGS["index.radar_lists_dir"] = os.path.join(self.folder, "missing")
        joined, _ = self.learn.join_marks(radar, radar.SETTINGS, self.learn.real_marks(radar))
        self.assertEqual(len(joined), 1)


class BothSourcesTests(JoinCase):
    def test_the_newer_of_a_check_and_a_daily_list_wins(self):
        write_daily(self.lists, "2026-12-05", ["a/one"])
        self.impressions((NOON - timedelta(days=3), "older check", ["x/a", "a/one"]))
        self.fixture.add("a/one", "useful", NOON)
        row, = self.join()[0]
        self.assertEqual(row["list"]["kind"], "daily-list")
        self.impressions((NOON - timedelta(hours=1), "newer check", ["x/a", "a/one"]))
        row, = self.join()[0]
        self.assertEqual((row["list"]["kind"], row["position"]), ("idea-check", 1))

    def test_a_check_beats_a_daily_list_of_the_same_moment(self):
        write_daily(self.lists, "2026-12-07", ["a/one"])
        self.impressions((NOON.replace(hour=0, minute=0), "tie", ["x/a", "a/one"]))
        self.fixture.add("a/one", "useful", NOON)
        self.assertEqual(self.join()[0][0]["list"]["kind"], "idea-check")


if __name__ == "__main__":
    unittest.main()
