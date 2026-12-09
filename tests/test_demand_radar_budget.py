"""Stage 4a: the radar and the demand check can share one day's GitHub search budget.

Design: the daily radar and the idea check draw on one reservation pool, so a
heavy check day cannot starve the 04:30 run. Off by default
(demand.radar_shares_budget): with it off the radar writes nothing anywhere
and the check ignores the radar. With it on, the radar notes each search it
makes in the demand file (never blocked, never slowed, and a broken file never
breaks a radar run) and the check refuses once checks plus radar reach the
day's cap.
"""

import json
import os
import shutil
import sqlite3
import tempfile
import unittest
from unittest import mock

from demand_harness import CommandCase, good_issues
from test_gitradar import load_module

DISCOVER = "scripts/gitradar-discover.py"


class RadarSideTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="gitradar-demand-radar-")
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.db = os.path.join(self.folder, "demand.sqlite")

    def radar(self, shares):
        path = os.path.join(self.folder, "settings.json")
        demand = {"db_path": self.db}
        if shares is not None:
            demand["radar_shares_budget"] = shares
        with open(path, "w", encoding="utf-8") as handle:
            json.dump({"demand": demand}, handle)
        return load_module("radar_budget_probe", DISCOVER, argv=["probe", "--settings", path], testcase=self)

    def search(self, radar):
        answer = mock.MagicMock()
        answer.read.return_value = json.dumps({"items": [], "total_count": 0}).encode()
        answer.__enter__.return_value = answer
        answer.__exit__.return_value = False
        with mock.patch.object(radar, "gh_auth_token", return_value="tok"), \
                mock.patch.object(radar, "wait_for_rate_limit"), \
                mock.patch.object(radar.urllib.request, "urlopen", return_value=answer):
            return radar.github_search("language:python")

    def used(self):
        conn = sqlite3.connect(self.db)
        self.addCleanup(conn.close)
        return conn.execute("SELECT used, radar_used FROM budget").fetchall()

    def test_off_by_default_the_radar_writes_nothing(self):
        self.assertIs(self.radar(None).SETTINGS["demand.radar_shares_budget"], False)
        self.search(self.radar(None))
        self.assertFalse(os.path.exists(self.db))

    def test_on_each_radar_search_is_noted_in_the_shared_pool(self):
        radar = self.radar(True)
        self.search(radar)
        self.search(radar)
        self.assertEqual([tuple(row) for row in self.used()], [(0, 2)])

    def test_a_broken_demand_file_never_breaks_a_radar_search(self):
        with open(self.db, "w", encoding="utf-8") as handle:
            handle.write("this is not a database")
        radar = self.radar(True)
        items, total = self.search(radar)
        self.assertEqual((items, total), ([], 0))

    def test_the_setting_must_be_true_or_false(self):
        path = os.path.join(self.folder, "bad.json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump({"demand": {"radar_shares_budget": "yes"}}, handle)
        with self.assertRaises(SystemExit):
            load_module("radar_budget_bad", DISCOVER, argv=["probe", "--settings", path], testcase=self)


class CheckSideTests(CommandCase):
    def set_radar_use(self, count, shares):
        with open(self.settings_path, encoding="utf-8") as handle:
            settings = json.load(handle)
        settings["demand"]["radar_shares_budget"] = shares
        with open(self.settings_path, "w", encoding="utf-8") as handle:
            json.dump(settings, handle)
        conn = self.module.open_store(self.db)
        conn.execute("INSERT INTO budget (day, pool, used, radar_used) VALUES ('2026-12-07', 'github', 0, ?)", (count,))
        conn.close()

    def test_sharing_on_a_radar_that_used_the_whole_day_leaves_the_check_nothing(self):
        self.write_settings(issues=True, discussions=False, per_day=40)
        self.set_radar_use(40, True)
        code, out, _, requests = self.command([good_issues()])
        self.assertEqual(requests, [])
        self.assertIn("refused (budget_spent)", out)
        self.assertNotEqual(code, 0)

    def test_sharing_on_leaves_the_check_what_the_radar_did_not_use(self):
        self.write_settings(issues=True, discussions=False, per_day=40)
        self.set_radar_use(38, True)
        _, _, _, requests = self.command([good_issues()], idea='"a store", "b store", "c store"')
        self.assertEqual(len(requests), 2)

    def test_sharing_off_the_check_ignores_the_radar(self):
        self.write_settings(issues=True, discussions=False, per_day=40)
        self.set_radar_use(500, False)
        _, _, _, requests = self.command([good_issues()])
        self.assertEqual(len(requests), 1)


if __name__ == "__main__":
    unittest.main()
