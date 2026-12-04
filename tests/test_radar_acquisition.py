"""Acquisition outcomes: a failed scan is not an empty scan.

A failure of any kind (an outage, an expired token, a rate limit) must be
labelled as such. If it came back looking like a genuinely empty result, the
tuner would read it as a real observation of zero finds and lower the
threshold. These contracts keep a failed run and a quiet run apart.
"""
from __future__ import annotations

import urllib.error
from unittest import mock

import radar_support as T
from radar_support import pytest


@pytest.fixture()
def radar():
    return T.load_radar("acquisition_outcomes")


def _search(radar, side_effect):
    with mock.patch.object(radar, "gh_auth_token", return_value="tok"), \
            mock.patch.object(radar, "wait_for_rate_limit"), \
            mock.patch.object(radar.urllib.request, "urlopen", side_effect=side_effect):
        return radar.github_search("language:python")


def test_missing_token_is_unauthenticated_not_empty(radar):
    with mock.patch.object(radar, "gh_auth_token", return_value=""):
        items, total = radar.github_search("language:python")

    assert (items, total) == ([], 0)
    assert radar.last_search_outcome()["outcome"] == radar.ACQ_NO_AUTH


def test_rate_limit_is_typed(radar):
    err = urllib.error.HTTPError("u", 429, "Too Many Requests", {}, None)
    _search(radar, err)
    assert radar.last_search_outcome()["outcome"] == radar.ACQ_RATE_LIMITED


def test_permission_denied_is_typed(radar):
    err = urllib.error.HTTPError("u", 403, "Forbidden", {}, None)
    _search(radar, err)
    assert radar.last_search_outcome()["outcome"] == radar.ACQ_FORBIDDEN


def test_timeout_is_typed(radar):
    _search(radar, TimeoutError("timed out"))
    assert radar.last_search_outcome()["outcome"] == radar.ACQ_TIMEOUT


def test_generic_error_is_typed(radar):
    _search(radar, RuntimeError("connection reset"))
    assert radar.last_search_outcome()["outcome"] == radar.ACQ_ERROR


def test_successful_empty_search_is_ok(radar):
    """Crucially, a genuinely empty scan must read as ok, not as a failure."""
    class Resp:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self): return b'{"items": [], "total_count": 0}'

    _search(radar, lambda *a, **k: Resp())
    assert radar.last_search_outcome()["outcome"] == radar.ACQ_OK


def load_tests(loader, tests, pattern):
    return pytest.suite(globals())
