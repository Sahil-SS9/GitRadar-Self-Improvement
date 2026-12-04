"""The report builders: the HTML page, the repos list and the badge colours.

Neither copy of the script tested these beyond one count check, so these are
new. They describe what the builders do today, with expected text worked out by
hand from the code, so a later change shows up as a failing test and not as a
quiet change in what gets posted. Repos are made up (acme/...).

Every test builds its rows from ``row()`` and loads the script in one mode, so
the weekly-only parts need ``--mode weekly``.
"""

import re
import unittest

from test_settings import SettingsCase


def row(name, label: "str | None" = "INSPIRATION", score=50.0, stars: "int | None" = 100, **extra):
    """A scored repo as the pipeline hands it to the builders."""
    out = {
        "full_name": f"acme/{name}",
        "classification": label,
        "score": score,
        "stars": stars,
        "language": "Python",
        "description": f"about {name}",
        "html_url": f"https://github.com/acme/{name}",
        "why": f"why {name}",
    }
    out.update(extra)
    return out


def stats(after_dedup=3, scored=3, noise=0, actions=()):
    return {"after_dedup": after_dedup, "scored": scored, "noise": noise, "tuning_actions": list(actions)}


class BadgeTests(SettingsCase):
    def test_each_class_has_its_own_colour(self):
        m = self.load()
        expected = {
            "ADOPT": "badge-green",
            "EXTRACT": "badge-blue",
            "PLUGIN/SKILL": "badge-yellow",
            "FORK/PRODUCT": "badge-red",
            "INSPIRATION": "badge-grey",
        }
        for label, css in expected.items():
            self.assertEqual(m.badge_class(label), css, label)

    def test_anything_else_is_grey(self):
        m = self.load()
        for label in ("NOISE", "", "adopt", None, "UNSORTED"):
            self.assertEqual(m.badge_class(label), "badge-grey", label)

    def test_every_badge_colour_is_defined_in_the_stylesheet(self):
        m = self.load()
        for css in {m.badge_class(x) for x in ("ADOPT", "EXTRACT", "PLUGIN/SKILL", "FORK/PRODUCT", "INSPIRATION")}:
            self.assertIn(f".{css}", m.DARK_CSS, css)


