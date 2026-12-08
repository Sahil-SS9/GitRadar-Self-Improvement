"""Meaning search over the index, through main(), with a faked embedder.

No socket, no model, no network: the adapter is replaced by a fake whose
vectors are chosen by hand, so the assertions are about the index and the
fusion, not about any particular model.
"""

import io
import json
import os
import sqlite3
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

from test_gitradar import ROOT, load_module

INDEX = "scripts/gitradar-index.py"


class FakeEmbedder:
    """Three dimensions; the word 'memory' is near 'recall' and nothing else."""

    VECTORS = {
        "memory": (1.0, 0.0, 0.0),
        "recall": (0.98, 0.14, 0.0),
        "notes": (0.9, 0.2, 0.1),
        "printer": (0.0, 1.0, 0.0),
        "local memory store": (1.0, 0.0, 0.0),
    }

    def __init__(self, model="fake-embed", revision="rev-1"):
        self.model = model
        self.revision = revision

    def _vector(self, text):
        lowered = text.lower()
        for word, vector in self.VECTORS.items():
            if word in lowered:
                return list(vector)
        return [0.1, 0.1, 0.98]

    def encode(self, text):
        return self._vector(text)

    def encode_query(self, text):
        return self._vector(text)

    def describe(self):
        return {"model": self.model, "revision": self.revision, "dim": 3}


class MeaningCase(unittest.TestCase):
    def setUp(self):
        import tempfile
        import shutil
        self.folder = tempfile.mkdtemp(prefix="gitradar-meaning-")
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.settings = os.path.join(self.folder, "settings.json")
        with open(ROOT / "config" / "settings.example.json", encoding="utf-8") as handle:
            settings = json.load(handle)
        settings["paths"] = {"data_dir": os.path.join(self.folder, "data"),
                             "output_dir": os.path.join(self.folder, "out")}
        settings["index"] = {"db_path": os.path.join(self.folder, "index.sqlite")}
        settings["meaning"] = {"enabled": True, "socket": "/nonexistent/fake.sock",
                               "model": "fake-embed", "revision": "rev-1", "timeout": 1}
        json.dump(settings, open(self.settings, "w", encoding="utf-8"))
        os.makedirs(os.path.join(self.folder, "data"), exist_ok=True)
        self.module = self.load()
        self.embedder = FakeEmbedder()

    def load(self):
        with mock.patch.dict(os.environ, {"GITHUB_TOKEN": "invented-test-value"}):
            return load_module("meaning_probe", INDEX,
                               argv=["probe", "--settings", self.settings], testcase=self)

    def run_main(self, args, embedder=None, as_json=True):
        embedder = embedder or self.embedder
        out, err = io.StringIO(), io.StringIO()

        def no_live(radar, query, per_page=100, token=None, timeout=None):
            return [], {"state": "ok", "detail": ""}

        with mock.patch.object(self.module, "open_embedder", return_value=embedder), \
             mock.patch.object(self.module, "search_github", no_live), \
             mock.patch.object(sys, "argv", [str(ROOT / INDEX), "--settings", self.settings]), \
             mock.patch.dict(os.environ, {"GITHUB_TOKEN": "invented-test-value"}), \
             redirect_stdout(out), redirect_stderr(err):
            code = self.module.main([str(ROOT / INDEX), *args, "--settings", self.settings])
        return code, out.getvalue(), err.getvalue()

    def build(self, embedder=None):
        code, out, err = self.run_main(["build"], embedder)
        self.assertEqual(code, 0, err + out)
        return out

    def make_repos(self, repos):
        conn = sqlite3.connect(os.path.join(self.folder, "index.sqlite"))
        conn.executescript(self.module.SCHEMA)
        for repo in repos:
            key = repo["full_name"].lower()
            conn.execute("INSERT INTO repos (full_name, display_name, description, topics, stars, sources)"
                         " VALUES (?, ?, ?, ?, ?, ?)",
                         (key, repo["full_name"], repo.get("description", ""), "",
                          repo.get("stars", 1), "catalog"))
            conn.execute("INSERT INTO items_fts (kind, key, name, body) VALUES ('repo', ?, ?, ?)",
                         (key, key, repo.get("description", "")))
        conn.commit()
        conn.close()


class BuildStoresVectorsTests(MeaningCase):
    def test_a_build_writes_one_vector_per_repo_and_records_the_model(self):
        # One repo straight into write_index, which is where the vectors are
        # written, so the assertion is about the index and not about collecting.
        record = self.module.new_repo_record()
        record.update({"display_name": "acme/memory", "description": "recall for notes",
                       "sources": {"catalog"}, "descriptions": ["recall for notes"]})
        repos = {"acme/memory": record}
        self.module.write_index(os.path.join(self.folder, "index.sqlite"), repos, [],
                                embedder=self.embedder)
        conn = sqlite3.connect(os.path.join(self.folder, "index.sqlite"))
        vector_row = conn.execute("SELECT key, vector FROM repo_vectors").fetchall()
        meta = dict(conn.execute("SELECT name, value FROM meta").fetchall())
        conn.close()
        self.assertEqual(len(vector_row), 1)
        self.assertEqual(vector_row[0][0], "acme/memory")
        self.assertEqual(len(self.module.unpack_vector(vector_row[0][1])), 3)
        self.assertEqual(meta["embed_model"], "fake-embed")
        self.assertEqual(meta["embed_revision"], "rev-1")
        self.assertEqual(meta["embed_dim"], "3")
        self.assertEqual(meta["embed_count"], "1")


