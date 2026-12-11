"""GitRadar Studio: the local page's server, its live data and every write it makes.

Proved against a throwaway folder that holds the same kinds of files the real install reads: a daily
radar run, run folders, library pages, idea briefs. Writes are proved by reading the files back:
marks through the radar's outcome recorder, the arrangement in the studio file. The idea check is
proved with a stand-in command, so no test reaches GitHub or a model.
"""

import io
import json
import os
import shutil
import stat
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request

from test_gitradar import ROOT, load_module

STUDIO = "scripts/gitradar-studio.py"


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)


BRIEF = """# Hermes Lens \u2014 Idea brief

**Product direction:** Contextual visual selection  \n**Status:** Confirmed concept  \n**Prepared:** 2 December 2026

## 1. Product concept

Lens selects what is on screen. It then offers actions.

**Problem:** Information is trapped in apps.

**Positioning:** Unlike Guide, Lens starts from what you select.

## 9. Competition and risks

Circle to Search and Click to Do do some of this.

Visible content can hold secrets.

| Capability | Interface |
|---|---|
| Capture | `capture_region` |

- Week 1: audit the overlay
- Week 2: build the capture
"""


class StudioCase(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="gitradar-studio-")
        self.addCleanup(shutil.rmtree, self.root, True)
        self.data = os.path.join(self.root, "data")
        self.runs = os.path.join(self.root, "runs")
        self.library = os.path.join(self.root, "wiki", "repos")
        self.ideas = os.path.join(self.root, "ideas")
        repos = [{"full_name": f"owner/repo{n}", "description": f"tool number {n} for agents", "stars": 10 * n,
                  "topics": ["agent"], "score": 100 - n, "classification": "ADOPT", "why": "On mission \u2014 yes.",
                  "created_at": "2026-12-01T00:00:00Z", "pushed_at": "2026-12-09T00:00:00Z"} for n in range(1, 46)]
        write(os.path.join(self.data, "discoveries-daily.json"),
              json.dumps({"collected_at": "2026-12-10T04:34:00Z", "repos": repos}))
        listing = ("**GitHub Radar** · 09/12/2026 04:31\n120 repos · 100 listed · 90 scored · 4 ADOPT · 2 EXTRACT\n"
                   "**Cache:** 50 repos cached · 30 new API finds · 10 from trending\n\n"
                   "[REPO] old/one | stars:5 | lang:Python | score:70 | classification:ADOPT | url:https://github.com/old/one\n"
                   "  Description: an older find\n  Why it matters: it was good\n")
        write(os.path.join(self.runs, "2026-12-09", "github-radar-repos-daily.txt"), listing)
        write(os.path.join(self.runs, "2026-12-09", "github-radar-2026-12-09-0431.html"), "<p>run</p>")
        write(os.path.join(self.runs, "2026-12-10", "github-radar-repos-daily.txt"),
              listing.replace("09/12", "10/12") + "[REPO] owner/repo1 | stars:10 | url:https://github.com/owner/repo1\n"
              "  Description: tool number 1 for agents\n")
        write(os.path.join(self.library, "owner-repo1.md"),
              "---\ntitle: owner/repo1\nupdated: 2026-12-10\ntags: [agent, cli]\nstars: 1,234\n"
              "adoption_status: evaluated\nupstream_url: https://github.com/owner/repo1\n---\n# owner/repo1\n\n"
              "A tool for agents.\n\n**Why it matters:** it helps.\n")
        write(os.path.join(self.library, "Owner-Dup.md"), "---\ntitle: Owner/Dup\n---\nOne.\n")
        write(os.path.join(self.library, "owner-dup.md"), "---\ntitle: owner/dup\n---\nTwo.\n")
        write(os.path.join(self.root, "wiki", "log.md"),
              "## [2026-12-10] ingest | GitRadar daily, 3 new repos\n- stamp 10/12/2026 04:40\n")
        write(os.path.join(self.ideas, "07-hermes-lens-idea.md"), BRIEF)
        write(os.path.join(self.ideas, "05-hermes-guide-idea.md"), BRIEF.replace("Lens", "Guide"))
        self.settings_path = os.path.join(self.root, "settings.json")
        with open(ROOT / "config" / "settings.example.json", encoding="utf-8") as handle:
            settings = json.load(handle)
        settings["paths"] = {"data_dir": self.data, "output_dir": self.runs}
        settings.setdefault("index", {})["library_dir"] = self.library
        settings["studio"] = {"ideas_dir": self.ideas, "state_path": os.path.join(self.root, "studio.json")}
        settings.setdefault("scoring", {}).setdefault("relevance_words", {})["high"] = ["agent"]
        with open(self.settings_path, "w", encoding="utf-8") as handle:
            json.dump(settings, handle)
        self.module = load_module("studio_probe", STUDIO, argv=[STUDIO, "data", "--settings", self.settings_path],
                                  data_dir=self.data, testcase=self)
        argv = sys.argv
        sys.argv = [STUDIO, "--settings", self.settings_path]
        try:
            self.radar = self.module.load_radar_module()
        finally:
            sys.argv = argv
        self.radar.DATA_DIR = self.data
        self.radar.OUTPUT_DIR = self.runs
        self.radar.OUTCOMES_FILE = os.path.join(self.data, "outcomes.json")
        self.radar.STATE_LOCK_FILE = os.path.join(self.data, ".state.lock")
        self.studio = self.module.Studio(self.radar)