class HtmlReportTests(SettingsCase):
    def setUp(self):
        self.m = self.load()

    def html(self, repos, st=None, extra=None, module=None):
        return (module or self.m).build_html(repos, st or stats(len(repos), len(repos)), extra)

    def test_the_page_is_a_complete_document_with_the_day_and_mode_in_the_heading(self):
        page = self.html([row("a", "ADOPT")])
        self.assertTrue(page.startswith("<!DOCTYPE html><html><head>"))
        self.assertTrue(page.endswith("</div></body></html>"))
        self.assertIn(f"<h1>GitHub Radar · {self.m.DAY_LABEL} (DAILY)</h1>", page)
        self.assertRegex(self.m.DAY_LABEL, r"^\d{2}/\d{2}/\d{4}$")

    def test_the_stat_boxes_count_each_class_and_use_the_runs_totals(self):
        repos = [row("a", "ADOPT"), row("b", "ADOPT"), row("c", "EXTRACT"), row("d", "FORK/PRODUCT")]
        page = self.html(repos, stats(after_dedup=9, scored=8, noise=5))
        def box(label):
            found = re.search(rf'<div class="stat-label">{re.escape(label)}</div><div class="stat-value">(\d+)</div>', page)
            self.assertIsNotNone(found, label)
            return found.group(1) if found else None

        self.assertEqual(
            {k: box(k) for k in ("Repos", "Scored", "ADOPT", "EXTRACT", "PLUGIN/SKILL", "FORK/PRODUCT", "INSPIRATION", "NOISE")},
            {"Repos": "9", "Scored": "8", "ADOPT": "2", "EXTRACT": "1", "PLUGIN/SKILL": "0", "FORK/PRODUCT": "1", "INSPIRATION": "0", "NOISE": "5"},
        )

    def test_a_repo_card_shows_name_link_stars_language_badge_score_description_and_reason(self):
        page = self.html([row("a", "ADOPT", score=71.5, stars=1234, description="a tool", why="because")])
        for fragment in (
            '<a href="https://github.com/acme/a" target="_blank">acme/a</a>',
            '<span class="repo-stars">★ 1234</span>',
            '<span class="repo-lang">Python</span>',
            '<span class="badge badge-green">ADOPT</span>',
            '<span class="repo-score">Score: 71.5</span>',
            '<div class="repo-desc">a tool</div>',
            '<div class="repo-why">→ because</div>',
        ):
            self.assertIn(fragment, page)

    def test_unknown_stars_read_as_unknown_not_zero(self):
        page = self.html([row("a", "INSPIRATION", stars=None)])
        self.assertIn('<span class="repo-stars">★ unknown</span>', page)
        self.assertNotIn("★ 0<", page)

    def test_a_missing_language_reads_as_unknown(self):
        self.assertIn('<span class="repo-lang">Unknown</span>', self.html([row("a", language="")]))

    def test_an_empty_description_leaves_no_description_line(self):
        page = self.html([row("a", description="")])
        self.assertNotIn("repo-desc", page.split("</style>")[1])

    def test_new_finds_and_new_activity_get_their_marker_in_the_name(self):
        page = self.html([row("fresh", new_find=True), row("moved", new_activity=True), row("plain")])
        self.assertIn('target="_blank">🆕 acme/fresh</a>', page)
        self.assertIn('target="_blank">🔄 acme/moved</a>', page)
        self.assertIn('target="_blank">acme/plain</a>', page)

    def test_only_the_first_fifteen_listed_repos_are_shown_and_noise_is_never_shown(self):
        repos = [row(f"r{i:02d}", "EXTRACT") for i in range(17)]
        repos.insert(3, row("junk", "NOISE"))
        page = self.html(repos)
        self.assertIn("<h2>Top 15 Scored Repos</h2>", page)
        self.assertIn("acme/r14", page)
        self.assertNotIn("acme/r15", page)
        self.assertNotIn("acme/junk", page)

    def test_the_heading_says_how_many_are_shown_when_fewer_than_fifteen(self):
        self.assertIn("<h2>Top 2 Scored Repos</h2>", self.html([row("a"), row("b")]))

    def test_no_repos_means_no_top_section(self):
        self.assertNotIn("Scored Repos", self.html([]))

    def test_the_noise_footer_counts_noise_and_names_the_data_file(self):
        repos = [row(f"r{i}", "EXTRACT") for i in range(16)] + [row("junk1", "NOISE"), row("junk2", "NOISE")]
        page = self.html(repos)
        self.assertIn(f"+ 2 noise-repos filtered. Full data in {self.m.OUTPUT_FILE}.", page)

    def test_known_quirk_the_footer_appears_whenever_more_than_fifteen_are_listed_even_with_no_noise(self):
        """Characterised, not fixed: the footer is shown when there are more repos than the fifteen listed,
        counting noise rows, so sixteen real repos and no noise give '+ 0 noise-repos filtered'."""
        page = self.html([row(f"r{i}", "EXTRACT") for i in range(16)])
        self.assertIn("+ 0 noise-repos filtered.", page)

    def test_a_short_list_with_no_noise_has_no_footer(self):
        self.assertNotIn("noise-repos filtered", self.html([row("a"), row("b")]))

    def test_any_noise_row_brings_the_footer_even_on_a_short_list(self):
        # The footer's condition is "more repos than shown", and noise rows count as repos.
        self.assertIn("+ 1 noise-repos filtered.", self.html([row("a"), row("junk", "NOISE")]))


class WeeklyHtmlTests(SettingsCase):
    def setUp(self):
        self.m = self.load("--mode", "weekly", name="outputs_weekly")

    def test_the_heading_and_the_extra_stat_boxes_are_weekly(self):
        extra = {"re_evaluated": 40, "with_new_activity": 3, "new_finds": 2, "total_in_scope": 90}
        page = self.m.build_html([row("a")], stats(), extra)
        self.assertIn("(WEEKLY)</h1>", page)
        for label, value in (("Re-evaluated", 40), ("New activity", 3), ("New finds", 2), ("In scope", 90)):
            self.assertIn(f'<div class="stat-label">{label}</div><div class="stat-value">{value}</div>', page)

    def test_repos_with_new_activity_get_their_own_section_with_the_push_dates(self):
        moved = row("moved", "EXTRACT", new_activity=True, old_pushed="2026-10-01T00:00:00Z", pushed_at="2026-11-20T00:00:00Z")
        page = self.m.build_html([moved, row("quiet")], stats(), {})
        self.assertIn("<h2>Repos With New Activity</h2>", page)
        self.assertIn("→ Last checked pushed: 2026-10-01, now: 2026-11-20", page)

    def test_the_new_activity_section_is_capped_at_twenty(self):
        repos = [row(f"m{i:02d}", new_activity=True) for i in range(23)]
        section = self.m.build_html(repos, stats(), {}).split("<h2>Repos With New Activity</h2>")[1].split("<h2>Top")[0]
        self.assertEqual(section.count('class="repo"'), 20)

    def test_with_no_new_activity_there_is_no_such_section(self):
        self.assertNotIn("New Activity</h2>", self.m.build_html([row("a")], stats(), {}))

    def test_a_daily_run_never_shows_the_weekly_section_even_for_flagged_rows(self):
        daily = self.load(name="outputs_daily_probe")
        page = daily.build_html([row("a", new_activity=True)], stats(), {"re_evaluated": 9})
        self.assertNotIn("Repos With New Activity", page)
        self.assertNotIn("Re-evaluated", page)


