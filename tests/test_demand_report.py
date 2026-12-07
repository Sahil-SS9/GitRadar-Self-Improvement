"""Stage 4a checkpoint 3: the T1 report, "does each source earn its place".

T1 (approved design): over a window of finds, count the useful finds each
source produced that no other source produced and the radar did not already
know. A source with none, over enough searches and marks to judge, is
switched off in the plan. The report reads three things and writes nothing:
the demand file, Sahil's own marks (source "idea-check", state useful, inside
the window) and the idea index (what the radar already knew). It gives a
verdict only when there is enough to judge, and says what is missing when
there is not. A source that was not answering is never judged on its silence.
"""

import json
import os
import sqlite3
import unittest
from datetime import timedelta

from demand_harness import CommandCase, NOW, page, refusal
from test_gitradar import load_module

INDEX = "scripts/gitradar-index.py"


def issue(n, body, author=None):
    return {"html_url": f"https://github.com/o/r/issues/{n}", "title": "Wanted", "body": body,
            "created_at": "2026-11-01T00:00:00Z", "user": {"login": author or f"user{n}"}}


def issues_reply(*items):
    return page({"total_count": len(items), "incomplete_results": False, "items": list(items)})


def hn_reply(*hits):
    return page({"nbHits": len(hits), "hits": list(hits)})


def hn_hit(n, text, author=None):
    return {"objectID": str(n), "author": author or f"hn{n}", "created_at": "2026-11-03T09:30:00.000Z",
            "title": text, "_tags": ["story"]}


class ReportCase(CommandCase):
    def setUp(self):
        super().setUp()
        self.write_settings(issues=True, discussions=False, hn=True)
        self.add_index_setting()
        # The radar as the command itself loads it, so marks land where the report reads them.
        self.radar = self.module.load_radar_module(self.settings_path)

    def add_index_setting(self):
        with open(self.settings_path, encoding="utf-8") as handle:
            settings = json.load(handle)
        settings["index"] = {"db_path": os.path.join(self.folder, "index.sqlite")}
        with open(self.settings_path, "w", encoding="utf-8") as handle:
            json.dump(settings, handle)

    def build_index(self, known):
        """An index in which ``known`` (name -> sources) is held."""
        index = load_module("report_index", INDEX, argv=["probe", "--settings", self.settings_path], testcase=self)
        conn = sqlite3.connect(os.path.join(self.folder, "index.sqlite"))
        conn.executescript(index.SCHEMA)
        for name, sources in known.items():
            conn.execute("INSERT INTO repos (full_name, display_name, sources) VALUES (?, ?, ?)",
                         (name.lower(), name, json.dumps(sources)))
        conn.commit()
        conn.close()

    def mark(self, name, state="useful", source="idea-check", days_ago=2):
        data = self.radar.load_outcomes()
        stamp = (NOW - timedelta(days=days_ago)).isoformat().replace("+00:00", "Z")
        data["events"][f"{name}|{state}"] = {"finding": name, "state": state, "count": 1, "first_at": stamp,
                                              "last_at": stamp, "source": source, "note": ""}
        self.radar.atomic_write_json(self.radar.OUTCOMES_FILE, data)

    def search(self, github, hn, idea):
        self.command([github, hn], idea=idea)

    def many_searches(self, n=5):
        """n ideas answered by both sources, nothing in them that names a marked repo."""
        for i in range(n):
            self.command([issues_reply(issue(100 + i, f"plain wish {i}")), hn_reply(hn_hit(200 + i, f"plain ask {i}"))],
                         idea=f"filler idea number {i}")

    def data(self, extra=()):
        code, out, err = self.report(["--json", *extra])
        self.assertEqual(code, 0, err)
        return json.loads(out)


class SetupTests(ReportCase):
    def test_without_a_db_path_it_stops_and_says_so(self):
        with open(self.settings_path, encoding="utf-8") as handle:
            settings = json.load(handle)
        del settings["demand"]["db_path"]
        with open(self.settings_path, "w", encoding="utf-8") as handle:
            json.dump(settings, handle)
        code, _, err = self.report()
        self.assertEqual(code, 2)
        self.assertIn("demand.db_path", err)

    def test_before_any_search_every_source_has_no_verdict_yet_and_nothing_is_written(self):
        self.build_index({})
        code, out, _ = self.report()
        self.assertEqual(code, 0)
        self.assertIn("github_issues", out)
        self.assertIn("no verdict yet", out)
        self.assertFalse(os.path.exists(self.db), "the report created the demand file")

    def test_the_report_changes_nothing_in_the_demand_file_and_asks_nothing(self):
        self.many_searches(1)
        before = open(self.db, "rb").read()
        self.report()
        self.assertEqual(open(self.db, "rb").read(), before)


