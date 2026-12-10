"""Every lane says what it did, including the ones that did nothing."""

import io
import json
import os
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

from test_gitradar import ROOT, load_module
from test_idea_check_live import FakeGitHub, item

INDEX = "scripts/gitradar-index.py"


class LaneCase(unittest.TestCase):
    def setUp(self):
        import shutil
        import tempfile
        self.folder = tempfile.mkdtemp(prefix="gitradar-lanes-")
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.settings = os.path.join(self.folder, "settings.json")
        with open(ROOT / "config" / "settings.example.json", encoding="utf-8") as handle:
            settings = json.load(handle)
        settings["paths"] = {"data_dir": os.path.join(self.folder, "data"),
                             "output_dir": os.path.join(self.folder, "out")}
        settings["index"] = {"db_path": os.path.join(self.folder, "index.sqlite")}
        settings["meaning"] = {"enabled": False}
        settings["phrases"] = {"enabled": False}
        settings["meaning"] = {"enabled": False}
        settings["web"] = {"enabled": False}
        json.dump(settings, open(self.settings, "w", encoding="utf-8"))
        os.makedirs(os.path.join(self.folder, "data"), exist_ok=True)
        with mock.patch.dict(os.environ, {"GITHUB_TOKEN": "invented-test-value"}):
            self.module = load_module("lanes_probe", INDEX,
                                      argv=["probe", "--settings", self.settings])
        self.module.write_index(os.path.join(self.folder, "index.sqlite"), {}, [], embedder=None)

    def seed(self):
        import sqlite3
        conn = sqlite3.connect(os.path.join(self.folder, "index.sqlite"))
        conn.execute("INSERT INTO repos (full_name, display_name, description, topics, stars, sources)"
                     " VALUES ('acme/tool','acme/tool','a filesystem for local notes','',3,'catalog')")
        conn.execute("INSERT INTO items_fts (kind, key, name, body) VALUES "
                     "('repo','acme/tool','acme/tool','a filesystem for local notes')")
        conn.commit()
        conn.close()

    def run_main(self, github=None, as_json=True, idea="a filesystem for local notes"):
        self.seed()
        github = github or FakeGitHub(search=(200, {"items": [item("acme/tool")], "total_count": 1}))

        def labeller(name, at, token=None):
            return {"state": "active", "detail": "", "description": "", "stars": 3, "sources": "catalog"}

        out, err = io.StringIO(), io.StringIO()
        args = ["--json"] if as_json else []
        with mock.patch.object(sys, "argv", [str(ROOT / INDEX), "--settings", self.settings]), \
             mock.patch.object(self.module, "label_one", labeller), \
             mock.patch("urllib.request.urlopen", github), \
             redirect_stdout(out), redirect_stderr(err):
            code = self.module.main([str(ROOT / INDEX), "idea-check", idea, *args,
                                     "--settings", self.settings])
        self.assertEqual(code, 0, err.getvalue())
        return (json.loads(out.getvalue()) if as_json else out.getvalue()), github


