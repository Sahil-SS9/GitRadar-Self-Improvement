"""Rank the pool on what a repo is: the searches' votes, fused with meaning.

Measured on the last round: most right answers never reached the pool, and ranking
lost about one idea in ten. The pool is now three hundred rows - the index's own
candidates plus every search's - and each search's own order is a vote. Reciprocal
rank fusion (k=60) lifts what several searches agree on; the top of that pool is then
embedded and fused with the idea's meaning, so a repo whose description and topics are
the thing itself is not buried by the words it happens not to use.

The cross-encoder is gone: it read name and description as one line and cost a socket
round trip per batch for a score the meaning pass already gives.
"""

import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from unittest import mock

from test_gitradar import ROOT, load_module

INDEX = "scripts/gitradar-index.py"
DISCOVER = "scripts/gitradar-discover.py"


def row(name, description="", topics="", stars=1, sources="live search"):
    return {"full_name": name, "description": description, "topics": topics,
            "stars": stars, "sources": sources}


class Scorer:
    """Embeds by counting the idea's words; unavailable on demand."""

    def __init__(self, module, error=None):
        self.module, self.error = module, error
        self.texts = []
        self.dim = 3

    def encode(self, text):
        if self.error:
            raise self.module.MeaningUnavailable(self.error)
        self.texts.append(text)
        words = set(text.lower().replace(":", " ").replace(",", " ").split())
        return [float(len(words & {"notes", "index", "local", "recall"})), 1.0, 1.0]

    def encode_query(self, text):
        return [4.0, 0.0, 1.0]

    def describe(self):
        return {"model": "fake-embed", "revision": "rev-1", "dim": 3}


class RankCase(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="gitradar-rank-")
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.settings = os.path.join(self.folder, "settings.json")
        with open(ROOT / "config" / "settings.example.json", encoding="utf-8") as handle:
            settings = json.load(handle)
        settings["paths"] = {"data_dir": os.path.join(self.folder, "data"),
                             "output_dir": os.path.join(self.folder, "out")}
        settings["index"] = {"db_path": os.path.join(self.folder, "index.sqlite")}
        settings["meaning"] = {"enabled": True, "socket": "/nonexistent.sock",
                               "model": "fake-embed", "revision": "rev-1", "timeout": 1}
        settings["phrases"] = {"enabled": False}
        settings["web"] = {"enabled": False}
        json.dump(settings, open(self.settings, "w", encoding="utf-8"))
        os.makedirs(os.path.join(self.folder, "data"), exist_ok=True)
        with mock.patch.dict(os.environ, {"GITHUB_TOKEN": "invented-test-value",
                                          "GITRADAR_GITHUB_TOKEN": "invented-search-value"}):
            self.module = load_module("rank_probe", INDEX,
                                      argv=["probe", "--settings", self.settings])
        self.module.write_index(os.path.join(self.folder, "index.sqlite"), {}, [], embedder=None)

    def run_main(self, idea, live, embedder=None, limit=20):
        seen = []

        def searcher(radar, query, per_page=100, token=None, timeout=None):
            rows = live.get(query, [])
            seen.append(query)
            return rows, {"state": "ok", "detail": ""}

        def labeller(name, at, token=None):
            return {"state": "active", "detail": ""}

        embedder = embedder if embedder is not None else Scorer(self.module)
        out = io.StringIO()
        with ExitStack() as stack:
            stack.enter_context(mock.patch.object(self.module, "search_github", searcher))
            stack.enter_context(mock.patch.object(self.module, "open_embedder", return_value=embedder))
            stack.enter_context(mock.patch.object(self.module, "label_one", labeller))
            stack.enter_context(mock.patch.object(sys, "argv",
                                                  [str(ROOT / INDEX), "--settings", self.settings]))
            stack.enter_context(redirect_stdout(out))
            stack.enter_context(redirect_stderr(io.StringIO()))
            code = self.module.main([str(ROOT / INDEX), "idea-check", idea, "--json",
                                     "-n", str(limit), "--settings", self.settings])
        self.assertEqual(code, 0, out.getvalue()[:800])
        self.seen, self.embedder = seen, embedder
        return json.loads(out.getvalue())

    @staticmethod
    def names(answer):
        return [one["full_name"] for bucket in ("exists", "dead", "unchecked")
                for one in answer["parts"][bucket]]

    def seed(self, count):
        conn = __import__("sqlite3").connect(os.path.join(self.folder, "index.sqlite"))
        conn.executescript(self.module.SCHEMA)
        for number in range(count):
            key = f"acme/index-{number:03d}"
            conn.execute("INSERT INTO repos (full_name, display_name, description, topics, stars,"
                         " sources) VALUES (?, ?, ?, ?, ?, ?)",
                         (key, key, "an invented index row", "", 1, "catalog"))
            conn.execute("INSERT INTO items_fts (kind, key, name, body) VALUES ('repo', ?, ?, ?)",
                         (key, key, "an invented index row"))
        conn.commit()
        conn.close()


