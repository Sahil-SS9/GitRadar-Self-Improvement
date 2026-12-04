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
import json
from pathlib import Path
from radar_support import _REAL_PATHS
import sys
from radar_support import REPO_ROOT
from radar_support import STATE_PATH_ATTRS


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
    """Classification is wired and emits the field."""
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


ONE_QUERY = [{"q": "language:python stars:>25", "sort": "stars", "order": "desc"}]


def test_collect_daily_persists_cache_without_touching_real_state(radar):
    """The real cache writer must run and its written cache must be readable.

    The previous version of this test replaced ``save_cache_v2`` with an
    inert mock, so it asserted neither a write nor a round trip: a no-op
    writer would have passed it. This version keeps the REAL writer (spied
    with ``wraps=``) so production persistence actually executes, then
    parses the file it wrote.

    Acquisition is still mocked, and every cache/state path stays inside
    the disposable fixture root created by ``load_radar``.
    """
    real_cache = Path(_REAL_PATHS["CACHE_FILE"])
    real_before = real_cache.stat().st_mtime_ns if real_cache.exists() else None

    # Fresh, disposable store for this test: no prior cache on disk.
    assert not Path(radar.CACHE_FILE).exists()

    def search(query, sort="stars", order="desc", per_page=100, page=1):
        if page == 1:
            return [api_item("acme/alpha", pushed_at="2026-11-21T09:00:00Z")], 1
        return [], 1

    with mock.patch.object(radar, "scrape_all_trending", return_value=[]), \
            mock.patch.object(radar, "github_search", side_effect=search), \
            mock.patch.object(radar, "save_cache_v2", wraps=radar.save_cache_v2) as save_spy:
        repos, extra = radar.collect_daily(ONE_QUERY)

    # The real writer was reached...
    assert save_spy.call_count == 1
    # ...and it actually put a file on disk inside the isolated root.
    cache_path = Path(radar.CACHE_FILE)
    assert str(cache_path).startswith(radar._isolated_root)
    assert cache_path.exists(), "the real writer produced no cache file"

    # Parse what production wrote, rather than trusting the call count.
    written = json.loads(cache_path.read_text(encoding="utf-8"))
    assert "seen" in written
    seen = written["seen"]
    assert isinstance(seen, dict)
    assert "acme/alpha" in seen, f"collected repo missing from cache: {sorted(seen)}"

    entry = seen["acme/alpha"]
    assert set(entry) >= {"first_seen", "last_pushed"}, entry
    assert entry["last_pushed"] == "2026-11-21T09:00:00Z"

    # A real round trip: the loader reads the same file back.
    active, pushed_map = radar.load_cache_v2()
    assert "acme/alpha" in active
    assert pushed_map.get("acme/alpha") == "2026-11-21T09:00:00Z"

    # Production isolation still holds.
    real_after = real_cache.stat().st_mtime_ns if real_cache.exists() else None
    assert real_after == real_before, "the deployed/checkout cache must not be written"


def test_weekly_re_evaluated_counts_real_checks(radar):
    """FIXED (Phase 1D): `re_evaluated` counts repos actually checked.

    It used to be `len(active_cache)` — an inventory count reported as if
    every tracked repo had been re-checked. A run that re-verified nothing
    still claimed the whole cache had been evaluated.
    """
    cache = {"acme/alpha", "acme/beta", "acme/gamma"}

    def search(query, sort="stars", order="desc", per_page=100, page=1):
        return [], 0          # nothing returned: nothing was checked

    with mock.patch.object(radar, "load_cache_v2", return_value=(cache, {})), \
            mock.patch.object(radar, "save_cache_v2"), \
            mock.patch.object(radar, "scrape_all_trending", return_value=[]), \
            mock.patch.object(radar, "enrich_trending_metadata",
                              side_effect=lambda repos, limit=None: list(repos)), \
            mock.patch.object(radar, "github_search", side_effect=search):
        _, extra = radar.collect_weekly(ONE_QUERY)

    assert extra["checked"] == 0, "claimed checks that never happened"
    # Discovery not returning a repo means it was NOT QUERIED, not unavailable.
    assert extra["not_queried"] == 3
    assert extra["recheck"]["enabled"] is False, "recheck ran without an operator budget"
    assert extra["cache_size"] == 3, "inventory count must stay separate"
    assert extra["re_evaluated"] == 0


def test_weekly_counts_only_repos_genuinely_checked(radar):
    """A repo returned by this run counts as checked; the others do not."""
    cache = {"acme/alpha", "acme/gone"}
    returned = [api_item("acme/alpha")]

    def search(query, sort="stars", order="desc", per_page=100, page=1):
        return (returned, 1) if page == 1 else ([], 1)

    with mock.patch.object(radar, "load_cache_v2", return_value=(cache, {})), \
            mock.patch.object(radar, "save_cache_v2"), \
            mock.patch.object(radar, "scrape_all_trending", return_value=[]), \
            mock.patch.object(radar, "enrich_trending_metadata",
                              side_effect=lambda repos, limit=None: list(repos)), \
            mock.patch.object(radar, "github_search", side_effect=search):
        _, extra = radar.collect_weekly(ONE_QUERY)

    assert extra["checked"] == 1
    assert extra["not_queried"] == 1
    assert extra["re_evaluated"] == 1


