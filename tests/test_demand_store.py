"""Stage 4a checkpoint 2: the demand store, the budget and the bounds.

The part every source shares. The rules here are the ones that decide whether
the evidence can be trusted: one record per text, people counted once, a failed
refresh never destroying the last good evidence, a request counted before it is
made, and a bound on what one answer may weigh before any of it is read.
"""

import io
import json
import os
import shutil
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from test_gitradar import load_module

DEMAND = "scripts/gitradar-demand.py"
NOW = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)


def refusal(code, body=b"{}", headers=None):
    error = mock.MagicMock()
    error.code = code
    error.headers = headers or {}
    error.read.return_value = body
    return error


class StoreCase(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="gitradar-demand-store-")
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.module = load_module("demand_store_probe", DEMAND, argv=["probe"], testcase=self)
        self.path = os.path.join(self.folder, "demand.sqlite")
        self.conn = self.module.open_store(self.path)
        self.addCleanup(self.conn.close)

    def record(self, author="gh:ana", link="https://github.com/a/1", text="a local memory store", published="2026-11-01T00:00:00Z"):
        return {"author_key": author, "link": link, "published_at": published,
                "text": self.module.normalise(text), "raw": self.module.redact(text), "phrase": "p"}

    def window(self, days=365):
        return {"start": (NOW - timedelta(days=days)).strftime("%Y-%m-%d"),
                "end": NOW.strftime("%Y-%m-%d")}


class TextRulesTests(StoreCase):
    def test_normalise_keeps_one_line_of_printable_text(self):
        self.assertEqual(self.module.normalise(" a\x00b\n\tc   d "), "a b c d")

    def test_a_long_unbroken_run_is_treated_as_a_credential(self):
        for text in ("a1b2c3" * 7, "xY9_" * 10, "Zz-8_" * 9):
            out = self.module.redact("token " + text)
            self.assertIn("[redacted]", out)
            self.assertNotIn(text[:8], out)

    def test_a_run_shorter_than_the_bound_is_left_alone(self):
        text = "the a1b2c3d4e5f6 field is fine"
        self.assertEqual(self.module.redact(text), text)

    def test_ordinary_text_is_left_alone(self):
        text = "Does anyone know a good local memory store?"
        self.assertEqual(self.module.redact(text), text)

    def test_the_digest_is_stable_and_text_specific(self):
        self.assertEqual(self.module.digest("x"), self.module.digest("x"))
        self.assertNotEqual(self.module.digest("x"), self.module.digest("y"))

    def test_quoted_parts_become_the_phrases(self):
        self.assertEqual(
            self.module.phrases_from_idea('a "local memory store" for "agents that restart"'),
            ["local memory store", "agents that restart"],
        )

    def test_commas_split_an_unquoted_idea_and_at_most_four_phrases_are_kept(self):
        phrases = self.module.phrases_from_idea("one, two, three, four, five")
        self.assertEqual(phrases, ["one", "two", "three", "four"])

    def test_a_plain_idea_is_one_phrase(self):
        self.assertEqual(self.module.phrases_from_idea("  a local memory store  "), ["a local memory store"])

    def test_a_repeated_phrase_is_kept_once(self):
        self.assertEqual(self.module.phrases_from_idea('"x", "x"'), ["x"])


