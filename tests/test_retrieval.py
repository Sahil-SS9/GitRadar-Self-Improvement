"""Finding first: more angles, more fields, a pool that is not capped at a hundred.

The exam's right answers were mostly absent from the candidate pool, and the pool
stopped at a hundred rows whatever the live lanes brought back. Two changes here:
each phrase is asked of the names and descriptions and of the READMEs as well (a
repo whose README describes the thing but whose description does not is otherwise
invisible), and every live row that comes back is reranked instead of being cut
to the index's hundred.
"""

import io
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from unittest import mock

from test_gitradar import ROOT, load_module

INDEX = "scripts/gitradar-index.py"


def item(name, description, stars=1):
    owner, repo = name.split("/")
    return {"full_name": name, "name": repo, "owner": {"login": owner},
            "description": description, "html_url": f"https://github.com/{name}",
            "stargazers_count": stars, "topics": [], "archived": False,
            "pushed_at": "2026-01-01T00:00:00Z", "created_at": "2025-01-01T00:00:00Z",
            "fork": False}


class RetrievalCase(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="gitradar-retrieval-")
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.settings = os.path.join(self.folder, "settings.json")
        with open(ROOT / "config" / "settings.example.json", encoding="utf-8") as handle:
            settings = json.load(handle)
        settings["paths"] = {"data_dir": os.path.join(self.folder, "data"),
                             "output_dir": os.path.join(self.folder, "out")}
        settings["index"] = {"db_path": os.path.join(self.folder, "index.sqlite")}
        settings["meaning"] = {"enabled": False}
        settings["phrases"] = {"enabled": True, "endpoint": "http://127.0.0.1:8091/v1/chat/completions",
                               "model": "auto", "timeout": 5}
        settings["rerank"] = {"enabled": False}
        settings["web"] = {"enabled": False}
        json.dump(settings, open(self.settings, "w", encoding="utf-8"))
        os.makedirs(os.path.join(self.folder, "data"), exist_ok=True)
        with mock.patch.dict(os.environ, {"GITHUB_TOKEN": "invented-test-value"}):
            self.module = load_module("retrieval", INDEX, argv=["probe", "--settings", self.settings])
        self.module.write_index(os.path.join(self.folder, "index.sqlite"), {}, [], embedder=None)

    def seed(self, count):
        conn = sqlite3.connect(os.path.join(self.folder, "index.sqlite"))
        for number in range(count):
            name = f"acme/index-{number:03d}"
            conn.execute("INSERT OR REPLACE INTO repos (full_name, display_name, description,"
                         " topics, stars, sources) VALUES (?,?,?,?,?,?)",
                         (name, name, "an index row", "", 1, "catalog"))
            conn.execute("INSERT INTO items_fts (kind, key, name, body) VALUES ('repo', ?, ?, ?)",
                         (name, name, "an index row"))
        conn.commit()
        conn.close()

    def run_main(self, ideas, rows, maker, index_rows=0):
        self.seed(index_rows)
        calls = []

        def searcher(radar, query, per_page=30):
            calls.append((query, per_page))
            return rows.get(query, []), {"state": "ok", "detail": ""}

        out = io.StringIO()
        with ExitStack() as stack:
            stack.enter_context(mock.patch.object(self.module, "search_github", searcher))
            stack.enter_context(mock.patch.object(self.module, "open_phrases", return_value=maker))
            stack.enter_context(mock.patch.object(sys, "argv",
                                                 [str(ROOT / INDEX), "--settings", self.settings]))
            stack.enter_context(redirect_stdout(out))
            stack.enter_context(redirect_stderr(io.StringIO()))
            code = self.module.main([str(ROOT / INDEX), "idea-check", ideas, "--json",
                                     "--settings", self.settings])
        self.assertEqual(code, 0, out.getvalue()[:800])
        self.calls = calls
        return json.loads(out.getvalue())


class Maker:
    """Stands in for the model, so the check never calls it."""

    def __init__(self, phrases=(), error=""):
        self.phrases = list(phrases)
        self.error = error

    def ask(self, idea):
        return {"keywords": [], "phrases": self.phrases}


class RetrievalTests(RetrievalCase):
    def test_the_phrases_take_turns_between_descriptions_and_readmes(self):
        """Thirty calls a minute means two seconds a call: both fields, half each."""
        phrases = ["one alpha", "two beta", "three gamma", "four delta"]
        self.run_main("local notes", {}, Maker(phrases))
        self.assertEqual(self.calls, [("one alpha", 30), ("two beta in:readme", 30),
                                      ("three gamma", 30), ("four delta in:readme", 30)])

    def test_a_repo_the_readme_search_finds_alone_still_reaches_the_answer(self):
        readme_only = item("acme/readme-only", "a tool")
        answer = self.run_main("local notes",
                               {"local notes in:readme": [readme_only]},
                               Maker(["first phrase", "local notes"]))
        shown = [row["full_name"].lower() for bucket in ("exists", "dead", "unchecked")
                 for row in answer["parts"][bucket]]
        self.assertIn("acme/readme-only", shown, shown)

    def test_the_live_pool_is_not_cut_at_the_index_hundred(self):
        self.seed(100)
        live = [item(f"acme/live-{number:02d}", "a notes index", stars=0) for number in range(60)]
        answer = self.run_main("local notes", {"local notes": live}, Maker(["local notes"]),
                              index_rows=100)
        self.assertEqual(answer["lanes"][3]["lane"], "phrases")
        shown = [row["full_name"].lower() for bucket in ("exists", "dead", "unchecked")
                 for row in answer["parts"][bucket]]
        self.assertTrue(any(name.startswith("acme/live-") for name in shown), shown[:25])
        self.assertGreaterEqual(len(shown), 20, shown)

    def test_the_phrase_prompt_asks_for_what_it_does_who_for_and_other_words(self):
        system = self.module.PHRASES_SYSTEM.lower()
        self.assertIn("what it does", system)
        self.assertIn("who it is for", system)
        self.assertIn("other words", system)

    def test_the_live_search_cap_covers_more_angles_than_before(self):
        self.assertGreaterEqual(self.module.LIVE_SEARCH_CAP, 8)

    def test_the_live_search_asks_for_best_match_not_most_stars(self):
        """Sorting by stars is how small and new repos sink before anyone reads them."""
        seen = []

        class Answer:
            def __enter__(self):
                return self

            def __exit__(self, *rest):
                return False

            def read(self):
                return b'{"items": [], "total_count": 0}'

        def urlopen(request, timeout=None):
            seen.append(request.full_url)
            return Answer()

        radar = mock.MagicMock()
        radar.gh_auth_token.return_value = "invented-test-value"
        radar.wait_for_rate_limit.return_value = None
        with mock.patch("urllib.request.urlopen", urlopen):
            self.module.search_github(radar, "notes index")
        self.assertTrue(seen)
        self.assertNotIn("sort=stars", seen[0], seen[0])
        self.assertIn("per_page=30", seen[0], seen[0])


if __name__ == "__main__":
    unittest.main()
