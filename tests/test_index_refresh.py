"""The refresh command: incremental, atomic, locked.

Sources are small temp folders written by the test, so what is asserted is the
bookkeeping: what was added, changed, removed, kept, and - the point of it -
that unchanged rows are not embedded again.
"""

import io
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

from test_gitradar import ROOT, load_module

INDEX = "scripts/gitradar-index.py"


# Two repos only the catalogue knows, so a cache-absent refresh has something
# real to drop and a present one has something real to add back.
CATALOGUE = {
    "entries": [
        {"name": "catalogue-one", "repo": "https://github.com/acme/catalogue-one",
         "description": "Only the catalogue knows this repo."},
        {"name": "catalogue-two", "repo": "https://github.com/acme/catalogue-two",
         "description": "Also catalogue only."},
    ]
}


class CountingEmbedder:
    def __init__(self, model="fake-embed", revision="rev-1", fail_on=None):
        self.model, self.revision = model, revision
        self.texts = []
        self.fail_on = fail_on

    def encode(self, text):
        self.texts.append(text)
        if self.fail_on and self.fail_on in text:
            raise RuntimeError("the model fell over")
        return [float(len(text) % 7), 1.0, 0.5]

    encode_query = encode

    def describe(self):
        return {"model": self.model, "revision": self.revision, "dim": 3}


class RefreshCase(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="gitradar-refresh-")
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.library = os.path.join(self.folder, "library")
        self.lists = os.path.join(self.folder, "lists")
        self.state = os.path.join(self.folder, "state")
        self.catalog = os.path.join(self.folder, "catalog.json")
        for folder in (self.library, self.lists, self.state):
            os.makedirs(folder)
        with open(self.catalog, "w", encoding="utf-8") as handle:
            json.dump({"entries": []}, handle)
        self.settings = os.path.join(self.folder, "settings.json")
        with open(ROOT / "config" / "settings.example.json", encoding="utf-8") as handle:
            settings = json.load(handle)
        settings["paths"] = {"data_dir": os.path.join(self.folder, "data"),
                             "output_dir": os.path.join(self.folder, "out")}
        settings["index"] = {"db_path": os.path.join(self.folder, "index.sqlite"),
                             "library_dir": self.library,
                             "radar_lists_dir": self.lists,
                             "radar_state_dir": self.state,
                             "catalog_path": self.catalog,
                             "note_paths": []}
        settings["meaning"] = {"enabled": True, "socket": "/nonexistent.sock",
                               "model": "fake-embed", "revision": "rev-1", "timeout": 1}
        json.dump(settings, open(self.settings, "w", encoding="utf-8"))
        os.makedirs(os.path.join(self.folder, "data"), exist_ok=True)
        with mock.patch.dict(os.environ, {"GITHUB_TOKEN": "invented-test-value"}):
            self.module = load_module("refresh_probe", INDEX,
                                      argv=["probe", "--settings", self.settings])
        self.embedder = CountingEmbedder()

    def write_page(self, name, description):
        path = os.path.join(self.library, f"{name.replace('/', '-')}.md")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("---\n"
                         f"title: {name}\n"
                         f"upstream_url: https://github.com/{name}\n"
                         "---\n\n"
                         f"{description}\n")

    def remove_page(self, name):
        os.remove(os.path.join(self.library, f"{name.replace('/', '-')}.md"))

    def run_command(self, command, embedder=None):
        embedder = embedder or self.embedder
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(self.module, "open_embedder", return_value=embedder), \
             mock.patch.object(sys, "argv", [str(ROOT / INDEX), "--settings", self.settings]), \
             redirect_stdout(out), redirect_stderr(err):
            code = self.module.main([str(ROOT / INDEX), command, "--settings", self.settings])
        return code, out.getvalue(), err.getvalue()

    def rows(self):
        conn = sqlite3.connect(os.path.join(self.folder, "index.sqlite"))
        try:
            return dict(conn.execute("SELECT full_name, description FROM repos").fetchall())
        finally:
            conn.close()

    def vectors(self):
        conn = sqlite3.connect(os.path.join(self.folder, "index.sqlite"))
        try:
            return dict(conn.execute("SELECT key, vector FROM repo_vectors").fetchall())
        finally:
            conn.close()


