"""GitRadar Studio: the local page's server, its live data and every write it makes.

Proved against a throwaway folder that holds the same kinds of files the real install reads: a daily
radar run, run folders, library pages, idea briefs. Writes are proved by reading the files back:
marks through the radar's outcome recorder, the arrangement in the studio file. The idea check is
proved with a stand-in command, so no test reaches GitHub or a model.
"""

import http.client
import io
import json
from datetime import date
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
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from test_gitradar import ROOT, load_module

STUDIO = "scripts/gitradar-studio.py"


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)


BRIEF = """# Hermes Prism \u2014 Idea brief

**Product direction:** Contextual visual selection  \n**Status:** Confirmed concept  \n**Prepared:** 2 December 2026

## 1. Product concept

Prism selects what is on screen. It then offers actions.

**Problem:** Information is trapped in apps.

**Positioning:** Unlike Lantern, Prism starts from what you select.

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
        write(os.path.join(self.ideas, "07-hermes-prism-idea.md"), BRIEF)
        write(os.path.join(self.ideas, "05-hermes-lantern-idea.md"), BRIEF.replace("Prism", "Lantern"))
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
        self.assertEqual(data["now"], date.today().isoformat())  # the run's day and the real day can differ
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
        prism = ideas["prism"]
        self.assertEqual((prism["title"], prism["short"]), ("Hermes Prism", "Prism"))
        self.assertEqual(prism["problem"], "Information is trapped in apps.")
        self.assertEqual(prism["pitch"], "Prism selects what is on screen.")
        self.assertEqual([m["when"] for m in prism["milestones"]], ["Week 1", "Week 2"])
        self.assertEqual(prism["shares"], ["lantern"])
        self.assertIn("<table>", prism["briefHtml"])
        self.assertIn("<code>capture_region</code>", prism["briefHtml"])

    def test_interest_words_are_counted_against_today(self):
        interest = self.studio.data()["interests"][0]
        self.assertEqual(interest["word"], "agent")
        self.assertEqual(len(interest["finds"]), 40)

    def test_a_missing_score_file_is_unknown_not_zero(self):
        self.assertIsNone(self.studio.data()["score"]["latest"])

    def test_the_weekly_exam_logs_give_the_score_and_its_history(self):
        logs = os.path.join(self.root, "exam-weekly")
        write(os.path.join(logs, "exam-20261202.log"), "SCORE exam4: 6/89\nIDEAS exam4: 8/29 gating ideas (bar 21); x\n")
        write(os.path.join(logs, "exam-20261209.log"), "IDEAS exam4: 7/29 gating ideas strict(checked); shown-anywhere 7/29 (bar 21); y\n")
        write(os.path.join(logs, "exam-20261210.log"), "NOT RUN - the exam seal does not check\n")
        write(os.path.join(logs, "notes.txt"), "IDEAS exam4: 29/29 (bar 21)\n")
        score = self.module.read_score(logs)
        self.assertEqual((score["latest"], score["outOf"], score["pass_"]), (7, 29, 21))
        self.assertEqual([h["found"] for h in score["history"]], [8, 7])
        self.assertIn("2026-12-09", score["source"])

    def test_a_score_file_in_json_is_read_too(self):
        path = os.path.join(self.root, "score.json")
        write(path, json.dumps({"found": 12, "out_of": 29, "bar": 21}))
        self.assertEqual(self.module.read_score(path)["latest"], 12)
        write(path, "{not json")
        self.assertIsNone(self.module.read_score(path)["latest"])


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
        self.studio.save_state({"ideaOrder": ["prism", "lantern"], "marks": {"x/y": {"m": "useful"}}})
        path = os.path.join(self.root, "studio.json")
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        with open(path, encoding="utf-8") as handle:
            doc = json.load(handle)
        self.assertEqual(doc["studio"], {"ideaOrder": ["prism", "lantern"]})

    def test_saving_the_arrangement_keeps_evidence_and_checks(self):
        self.studio.save_check(self.module.check_record(SAMPLE_ANSWER, "screen selection", "prism", "2026-12-11"))
        self.studio.save_state({"ideaOrder": ["lantern", "prism"]})
        data = self.studio.data()
        prism = next(i for i in data["ideas"] if i["id"] == "prism")
        self.assertTrue(prism["checked"])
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
        record = self.module.check_record(SAMPLE_ANSWER, "screen selection", "prism", "2026-12-11")
        self.assertEqual([l["state"] for l in record["lanes"]], ["ok", "off"])
        self.assertEqual(record["lanes"][1]["consequence"], "Products that are not on GitHub were not looked for.")
        rels = [(e["rel"], e["name"], e["inLibrary"]) for e in record["evidence"]]
        self.assertEqual(rels[:3], [("exists", "a/one", True), ("build", "c/mine", True), ("notes", "b/old", False)])
        self.assertEqual(rels[3][0], "asking")
        self.assertNotIn("\u2014", record["evidence"][0]["why"])

    def test_a_new_check_replaces_only_the_old_checks_rows(self):
        state = {"evidence": {"prism": [{"id": "mine", "rel": "notes", "origin": "owner"}]}}
        with open(os.path.join(self.root, "studio.json"), "w", encoding="utf-8") as handle:
            json.dump(state, handle)
        record = self.module.check_record(SAMPLE_ANSWER, "screen selection", "prism", "2026-12-11")
        self.studio.save_check(record)
        self.studio.save_check(record)
        rows = self.studio.state()["evidence"]["prism"]
        self.assertEqual(sum(1 for r in rows if r.get("origin") == "check"), len(record["evidence"]))
        self.assertEqual(rows[0]["id"], "mine")

    def run_check(self, script):
        fake = os.path.join(self.root, "fake-check.py")
        write(fake, script)
        runner = self.module.CheckRunner(self.studio, self.settings_path, command=[sys.executable, fake])
        job = runner.start("screen selection", "prism")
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
        self.assertEqual(self.studio.state()["lastCheck"]["ideaId"], "prism")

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
        # The studio is on this machine; a proxy named in the environment must not be in the way.
        direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with direct.open(request, timeout=10) as answer:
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


class SandboxedPageTests(StudioCase):
    """Hermes Desktop shows the studio in a sandboxed frame: an opaque origin, whose calls arrive with
    `Origin: null`. Only the /api/ answers are opened to it; the page, which carries the token, never is."""

    def setUp(self):
        super().setUp()
        self.server = self.module.make_server(self.studio, 0, token="tok")
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def ask(self, method, path, headers=None, host=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            connection.request(method, path, headers={"Host": host or f"127.0.0.1:{self.port}", **(headers or {})})
            answer = connection.getresponse()
            answer.read()
            return answer.status, {k.lower(): v for k, v in answer.getheaders()}
        finally:
            connection.close()

    def test_the_pre_flight_for_an_api_call_is_answered(self):
        status, headers = self.ask("OPTIONS", "/api/mark", {"Origin": "null", "Access-Control-Request-Method": "POST"})
        self.assertEqual(status, 204)
        self.assertEqual(headers["access-control-allow-origin"], "null")
        self.assertIn("X-GitRadar-Studio", headers["access-control-allow-headers"])

    def test_an_api_answer_is_readable_by_the_sandboxed_page(self):
        status, headers = self.ask("GET", "/api/marks", {"Origin": "null", "X-GitRadar-Studio": "tok"})
        self.assertEqual(status, 200)
        self.assertEqual(headers["access-control-allow-origin"], "null")

    def test_the_page_that_carries_the_token_is_never_opened(self):
        status, headers = self.ask("GET", "/", {"Origin": "null"})
        self.assertEqual(status, 200)
        self.assertNotIn("access-control-allow-origin", headers)
        status, _ = self.ask("OPTIONS", "/", {"Origin": "null"})
        self.assertEqual(status, 404)

    def test_a_private_read_still_needs_the_token(self):
        status, _ = self.ask("GET", "/api/marks", {"Origin": "null"})
        self.assertEqual(status, 403)

    def test_no_other_origin_is_opened(self):
        for origin in ("https://example.com", "http://127.0.0.1:9999"):
            with self.subTest(origin=origin):
                _, headers = self.ask("GET", "/api/health", {"Origin": origin})
                self.assertNotIn("access-control-allow-origin", headers)
                status, _ = self.ask("OPTIONS", "/api/mark", {"Origin": origin})
                self.assertEqual(status, 404)

    def test_a_pre_flight_for_another_host_name_is_refused(self):
        status, _ = self.ask("OPTIONS", "/api/mark", {"Origin": "null"}, host="attacker.example")
        self.assertEqual(status, 421)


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


class SettingsEditTests(StudioCase):
    def setUp(self):
        super().setUp()
        self.radar_file = os.path.join(self.root, "radar-settings.json")
        with open(ROOT / "config" / "settings.example.json", encoding="utf-8") as handle:
            radar_doc = json.load(handle)
        radar_doc.pop("studio", None)
        radar_doc["scoring"]["relevance_words"] = {"high": ["agent"], "generic": ["cli"]}
        radar_doc.setdefault("lanes", {}).setdefault("match", {})["enabled"] = True
        radar_doc["lanes"].pop("small_new", None)  # an older radar file: this key is not in it
        with open(self.radar_file, "w", encoding="utf-8") as handle:
            json.dump(radar_doc, handle)
        self.studio.settings["studio.radar_settings_path"] = self.radar_file

    def radar_doc(self):
        with open(self.radar_file, encoding="utf-8") as handle:
            return json.load(handle)

    def test_interests_are_written_to_the_radars_file_with_a_backup(self):
        self.studio.edit_settings([{"key": "scoring.relevance_words.high", "value": ["agent", "wayland"]}])
        self.assertEqual(self.radar_doc()["scoring"]["relevance_words"]["high"], ["agent", "wayland"])
        backups = [f for f in os.listdir(self.root) if f.startswith("radar-settings.json.studio-bak-")]
        self.assertEqual(len(backups), 1)
        words = [i["word"] for i in self.studio.data()["interests"]]
        self.assertIn("wayland", words)

    def test_only_the_last_ten_backups_are_kept(self):
        for n in range(13):
            self.studio.edit_settings([{"key": "lanes.match.enabled", "value": n % 2 == 0}])
        backups = [f for f in os.listdir(self.root) if f.startswith("radar-settings.json.studio-bak-")]
        self.assertEqual(len(backups), 10)

    def test_a_key_the_radars_file_does_not_hold_is_refused(self):
        with self.assertRaises(self.module.StudioError) as caught:
            self.studio.edit_settings([{"key": "lanes.small_new.enabled", "value": True}])
        self.assertEqual(caught.exception.status, 409)
        self.assertNotIn("small_new", self.radar_doc()["lanes"])

    def test_a_missing_key_in_a_section_the_file_has_is_refused_too(self):
        doc = self.radar_doc()
        doc["lanes"].setdefault("catalogue", {}).pop("enabled", None)
        with open(self.radar_file, "w", encoding="utf-8") as handle:
            json.dump(doc, handle)
        with self.assertRaises(self.module.StudioError) as caught:
            self.studio.edit_settings([{"key": "lanes.catalogue.enabled", "value": True}])
        self.assertEqual(caught.exception.status, 409)
        self.assertNotIn("enabled", self.radar_doc()["lanes"]["catalogue"])

    def test_a_setting_not_on_the_list_or_a_bad_value_is_refused(self):
        for change in ({"key": "enrich.model", "value": "x"}, {"key": "lanes.match.enabled", "value": "yes"},
                       {"key": "scoring.relevance_words.high", "value": ["Agent"]},
                       {"key": "scoring.relevance_words.high", "value": ["a", "a"]}):
            with self.assertRaises(self.module.StudioError) as caught:
                self.studio.edit_settings([change])
            self.assertEqual(caught.exception.status, 400, change)

    def test_a_change_the_loader_refuses_never_reaches_the_file(self):
        before = self.radar_doc()
        self.studio.edit_settings([{"key": "scoring.relevance_words.generic", "value": []}])  # allowed
        with self.assertRaises(self.module.StudioError):
            self.module.edit_settings_file(self.radar, self.radar_file, [("http.user_agent", "")], may_add=False)
        self.assertEqual(self.radar_doc()["http"], before["http"])

    def test_the_studios_own_settings_change_and_are_read_again(self):
        self.studio.edit_settings([{"key": "demand.sources.hacker_news", "value": True}])
        with open(self.settings_path, encoding="utf-8") as handle:
            self.assertTrue(json.load(handle)["demand"]["sources"]["hacker_news"])
        self.assertTrue(self.studio.settings["demand.sources.hacker_news"])

    def test_without_the_radars_file_named_interests_cannot_change(self):
        self.studio.settings["studio.radar_settings_path"] = None
        with self.assertRaises(self.module.StudioError) as caught:
            self.studio.edit_settings([{"key": "lanes.match.enabled", "value": False}])
        self.assertEqual(caught.exception.status, 409)
        self.assertFalse(self.studio.data()["editable"]["radar"])


class IdeaWriteTests(StudioCase):
    def test_a_new_idea_is_a_new_brief_file(self):
        idea = self.studio.create_idea("Hermes Notebook", "Notes that write themselves.", "Notes go stale.")
        self.assertEqual(idea["id"], "notebook")
        self.assertEqual(idea["file"], "08-hermes-notebook-idea.md")
        self.assertEqual(idea["problem"], "Notes go stale.")
        self.assertIn("notebook", [i["id"] for i in self.studio.data()["ideas"]])

    def test_the_same_name_twice_is_refused(self):
        self.studio.create_idea("Hermes Notebook", "", "")
        with self.assertRaises(self.module.StudioError) as caught:
            self.studio.create_idea("Hermes Notebook", "", "")
        self.assertEqual(caught.exception.status, 409)

    def test_taking_an_idea_back_moves_it_aside(self):
        idea = self.studio.create_idea("Hermes Notebook", "x", "")
        self.studio.remove_idea(idea["id"])
        self.assertFalse(os.path.exists(os.path.join(self.ideas, idea["file"])))
        self.assertTrue(os.path.exists(os.path.join(self.ideas, ".removed", idea["file"])))

    def test_only_an_idea_made_here_can_be_taken_back(self):
        with self.assertRaises(self.module.StudioError) as caught:
            self.studio.remove_idea("prism")
        self.assertEqual(caught.exception.status, 409)
        self.assertTrue(os.path.exists(os.path.join(self.ideas, "07-hermes-prism-idea.md")))


class LibraryTests(StudioCase):
    def test_search_reaches_every_page_not_just_the_loaded_ones(self):
        self.module.LIBRARY_LOADED = 0
        pages = self.studio.library_search("agents")
        self.assertEqual([p["slug"] for p in pages], ["owner-repo1"])
        self.assertEqual(self.studio.library_search("x"), [])

    def test_a_merge_runs_the_library_tools_plan_approve_and_apply(self):
        calls = []

        def tool(*args):
            calls.append(args[0])
            if args[0] == "plan":
                out = args[args.index("--out") + 1]
                os.makedirs(out)
                with open(os.path.join(out, "plan.json"), "w", encoding="utf-8") as handle:
                    json.dump({"plan_id": "ab" * 32, "groups": [{"removed": ["repos/Owner-Dup.md"]}]}, handle)
                self.assertEqual(args[args.index("--keep") + 1], "owner-dup.md")
            return "applied 2 pages"

        self.studio._library_tool = tool
        answer = self.studio.merge_pages("owner-dup")
        self.assertEqual(calls, ["plan", "approve", "apply"])
        self.assertEqual(answer["removed"], ["Owner-Dup"])

    def test_a_refusal_from_the_real_library_tool_is_passed_on(self):
        with self.assertRaises(self.module.StudioError) as caught:
            self.studio.merge_pages("nobody-here")
        self.assertEqual(caught.exception.status, 409)

    def test_a_merge_the_tool_will_not_plan_says_why(self):
        def tool(*args):
            if args[0] == "plan":
                out = args[args.index("--out") + 1]
                os.makedirs(out)
                with open(os.path.join(out, "plan.json"), "w", encoding="utf-8") as handle:
                    json.dump({"plan_id": "cd" * 32, "groups": [], "review": [{"reason": "too_new"}]}, handle)
                return ""
            self.fail("nothing is approved or applied when nothing is planned")

        self.studio._library_tool = tool
        with self.assertRaises(self.module.StudioError) as caught:
            self.studio.merge_pages("owner-dup")
        self.assertIn("too_new", str(caught.exception))


class FakeAnswer(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class AgentTests(unittest.TestCase):
    def setUp(self):
        self.module = load_module("studio_agent", STUDIO, argv=[STUDIO], testcase=self)

    def agent(self, url="http://127.0.0.1:8642/v1/chat/completions"):
        return self.module.Agent({"studio.agent_url": url, "studio.agent_key_env": "K", "studio.agent_model": "m",
                                  "studio.agent_timeout": 5}, environ={"K": "secret"})

    def test_it_sends_the_question_and_scope_to_the_local_agent(self):
        seen = []

        def opener(request, timeout=None):
            seen.append((request.full_url, request.get_header("Authorization"), json.loads(request.data)))
            return FakeAnswer(json.dumps({"choices": [{"message": {"content": "Use **it** \u2014 now."}}]}).encode())

        answer = self.agent().ask("Is it good?", "Hermes Prism", {"idea": {"title": "Hermes Prism"}}, opener=opener)
        url, auth, body = seen[0]
        self.assertEqual((url, auth, body["model"]), ("http://127.0.0.1:8642/v1/chat/completions", "Bearer secret", "m"))
        self.assertIn("Hermes Prism", body["messages"][1]["content"])
        self.assertEqual(answer["html"], "<p>Use <strong>it</strong>, now.</p>")

    def test_a_remote_address_is_never_used(self):
        for url in ("https://api.example.com/v1/chat", "http://10.0.0.5/v1", "http://127.0.0.1@evil.example/v1"):
            with self.assertRaises(self.module.StudioError) as caught:
                self.agent(url).ask("q", "s", {}, opener=lambda *a, **k: self.fail("sent"))
            self.assertEqual(caught.exception.status, 503)

    def test_a_proxy_in_the_environment_is_not_used_for_the_local_agent(self):
        seen = []

        class Agent(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
                seen.append(self.path)
                raw = json.dumps({"choices": [{"message": {"content": "Hello."}}]}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        server = ThreadingHTTPServer(("127.0.0.1", 0), Agent)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        dead = "http://127.0.0.1:9"
        saved = {k: os.environ.get(k) for k in ("http_proxy", "HTTP_PROXY", "no_proxy", "NO_PROXY")}
        os.environ.update(http_proxy=dead, HTTP_PROXY=dead, no_proxy="", NO_PROXY="")
        try:
            answer = self.agent(f"http://127.0.0.1:{server.server_address[1]}/v1/chat/completions").ask("q", "s", {})
        finally:
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        self.assertEqual(answer["answer"], "Hello.")
        self.assertEqual(seen, ["/v1/chat/completions"])

    def test_not_set_up_says_so(self):
        agent = self.module.Agent({}, environ={})
        self.assertFalse(agent.status()["ready"])

    def test_a_failed_agent_is_an_error_not_an_answer(self):
        def opener(request, timeout=None):
            raise urllib.error.URLError("refused")
        with self.assertRaises(self.module.StudioError) as caught:
            self.agent().ask("q", "s", {}, opener=opener)
        self.assertEqual(caught.exception.status, 502)

    def test_send_to_build_returns_the_task_the_agent_filed(self):
        def opener(request, timeout=None):
            text = json.loads(request.data)["messages"][1]["content"]
            self.assertIn("Build: Hermes Prism", text)
            return FakeAnswer(json.dumps({"choices": [{"message": {"content": "Filed t_1a2b3c4d."}}]}).encode())
        task = self.agent().file_build({"title": "Hermes Prism", "file": "07.md"}, ["Spike"], opener=opener)
        self.assertEqual(task, "t_1a2b3c4d")

    def test_an_answer_with_no_task_id_is_not_a_filed_task(self):
        opener = lambda request, timeout=None: FakeAnswer(json.dumps({"choices": [{"message": {"content": "Sorry."}}]}).encode())
        with self.assertRaises(self.module.StudioError):
            self.agent().file_build({"title": "X"}, [], opener=opener)


if __name__ == "__main__":
    unittest.main()
