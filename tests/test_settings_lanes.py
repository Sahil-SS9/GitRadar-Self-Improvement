"""Stage 1's switches: four lanes, a search cap and the two run rules.

Every one of them keeps its neutral value by default, so a Stage 0 settings
file - which cannot mention them - still means exactly what it meant before.
A bad value must be refused by name, before any request or write.
"""

import json
import os
import tempfile
import shutil
import unittest

from test_gitradar import load_module

SCRIPT = "scripts/gitradar-discover.py"

# The settings a Stage 0 install already has. Stage 1 must not require them
# to change, and must not read anything out of them.
STAGE_ZERO_SETTINGS = {
    "http": {"user_agent": "GitRadar/1.0"},
    "paths": {"data_dir": "../data", "output_dir": "../output"},
    "output": {"file_prefix": "gitradar", "attach_tag": "", "stdout_format": "text"},
    "trending": {"enrich_limit": 5},
    "scoring": {"engine": "keywords"},
}


class LaneSettingsCase(unittest.TestCase):
    def setUp(self):
        self.discover = load_module("gitradar_discover_lanes", SCRIPT, testcase=self)

    def write_settings(self, document):
        folder = tempfile.mkdtemp(prefix="gitradar-lanes-")
        self.addCleanup(shutil.rmtree, folder, True)
        path = os.path.join(folder, "settings.json")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(document if isinstance(document, str) else json.dumps(document))
        return path

    def test_the_lane_switches_are_off_by_default(self):
        values = self.discover.load_settings(None)
        self.assertIs(values["lanes.catalogue.enabled"], False)
        self.assertIs(values["lanes.match.enabled"], False)
        self.assertIs(values["lanes.small_new.enabled"], False)
        # The two run rules ship with the production copy's present behaviour: a
        # partial run still reads as ordinary, and a refusal still does not stop it.
        self.assertIs(values["runs.honest_partial"], False)
        self.assertIs(values["runs.stop_after_refusal"], True)
        self.assertEqual(values["search.cap_per_run"], 0)

    def test_every_lane_setting_can_be_set(self):
        path = self.write_settings({
            "lanes": {
                "catalogue": {
                    "enabled": True,
                    "url": "https://example.com/plugin-catalog.json",
                    "max_bytes": 4000000,
                    "timeout": 15,
                },
                "match": {"enabled": True, "terms": ["acme-agent"], "star_floor": 7},
                "small_new": {
                    "enabled": True,
                    "topics": ["mcp", "agent-framework"],
                    "star_floor": 3,
                    "max_searches": 2,
                    "created_days": 30,
                },
            },
            "search": {"cap_per_run": 24},
            "runs": {"honest_partial": True, "stop_after_refusal": False},
        })
        values = self.discover.load_settings(path)
        self.assertIs(values["lanes.catalogue.enabled"], True)
        self.assertEqual(values["lanes.catalogue.url"], "https://example.com/plugin-catalog.json")
        self.assertEqual(values["lanes.catalogue.max_bytes"], 4000000)
        self.assertEqual(values["lanes.catalogue.timeout"], 15)
        self.assertIs(values["lanes.match.enabled"], True)
        self.assertEqual(values["lanes.match.terms"], ["acme-agent"])
        self.assertEqual(values["lanes.match.star_floor"], 7)
        self.assertIs(values["lanes.small_new.enabled"], True)
        self.assertEqual(values["lanes.small_new.topics"], ["mcp", "agent-framework"])
        self.assertEqual(values["lanes.small_new.star_floor"], 3)
        self.assertEqual(values["lanes.small_new.max_searches"], 2)
        self.assertEqual(values["lanes.small_new.created_days"], 30)
        self.assertEqual(values["search.cap_per_run"], 24)
        self.assertIs(values["runs.honest_partial"], True)
        self.assertIs(values["runs.stop_after_refusal"], False)

    def test_a_local_catalogue_file_is_a_path_beside_the_settings_file(self):
        folder = tempfile.mkdtemp(prefix="gitradar-lanes-")
        self.addCleanup(shutil.rmtree, folder, True)
        path = os.path.join(folder, "settings.json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump({"lanes": {"catalogue": {"enabled": True, "file": "catalog.json"}}}, handle)
        values = self.discover.load_settings(path)
        self.assertEqual(values["lanes.catalogue.file"], os.path.join(folder, "catalog.json"))

    def test_a_bad_lane_value_is_refused_by_name(self):
        bad_values = [
            ({"lanes": {"catalogue": {"enabled": "yes"}}}, "lanes.catalogue.enabled"),
            ({"lanes": {"catalogue": {"max_bytes": -1}}}, "lanes.catalogue.max_bytes"),
            ({"lanes": {"catalogue": {"url": "http://example.com/x.json"}}}, "lanes.catalogue.url"),
            ({"lanes": {"small_new": {"topics": ["MCP"]}}}, "lanes.small_new.topics"),
            ({"search": {"cap_per_run": -2}}, "search.cap_per_run"),
            ({"runs": {"honest_partial": 1}}, "runs.honest_partial"),
        ]
        for document, key in bad_values:
            with self.subTest(key=key):
                path = self.write_settings(document)
                with self.assertRaises(self.discover.SettingsError) as caught:
                    self.discover.load_settings(path)
                self.assertIn(key, str(caught.exception))

    def test_a_stage_zero_settings_file_still_loads(self):
        values = self.discover.load_settings(self.write_settings(STAGE_ZERO_SETTINGS))
        self.assertIs(values["lanes.catalogue.enabled"], False)
        self.assertIs(values["lanes.match.enabled"], False)
        self.assertIs(values["lanes.small_new.enabled"], False)
        self.assertEqual(values["scoring.engine"], "keywords")


class TokenLookupTests(LaneSettingsCase):
    """``search.cache_token``: one ``gh auth token`` lookup per run.

    The lookup is a subprocess, and every search makes one. Caching it changes
    how many subprocesses a run starts, not what it writes, so it is a switch:
    off, the run behaves exactly as it does today.
    """

    def load_module(self, settings_path):
        """Load a fresh copy of the script under this settings file."""
        from test_gitradar import load_module

        folder = tempfile.mkdtemp(prefix="gitradar-token-")
        self.addCleanup(shutil.rmtree, folder, True)
        return load_module(
            "gitradar_discover_token",
            SCRIPT,
            argv=["probe", "--settings", settings_path],
            data_dir=folder,
            testcase=self,
        )

    def fetch_twice(self, module):
        import subprocess
        from unittest import mock

        completed = mock.Mock(returncode=0, stdout="gh-token\n", stderr="")
        # Both variables are emptied rather than deleted, so the patch restores
        # whatever the runner had when the block ends.
        blank = {"GITHUB_TOKEN": "", "GH_TOKEN": ""}
        with mock.patch.dict(os.environ, blank, clear=False), \
             mock.patch.object(subprocess, "run", return_value=completed) as run:
            module._token_cache.clear()
            first = module.gh_auth_token()
            second = module.gh_auth_token()
        return first, second, run.call_count

    def test_the_switch_is_off_by_default_and_every_call_looks_again(self):
        self.assertIs(self.discover.SETTINGS["search.cache_token"], False)
        module = self.load_module(self.write_settings({}))
        first, second, calls = self.fetch_twice(module)
        self.assertEqual((first, second), ("gh-token", "gh-token"))
        self.assertEqual(calls, 2)

    def test_with_the_switch_on_one_lookup_serves_the_whole_run(self):
        module = self.load_module(self.write_settings({"search": {"cache_token": True}}))
        first, second, calls = self.fetch_twice(module)
        self.assertEqual((first, second), ("gh-token", "gh-token"))
        self.assertEqual(calls, 1, "the second call started another subprocess")

    def test_with_the_switch_on_an_environment_token_is_used_without_a_subprocess(self):
        import subprocess
        from unittest import mock

        module = self.load_module(self.write_settings({"search": {"cache_token": True}}))
        module._token_cache.clear()
        with mock.patch.dict(os.environ, {"GITHUB_TOKEN": "env-token"}, clear=False), \
             mock.patch.object(subprocess, "run") as run:
            self.assertEqual(module.gh_auth_token(), "env-token")
            self.assertEqual(module.gh_auth_token(), "env-token")
        run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
