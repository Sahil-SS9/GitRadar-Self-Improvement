"""The registries lane: Hacker News, crates.io and npm, beside GitHub's own search.

Many small projects are announced on Hacker News or published to a package
registry long before GitHub's search ranks them. The lane asks those places
with the same terms the GitHub searches use and keeps only GitHub repositories
they point at. Proved three ways: on real recorded answers, through main() with
every host faked, and with the lane switched off (the default).
"""

import importlib.util
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
import urllib.error
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

from test_gitradar import ROOT, load_module
from test_idea_check_live import FakeGitHub

INDEX = "scripts/gitradar-index.py"
FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")


def load_registries():
    spec = importlib.util.spec_from_file_location(
        "registries_real", os.path.join(ROOT, "scripts", "gitradar-registries.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def fixture(name):
    with open(os.path.join(FIXTURES, f"registry-{name}.json"), encoding="utf-8") as handle:
        return handle.read()


class Answer:
    def __init__(self, body, status=200):
        self.status = status
        self.body = body.encode() if isinstance(body, str) else body

    def read(self):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *rest):
        return None


class RecordedAnswerTests(unittest.TestCase):
    """The parsers on bytes the real services sent, not on hand-built dicts."""

    def setUp(self):
        self.reg = load_registries()

    def test_hacker_news_keeps_only_stories_that_link_a_repository(self):
        rows = self.reg.rows_from("hackernews", fixture("hn"))
        names = [row["full_name"] for row in rows]
        self.assertEqual(names, ["daniel31x13/link-warden", "kanishka-linux/reminiscence"])
        self.assertTrue(all(row["sources"] == "hacker news" for row in rows))

    def test_crates_keeps_github_repositories_and_drops_other_forges(self):
        rows = self.reg.rows_from("crates", fixture("crates"))
        names = [row["full_name"] for row in rows]
        self.assertIn("yingkitw/bookmark", names)
        self.assertIn("eolu/tree-space", names)            # trailing slash
        self.assertIn("dhth/bmm", names)
        self.assertNotIn("abrenneke/jj-vine", names)        # codeberg, not github
        self.assertTrue(all(row["sources"] == "crates.io" for row in rows))
        bmm = next(row for row in rows if row["full_name"] == "dhth/bmm")
        self.assertTrue(bmm["description"])

    def test_npm_reads_git_plus_https_repository_links(self):
        rows = self.reg.rows_from("npm", fixture("npm"))
        names = [row["full_name"] for row in rows]
        self.assertIn("archiverjs/node-zip-stream", names)
        self.assertIn("xhmikosr/archive-type", names)
        self.assertEqual(len(names), len(set(names)), "a repo appears once per answer")
        self.assertTrue(all(row["sources"] == "npm" for row in rows))

    def test_a_page_that_is_not_a_repository_is_dropped(self):
        for url in ("https://github.com/topics/bookmarks", "https://github.com/acme",
                    "https://github.com/acme/tool/issues/4", "https://gist.github.com/a/b",
                    "https://example.com/acme/tool", ""):
            with self.subTest(url=url):
                self.assertIsNone(self.reg.repo_of(url))
        self.assertEqual(self.reg.repo_of("git+https://github.com/Acme/Tool.git"), "acme/tool")
        self.assertEqual(self.reg.repo_of("git://github.com/acme/tool"), "acme/tool")
        self.assertEqual(self.reg.repo_of("https://github.com/acme/tool/tree/main"), "acme/tool")

    def test_an_answer_that_is_not_json_is_a_failure_not_an_empty_list(self):
        with self.assertRaises(self.reg.RegistryFailed):
            self.reg.rows_from("npm", "<html>gateway timeout</html>")


class FakeRegistries:
    """All three services at once, each answering from its recorded fixture."""

    def __init__(self, fail=(), bodies=None):
        self.fail = set(fail)
        self.bodies = bodies or {}
        self.calls = []

    def __call__(self, request, timeout=None):
        url = request.full_url if hasattr(request, "full_url") else str(request)
        headers = {name.lower(): value for name, value in dict(request.headers).items()}
        self.calls.append((url, headers))
        for host, name in (("hn.algolia.com", "hn"), ("crates.io", "crates"),
                           ("registry.npmjs.org", "npm")):
            if host in url:
                if name in self.fail:
                    raise urllib.error.HTTPError(url, 503, "unavailable", {}, None)
                return Answer(self.bodies.get(name, fixture(name)))
        raise AssertionError(f"unexpected host: {url}")


class LaneCase(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="gitradar-registries-")
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.settings = os.path.join(self.folder, "settings.json")
        with open(ROOT / "config" / "settings.example.json", encoding="utf-8") as handle:
            settings = json.load(handle)
        settings["paths"] = {"data_dir": os.path.join(self.folder, "data"),
                             "output_dir": os.path.join(self.folder, "out")}
        settings["index"] = {"db_path": os.path.join(self.folder, "index.sqlite")}
        settings["meaning"] = {"enabled": False}
        settings["phrases"] = {"enabled": False}
        self.base = settings
        os.makedirs(os.path.join(self.folder, "data"), exist_ok=True)
        env = mock.patch.dict(os.environ, {"GITHUB_TOKEN": "invented-test-value"})
        env.start()
        self.addCleanup(env.stop)

    def write(self, registries=None):
        settings = dict(self.base)
        if registries is not None:
            settings["registries"] = registries
        with open(self.settings, "w", encoding="utf-8") as handle:
            json.dump(settings, handle)
        self.module = load_module("registries_probe", INDEX,
                                  argv=["probe", "--settings", self.settings])
        self.module.write_index(os.path.join(self.folder, "index.sqlite"), {}, [], embedder=None)

    def run_main(self, registries, idea="keep a copy of every page I bookmark"):
        github = FakeGitHub(search=(200, {"items": [], "total_count": 0}))
        out, err = io.StringIO(), io.StringIO()

        def opener(request, timeout=None):
            url = request.full_url if hasattr(request, "full_url") else str(request)
            if "api.github.com" in url:
                return github(request, timeout=timeout)
            return registries(request, timeout=timeout)

        with mock.patch("urllib.request.urlopen", opener), \
             mock.patch.object(sys, "argv", [str(ROOT / INDEX), "--settings", self.settings]), \
             redirect_stdout(out), redirect_stderr(err):
            code = self.module.main([str(ROOT / INDEX), "idea-check", idea, "--json",
                                     "--settings", self.settings])
        self.assertEqual(code, 0, err.getvalue())
        return json.loads(out.getvalue())


def lane(answer, name):
    return next(line for line in answer["lanes"] if line["lane"] == name)


def shown(answer):
    parts = answer["parts"]
    return [row["full_name"] for key in ("exists", "dead", "unchecked")
            for row in parts[key]] + [row["full_name"] for row in parts["already_ours"]["repos"]]


ON = {"enabled": True, "sources": "hackernews, crates, npm", "max_searches": 3,
      "timeout": 5, "limit": 20, "workers": 3}


class RegistriesLaneTests(LaneCase):
    def test_off_by_default_asks_nobody_and_says_off(self):
        self.write()
        registries = FakeRegistries()
        answer = self.run_main(registries)
        self.assertEqual(registries.calls, [])
        self.assertEqual(lane(answer, "registries")["state"], "off")

    def test_a_repo_only_a_registry_found_reaches_the_shown_rows(self):
        self.write(ON)
        answer = self.run_main(FakeRegistries())
        names = shown(answer)
        self.assertIn("dhth/bmm", names)                       # crates.io only
        self.assertIn("kanishka-linux/reminiscence", names)    # hacker news only
        row = next(row for key in ("exists", "dead", "unchecked") for row in answer["parts"][key]
                   if row["full_name"] == "dhth/bmm")
        self.assertIn("crates.io", row["sources"])
        self.assertNotIn("live search", row["sources"])     # GitHub's search never found it
        line = lane(answer, "registries")
        self.assertEqual(line["state"], "ok", line)
        self.assertGreater(line["rows"], 0)
        # Phrases are off here, so the idea goes as one term: one call per service.
        self.assertEqual(line["searches"], 3)

    def test_one_service_down_reads_partial_and_keeps_the_others(self):
        self.write(ON)
        answer = self.run_main(FakeRegistries(fail={"npm"}))
        line = lane(answer, "registries")
        self.assertEqual(line["state"], "partial", line)
        self.assertIn("npm", line["detail"])
        self.assertIn("dhth/bmm", shown(answer))

    def test_every_service_down_reads_failed_never_ok(self):
        self.write(ON)
        answer = self.run_main(FakeRegistries(fail={"hn", "crates", "npm"}))
        line = lane(answer, "registries")
        self.assertEqual(line["state"], "failed", line)
        self.assertEqual(line["rows"], 0)

    def test_only_the_named_services_are_asked(self):
        self.write(dict(ON, sources="crates"))
        registries = FakeRegistries()
        self.run_main(registries)
        hosts = {url.split("/")[2] for url, _ in registries.calls}
        self.assertEqual(hosts, {"crates.io"})

    def test_every_call_names_itself_and_carries_no_credential(self):
        self.write(ON)
        registries = FakeRegistries()
        self.run_main(registries)
        self.assertTrue(registries.calls)
        for url, headers in registries.calls:
            with self.subTest(url=url):
                self.assertIn("gitradar", headers.get("user-agent", "").lower())
                self.assertNotIn("authorization", headers)

    def test_an_unknown_service_name_is_refused_at_settings(self):
        self.write(dict(ON, sources="crates, pypi-typo"))
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "argv", [str(ROOT / INDEX), "--settings", self.settings]), \
             redirect_stdout(out), redirect_stderr(err):
            code = self.module.main([str(ROOT / INDEX), "idea-check", "an idea", "--json",
                                     "--settings", self.settings])
        self.assertNotEqual(code, 0)
        self.assertIn("pypi-typo", err.getvalue())