class DataTests(StudioCase):
    def test_todays_finds_are_the_runs_best_forty_from_the_radars_own_file(self):
        data = self.studio.data()
        self.assertEqual(data["today"], "2026-12-10")
        finds = data["finds"]["2026-12-10"]
        self.assertEqual(len(finds), 40)
        self.assertEqual(finds[0]["full_name"], "owner/repo1")
        self.assertNotIn("\u2014", finds[0]["why"])

    def test_earlier_days_come_from_the_run_folders(self):
        data = self.studio.data()
        self.assertEqual([f["full_name"] for f in data["finds"]["2026-12-09"]], ["old/one"])
        run = {r["date"]: r for r in data["runs"]}["2026-12-09"]
        self.assertEqual((run["state"], run["listed"], run["started"]), ("ok", 100, "04:31"))

    def test_the_library_is_read_with_its_duplicates_and_total(self):
        data = self.studio.data()
        self.assertEqual(data["libraryTotal"], 3)
        self.assertEqual(data["duplicates"], [["Owner-Dup", "owner-dup"]])
        page = next(p for p in data["library"] if p["slug"] == "owner-repo1")
        self.assertEqual((page["stars"], page["tags"], page["status"]), (1234, ["agent", "cli"], "evaluated"))
        self.assertEqual(data["refreshes"][0]["added"], 3)

    def test_ideas_are_read_from_the_briefs_folder(self):
        ideas = {i["id"]: i for i in self.studio.data()["ideas"]}
        lens = ideas["lens"]
        self.assertEqual((lens["title"], lens["short"]), ("Hermes Lens", "Lens"))
        self.assertEqual(lens["problem"], "Information is trapped in apps.")
        self.assertEqual(lens["pitch"], "Lens selects what is on screen.")
        self.assertEqual([m["when"] for m in lens["milestones"]], ["Week 1", "Week 2"])
        self.assertEqual(lens["shares"], ["guide"])
        self.assertIn("<table>", lens["briefHtml"])
        self.assertIn("<code>capture_region</code>", lens["briefHtml"])

    def test_interest_words_are_counted_against_today(self):
        interest = self.studio.data()["interests"][0]
        self.assertEqual(interest["word"], "agent")
        self.assertEqual(len(interest["finds"]), 40)

    def test_a_missing_score_file_is_unknown_not_zero(self):
        self.assertIsNone(self.studio.data()["score"]["latest"])


class MarkTests(StudioCase):
    def test_a_mark_goes_through_the_radars_recorder(self):
        answer = self.studio.mark("owner/repo1", "notforme")
        self.assertEqual(answer["mark"], "notforme")
        events = self.radar.read_outcomes()
        self.assertEqual([(e["finding"], e["state"], e["source"]) for e in events],
                         [("owner/repo1", "irrelevant", "studio")])
        self.assertEqual(self.studio.data()["marks"]["owner/repo1"]["m"], "notforme")

    def test_changing_a_mark_takes_back_the_old_one(self):
        self.studio.mark("owner/repo1", "useful")
        answer = self.studio.mark("owner/repo1", "tried", undo_of="useful")
        self.assertEqual(answer["mark"], "tried")
        self.assertEqual([e["state"] for e in self.radar.read_outcomes()], ["tried"])

    def test_clearing_a_mark_leaves_nothing_behind(self):
        self.studio.mark("owner/repo1", "known")
        answer = self.studio.mark("owner/repo1", None, undo_of="known")
        self.assertIsNone(answer["mark"])
        self.assertEqual(self.radar.read_outcomes(), [])
        self.assertEqual(answer["marks"]["count"], 0)

    def test_withdrawing_one_of_two_records_keeps_the_other(self):
        self.radar.record_outcome("owner/repo1", "useful")
        self.radar.record_outcome("owner/repo1", "useful")
        left = self.radar.withdraw_outcome("owner/repo1", "useful")
        self.assertEqual(left["count"], 1)

    def test_a_bad_name_or_mark_is_refused_and_writes_nothing(self):
        for name, mark in (("not a repo", "useful"), ("owner/repo1", "love-it")):
            with self.assertRaises(self.module.StudioError) as caught:
                self.studio.mark(name, mark)
            self.assertEqual(caught.exception.status, 400)
        self.assertEqual(self.radar.read_outcomes(), [])