class RefreshTests(RefreshCase):
    def setUp(self):
        super().setUp()
        self.write_page("acme/one", "a local file helper")
        self.write_page("acme/two", "a note indexer")
        code, out, err = self.run_command("build")
        self.assertEqual(code, 0, err)
        self.embedder.texts.clear()

    def test_a_new_page_is_added_and_only_it_is_embedded(self):
        self.write_page("acme/three", "a clipboard daemon")
        code, out, err = self.run_command("refresh")
        self.assertEqual(code, 0, err)
        self.assertIn("acme/three", self.rows())
        self.assertEqual(len(self.embedder.texts), 1, self.embedder.texts)
        self.assertIn("clipboard", self.embedder.texts[0])
        self.assertIn("1 new", out)

    def test_a_changed_description_is_re_embedded_and_re_searchable(self):
        before = self.vectors()["acme/one"]
        self.write_page("acme/one", "a semantic filesystem bridge")
        code, out, err = self.run_command("refresh")
        self.assertEqual(code, 0, err)
        self.assertNotEqual(self.vectors()["acme/one"], before)
        self.assertEqual(len(self.embedder.texts), 1)
        self.assertIn("semantic", self.rows()["acme/one"])

    def test_an_unchanged_index_is_not_touched(self):
        before = dict(self.vectors())
        code, out, err = self.run_command("refresh")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.embedder.texts, [])
        self.assertEqual(self.vectors(), before)
        self.assertIn("0 new", out)

    def test_a_removed_page_leaves_the_index(self):
        self.remove_page("acme/two")
        code, out, err = self.run_command("refresh")
        self.assertEqual(code, 0, err)
        self.assertNotIn("acme/two", self.rows())
        self.assertNotIn("acme/two", self.vectors())
        self.assertIn("1 gone", out)

    def test_a_model_change_re_embeds_everything(self):
        # A model change is a change of the name in the settings, which is what
        # the index records; the adapter reports the name it is configured with.
        settings = json.load(open(self.settings, encoding="utf-8"))
        settings["meaning"]["model"] = "other-embed"
        settings["meaning"]["revision"] = "rev-2"
        json.dump(settings, open(self.settings, "w", encoding="utf-8"))
        changed = CountingEmbedder(model="other-embed", revision="rev-2")
        code, out, err = self.run_command("refresh", embedder=changed)
        self.assertEqual(code, 0, err)
        self.assertEqual(len(changed.texts), 2, changed.texts)
        self.assertIn("model changed", out)

    def test_a_failure_leaves_the_last_good_index_and_says_so(self):
        self.write_page("acme/one", "a semantic filesystem bridge")
        before = self.rows()
        broken = CountingEmbedder(fail_on="semantic")
        code, out, err = self.run_command("refresh", embedder=broken)
        self.assertNotEqual(code, 0)
        self.assertIn("last good index", err + out)
        self.assertEqual(self.rows(), before)

    def test_a_second_refresh_is_refused_while_the_lock_is_held(self):
        import fcntl
        lock_path = os.path.join(self.folder, "index.sqlite.lock")
        with open(lock_path, "w") as held:
            fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.write_page("acme/three", "a clipboard daemon")
            code, out, err = self.run_command("refresh")
        self.assertEqual(code, 3)
        self.assertIn("another build or refresh", err + out)
        self.assertNotIn("acme/three", self.rows())