class VoteTests(RankCase):
    def test_a_repo_three_searches_agree_on_outranks_one_they_do_not(self):
        agreed = row("acme/agreed", "local notes index")
        single = row("acme/single", "local notes index")
        answer = self.run_main("notes, index, local",
                               {"notes": [single, agreed], "index": [agreed], "local": [agreed]})
        names = self.names(answer)
        self.assertLess(names.index("acme/agreed"), names.index("acme/single"), names)

    def test_every_search_is_one_call_and_every_row_lands_in_the_pool(self):
        rows = {f"term{number}": [row(f"acme/live-{number}", "local notes")]
                for number in range(8)}
        answer = self.run_main(", ".join(rows), rows)
        self.assertEqual(len(self.seen), 8)
        self.assertEqual(answer["ranking"]["candidates"], 8)


class MeaningRankTests(RankCase):
    def test_a_row_the_words_rank_last_is_lifted_by_what_it_is(self):
        rows = [row(f"acme/other-{number:02d}", "unrelated invented text") for number in range(20)]
        rows.append(row("acme/notes-index", "local notes index", "notes index"))
        answer = self.run_main("local notes index", {"local notes index": rows})
        self.assertEqual(self.names(answer)[0], "acme/notes-index", self.names(answer)[:3])
        self.assertEqual(answer["ranking"]["state"], "ok")

    def test_a_small_repo_is_not_sunk_for_its_star_count(self):
        """Ninety thousand stars do not buy a better description, and do not count."""
        big = row("acme/popular", "an app", stars=90000)
        small = row("acme/tiny", "local notes index", topics="notes index", stars=1)
        answer = self.run_main("local notes index", {"local notes index": [big, small]})
        self.assertEqual(self.names(answer)[0], "acme/tiny", self.names(answer)[:3])

    def test_the_embedder_is_asked_for_the_top_three_hundred_at_most(self):
        rows = [row(f"acme/live-{number:03d}", "local notes") for number in range(320)]
        embedder = Scorer(self.module)
        answer = self.run_main("local notes", {"local notes": rows}, embedder=embedder)
        self.assertEqual(answer["ranking"]["candidates"], 300)
        self.assertLessEqual(len(embedder.texts), 302)

    def test_a_down_socket_ranks_by_votes_and_says_so(self):
        embedder = Scorer(self.module, error="socket refused")
        answer = self.run_main("local notes",
                               {"local notes": [row("acme/one", "local notes")]}, embedder=embedder)
        self.assertEqual(answer["ranking"]["state"], "unavailable")
        self.assertIn("socket refused", answer["ranking"]["detail"])
        self.assertEqual(self.names(answer), ["acme/one"])
        lane = {one["lane"]: one for one in answer["lanes"]}["ranking"]
        self.assertEqual(lane["state"], "unavailable")


class SettingsTests(unittest.TestCase):
    def test_the_cross_encoder_settings_are_gone(self):
        with open(ROOT / "config" / "settings.example.json", encoding="utf-8") as handle:
            example = json.load(handle)
        self.assertNotIn("rerank", example)
        discover = load_module("rank_settings", DISCOVER, argv=["probe"])
        stray = [key for key in discover.SETTING_SPECS if key.startswith("rerank.")]
        self.assertEqual(stray, [])

    def test_the_pool_is_a_setting_of_its_own(self):
        discover = load_module("rank_settings_pool", DISCOVER, argv=["probe"])
        self.assertEqual(discover.SETTING_SPECS["ranking.pool"].default, 300)


if __name__ == "__main__":
    unittest.main()
