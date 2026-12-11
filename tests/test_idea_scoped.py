"""Scoped searches: the same first terms asked again, limited to small and recently pushed repos.

On an unqualified best-match search a two-star repo that is exactly the idea sits below a hundred
popular repos that share its words. Asking again with `stars:0..N pushed:>DATE` brings that population
to the surface. Proved through main() with GitHub faked: the qualifier, the date, the count, the
default, switching it off, and that the other lanes never receive a qualified term.
"""

import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from unittest import mock

from test_gitradar import ROOT, load_module
from test_idea_check_live import FakeGitHub

INDEX = "scripts/gitradar-index.py"


class ScopedCase(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="gitradar-scoped-")
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.settings = os.path.join(self.folder, "settings.json")
        with open(ROOT / "config" / "settings.example.json", encoding="utf-8") as handle:
            self.base = json.load(handle)
        self.base["paths"] = {"data_dir": os.path.join(self.folder, "data"),
                              "output_dir": os.path.join(self.folder, "out")}
        self.base["index"] = {"db_path": os.path.join(self.folder, "index.sqlite")}
        self.base["meaning"] = {"enabled": False}
        self.base["phrases"] = {"enabled": False}
        os.makedirs(os.path.join(self.folder, "data"), exist_ok=True)
        env = mock.patch.dict(os.environ, {"GITHUB_TOKEN": "invented-test-value"})
        env.start()
        self.addCleanup(env.stop)

    def run_main(self, fake=None, idea="keep a copy of every page I bookmark", **groups):
        settings = json.loads(json.dumps(self.base))
        for group, values in groups.items():
            settings.setdefault(group, {}).update(values)
        with open(self.settings, "w", encoding="utf-8") as handle:
            json.dump(settings, handle)
        self.module = load_module("scoped_probe", INDEX, argv=["probe", "--settings", self.settings])
        self.module.write_index(os.path.join(self.folder, "index.sqlite"), {}, [], embedder=None)
        fake = fake or FakeGitHub(search=(200, {"items": [], "total_count": 0}))
        out, err = io.StringIO(), io.StringIO()
        with mock.patch("urllib.request.urlopen", fake), \
             mock.patch.object(sys, "argv", [str(ROOT / INDEX), "--settings", self.settings]), \
             redirect_stdout(out), redirect_stderr(err):
            code = self.module.main([str(ROOT / INDEX), "idea-check", idea, "--json",
                                     "--settings", self.settings])
        self.assertEqual(code, 0, err.getvalue())
        return json.loads(out.getvalue()), fake


class ScopedTests(ScopedCase):
    def test_it_is_off_unless_the_settings_turn_it_on(self):
        answer, github = self.run_main()
        self.assertFalse([q for q in github.queries() if "stars:" in q or "pushed:" in q])

    def test_the_first_terms_are_asked_again_for_small_recent_repos(self):
        answer, github = self.run_main(github={"scoped_searches": 3})
        queries = github.queries()
        scoped = [q for q in queries if "stars:0.." in q]
        plain = [q for q in queries if "stars:0.." not in q]
        self.assertTrue(plain)
        self.assertEqual(len(scoped), min(3, len(plain)))
        for plain_term, scoped_term in zip(plain, scoped):
            self.assertTrue(scoped_term.startswith(plain_term + " "), (plain_term, scoped_term))
            self.assertIn("stars:0..200", scoped_term)
            self.assertRegex(scoped_term, r"pushed:>\d{4}-\d{2}-\d{2}$")

    def test_the_date_is_a_window_back_from_today_not_a_fixed_day(self):
        answer, github = self.run_main(github={"scoped_searches": 1, "scoped_months": 6})
        term = next(q for q in github.queries() if "pushed:>" in q)
        day = datetime.strptime(term.rsplit("pushed:>", 1)[1], "%Y-%m-%d").replace(tzinfo=timezone.utc)
        age = (datetime.now(timezone.utc) - day).days
        self.assertTrue(175 <= age <= 190, age)

    def test_the_star_ceiling_and_count_come_from_the_settings(self):
        answer, github = self.run_main(github={"scoped_searches": 2, "scoped_max_stars": 50})
        scoped = [q for q in github.queries() if "stars:0.." in q]
        self.assertLessEqual(len(scoped), 2)
        self.assertTrue(scoped and all("stars:0..50 " in q for q in scoped), scoped)

    def test_zero_switches_it_off(self):
        answer, github = self.run_main(github={"scoped_searches": 0})
        self.assertFalse([q for q in github.queries() if "stars:" in q])

    def test_a_scoped_find_reaches_the_shown_rows(self):
        def search(url):
            from urllib.parse import parse_qs, urlsplit
            q = parse_qs(urlsplit(url).query)["q"][0]
            if "stars:0.." in q:
                return 200, {"items": [{"full_name": "tiny/exact-thing", "description": "keep pages",
                                        "stargazers_count": 2}], "total_count": 1}
            return 200, {"items": [], "total_count": 0}

        class Routed(FakeGitHub):
            def __call__(self, request, timeout=None):
                url = request.full_url if hasattr(request, "full_url") else request
                if "/search/repositories" in url:
                    self.search = search(url)
                return super().__call__(request, timeout=timeout)

        answer, _ = self.run_main(fake=Routed(), github={"scoped_searches": 3})
        shown = [row["full_name"] for key in ("exists", "dead", "unchecked")
                 for row in answer["parts"][key]]
        self.assertIn("tiny/exact-thing", shown)

    def test_the_registries_never_receive_a_qualified_term(self):
        asked = []

        class Registry:
            sources = ["crates"]

            def search(self, query, timeout=None):
                asked.append(query)
                return [], {"state": "ok", "detail": "", "sources": {"crates": {"state": "ok"}}}

        self.run_main(github={"scoped_searches": 3})     # builds self.module and the settings
        original = self.module.open_registries
        self.module.open_registries = lambda settings: Registry()
        try:
            out, err = io.StringIO(), io.StringIO()
            github = FakeGitHub(search=(200, {"items": [], "total_count": 0}))
            with mock.patch("urllib.request.urlopen", github), \
                 mock.patch.object(sys, "argv", [str(ROOT / INDEX), "--settings", self.settings]), \
                 redirect_stdout(out), redirect_stderr(err):
                self.module.main([str(ROOT / INDEX), "idea-check", "keep a copy of every page",
                                  "--json", "--settings", self.settings])
        finally:
            self.module.open_registries = original
        self.assertTrue(asked)
        self.assertFalse([q for q in asked if "stars:" in q or "pushed:" in q], asked)


if __name__ == "__main__":
    unittest.main()