class VerdictTests(ReportCase):
    def setUp(self):
        super().setUp()
        self.build_index({})
        for name in ("acme/alpha", "acme/beta", "acme/gamma"):
            self.mark(name)

    def source(self, data, name):
        return data["sources"][name]

    def test_a_source_with_a_unique_useful_find_the_radar_missed_earns_its_place(self):
        self.many_searches(4)
        self.command([issues_reply(issue(1, "wish there were acme/alpha but local")),
                      hn_reply(hn_hit(2, "plain ask"))], idea="the marked idea")
        data = self.data()
        issues = self.source(data, "github_issues")
        self.assertEqual(issues["unique_useful_missed"], ["acme/alpha"])
        self.assertEqual(issues["verdict"], "earns its place")
        self.assertEqual(self.source(data, "hacker_news")["verdict"].split(":")[0], "switch off")
        self.assertEqual(data["useful_marks"], 3)

    def test_a_find_both_sources_made_is_nobody_s_unique_find(self):
        self.many_searches(4)
        self.command([issues_reply(issue(1, "see github.com/acme/alpha")),
                      hn_reply(hn_hit(2, "ACME/Alpha is what I mean"))], idea="the marked idea")
        data = self.data()
        for name in ("github_issues", "hacker_news"):
            self.assertEqual(self.source(data, name)["unique_useful_missed"], [], name)
            self.assertEqual(self.source(data, name)["useful_found"], ["acme/alpha"], name)
            self.assertTrue(self.source(data, name)["verdict"].startswith("switch off"), name)
        self.assertIn("every source overlaps", data["note"])

    def test_a_find_the_radar_already_knew_is_not_one_it_would_have_missed(self):
        os.remove(os.path.join(self.folder, "index.sqlite"))
        self.build_index({"acme/alpha": ["radar_state", "catalog"]})
        self.many_searches(4)
        self.command([issues_reply(issue(1, "wish there were acme/alpha")), hn_reply(hn_hit(2, "plain"))], idea="x idea")
        issues = self.source(self.data(), "github_issues")
        self.assertEqual(issues["useful_found"], ["acme/alpha"])
        self.assertEqual(issues["unique_useful_missed"], [])
        self.assertEqual(issues["radar_knew"], ["acme/alpha"])

    def test_a_repo_only_the_catalogue_knows_is_still_one_the_radar_would_have_missed(self):
        os.remove(os.path.join(self.folder, "index.sqlite"))
        self.build_index({"acme/alpha": ["catalog"]})
        self.many_searches(4)
        self.command([issues_reply(issue(1, "wish there were acme/alpha")), hn_reply(hn_hit(2, "plain"))], idea="x idea")
        self.assertEqual(self.source(self.data(), "github_issues")["unique_useful_missed"], ["acme/alpha"])

    def test_marks_that_are_not_the_owners_or_not_useful_or_too_old_are_not_counted(self):
        self.mark("acme/delta", source="local")
        self.mark("acme/epsilon", state="irrelevant")
        self.mark("acme/zeta", days_ago=60)
        self.many_searches(4)
        self.command([issues_reply(issue(1, "acme/delta acme/epsilon acme/zeta")), hn_reply(hn_hit(2, "plain"))],
                     idea="x idea")
        data = self.data()
        self.assertEqual(data["useful_marks"], 3)
        self.assertEqual(self.source(data, "github_issues")["useful_found"], [])

    def test_a_withdrawn_post_is_not_a_find(self):
        self.many_searches(4)
        self.command([issues_reply(issue(1, "wish there were acme/alpha"), issue(2, "other words")),
                      hn_reply(hn_hit(2, "plain"))], idea="x idea")
        self.command([issues_reply(issue(2, "other words")), hn_reply(hn_hit(2, "plain"))], idea="x idea")
        self.assertEqual(self.source(self.data(), "github_issues")["useful_found"], [])

    def test_too_few_searches_or_marks_gives_no_verdict_and_says_what_is_missing(self):
        self.many_searches(2)
        data = self.data()
        verdict = self.source(data, "github_issues")["verdict"]
        self.assertTrue(verdict.startswith("no verdict yet"), verdict)
        self.assertIn("3 more searches", verdict)
        os.remove(self.radar.OUTCOMES_FILE)
        self.many_searches(5)
        verdict = self.source(self.data(), "github_issues")["verdict"]
        self.assertIn("3 more useful marks", verdict)

    def test_a_source_that_was_not_answering_is_not_judged_on_its_silence(self):
        for i in range(5):
            self.command([issues_reply(issue(i, f"wish {i}")), refusal(503)], idea=f"idea number {i}")
        data = self.data()
        hn = self.source(data, "hacker_news")
        self.assertEqual((hn["searches_answered"], hn["searches_unanswered"]), (0, 5))
        self.assertTrue(hn["verdict"].startswith("no verdict: not answering"), hn["verdict"])
        self.assertFalse(self.source(data, "github_issues")["verdict"].startswith("no verdict: not answering"))

    def test_without_an_index_the_radar_s_knowledge_is_unknown_and_no_verdict_is_given(self):
        os.remove(os.path.join(self.folder, "index.sqlite"))
        self.many_searches(5)
        verdict = self.source(self.data(), "github_issues")["verdict"]
        self.assertTrue(verdict.startswith("no verdict: the index is not built"), verdict)


class PrintingTests(ReportCase):
    def test_the_text_report_states_the_bar_the_counts_and_the_window(self):
        self.build_index({})
        self.many_searches(5)
        for name in ("acme/alpha", "acme/beta", "acme/gamma"):
            self.mark(name)
        code, out, _ = self.report()
        self.assertEqual(code, 0)
        self.assertIn("T1: does each source earn its place", out)
        self.assertIn("28 days", out)
        self.assertIn("3 useful marks", out)
        self.assertIn("at least 5 searches", out)
        self.assertIn("github_issues:", out)
        self.assertIn("hacker_news:", out)

    def test_days_can_be_set_and_must_be_a_whole_number(self):
        self.build_index({})
        self.assertEqual(self.data(["--days", "7"])["days"], 7)
        code, _, err = self.report(["--days", "soon"])
        self.assertEqual(code, 2)
        self.assertIn("--days", err)


if __name__ == "__main__":
    unittest.main()
