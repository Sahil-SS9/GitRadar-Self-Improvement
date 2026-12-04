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

from radar_support import api_item, load_radar, pytest


@pytest.fixture(scope="module")
def radar():
    return load_radar()


def test_search_has_no_rate_limit_sentinel(radar):
    """github_search returns ([], 0) — it does not use the public -1 sentinel.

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


def test_classification_is_wired_and_produces_labels(radar):
    """Private classification is wired — unlike public it emits the field."""
    classified = radar.classify_all([api_item("acme/alpha")])
    assert len(classified) == 1
    row = classified[0]
    assert "score" in row and "classification" in row and "why" in row
    assert isinstance(row["score"], (int, float))
    assert row["classification"] in {
        "ADOPT", "EXTRACT", "FORK/PRODUCT", "PLUGIN/SKILL", "INSPIRATION", "NOISE",
    }
    assert row["why"]


def test_classify_all_sorts_by_score_descending(radar):
    """Genuinely unsorted input must come back in descending score order.

    The previous version fed already-ordered input (huge then tiny) and only
    checked that the result was monotonic, which an implementation that
    returned its input untouched would also satisfy. This version supplies
    the LOW score first, so identity order and score order disagree, and
    asserts the returned identities as well as strict descending order.
    """
    # Low-signal item FIRST, high-signal item SECOND.
    low = api_item(
        "acme/tiny",
        stargazers_count=5,
        description="",
        topics=[],
        language="",
        pushed_at="2020-01-01T00:00:00Z",
        created_at="2020-01-01T00:00:00Z",
    )
    high = api_item(
        "acme/huge",
        stargazers_count=90000,
        topics=["llm", "mcp", "agent"],
        description="agent tooling mcp server plugin skill for llm workflows",
        pushed_at="2026-11-20T00:00:00Z",
        created_at="2026-11-01T00:00:00Z",
    )

    rows = radar.classify_all([low, high])

    returned = [r["full_name"] for r in rows]
    scores = [r["score"] for r in rows]

    # Identity proves real reordering happened, not incidental monotonicity.
    assert returned == ["acme/huge", "acme/tiny"], f"input order was not sorted: {returned}"
    # Distinct, strictly descending scores.
    assert scores[0] > scores[1], f"scores not strictly descending: {scores}"


def test_classify_all_preserves_items_while_sorting(radar):
    """Sorting must not drop or duplicate rows."""
    rows = radar.classify_all([
        api_item("acme/b", stargazers_count=10, description="", topics=[], language=""),
        api_item("acme/a", stargazers_count=50000, topics=["llm", "mcp", "agent"]),
        api_item("acme/c", stargazers_count=2000, topics=["mcp"]),
    ])
    assert len(rows) == 3
    assert {r["full_name"] for r in rows} == {"acme/a", "acme/b", "acme/c"}


def load_tests(loader, tests, pattern):
    return pytest.suite(globals())
