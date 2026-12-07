"""Stage 4a checkpoint 2, defect 2: failures never read as ok, through the command.

401, 403, 429, 500, 503, timeouts and dropped connections are typed ``refused``
or ``failed`` with a reason, print as such, exit non-zero, and are never
recorded as coverage (no fetch time, no rows). The last good evidence survives.
"""

import io
import os
import socket
import unittest
import urllib.error

from demand_harness import CommandCase, NOW, WINDOW_START, good_issues, good_discussions, page, refusal


class FailureTests(CommandCase):
    """Every kind of failure, through both sources, through the command."""

    CASES = {
        "401": (lambda: refusal(401), "refused", "unauthorized"),
        "403 plain": (lambda: refusal(403, body=b'{"message": "Resource not accessible"}'),
                      "refused", "permission_denied"),
        "403 quota": (lambda: refusal(403, {"X-RateLimit-Remaining": "0"}), "refused", "rate_limited"),
        "403 secondary": (lambda: refusal(403, body=b'{"message": "You have exceeded a secondary rate limit"}'),
                          "refused", "rate_limited"),
        "429": (lambda: refusal(429), "refused", "rate_limited"),
        "500": (lambda: refusal(500), "failed", "server_error"),
        "503": (lambda: refusal(503), "failed", "server_error"),
        "timeout (URLError)": (lambda: urllib.error.URLError(socket.timeout("timed out")), "failed", "timeout"),
        "timeout (TimeoutError)": (lambda: TimeoutError("timed out"), "failed", "timeout"),
        "connection reset": (lambda: ConnectionResetError("reset"), "failed", "unreachable"),
        "cut short": (lambda: OSError("incomplete read"), "failed", "unreachable"),
    }

    def check_case(self, name, source, make):
        expected_state, expected_reason = self.CASES[name][1:]
        if source == "github_discussions" and expected_reason == "permission_denied":
            expected_reason = "not_permitted"  # a login that cannot search discussions says so
        self.write_settings(issues=source == "github_issues", discussions=source == "github_discussions")
        code, out, _, _ = self.command([make()])
        with self.subTest(case=name, source=source):
            self.assertNotEqual(code, 0, "a failed source exited 0")
            self.assertIn(f"{source}: ", out)
            line = [l for l in out.splitlines() if l.startswith(f"{source}:")][0]
            self.assertNotIn(": ok", line)
            self.assertNotIn("no matches", out)
            self.assertIn("not permitted" if expected_reason == "not_permitted" else expected_state, line)
            coverage = self.db_rows("coverage")
            self.assertEqual(len(coverage), 1)
            self.assertEqual(coverage[0]["state"], expected_state)
            self.assertEqual(coverage[0]["reason"], expected_reason)
            self.assertEqual(coverage[0]["fetched_at"], "", "a failed fetch was recorded as covered")
            self.assertEqual(coverage[0]["rows"], 0)
            self.assertEqual(self.db_rows("evidence"), [])

    def test_every_failure_is_typed_never_ok_and_never_coverage_for_issues(self):
        for name, case in self.CASES.items():
            self.reset_db()
            self.check_case(name, "github_issues", case[0])

    def test_every_failure_is_typed_never_ok_and_never_coverage_for_discussions(self):
        for name, case in self.CASES.items():
            self.reset_db()
            self.check_case(name, "github_discussions", case[0])

    def reset_db(self):
        for suffix in ("", "-journal", "-wal", "-shm"):
            if os.path.exists(self.db + suffix):
                os.remove(self.db + suffix)

    def test_a_search_that_says_it_is_incomplete_is_partial_not_ok(self):
        answer = page({"total_count": 5, "incomplete_results": True, "items": []})
        code, out, _, _ = self.command([answer])
        line = [l for l in out.splitlines() if l.startswith("github_issues:")][0]
        self.assertIn("partial", line)
        self.assertNotIn("no matches", out)
        self.assertEqual(self.db_rows("coverage")[0]["state"], "partial")
        self.assertEqual(self.db_rows("coverage")[0]["reason"], "incomplete_results")

    def test_a_graphql_rate_limit_inside_a_200_answer_is_refused(self):
        self.write_settings(issues=False, discussions=True)
        answer = page({"data": None, "errors": [{"type": "RATE_LIMITED", "message": "API rate limit exceeded"}]})
        code, out, _, _ = self.command([answer])
        self.assertNotEqual(code, 0)
        self.assertEqual(self.db_rows("coverage")[0]["state"], "refused")
        self.assertEqual(self.db_rows("coverage")[0]["reason"], "rate_limited")

    def test_a_failure_after_a_good_run_keeps_the_last_good_evidence_and_says_stale(self):
        self.command([good_issues()])
        code, out, _, _ = self.command([refusal(503), refusal(503)])
        self.assertNotEqual(code, 0)
        self.assertEqual(len(self.db_rows("evidence")), 1, "the last good evidence was lost")
        coverage = self.db_rows("coverage")[0]
        self.assertEqual(coverage["state"], "failed")
        self.assertEqual(coverage["stale"], 1)
        self.assertNotEqual(coverage["fetched_at"], "", "the last good fetch time was lost")
        self.assertIn("last good", out)
        self.assertIn("2026-12-07", coverage["attempted_at"])
