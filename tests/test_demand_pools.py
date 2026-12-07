"""Stage 4a: the day's budget is kept per pool.

GitHub (issues and discussions) and Hacker News each have their own daily
pool of 40, so one source's busy day can never use up the other's. A file
written before pools existed keeps its count, as the GitHub pool.
"""

import os
import shutil
import sqlite3
import tempfile
import unittest

from test_gitradar import load_module

DEMAND = "scripts/gitradar-demand.py"


class PoolTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="gitradar-demand-pools-")
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.db = os.path.join(self.folder, "demand.sqlite")
        self.module = load_module("demand_pools", DEMAND, argv=["probe"], testcase=self)

    def test_one_pool_being_spent_leaves_the_other_untouched(self):
        conn = self.module.open_store(self.db)
        self.addCleanup(conn.close)
        self.assertTrue(self.module.reserve(conn, "2026-12-07", 2, 2, pool="github"))
        self.assertFalse(self.module.reserve(conn, "2026-12-07", 1, 2, pool="github"))
        self.assertTrue(self.module.reserve(conn, "2026-12-07", 2, 2, pool="hacker_news"))

    def test_the_default_pool_is_github(self):
        conn = self.module.open_store(self.db)
        self.addCleanup(conn.close)
        self.module.reserve(conn, "2026-12-07", 1, 40)
        rows = conn.execute("SELECT pool, used FROM budget").fetchall()
        self.assertEqual([(r["pool"], r["used"]) for r in rows], [("github", 1)])

    def test_a_file_from_before_pools_keeps_its_count_as_the_github_pool(self):
        old = sqlite3.connect(self.db)
        old.executescript("CREATE TABLE budget (day TEXT PRIMARY KEY, used INTEGER NOT NULL DEFAULT 0);"
                          "INSERT INTO budget VALUES ('2026-12-07', 39);")
        old.commit()
        old.close()
        conn = self.module.open_store(self.db)
        self.addCleanup(conn.close)
        self.assertTrue(self.module.reserve(conn, "2026-12-07", 1, 40))
        self.assertFalse(self.module.reserve(conn, "2026-12-07", 1, 40), "the old count was lost")
        self.assertTrue(self.module.reserve(conn, "2026-12-07", 1, 40, pool="hacker_news"))


if __name__ == "__main__":
    unittest.main()
