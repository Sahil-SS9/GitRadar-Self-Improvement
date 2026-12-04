"""The short summary written for a chat post, and the setting for its attachment tag.

The summary ends with a line pointing at the full HTML report. Some chat
tools attach a file when the line carries their own tag in front of the path,
so the tag is a setting: empty by default (a plain path), and whatever the
operator's tool expects otherwise.

Repos are made up (acme/...). Expected text is worked out from the code.
"""

import re
import unittest

from test_outputs import row, stats
from test_settings import SettingsCase


class AttachTagSettingTests(SettingsCase):
    def test_the_default_is_no_tag(self):
        self.assertEqual(self.load().ATTACH_TAG, "")

    def test_a_tag_in_the_file_reaches_the_script(self):
        path = self.write_settings({"output": {"attach_tag": "ATTACH:"}})
        self.assertEqual(self.load("--settings", path).ATTACH_TAG, "ATTACH:")

    def test_an_empty_tag_is_allowed(self):
        path = self.write_settings({"output": {"attach_tag": ""}})
        self.assertEqual(self.load("--settings", path).ATTACH_TAG, "")

    def test_a_tag_that_could_break_the_line_is_refused(self):
        for bad in ("two words", "line\nbreak", "tab\t", " lead", 7, None, ["x"], "x" * 33):
            with self.subTest(tag=bad):
                code, message = self.refused(self.write_settings({"output": {"attach_tag": bad}}))
                self.assertNotEqual(code, 0)
                self.assertIn("output.attach_tag", message)

    def test_the_longest_allowed_tag_is_thirty_two_characters(self):
        path = self.write_settings({"output": {"attach_tag": "x" * 32}})
        self.assertEqual(len(self.load("--settings", path).ATTACH_TAG), 32)


class ChatSummaryTests(SettingsCase):
    def setUp(self):
        self.m = self.load()

    def lines(self, repos, st=None, extra=None, module=None):
        return (module or self.m).build_discord_summary(repos, st or stats(len(repos), len(repos)), extra).split("\n")

    def test_the_first_line_names_the_day_the_time_and_the_mode(self):
        first = self.lines([row("a")])[0]
        self.assertRegex(first, rf"^\*\*GitHub Radar\*\* · {re.escape(self.m.DAY_LABEL)} \d{{2}}:\d{{2}} \(DAILY\)$")

    def test_the_last_line_points_at_the_report_with_no_tag_by_default(self):
        last = self.lines([row("a")])[-1]
        self.assertEqual(last, f"**Full detail:** {self.m.HTML_FILE}")
        self.assertNotIn("MEDIA", last)

    def test_a_configured_tag_goes_directly_before_the_path(self):
        path = self.write_settings({"output": {"attach_tag": "MEDIA:"}})
        m = self.load("--settings", path, name="chat_tagged")
        self.assertEqual(self.lines([row("a")], module=m)[-1], f"**Full detail:** MEDIA:{m.HTML_FILE}")

    def test_the_top_picks_are_at_most_three_and_skip_noise_and_unclassified_rows(self):
        repos = [row("junk", "NOISE"), row("odd", None)] + [row(n, "EXTRACT", score=60.0 + i) for i, n in enumerate("abcd")]
        out = self.lines(repos)
        picks = out[out.index("**Top picks**") + 1 : out.index("**Top picks**") + 4]
        self.assertEqual(picks[0], "• `EXTRACT` [acme/a](https://github.com/acme/a) — ★ 100, score 60.0")
        self.assertEqual([p.split("[")[1].split("]")[0] for p in picks], ["acme/a", "acme/b", "acme/c"])
        self.assertNotIn("acme/d", "\n".join(out))

    def test_new_finds_and_new_activity_are_marked_and_unknown_stars_say_so(self):
        out = "\n".join(self.lines([row("fresh", "ADOPT", new_find=True), row("moved", "ADOPT", new_activity=True, stars=None)]))
        self.assertIn("• 🆕 `ADOPT` [acme/fresh]", out)
        self.assertIn("• 🔄 `ADOPT` [acme/moved](https://github.com/acme/moved) — ★ unknown,", out)

    def test_with_nothing_to_pick_there_is_no_top_picks_heading(self):
        self.assertNotIn("**Top picks**", "\n".join(self.lines([row("junk", "NOISE")])))

    def test_the_summary_line_counts_every_class_across_all_repos_not_just_the_top_three(self):
        repos = [row(f"a{i}", "ADOPT") for i in range(4)] + [row("e", "EXTRACT"), row("p", "PLUGIN/SKILL"), row("f", "FORK/PRODUCT"), row("i", "INSPIRATION"), row("n", "NOISE")]
        self.assertIn(
            "**Summary:** `ADOPT:4 EXTRACT:1 PLUGIN/SKILL:1 FORK/PRODUCT:1 INSPIRATION:1`", self.lines(repos)
        )

    def test_a_daily_run_with_repos_gives_the_counts_and_a_cache_trending_line(self):
        out = self.lines([row("a", "ADOPT")], stats(after_dedup=5, scored=4), {"total": 90, "new_trending": 3})
        self.assertIn("`5 repos · 4 scored`", out)
        self.assertEqual(out[-3], "`90 cached · 3 trending`")

    def test_a_daily_run_that_found_nothing_says_how_much_is_cached(self):
        out = self.lines([], stats(after_dedup=0, scored=0), {"total": 90, "new_trending": 0})
        self.assertIn("`0 repos · 0 scored` — `90 cached`", out)
        self.assertNotIn("new from trending", "\n".join(out))

    def test_a_daily_run_that_found_nothing_but_saw_trending_says_so(self):
        out = self.lines([], stats(after_dedup=0, scored=0), {"total": 90, "new_trending": 2})
        self.assertIn("`2 new from trending`", out)

    def test_without_extra_stats_a_daily_run_has_just_the_counts(self):
        out = self.lines([row("a", "ADOPT")], stats(after_dedup=1, scored=1))
        self.assertIn("`1 repos · 1 scored`", out)
        self.assertNotIn("cached", "\n".join(out))

    def test_a_weekly_run_reports_re_evaluation_and_has_no_cache_line(self):
        weekly = self.load("--mode", "weekly", name="chat_weekly")
        out = self.lines(
            [row("a", "ADOPT")], stats(), {"re_evaluated": 30, "with_new_activity": 3, "new_finds": 1}, module=weekly
        )
        self.assertIn("`30 re-evaluated · 3 with new activity · 1 new finds`", out)
        self.assertNotIn(" cached ·", "\n".join(out))
        self.assertTrue(out[0].endswith("(WEEKLY)"))


if __name__ == "__main__":
    unittest.main()