class LaneStatusTests(LaneCase):
    def test_every_lane_has_a_state_and_none_is_missing(self):
        answer, _ = self.run_main()
        lanes = {lane["lane"]: lane for lane in answer["lanes"]}
        self.assertEqual(set(lanes),
                         {"index", "meaning", "phrases", "ranking", "github", "web", "registries", "judge"})
        for lane in lanes.values():
            self.assertTrue(lane["state"], lane)
            self.assertIn("detail", lane)

    def test_a_lane_that_was_not_used_says_so_rather_than_looking_green(self):
        answer, _ = self.run_main()
        lanes = {lane["lane"]: lane for lane in answer["lanes"]}
        self.assertEqual(lanes["meaning"]["state"], "off")
        self.assertEqual(lanes["phrases"]["state"], "off")
        self.assertEqual(lanes["ranking"]["state"], "off")
        self.assertEqual(lanes["web"]["state"], "off")

    def test_a_refused_github_search_is_never_reported_as_ok(self):
        github = FakeGitHub(search=(403, {"message": "rate limited"}))
        answer, _ = self.run_main(github=github)
        lane = {lane["lane"]: lane for lane in answer["lanes"]}["github"]
        self.assertEqual(lane["state"], "refused")
        self.assertNotEqual(lane["state"], "ok")

    def test_a_lane_that_answered_but_found_nothing_is_empty_not_ok(self):
        empty = FakeGitHub(search=(200, {"items": [], "total_count": 0}))
        answer, _ = self.run_main(github=empty,
                                  idea="a filesystem for local notes")
        lane = {lane["lane"]: lane for lane in answer["lanes"]}["github"]
        self.assertEqual(lane["state"], "empty", lane)
        self.assertTrue(lane["searches"], lane)

    def test_the_web_lane_reports_its_searches_and_its_rows(self):
        settings = json.load(open(self.settings, encoding="utf-8"))
        settings["web"] = {"enabled": False}
        json.dump(settings, open(self.settings, "w", encoding="utf-8"))
        answer, _ = self.run_main()
        lane = {lane["lane"]: lane for lane in answer["lanes"]}["web"]
        self.assertIn("searches", lane, lane)
        self.assertIn("rows", lane, lane)
        self.assertEqual(lane["rows"], 0)
        self.assertEqual(lane["state"], "off")

    def test_a_web_lane_that_answered_with_no_repositories_says_empty(self):
        from test_idea_web import FakeMCP
        settings = json.load(open(self.settings, encoding="utf-8"))
        settings["web"] = {"enabled": True, "url": "http://127.0.0.1:8088/mcp",
                           "token_env": "GITRADAR_LANES_TOKEN", "timeout": 5,
                           "max_searches": 5, "limit": 10}
        json.dump(settings, open(self.settings, "w", encoding="utf-8"))
        env = mock.patch.dict(os.environ, {"GITHUB_TOKEN": "invented-test-value",
                                           "GITRADAR_LANES_TOKEN": "invented"})
        env.start()
        self.addCleanup(env.stop)
        with mock.patch.dict(os.environ, {"GITHUB_TOKEN": "invented-test-value",
                                          "GITRADAR_LANES_TOKEN": "invented"}):
            module = load_module("lanes_probe_web", INDEX,
                                 argv=["probe", "--settings", self.settings])
        mcp = FakeMCP(results=[])
        github = FakeGitHub(search=(200, {"items": [], "total_count": 0}))

        def opener(request, timeout=None):
            url = request.full_url if hasattr(request, "full_url") else str(request)
            return mcp(request, timeout=timeout) if "8088" in url else github(request, timeout=timeout)

        self.seed()
        out = io.StringIO()
        with mock.patch("urllib.request.urlopen", opener), \
             mock.patch.object(module, "label_one", lambda name, at, token=None: {"state": "active",
                                                                                  "detail": "",
                                                                                  "description": "",
                                                                                  "stars": 1,
                                                                                  "sources": "catalog"}), \
             mock.patch.object(sys, "argv", [str(ROOT / INDEX), "--settings", self.settings]), \
             redirect_stdout(out):
            code = module.main([str(ROOT / INDEX), "idea-check", "a filesystem for local notes",
                                "--json", "--settings", self.settings])
        self.assertEqual(code, 0)
        answer = json.loads(out.getvalue())
        lane = {lane["lane"]: lane for lane in answer["lanes"]}["web"]
        self.assertEqual(lane["state"], "empty", lane)
        self.assertTrue(lane["searches"], lane)
        self.assertEqual(lane["rows"], 0, lane)

    def test_the_markdown_carries_one_line_per_lane(self):
        text, _ = self.run_main(as_json=False)
        for name in ("index", "meaning", "ranking", "github", "web"):
            self.assertRegex(text, rf"(?m)^- {name}: ", f"no lane line for {name}")

    def test_a_skipped_search_carries_the_reason_in_the_lane_line(self):
        self.module.busy_window = lambda now: (now, now)
        text, github = self.run_main(as_json=False)
        self.assertIn("skipped", text)
        self.assertIn("busy window", text)


if __name__ == "__main__":
    unittest.main()
