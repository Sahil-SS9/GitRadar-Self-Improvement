"""Pipeline contracts: the collectors, filters, tuner and loading of the script.

Each test pins behaviour that already works, so a later change can show a
before and after. Known defects are labelled as defects in the test that
characterises them.

Isolation: the script runs at import time, reads ``--mode``, ``--help`` and
``--settings`` from ``sys.argv``, and derives its folders from its settings.
``load_radar()`` restores the caller's argv and re-points every state path at
a throwaway folder, so no test touches a real checkout.
"""
from __future__ import annotations

from unittest import mock

from radar_support import load_radar, pytest


@pytest.fixture(scope="module")
def radar():
    return load_radar()


def test_search_has_no_rate_limit_sentinel(radar):
    """Private github_search returns ([], 0) — it does not use the public -1 sentinel.

    This guards against a future 'fix' that imposes the public contract on
    this variant without a deliberate decision.
    """
    with mock.patch.object(radar, "gh_auth_token", return_value="tok"), \
            mock.patch.object(radar, "wait_for_rate_limit"), \
            mock.patch.object(radar.urllib.request, "urlopen", side_effect=TimeoutError("boom")):
        items, total = radar.github_search("language:python")

    assert items == []
    assert total == 0
    assert total != -1


def test_search_without_token_returns_empty(radar):
    with mock.patch.object(radar, "gh_auth_token", return_value=""):
        items, total = radar.github_search("language:python")
    assert (items, total) == ([], 0)


def load_tests(loader, tests, pattern):
    return pytest.suite(globals())