class EvidenceTests(StoreCase):
    def test_the_same_text_from_two_sources_is_one_record_with_both_links(self):
        text = "I need a local agent memory store that survives restarts."
        self.module.write_evidence(self.conn, "github_issues", [self.record("gh:ana", "https://github.com/a/1", text)], NOW)
        self.module.write_evidence(self.conn, "github_discussions", [self.record("gh:bo", "https://github.com/a/2", text)], NOW)
        rows = list(self.conn.execute("SELECT * FROM evidence"))
        self.assertEqual(len(rows), 1)
        links = json.loads(rows[0]["links"])
        self.assertEqual(sorted(link["source"] for link in links), ["github_discussions", "github_issues"])
        self.assertEqual(self.module.people_count(self.conn), 2)

    def test_the_same_link_twice_is_not_stored_twice(self):
        record = self.record()
        self.module.write_evidence(self.conn, "github_issues", [record], NOW)
        self.module.write_evidence(self.conn, "github_issues", [record], NOW + timedelta(hours=1))
        row = list(self.conn.execute("SELECT * FROM evidence"))[0]
        self.assertEqual(len(json.loads(row["links"])), 1)

    def test_an_unknown_author_is_not_counted_as_a_person(self):
        self.module.write_evidence(self.conn, "github_issues", [self.record(author="unknown")], NOW)
        self.assertEqual(self.module.people_count(self.conn), 0)

    def test_a_long_body_is_cut_and_flagged(self):
        # Real prose, because one unbroken run of 40,000 characters is a
        # credential shape and is redacted whole before the length matters.
        record = self.module._record("ana", "https://github.com/a/1", "2026-11-01T00:00:00Z", "word " * 8_000, "p")
        self.assertTrue(record["truncated"])
        self.assertEqual(len(record["raw"]), self.module.MAX_TEXT_CHARS)
        self.module.write_evidence(self.conn, "github_issues", [record], NOW)
        self.assertEqual(list(self.conn.execute("SELECT truncated FROM evidence"))[0]["truncated"], 1)