class ReposTextTests(SettingsCase):
    def setUp(self):
        self.m = self.load()

    def text(self, repos, st=None, extra=None):
        return self.m.build_repos_text(repos, st or stats(len(repos), len(repos)), extra)

    def test_the_first_line_names_the_day_the_time_and_the_mode(self):
        first = self.text([row("a")]).split("\n")[0]
        self.assertRegex(first, rf"^\*\*GitHub Radar\*\* · {re.escape(self.m.DAY_LABEL)} \d{{2}}:\d{{2}} \(DAILY\)$")

    def test_the_count_line_separates_found_listed_and_scored_and_counts_each_class(self):
        repos = [row("a", "ADOPT"), row("b", "ADOPT"), row("c", "EXTRACT"), row("d", "INSPIRATION"), row("e", "NOISE")]
        line = self.text(repos, stats(after_dedup=5, scored=4)).split("\n")[1]
        self.assertEqual(
            line, "5 repos · 4 listed · 4 scored · 2 ADOPT · 1 EXTRACT · 0 PLUGIN/SKILL · 0 FORK/PRODUCT · 1 INSPIRATION"
        )

    def test_daily_runs_get_a_cache_line_and_weekly_runs_a_re_evaluation_line(self):
        daily = self.text([row("a")], extra={"total": 50, "new_api": 4, "new_trending": 2})
        self.assertIn("**Cache:** 50 repos cached · 4 new API finds · 2 from trending", daily)
        weekly = self.load("--mode", "weekly", name="repos_text_weekly").build_repos_text(
            [row("a")], stats(), {"re_evaluated": 30, "with_new_activity": 3, "new_finds": 1}
        )
        self.assertIn("**Weekly re-evaluation:** 30 repos checked · 3 with new activity · 1 new finds", weekly)

    def test_without_extra_stats_there_is_no_cache_or_re_evaluation_line(self):
        out = self.text([row("a")])
        self.assertNotIn("**Cache:**", out)
        self.assertNotIn("Weekly re-evaluation", out)

    def test_each_listed_repo_is_one_block_between_the_markers_and_noise_is_left_out(self):
        out = self.text([row("a", "ADOPT", score=71.5, stars=1234), row("junk", "NOISE")])
        block = out.split("---REPOS---\n")[1].split("\n---END REPOS---")[0]
        self.assertEqual(
            block,
            "[REPO] acme/a | stars:1234 | lang:Python | classification:ADOPT | score:71.5 | url:https://github.com/acme/a\n"
            "  Description: about a\n"
            "  Why it matters: why a",
        )

    def test_new_finds_and_new_activity_are_prefixed_in_the_block(self):
        out = self.text([row("fresh", new_find=True), row("moved", new_activity=True), row("both", new_find=True, new_activity=True)])
        self.assertIn("[NEW FIND] [REPO] acme/fresh", out)
        self.assertIn("[NEW ACTIVITY] [REPO] acme/moved", out)
        self.assertIn("[NEW ACTIVITY] [REPO] acme/both", out, "activity wins over a new find")

    def test_unknown_stars_read_as_unknown(self):
        self.assertIn("stars:unknown |", self.text([row("a", stars=None)]))

    def test_the_top_three_skip_noise_and_carry_the_reason(self):
        repos = [row("junk", "NOISE")] + [row(n, "EXTRACT") for n in ("a", "b", "c", "d")]
        tail = self.text(repos).split("Top 3 this batch:\n")[1].split("\n\nTuning:")[0]
        self.assertEqual(tail, "1. acme/a — why a\n2. acme/b — why b\n3. acme/c — why c")

    def test_tuning_actions_are_listed_as_bullets_at_the_end(self):
        out = self.text([row("a")], stats(actions=["RAISE: x", "HOLD: y"]))
        self.assertTrue(out.endswith("Tuning:\n  • RAISE: x\n  • HOLD: y"))

    def test_the_declared_total_and_the_listed_total_are_both_stated(self):
        """Regression carried from the other copy's suite: a report with noise rows is not 'truncated'."""
        out = self.text([row("a"), row("junk", "NOISE")], stats(after_dedup=2, scored=2))
        self.assertIn("2 repos · 1 listed ·", out)
        self.assertEqual(out.count("[REPO]"), 1)


if __name__ == "__main__":
    unittest.main()