class RefreshSafetyTests(RefreshCase):
    """The refresh runs unattended every day: a source that vanishes, or a
    sudden mass removal, must keep the last good index rather than empty it."""

    def setUp(self):
        super().setUp()
        for number in range(60):
            self.write_page(f"acme/tool-{number:02d}", f"an invented helper number {number}")
        code, out, err = self.run_command("build")
        self.assertEqual(code, 0, err)
        self.embedder.texts.clear()
        self.before = self.rows()

    def run_refresh(self, *extra):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(self.module, "open_embedder", return_value=self.embedder), \
             mock.patch.object(sys, "argv", [str(ROOT / INDEX), "--settings", self.settings]), \
             redirect_stdout(out), redirect_stderr(err):
            code = self.module.main([str(ROOT / INDEX), "refresh", *extra, "--settings", self.settings])
        return code, out.getvalue(), err.getvalue()

    def test_a_missing_library_folder_is_refused_and_the_index_kept(self):
        shutil.rmtree(self.library)
        code, out, err = self.run_refresh()
        self.assertEqual(code, 2, out + err)
        self.assertIn("index.library_dir", err)
        self.assertIn("last good index kept", err)
        self.assertEqual(self.rows(), self.before)

    def write_catalogue(self):
        with open(self.catalog, "w", encoding="utf-8") as handle:
            json.dump(CATALOGUE, handle)

    def repo_row(self, key):
        conn = sqlite3.connect(os.path.join(self.folder, "index.sqlite"))
        try:
            return conn.execute("SELECT full_name, description, sources FROM repos "
                                "WHERE full_name = ?", (key,)).fetchone()
        finally:
            conn.close()

    def test_each_required_source_still_refuses_when_it_vanishes(self):
        # Demoting the catalogue must not weaken the guard on the real sources.
        for attribute, key in (("library", "index.library_dir"),
                               ("lists", "index.radar_lists_dir"),
                               ("state", "index.radar_state_dir")):
            folder = getattr(self, attribute)
            shutil.rmtree(folder)
            code, out, err = self.run_refresh()
            self.assertEqual(code, 2, f"{key}: " + out + err)
            self.assertIn(key, err)
            self.assertIn("last good index kept", err)
            self.assertEqual(self.rows(), self.before, key)
            os.makedirs(folder)

    def test_a_missing_catalogue_no_longer_refuses_the_refresh(self):
        # hermes update deletes the plugin-catalog cache on purpose, so the
        # catalogue is an optional enrichment: a refresh whose real sources are
        # all present must go through, and it must say the catalogue was skipped
        # rather than leaving a bare zero that reads the same as an empty cache.
        os.remove(self.catalog)
        code, out, err = self.run_refresh()
        self.assertEqual(code, 0, out + err)
        self.assertIn("index.catalog_path does not exist; skipped", err)
        self.assertIn("catalogue skipped, cache absent", out)
        self.assertEqual(self.rows(), self.before)

    def test_a_loaded_catalogue_is_counted_in_the_summary(self):
        code, out, err = self.run_refresh()
        self.assertEqual(code, 0, out + err)
        self.assertIn("catalogue 0 entries", out)
        self.write_catalogue()
        code, out, err = self.run_refresh()
        self.assertEqual(code, 0, out + err)
        self.assertIn(f"catalogue {len(CATALOGUE['entries'])} entries", out)
        row = self.repo_row("acme/catalogue-one")
        self.assertIsNotNone(row)
        self.assertEqual(row[1], "Only the catalogue knows this repo.")
        self.assertEqual(json.loads(row[2]), ["catalog"])

    def test_an_unreadable_catalogue_is_named_as_skipped(self):
        # A half-written cache must not read as "loaded, zero entries": the one
        # line has to say the catalogue was skipped.
        with open(self.catalog, "w", encoding="utf-8") as handle:
            handle.write('["not", "an", "object"]')
        code, out, err = self.run_refresh()
        self.assertEqual(code, 0, out + err)
        self.assertIn("is not a JSON object; skipped", err)
        self.assertIn("catalogue skipped, file unreadable", out)
        self.assertEqual(self.rows(), self.before)

    def test_a_catalogue_that_is_not_configured_is_not_mentioned(self):
        settings = json.load(open(self.settings, encoding="utf-8"))
        settings["index"].pop("catalog_path")
        json.dump(settings, open(self.settings, "w", encoding="utf-8"))
        code, out, err = self.run_refresh()
        self.assertEqual(code, 0, out + err)
        self.assertNotIn("catalogue", out)
        self.assertEqual(self.rows(), self.before)

    def test_a_catalogue_that_goes_away_drops_its_own_rows_and_can_be_restored(self):
        # The catalogue's rows are few next to the library's, so the shrink guard
        # lets them go; the rows that come back prove the drop was the catalogue's
        # and nothing else moved.
        self.write_catalogue()
        code, out, err = self.run_refresh()
        self.assertEqual(code, 0, out + err)
        self.assertEqual(len(self.rows()), len(self.before) + len(CATALOGUE["entries"]))
        os.remove(self.catalog)
        self.embedder.texts.clear()
        code, out, err = self.run_refresh()
        self.assertEqual(code, 0, out + err)
        self.assertIn("catalogue skipped, cache absent", out)
        self.assertIn(f"{len(CATALOGUE['entries'])} gone", out)
        self.assertEqual(self.rows(), self.before)
        self.assertIsNone(self.repo_row("acme/catalogue-one"))
        self.write_catalogue()
        code, out, err = self.run_refresh()
        self.assertEqual(code, 0, out + err)
        self.assertIn(f"catalogue {len(CATALOGUE['entries'])} entries", out)
        row = self.repo_row("acme/catalogue-one")
        self.assertIsNotNone(row)
        self.assertEqual(row[1], "Only the catalogue knows this repo.")

    def test_a_mass_removal_is_refused_and_the_index_kept(self):
        for number in range(55):
            self.remove_page(f"acme/tool-{number:02d}")
        code, out, err = self.run_refresh()
        self.assertEqual(code, 2, out + err)
        self.assertIn("55 of 60", err)
        self.assertIn("--allow-shrink", err)
        self.assertEqual(self.rows(), self.before)

    def test_a_mass_removal_goes_through_when_asked_for(self):
        for number in range(55):
            self.remove_page(f"acme/tool-{number:02d}")
        code, out, err = self.run_refresh("--allow-shrink")
        self.assertEqual(code, 0, err)
        self.assertEqual(len(self.rows()), 5)
        self.assertIn("55 gone", out)

    def test_an_ordinary_removal_needs_no_permission(self):
        for number in range(3):
            self.remove_page(f"acme/tool-{number:02d}")
        code, out, err = self.run_refresh()
        self.assertEqual(code, 0, err)
        self.assertEqual(len(self.rows()), 57)

    def test_with_meaning_off_nothing_is_reported_as_embedded(self):
        settings = json.load(open(self.settings, encoding="utf-8"))
        settings["meaning"]["enabled"] = False
        json.dump(settings, open(self.settings, "w", encoding="utf-8"))
        self.write_page("acme/tool-00", "a changed invented helper")
        code, out, err = self.run_refresh()
        self.assertEqual(code, 0, err)
        self.assertIn("1 changed", out)
        self.assertIn("0 embedded", out)