class StateTests(StudioCase):
    def test_the_arrangement_is_saved_privately_and_never_holds_marks(self):
        self.studio.save_state({"ideaOrder": ["lens", "guide"], "marks": {"x/y": {"m": "useful"}}})
        path = os.path.join(self.root, "studio.json")
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        with open(path, encoding="utf-8") as handle:
            doc = json.load(handle)
        self.assertEqual(doc["studio"], {"ideaOrder": ["lens", "guide"]})

    def test_saving_the_arrangement_keeps_evidence_and_checks(self):
        self.studio.save_check(self.module.check_record(SAMPLE_ANSWER, "screen selection", "lens", "2026-12-11"))
        self.studio.save_state({"ideaOrder": ["guide", "lens"]})
        data = self.studio.data()
        lens = next(i for i in data["ideas"] if i["id"] == "lens")
        self.assertTrue(lens["checked"])
        self.assertEqual(data["check"]["idea"], "screen selection")

    def test_an_oversized_arrangement_is_refused(self):
        with self.assertRaises(self.module.StudioError) as caught:
            self.studio.save_state({"notes": "x" * (self.module.STATE_MAX_BYTES + 10)})
        self.assertEqual(caught.exception.status, 413)


SAMPLE_ANSWER = {
    "budget": {"elapsed": 21.3, "phases": {"index": 2.3, "searches": 5.7}},
    "lanes": [{"lane": "index", "state": "ok", "detail": "300 rows", "rows": 300, "searches": 0},
              {"lane": "web", "state": "off", "detail": "off in settings", "rows": 0, "searches": 0}],
    "parts": {"exists": [{"full_name": "a/one", "description": "does it \u2014 well", "link": "https://github.com/a/one",
                          "stars": 9, "detail": "last push 2026-12-01"}],
              "dead": [{"full_name": "b/old", "description": "did it once", "link": "https://github.com/b/old"}],
              "already_ours": {"repos": [{"full_name": "a/one"}, {"full_name": "c/mine"}], "notes": []},
              "gap": {"found": {"exists": 1, "dead": 1, "unchecked": 0},
                      "searched": {"index": 300, "live_searches": 4}}},
    "whos_asking": {"people": 1, "requests": 2, "window": {"start": "2025-12-11", "end": "2026-12-11"},
                    "sources": {"hacker_news": {"state": "ok", "rows": 1,
                                                "items": [{"snippet": "I want this", "link": "https://news.ycombinator.com/item?id=1"}]}}},
}


class CheckTests(StudioCase):
    def test_a_check_answer_becomes_lanes_and_evidence(self):
        record = self.module.check_record(SAMPLE_ANSWER, "screen selection", "lens", "2026-12-11")
        self.assertEqual([l["state"] for l in record["lanes"]], ["ok", "off"])
        self.assertEqual(record["lanes"][1]["consequence"], "Products that are not on GitHub were not looked for.")
        rels = [(e["rel"], e["name"], e["inLibrary"]) for e in record["evidence"]]
        self.assertEqual(rels[:3], [("exists", "a/one", True), ("build", "c/mine", True), ("notes", "b/old", False)])
        self.assertEqual(rels[3][0], "asking")
        self.assertNotIn("\u2014", record["evidence"][0]["why"])

    def test_a_new_check_replaces_only_the_old_checks_rows(self):
        state = {"evidence": {"lens": [{"id": "mine", "rel": "notes", "origin": "owner"}]}}
        with open(os.path.join(self.root, "studio.json"), "w", encoding="utf-8") as handle:
            json.dump(state, handle)
        record = self.module.check_record(SAMPLE_ANSWER, "screen selection", "lens", "2026-12-11")
        self.studio.save_check(record)
        self.studio.save_check(record)
        rows = self.studio.state()["evidence"]["lens"]
        self.assertEqual(sum(1 for r in rows if r.get("origin") == "check"), len(record["evidence"]))
        self.assertEqual(rows[0]["id"], "mine")

    def run_check(self, script):
        fake = os.path.join(self.root, "fake-check.py")
        write(fake, script)
        runner = self.module.CheckRunner(self.studio, self.settings_path, command=[sys.executable, fake])
        job = runner.start("screen selection", "lens")
        for _ in range(100):
            status = runner.status(job["id"])
            if status["state"] != "running":
                return runner, status
            time.sleep(0.05)
        self.fail("the check never finished")

    def test_the_runner_runs_the_real_command_and_saves_the_answer(self):
        runner, status = self.run_check("import json,sys\nassert sys.argv[1:3]==['idea-check','screen selection']\n"
                                        f"print(json.dumps({SAMPLE_ANSWER!r}))\n")
        self.assertEqual(status["state"], "done")
        self.assertEqual(self.studio.state()["lastCheck"]["ideaId"], "lens")

    def test_a_failed_command_is_reported_not_saved(self):
        runner, status = self.run_check("import sys\nprint('no token', file=sys.stderr)\nsys.exit(2)\n")
        self.assertEqual(status["state"], "failed")
        self.assertIn("no token", status["error"])
        self.assertNotIn("lastCheck", self.studio.state())

    def test_one_check_at_a_time(self):
        fake = os.path.join(self.root, "slow.py")
        write(fake, "import time\ntime.sleep(1)\n")
        runner = self.module.CheckRunner(self.studio, None, command=[sys.executable, fake])
        runner.start("one", None)
        with self.assertRaises(self.module.StudioError) as caught:
            runner.start("two", None)
        self.assertEqual(caught.exception.status, 409)

    def test_an_empty_idea_is_refused(self):
        runner = self.module.CheckRunner(self.studio, None)
        with self.assertRaises(self.module.StudioError):
            runner.start("   ", None)