def test_absent_repo_is_retained_not_deleted_from_watchlist(radar):
    """FIXED (Phase 1D): absence from discovery is not a deletion instruction.

    `collect_weekly` built its saved set from an empty set, so every weekly
    run replaced the whole watchlist with whatever that single scan
    returned. A temporarily unreachable repo silently vanished.
    """
    cache = {"acme/alpha", "acme/quiet", "acme/temporarily-gone"}
    saved: dict = {}

    def fake_save(seen_set, pushed_map=None, checked_set=None):
        saved["seen"] = set(seen_set)
        saved["checked"] = set(checked_set or ())

    def search(query, sort="stars", order="desc", per_page=100, page=1):
        return ([api_item("acme/alpha")], 1) if page == 1 else ([], 1)

    with mock.patch.object(radar, "load_cache_v2", return_value=(cache, {})), \
            mock.patch.object(radar, "save_cache_v2", side_effect=fake_save), \
            mock.patch.object(radar, "scrape_all_trending", return_value=[]), \
            mock.patch.object(radar, "enrich_trending_metadata",
                              side_effect=lambda repos, limit=None: list(repos)), \
            mock.patch.object(radar, "github_search", side_effect=search):
        radar.collect_weekly(ONE_QUERY)

    assert saved["seen"] == cache, f"watchlist lost entries: {cache - saved['seen']}"
    assert saved["checked"] == {"acme/alpha"}, (
        "only repos actually returned may be stamped as checked"
    )


def test_spam_name_filter_does_not_catch_legit_names(radar):
    thresholds = radar.DEFAULT_THRESHOLDS
    for legit in ("meta/llama-3", "openai/gpt-4", "vercel/next.js", "anthropics/claude-mcp"):
        repo = {
            "full_name": legit,
            "description": "a real description",
            "stars": 500,
            "forks": 10,
            "language": "Python",
            "topics": [],
            "created_at": "",
            "pushed_at": "",
            "open_issues": 0,
            "license": "",
            "html_url": f"https://github.com/{legit}",
            "source": "api",
        }
        _, reason = radar.classify_noise(repo, thresholds)
        assert reason != "spam_name", legit


def _collect(radar, method_name, queries, search, trending=None):
    """Run collect_daily/collect_weekly with every I/O seam patched."""
    with mock.patch.object(radar, "load_cache_v2", return_value=(set(), {})), \
            mock.patch.object(radar, "save_cache_v2") as save_cache, \
            mock.patch.object(radar, "scrape_all_trending", return_value=list(trending or [])), \
            mock.patch.object(radar, "enrich_trending_metadata", side_effect=lambda repos, limit=None: list(repos)), \
            mock.patch.object(radar, "github_search", side_effect=search) as search_mock:
        repos, extra = getattr(radar, method_name)(queries)
    return repos, extra, search_mock, save_cache


def test_mode_flag_is_read_from_argv_at_import():
    """Documents the import-time argv hazard this harness has to contain."""
    module = load_radar("radar_mode_probe", argv=["probe", "--mode", "weekly"])
    assert module.MODE == "weekly"


def test_default_mode_is_daily():
    module = load_radar("radar_mode_default", argv=["probe"])
    assert module.MODE == "daily"


def test_import_restores_caller_argv():
    before = list(sys.argv)
    load_radar("radar_argv_restore", argv=["probe", "--mode", "weekly"])
    assert sys.argv == before


def test_state_paths_are_redirected_away_from_checkout(radar):
    """No state path may still point inside the checkout."""
    for attr in STATE_PATH_ATTRS:
        actual = getattr(radar, attr, None)
        if actual is None:
            continue
        assert not str(actual).startswith(str(REPO_ROOT)), (
            f"{attr} still points into the checkout: {actual}"
        )


def test_collect_daily_returns_api_items(radar):
    def search(query, sort="stars", order="desc", per_page=100, page=1):
        if page == 1:
            return [api_item("acme/alpha"), api_item("acme/beta")], 2
        return [], 2

    repos, extra, search_mock, save_cache = _collect(radar, "collect_daily", ONE_QUERY, search)

    assert [r["full_name"] for r in repos] == ["acme/alpha", "acme/beta"]
    assert save_cache.called
    assert search_mock.call_count == 2


def test_collect_weekly_returns_api_items_and_stats(radar):
    def search(query, sort="stars", order="desc", per_page=100, page=1):
        if page == 1:
            return [api_item("acme/alpha")], 1
        return [], 1

    repos, extra, _, save_cache = _collect(radar, "collect_weekly", ONE_QUERY, search)

    assert [r["full_name"] for r in repos] == ["acme/alpha"]
    assert {"re_evaluated", "with_new_activity", "new_finds", "total_in_scope"} <= set(extra)
    # Coverage must be stated honestly and separately from inventory size.
    assert {"cache_size", "attempted", "checked", "not_queried", "recheck"} <= set(extra)
    assert save_cache.called


def test_empty_search_yields_empty_collection(radar):
    """A successful empty search is a valid, non-error outcome."""
    repos, extra, _, _ = _collect(radar, "collect_daily", ONE_QUERY, lambda *a, **k: ([], 0))
    assert repos == []
    assert extra["new_api"] == 0


def test_check_confirms_last_checked_moves_only_for_checked_repos(radar):
    """last_checked must not be refreshed for a repo nobody re-verified."""
    import json as _json
    from pathlib import Path as _Path

    old = "2026-01-01T00:00:00Z"
    radar.save_cache_v2(
        {"acme/alpha", "acme/quiet"},
        {"acme/alpha": "2026-11-20T00:00:00Z"},
        checked_set={"acme/alpha"},
    )
    written = _json.loads(_Path(radar.CACHE_FILE).read_text(encoding="utf-8"))["seen"]

    assert written["acme/alpha"]["last_checked"] != old
    assert written["acme/quiet"]["last_checked"] == "" or written["acme/quiet"]["last_checked"] == old


def load_tests(loader, tests, pattern):
    return pytest.suite(globals())
