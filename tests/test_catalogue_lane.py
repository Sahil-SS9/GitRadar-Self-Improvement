"""The catalogue lane (``lanes.catalogue.*``).

A published JSON list of repositories is read - from a local file or over
https - bounded in size and time, and the last good copy is kept for a failed
read. The first run with the lane on records every entry as known without
listing it. Later runs list only the entries that are new since the previous
run, so the whole catalogue can never become the daily list.
"""

import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from test_settings import SettingsCase


def entry(name, description="a plugin"):
    return {"name": name, "repo": f"https://github.com/{name}", "sha": "0" * 40,
            "description": description}


def document(*entries):
    return {"schema": 1, "generated_at": "2026-12-01T00:00:00Z",
            "entries": list(entries), "removed": []}


class CatalogueCase(SettingsCase):
    def setUp(self):
        super().setUp()
        self.folder = tempfile.mkdtemp(prefix="gitradar-catalogue-")
        self.addCleanup(shutil.rmtree, self.folder, True)

    def module_with(self, catalogue, name="catalogue_probe"):
        block = {"enabled": True, "file": "catalog.json"}
        for key, value in catalogue.items():
            if value is None:
                block.pop(key, None)   # a None here means "do not set this key"
            else:
                block[key] = value
        path = os.path.join(self.folder, "settings.json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump({"lanes": {"catalogue": block}}, handle)
        return self.load_module(path, name)

    def write_catalogue(self, payload):
        with open(os.path.join(self.folder, "catalog.json"), "w", encoding="utf-8") as handle:
            handle.write(payload if isinstance(payload, str) else json.dumps(payload))

    def load_module(self, settings_path, name):
        from test_gitradar import load_module

        data = os.path.join(self.folder, "data")
        return load_module(name, "scripts/gitradar-discover.py", argv=["probe", "--settings", settings_path],
                           data_dir=data, testcase=self)


class ReadCatalogueTests(CatalogueCase):
    def test_a_local_file_is_read_and_its_names_extracted(self):
        self.write_catalogue(document(entry("acme/one"), entry("acme/two")))
        module = self.module_with({})
        names, info = module.read_catalogue()
        self.assertEqual(names, ["acme/one", "acme/two"])
        self.assertEqual(info["state"], "ok")
        self.assertEqual(info["source"], "file")

    def test_an_entry_that_is_not_a_github_repo_is_ignored(self):
        payload = {"entries": [
            {"name": "x", "repo": "https://gitlab.com/acme/one"},
            {"name": "y", "repo": "https://github.com/acme/two"},
            {"name": "z"},
        ]}
        self.write_catalogue(payload)
        module = self.module_with({})
        names, info = module.read_catalogue()
        self.assertEqual(names, ["acme/two"])
        self.assertEqual(info["ignored"], 2)

    def test_a_catalogue_that_is_not_a_document_is_refused_not_crashed(self):
        self.write_catalogue("this is not json")
        module = self.module_with({})
        names, info = module.read_catalogue()
        self.assertEqual(names, [])
        self.assertEqual(info["state"], "refused")
        self.assertIn("not a JSON document", info["detail"])

    def test_a_file_over_the_limit_is_refused(self):
        payload = document(entry("acme/one"))
        self.write_catalogue(payload)
        module = self.module_with({"max_bytes": 10})
        names, info = module.read_catalogue()
        self.assertEqual(names, [])
        self.assertEqual(info["state"], "refused")
        self.assertIn("larger than", info["detail"])

    def test_a_download_is_cached_and_a_failed_download_uses_the_last_good_copy(self):
        module = self.module_with({"file": None, "url": "https://example.com/catalog.json"})
        # No file is configured, so this module downloads instead.
        self.assertIsNone(module.CATALOGUE_FILE)
        body = json.dumps(document(entry("acme/one"))).encode()
        handle = mock.MagicMock()
        handle.read.return_value = body
        handle.__enter__.return_value = handle
        handle.__exit__.return_value = False
        with mock.patch.object(module.urllib.request, "urlopen", return_value=handle) as urlopen:
            names, info = module.read_catalogue()
        self.assertEqual(names, ["acme/one"])
        self.assertEqual(info["source"], "url")
        self.assertTrue(os.path.exists(module.CATALOGUE_CACHE_FILE), "the good copy was not kept")

        with mock.patch.object(module.urllib.request, "urlopen", side_effect=OSError("no network")):
            names, info = module.read_catalogue()
        self.assertEqual(names, ["acme/one"])
        self.assertEqual(info["source"], "last good copy")
        self.assertIn("no network", info["detail"])


class KnownNamesTests(CatalogueCase):
    def collect(self, module, catalogue=None):
        """Run collect_daily once, with every outside call replaced."""
        def search(query, sort="stars", order="desc", per_page=100, page=1):
            return [], 0

        from unittest import mock as m

        with m.patch.object(module, "gh_auth_token", return_value=""), \
             m.patch.object(module, "wait_for_rate_limit"), \
             m.patch.object(module, "github_search", side_effect=search), \
             m.patch.object(module, "scrape_all_trending", return_value=[]), \
             m.patch.object(module, "enrich_trending_metadata", side_effect=lambda repos: list(repos)):
            repos, extra = module.collect_daily([
                {"q": "stars:>100", "sort": "stars", "order": "desc"},
            ])
        return repos, extra

    def test_the_first_run_records_every_entry_as_known_and_lists_none(self):
        self.write_catalogue(document(entry("acme/one"), entry("acme/two")))
        module = self.module_with({})
        repos, extra = self.collect(module)

        catalogue_rows = [r for r in repos if r.get("source") == "catalogue"]
        self.assertEqual(catalogue_rows, [], "the first run listed the catalogue")
        self.assertEqual(extra["catalogue"]["entries"], 2)
        self.assertEqual(extra["catalogue"]["listed"], 0)
        self.assertEqual(extra["catalogue"]["recorded"], 2)
        with open(module.CATALOGUE_KNOWN_FILE, encoding="utf-8") as handle:
            known = json.load(handle)
        self.assertEqual(sorted(known["names"]), ["acme/one", "acme/two"])

    def test_a_later_run_lists_only_the_entries_new_since_the_last_one(self):
        self.write_catalogue(document(entry("acme/one"), entry("acme/two")))
        module = self.module_with({})
        self.collect(module)

        self.write_catalogue(document(entry("acme/one"), entry("acme/two"), entry("acme/three")))
        repos, extra = self.collect(module)

        rows = [r for r in repos if r.get("source") == "catalogue"]
        self.assertEqual([r["full_name"] for r in rows], ["acme/three"])
        self.assertEqual(extra["catalogue"]["listed"], 1)
        self.assertEqual(extra["catalogue"]["new"], 1)

    def test_the_whole_catalogue_never_becomes_the_list(self):
        many = [entry(f"acme/repo{i}") for i in range(40)]
        self.write_catalogue(document(*many))
        module = self.module_with({})
        self.collect(module)  # records them all

        self.write_catalogue(document(*(many + [entry("acme/late-one"), entry("acme/late-two")])))
        repos, extra = self.collect(module)
        rows = [r for r in repos if r.get("source") == "catalogue"]
        self.assertEqual(len(rows), 2)
        self.assertEqual(extra["catalogue"]["entries"], 42)

    def test_a_catalogue_row_is_not_thrown_away_for_having_no_star_count(self):
        self.write_catalogue(document(entry("acme/one")))
        module = self.module_with({})
        self.collect(module)
        self.write_catalogue(document(entry("acme/one"), entry("acme/new-one", "mcp server for agents")))
        repos, extra = self.collect(module)
        row = [r for r in repos if r.get("source") == "catalogue"][0]
        self.assertIsNone(row["stars"])
        self.assertFalse(module.metadata_is_known(row))
        self.assertFalse(module.classify_noise(row, module.DEFAULT_THRESHOLDS)[0])

    def test_the_lane_reports_a_refused_catalogue_without_stopping_the_run(self):
        self.write_catalogue("not json at all")
        module = self.module_with({})
        repos, extra = self.collect(module)
        self.assertEqual(extra["catalogue"]["state"], "refused")
        self.assertEqual(extra["catalogue"]["listed"], 0)

    def test_with_the_lane_off_nothing_is_read_and_no_state_is_written(self):
        self.write_catalogue(document(entry("acme/one")))
        path = os.path.join(self.folder, "settings.json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump({"lanes": {"catalogue": {"enabled": False, "file": "catalog.json"}}}, handle)
        module = self.load_module(path, "catalogue_off")
        repos, extra = self.collect(module)
        self.assertNotIn("catalogue", extra, "a lane that is off must leave no record behind")
        self.assertFalse(os.path.exists(module.CATALOGUE_KNOWN_FILE))
        self.assertFalse(os.path.exists(module.CATALOGUE_CACHE_FILE))


if __name__ == "__main__":
    unittest.main()