class ServerTests(StudioCase):
    def setUp(self):
        super().setUp()
        self.server = self.module.make_server(self.studio, 0, token="tok")
        self.port = self.server.server_address[1]
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def call(self, method, path, body=None, headers=None, host=None):
        request = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", method=method,
                                         data=None if body is None else json.dumps(body).encode())
        request.add_header("Host", host or f"127.0.0.1:{self.port}")
        for key, value in (headers or {}).items():
            request.add_header(key, value)
        try:
            with urllib.request.urlopen(request, timeout=10) as answer:
                return answer.status, answer.read().decode()
        except urllib.error.HTTPError as error:
            with error:
                return error.code, error.read().decode()

    def test_the_page_is_served_with_the_live_data_inline(self):
        status, page = self.call("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("window.GR_DATA=", page)
        self.assertIn("owner/repo1", page)
        self.assertIn('window.GR_API={"token":"tok"}', page)
        self.assertNotIn("/*JS*/", page)

    def test_another_host_name_is_refused(self):
        status, _ = self.call("GET", "/", host="attacker.example")
        self.assertEqual(status, 421)

    def test_a_write_without_the_token_is_refused(self):
        status, _ = self.call("POST", "/api/mark", {"name": "owner/repo1", "mark": "useful"},
                              {"Content-Type": "application/json"})
        self.assertEqual(status, 403)
        self.assertEqual(self.radar.read_outcomes(), [])

    def test_a_write_that_is_not_json_is_refused(self):
        status, _ = self.call("POST", "/api/mark", {"name": "owner/repo1", "mark": "useful"},
                              {"Content-Type": "text/plain", "X-GitRadar-Studio": "tok"})
        self.assertEqual(status, 415)

    def test_a_mark_through_the_server(self):
        status, body = self.call("POST", "/api/mark", {"name": "owner/repo1", "mark": "useful"},
                                 {"Content-Type": "application/json", "X-GitRadar-Studio": "tok"})
        self.assertEqual(status, 200, body)
        self.assertEqual(json.loads(body)["marks"]["count"], 1)

    def test_the_arrangement_through_the_server(self):
        status, _ = self.call("PUT", "/api/state", {"tourDone": True},
                              {"Content-Type": "application/json", "X-GitRadar-Studio": "tok"})
        self.assertEqual(status, 200)
        status, body = self.call("GET", "/api/state", headers={"X-GitRadar-Studio": "tok"})
        self.assertEqual(json.loads(body)["studio"], {"tourDone": True})

    def test_reads_of_private_data_need_the_token_too(self):
        status, _ = self.call("GET", "/api/data")
        self.assertEqual(status, 403)


class MarkdownTests(unittest.TestCase):
    def setUp(self):
        self.module = load_module("studio_md", STUDIO, argv=[STUDIO], testcase=self)

    def test_text_is_escaped_before_it_is_shaped(self):
        html = self.module.markdown_to_html("A <script>x</script> and **bold** [link](https://a.example)")
        self.assertIn("&lt;script&gt;", html)
        self.assertIn("<strong>bold</strong>", html)
        self.assertIn('href="https://a.example"', html)

    def test_only_web_links_become_links(self):
        self.assertNotIn("href", self.module.markdown_to_html("[x](javascript:alert(1))"))


if __name__ == "__main__":
    unittest.main()