class LikeTheRealAdapter(CountingEmbedder):
    """Reports its dimension only after it has encoded something, as the real
    socket adapter does: a refresh with nothing new never learns it."""

    def __init__(self):
        super().__init__()
        self.dim = 0

    def encode(self, text):
        vector = super().encode(text)
        self.dim = len(vector)
        return vector

    encode_query = encode

    def describe(self):
        return {"model": self.model, "revision": self.revision, "dim": self.dim}


class RefreshKeepsMeaningUsableTests(RefreshCase):
    """After a refresh the idea check must still be able to search by meaning.
    A quiet refresh once rewrote the index's record as 0 vectors of 0
    dimensions, and every later idea check called the meaning lane stale."""

    def setUp(self):
        super().setUp()
        self.write_page("acme/one", "a local file helper")
        self.write_page("acme/two", "a note indexer")
        code, out, err = self.run_command("build")
        self.assertEqual(code, 0, err)

    def meta(self):
        conn = sqlite3.connect(os.path.join(self.folder, "index.sqlite"))
        try:
            return dict(conn.execute("SELECT name, value FROM meta").fetchall())
        finally:
            conn.close()

    def meaning_search(self):
        conn = sqlite3.connect(os.path.join(self.folder, "index.sqlite"))
        try:
            return self.module.meaning_rank(conn, [1.0, 1.0, 0.5], CountingEmbedder().describe(), 10)
        finally:
            conn.close()

    def test_a_refresh_with_nothing_new_keeps_the_vector_record(self):
        code, out, err = self.run_command("refresh", embedder=LikeTheRealAdapter())
        self.assertEqual(code, 0, err)
        self.assertEqual(self.meta()["embed_count"], "2")
        self.assertEqual(self.meta()["embed_dim"], "3")
        self.assertTrue(self.meaning_search())

    def test_mixed_dimensions_refuse_refresh_and_keep_the_good_vectors(self):
        before = self.vectors()
        self.write_page("acme/three", "another invented helper")
        with mock.patch.object(self.embedder, "encode", return_value=[1.0, 2.0]):
            code, out, err = self.run_command("refresh")
        self.assertEqual(code, 2, out + err)
        self.assertIn("dimension", err)
        self.assertEqual(self.vectors(), before)

    def test_a_refresh_that_adds_one_counts_every_vector(self):
        self.write_page("acme/three", "a clipboard daemon")
        code, out, err = self.run_command("refresh", embedder=LikeTheRealAdapter())
        self.assertEqual(code, 0, err)
        self.assertEqual(self.meta()["embed_count"], "3")
        self.assertEqual(self.meta()["embed_dim"], "3")
        self.assertTrue(self.meaning_search())


if __name__ == "__main__":
    unittest.main()
