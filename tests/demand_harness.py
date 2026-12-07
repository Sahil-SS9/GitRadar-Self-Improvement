"""Shared harness for the demand command tests (Stage 4a).

``CommandCase.command`` runs ``main(["check", ...])`` -- the function the
command line runs -- with GitHub faked at the module's one opener call, ``_open``, the token
supplied through the environment and the clock frozen at ``NOW``. Tests built
on it never call a helper the command does not use, so a defect cannot hide
behind one. Not a test file: unittest discovery skips it.
"""

import contextlib
import io
import json
import os
import shutil
import socket
import sqlite3
import tempfile
import unittest
import urllib.error
from datetime import datetime, timezone
from unittest import mock

from test_gitradar import load_module

DEMAND = "scripts/gitradar-demand.py"
NOW = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)
WINDOW_START = "2025-12-07"  # 365 days before NOW


def clock_at(*instants):
    """A datetime class whose now() walks through ``instants``, then repeats the last."""
    queue = list(instants)

    class _Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            at = queue.pop(0) if len(queue) > 1 else queue[0]
            return at if tz is None else at.astimezone(tz)

    return _Clock


_Clock = clock_at(NOW)


def page(payload):
    body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    handle = mock.MagicMock()
    handle.read.return_value = body
    handle.__enter__.return_value = handle
    handle.__exit__.return_value = False
    return handle


def good_issues(link="https://github.com/acme/tool/issues/1", author="ana", body="I need this"):
    return page({"total_count": 1, "incomplete_results": False, "items": [{
        "html_url": link, "title": "Wanted", "body": body,
        "created_at": "2026-11-01T00:00:00Z", "user": {"login": author}}]})


def good_discussions():
    return page({"data": {"search": {"discussionCount": 1, "nodes": [{
        "title": "Anyone?", "url": "https://github.com/acme/tool/discussions/7",
        "createdAt": "2026-11-02T10:00:00Z", "author": {"login": "cy"}, "body": "wanted"}]}}})


def good_hn(n=1, author="pg", text="Ask HN: anyone built this?", created="2026-11-03T09:30:00.000Z"):
    return page({"nbHits": n, "hits": [{
        "objectID": str(1000 + i), "author": author, "created_at": created, "title": f"{text} {i}" if n > 1 else text,
        "story_text": None, "comment_text": None, "_tags": ["story"]} for i in range(n)]})


def refusal(code, headers=None, body=b"{}"):
    return urllib.error.HTTPError("https://api.github.com/x", code, "reason",
                                  headers or {}, io.BytesIO(body))


class CommandCase(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="gitradar-demand-cmd-")
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.db = os.path.join(self.folder, "demand.sqlite")
        self.settings_path = os.path.join(self.folder, "settings.json")
        self.module = load_module("demand_cmd", DEMAND, argv=["probe"], testcase=self)
        self.write_settings(issues=True, discussions=False)

    def write_settings(self, issues, discussions, per_phrase=2, per_day=40, hn=False, hn_per_day=40):
        with open(self.settings_path, "w", encoding="utf-8") as handle:
            json.dump({"paths": {"data_dir": os.path.join(self.folder, "data"),
                                 "output_dir": os.path.join(self.folder, "out")},
                       "demand": {
                "db_path": self.db, "window_days": 365,
                "requests": {"per_phrase": per_phrase, "per_check": 6, "per_day": per_day, "hn_per_day": hn_per_day},
                "sources": {"github_issues": issues, "github_discussions": discussions,
                            "hacker_news": hn}}}, handle)

    def report(self, extra=(), at=None):
        """Run the report command. Returns (exit code, stdout, stderr)."""
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, {"GITHUB_TOKEN": "test-token", "DRY_RUN": ""}), \
                mock.patch.object(self.module, "datetime", clock_at(*at) if at else _Clock), \
                mock.patch.object(self.module, "_open", side_effect=AssertionError("the report made a request")), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = self.module.main(["report", "--settings", self.settings_path, *extra])
        return code, out.getvalue(), err.getvalue()

    def command(self, replies, idea="agent memory store", at=None, extra=(), sleeps=None):
        """Run the check command. Returns (exit code, stdout, stderr, requests)."""
        requests = []
        self.sent_headers = []

        def opener(request, timeout=None, context=None):
            self.sent_headers.append({k.lower(): v for k, v in request.header_items()})
            data = getattr(request, "data", None)
            requests.append((request.full_url, json.loads(data) if data else None))
            reply = replies[min(len(requests), len(replies)) - 1]
            if isinstance(reply, BaseException):
                raise reply
            return reply

        out, err = io.StringIO(), io.StringIO()
        env = {"GITHUB_TOKEN": "test-token", "DRY_RUN": ""}
        with mock.patch.dict(os.environ, env), \
                mock.patch.object(self.module, "datetime", clock_at(*at) if at else _Clock), \
                mock.patch.object(self.module, "_open", opener), \
                mock.patch("time.sleep", (sleeps.append if sleeps is not None else (lambda _s: None))), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = self.module.main(["check", "--idea", idea, "--settings", self.settings_path, *extra])
        return code, out.getvalue(), err.getvalue(), requests

    def query_text(self, request):
        from urllib.parse import parse_qs, urlsplit
        url, payload = request
        if payload is not None:
            return payload["variables"]["q"]
        return parse_qs(urlsplit(url).query)["q"][0]

    def db_rows(self, table):
        conn = sqlite3.connect(self.db)
        self.addCleanup(conn.close)
        conn.row_factory = sqlite3.Row
        return conn.execute(f"SELECT * FROM {table}").fetchall()