class MeaningSearchTests(MeaningCase):
    def setUp(self):
        super().setUp()
        self.make_repos([{"full_name": "acme/local-recall", "description": "private on-device recall of notes"},
                         {"full_name": "acme/printer", "description": "virtual cups printer bridge"}])
        # Give both repos vectors as a build would.
        conn = sqlite3.connect(os.path.join(self.folder, "index.sqlite"))
        self.module.write_vectors(conn, {
            "acme/local-recall": self.embedder.encode("recall notes"),
            "acme/printer": self.embedder.encode("printer"),
        }, self.embedder.describe())
        conn.commit()
        conn.close()

    def test_a_repo_that_shares_no_word_with_the_idea_is_found_by_meaning(self):
        code, out, err = self.run_main(["idea-check", "memory store", "--json"])
        self.assertEqual(code, 0, err)
        answer = json.loads(out)
        names = [row["full_name"] for row in answer["parts"]["exists"]] + \
                [row["full_name"] for row in answer["parts"]["dead"]] + \
                [row["full_name"] for row in answer["parts"]["unchecked"]]
        self.assertIn("acme/local-recall", names)
        self.assertEqual(answer["meaning"]["state"], "ok")

    def test_with_meaning_off_the_same_idea_does_not_reach_that_repo(self):
        with open(self.settings, encoding="utf-8") as handle:
            settings = json.load(handle)
        settings["meaning"]["enabled"] = False
        json.dump(settings, open(self.settings, "w", encoding="utf-8"))
        module = self.load()
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(module, "open_embedder", side_effect=AssertionError("must not be opened")), \
             mock.patch.object(sys, "argv", [str(ROOT / INDEX), "--settings", self.settings]), \
             redirect_stdout(out), redirect_stderr(err):
            code = module.main([str(ROOT / INDEX), "idea-check", "memory store", "--json",
                                "--settings", self.settings])
        self.assertEqual(code, 0, err.getvalue())
        answer = json.loads(out.getvalue())
        self.assertNotIn("acme/local-recall", [row["full_name"] for row in answer["parts"]["exists"]])
        self.assertEqual(answer["meaning"]["state"], "off")

    def test_a_repo_found_by_both_halves_ranks_above_one_found_by_one(self):
        answer = json.loads(self.run_main(["idea-check", "recall notes", "--json"])[1])
        ranks = {}
        for bucket in ("exists", "dead", "unchecked"):
            for position, row in enumerate(answer["parts"][bucket]):
                ranks[row["full_name"]] = position
        self.assertLess(ranks["acme/local-recall"], ranks.get("acme/printer", 99))

    def test_the_answer_says_meaning_search_unavailable_when_the_service_is_down(self):
        unavailable = self.module.MeaningUnavailable

        class Down:
            def encode(self, text):
                raise unavailable("socket refused")

            def encode_query(self, text):
                raise unavailable("socket refused")

            def describe(self):
                return {"model": "fake-embed", "revision": "rev-1", "dim": 3}

        code, out, err = self.run_main(["idea-check", "recall notes", "--json"], embedder=Down())
        self.assertEqual(code, 0, err)
        answer = json.loads(out)
        self.assertEqual(answer["meaning"]["state"], "unavailable")
        self.assertIn("meaning search unavailable", out)
        code, out, err = self.run_main(["idea-check", "recall notes"], embedder=Down(), as_json=False)
        self.assertIn("meaning search unavailable", out)

    def test_a_different_model_in_the_index_is_refused_not_mixed(self):
        changed = FakeEmbedder(model="other-embed", revision="rev-2")
        code, out, err = self.run_main(["idea-check", "recall notes", "--json"], embedder=changed)
        self.assertEqual(code, 0, err)
        answer = json.loads(out)
        self.assertEqual(answer["meaning"]["state"], "stale")
        self.assertIn("rebuild", answer["meaning"]["detail"])
        self.assertEqual(answer["parts"]["exists"], [])


if __name__ == "__main__":
    unittest.main()


class ModelNameIsNotAPathTests(MeaningCase):
    def test_the_model_name_is_kept_as_written(self):
        settings = json.load(open(self.settings, encoding="utf-8"))
        settings["meaning"]["model"] = "Qwen/Qwen3-Embedding-0.6B"
        settings["meaning"]["revision"] = "qwen3-embedding-0.6b-384"
        json.dump(settings, open(self.settings, "w", encoding="utf-8"))
        module = self.load()
        with mock.patch.object(sys, "argv", ["probe", "--settings", self.settings]):
            radar = module.load_radar_module()
        self.assertEqual(radar.SETTINGS["meaning.model"], "Qwen/Qwen3-Embedding-0.6B")
        self.assertEqual(radar.SETTINGS["meaning.revision"], "qwen3-embedding-0.6b-384")