class CapTests(LaneCase):
    """registries.max_searches caps the terms; each term asks every named service once."""

    def test_only_the_first_terms_are_asked(self):
        self.write(ON)
        asked = []

        def searcher(query, timeout=None):
            asked.append(query)
            return [], {"state": "ok", "detail": "",
                        "sources": {"crates": {"state": "ok", "detail": ""}}}

        answer = self.module.run_idea_check(
            "an idea", self.module.datetime(2026, 12, 10, 12, 0, tzinfo=self.module.timezone.utc),
            False, [], [], lambda query, timeout=None: ([], {"state": "ok"}), lambda *a, **k: None,
            queries=["one", "two", "three", "four", "five"],
            registry_searcher=searcher, registry_max=2, registry_workers=2,
            registry_sources=["crates"])
        self.assertEqual(sorted(asked), ["one", "two"])
        self.assertEqual(lane(answer, "registries")["searches"], 2)


class PacingTests(unittest.TestCase):
    """crates.io asks crawlers for at most one request a second; the lane keeps to it."""

    def test_npm_calls_are_spaced_too(self):
        reg = load_registries()
        moments = []
        clock = {"now": 0.0}
        lanes = reg.Registries(["npm"], timeout=5, limit=10,
                               opener=lambda request, timeout=None: moments.append(clock["now"]) or
                               Answer(fixture("npm")),
                               stopwatch=lambda: clock["now"],
                               sleeper=lambda s: clock.__setitem__("now", clock["now"] + s))
        for term in ("bookmark", "archive", "page copy"):
            lanes.search(term, timeout=10)
        gaps = [later - earlier for earlier, later in zip(moments, moments[1:])]
        self.assertTrue(gaps and all(gap >= 0.5 for gap in gaps), gaps)

    def test_crates_calls_are_a_second_apart_even_from_parallel_searches(self):
        reg = load_registries()
        moments = []
        clock = {"now": 0.0}

        def stopwatch():
            return clock["now"]

        def sleeper(seconds):
            clock["now"] += seconds

        def opener(request, timeout=None):
            moments.append(clock["now"])
            return Answer(fixture("crates"))

        lanes = reg.Registries(["crates"], timeout=5, limit=10, opener=opener,
                               stopwatch=stopwatch, sleeper=sleeper)
        for term in ("bookmark", "archive", "page copy"):
            lanes.search(term, timeout=10)
        gaps = [later - earlier for earlier, later in zip(moments, moments[1:])]
        self.assertEqual(len(moments), 3)
        self.assertTrue(all(gap >= 1.0 for gap in gaps), gaps)

    def test_a_call_whose_turn_comes_after_its_timeout_is_not_sent(self):
        reg = load_registries()
        clock = {"now": 0.0}
        sent = []
        lanes = reg.Registries(["crates"], timeout=5, limit=10,
                               opener=lambda request, timeout=None: sent.append(1) or
                               Answer(fixture("crates")),
                               stopwatch=lambda: clock["now"],
                               sleeper=lambda s: clock.__setitem__("now", clock["now"] + s))
        lanes.search("first", timeout=10)
        rows, outcome = lanes.search("second", timeout=0.5)     # its turn is a second away
        self.assertEqual(len(sent), 1)
        self.assertEqual(rows, [])
        self.assertEqual(outcome["sources"]["crates"]["state"], "stopped")


if __name__ == "__main__":
    unittest.main()
