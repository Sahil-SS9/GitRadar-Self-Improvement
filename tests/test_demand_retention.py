"""Stage 4a: stored evidence is kept for the window plus 30 days, then pruned.

A check prunes, in one transaction, evidence whose post is older than 395
days (the 365-day window plus 30), with its found rows, plus coverage rows
whose window ended before then and budget days before then. A post inside the
window plus 30 days stays (it is outside the window, so it is not counted, but
a window that slides back still finds it). Checked through the command.
"""

import sqlite3
import unittest

from demand_harness import CommandCase, NOW, good_issues


class RetentionTests(CommandCase):
    def seed(self):
        module = self.module
        conn = module.open_store(self.db)
        self.addCleanup(conn.close)
        old = module._record("ana", "https://github.com/o/r/issues/1", "2025-11-01T00:00:00Z", "old old old", "agent memory store")
        edge = module._record("bo", "https://github.com/o/r/issues/2", "2025-11-20T00:00:00Z", "older but kept", "agent memory store")
        conn.execute("BEGIN")
        module.write_evidence(conn, "github_issues", [old, edge], NOW)
        conn.execute("COMMIT")
        conn.execute("INSERT INTO coverage (source, phrase, window_start, window_end, state) VALUES"
                     " ('github_issues', 'agent memory store', '2024-10-01', '2025-10-01', 'ok')")
        conn.execute("INSERT INTO budget (day, used) VALUES ('2025-09-01', 3)")

    def links(self):
        return sorted(row["link"] for row in self.db_rows("evidence"))

    def test_evidence_older_than_the_window_plus_30_days_is_pruned_and_the_rest_kept(self):
        self.seed()
        code, out, _, _ = self.command([good_issues()])
        self.assertEqual(code, 0)
        self.assertEqual(self.links(), sorted(["https://github.com/o/r/issues/2",
                                               "https://github.com/acme/tool/issues/1"]))
        self.assertIn("Pruned 1 stored post", out)

    def test_the_found_rows_of_a_pruned_post_go_with_it(self):
        self.seed()
        self.command([good_issues()])
        hashes = {row["raw_sha256"] for row in self.db_rows("evidence")}
        self.assertTrue({row["raw_sha256"] for row in self.db_rows("found")} <= hashes)

    def test_old_coverage_and_budget_rows_are_pruned_too(self):
        self.seed()
        self.command([good_issues()])
        windows = [row["window_end"] for row in self.db_rows("coverage")]
        self.assertNotIn("2025-10-01", windows)
        self.assertNotIn("2025-09-01", [row["day"] for row in self.db_rows("budget")])

    def test_a_post_outside_the_window_is_kept_but_never_counted(self):
        self.seed()
        _, out, _, _ = self.command([good_issues()])
        self.assertIn("1 posts, 1 people", [l for l in out.splitlines() if l.startswith("github_issues:")][0])

    def test_a_failed_prune_leaves_everything_in_place(self):
        self.seed()
        before = self.links()
        conn = sqlite3.connect(self.db)
        self.addCleanup(conn.close)
        conn.execute("CREATE TRIGGER stop_prune BEFORE DELETE ON coverage BEGIN SELECT RAISE(ABORT, 'no'); END")
        conn.commit()
        with self.assertRaises(sqlite3.DatabaseError):
            c = self.module.open_store(self.db)
            self.addCleanup(c.close)
            self.module.prune(c, NOW, 365)
        self.assertEqual(self.links(), before, "a half-finished prune removed evidence")


if __name__ == "__main__":
    unittest.main()