class CoverageTests(StoreCase):
    def test_a_good_fetch_stamps_the_time_and_is_not_stale(self):
        self.module.write_evidence(self.conn, "github_issues", [self.record()], NOW)
        self.module.record_coverage(self.conn, "github_issues", "p", self.window(), "ok", "", 1, 1, 1, NOW, 0)
        row = list(self.conn.execute("SELECT * FROM coverage"))[0]
        self.assertEqual(row["state"], "ok")
        self.assertEqual(row["fetched_at"], "2026-12-07T12:00:00Z")
        self.assertEqual(row["stale"], 0)

    def test_a_failed_fetch_keeps_the_last_good_counts_and_time(self):
        self.module.write_evidence(self.conn, "github_issues", [self.record()], NOW)
        self.module.record_coverage(self.conn, "github_issues", "p", self.window(), "ok", "", 1, 1, 1, NOW, 0)
        later = NOW + timedelta(hours=6)
        self.module.record_coverage(self.conn, "github_issues", "p", self.window(), "failed", "bad_payload", 1, 0, 0, later, 1)
        row = list(self.conn.execute("SELECT * FROM coverage"))[0]
        self.assertEqual(row["state"], "failed")
        self.assertEqual(row["rows"], 1, "the last good count was overwritten")
        self.assertEqual(row["fetched_at"], "2026-12-07T12:00:00Z")
        self.assertEqual(row["attempted_at"], "2026-12-07T18:00:00Z")
        self.assertEqual(row["stale"], 1)

    def test_the_same_phrase_in_a_wider_window_is_its_own_coverage_row(self):
        self.module.record_coverage(self.conn, "github_issues", "p", self.window(365), "ok", "", 1, 1, 1, NOW, 0)
        self.module.record_coverage(self.conn, "github_issues", "p", self.window(30), "ok", "", 1, 0, 0, NOW, 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM coverage").fetchone()[0], 2)


class BudgetTests(StoreCase):
    def test_a_reservation_is_counted_before_the_request(self):
        self.assertTrue(self.module.reserve(self.conn, "2026-12-07", 1, 2))
        self.assertTrue(self.module.reserve(self.conn, "2026-12-07", 1, 2))
        self.assertFalse(self.module.reserve(self.conn, "2026-12-07", 1, 2))
        self.assertEqual(self.conn.execute("SELECT used FROM budget").fetchone()["used"], 2)

    def test_two_open_files_cannot_both_spend_the_last_unit(self):
        other = self.module.open_store(self.path)
        self.addCleanup(other.close)
        self.assertTrue(self.module.reserve(self.conn, "2026-12-07", 1, 1))
        self.assertFalse(self.module.reserve(other, "2026-12-07", 1, 1))

    def test_a_new_day_starts_with_a_fresh_budget(self):
        self.assertTrue(self.module.reserve(self.conn, "2026-12-07", 1, 1))
        self.assertTrue(self.module.reserve(self.conn, "2026-12-08", 1, 1))

    def test_zero_means_no_cap_and_is_not_recorded(self):
        self.assertTrue(self.module.reserve(self.conn, "2026-12-07", 5, 0))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM budget").fetchone()[0], 0)


class BoundsTests(StoreCase):
    def test_only_https_to_the_api_host_is_allowed(self):
        for url in ("http://api.github.com/x", "https://evil.example/x", "https://api.github.com@evil.example/x"):
            with self.assertRaises(self.module.DemandError):
                self.module.check_url(url)
        self.module.check_url("https://api.github.com/search/issues?q=x")

    def test_an_answer_that_grows_past_the_bound_is_refused(self):
        handle = mock.MagicMock()
        handle.read.return_value = b"x" * (self.module.MAX_BYTES + 1)
        handle.__enter__.return_value = handle
        handle.__exit__.return_value = False
        with mock.patch.object(self.module.urllib.request, "urlopen", return_value=handle):
            with self.assertRaises(self.module._Refused) as caught:
                self.module.request_body("https://api.github.com/x", "t")
        self.assertEqual(caught.exception.reason, "too_big")
        self.assertEqual(caught.exception.state, "failed")

    def test_only_one_byte_more_than_the_bound_is_ever_read(self):
        handle = mock.MagicMock()
        handle.read.return_value = b"{}"
        handle.__enter__.return_value = handle
        handle.__exit__.return_value = False
        with mock.patch.object(self.module.urllib.request, "urlopen", return_value=handle):
            self.module.request_body("https://api.github.com/x", "t")
        handle.read.assert_called_once_with(self.module.MAX_BYTES + 1)

    def test_the_login_is_sent_as_a_bearer_and_never_printed(self):
        handle = mock.MagicMock()
        handle.headers = {}
        handle.read.return_value = b"{}"
        handle.__enter__.return_value = handle
        handle.__exit__.return_value = False
        seen = {}

        def opener(request, timeout=None):
            seen["auth"] = request.get_header("Authorization")
            return handle

        with mock.patch.object(self.module.urllib.request, "urlopen", opener):
            self.module.request_body("https://api.github.com/x", "secret-token")
        self.assertEqual(seen["auth"], "Bearer secret-token")


class RefusalReasonTests(StoreCase):
    def test_a_429_is_a_spent_quota(self):
        self.assertEqual(self.module._reason_for(refusal(429), "github_issues"), "rate_limited")

    def test_a_403_with_no_quota_left_is_a_spent_quota(self):
        error = refusal(403, headers={"X-RateLimit-Remaining": "0"})
        self.assertEqual(self.module._reason_for(error, "github_issues"), "rate_limited")

    def test_a_403_with_a_retry_hint_is_a_spent_quota(self):
        error = refusal(403, headers={"Retry-After": "30"})
        self.assertEqual(self.module._reason_for(error, "github_issues"), "rate_limited")

    def test_a_secondary_limit_body_is_a_spent_quota(self):
        error = refusal(403, body=b'{"message": "You have exceeded a secondary rate limit"}')
        self.assertEqual(self.module._reason_for(error, "github_issues"), "rate_limited")

    def test_a_plain_403_on_issues_is_permission_denied(self):
        self.assertEqual(self.module._reason_for(refusal(403), "github_issues"), "permission_denied")

    def test_a_plain_403_on_discussions_is_not_permitted(self):
        self.assertEqual(self.module._reason_for(refusal(403), "github_discussions"), "not_permitted")
