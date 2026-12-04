"""Contract regressions: each test pins a fault that was reproduced against the
script, so the corrected behaviour is asserted and not just described.

The groups, in file order: acquisition and tuning, caches and their expiry,
thresholds and their history, rechecks, outcomes, and the state-path guard.
"""
from __future__ import annotations


import radar_support as T
from radar_support import pytest
import json
from pathlib import Path


@pytest.fixture()
def radar():
    return T.load_radar("contracts")


def test_late_success_cannot_erase_earlier_failure(radar):
    radar.reset_acquisition()
    radar.record_acquisition(radar.ACQ_TIMEOUT, "q1")
    radar.record_acquisition(radar.ACQ_OK)
    radar.record_acquisition(radar.ACQ_OK)
    st = radar.acquisition_status()
    assert st["worst"] == radar.ACQ_TIMEOUT
    assert st["partial"] is True


def test_successful_empty_still_counts_as_ok(radar):
    radar.reset_acquisition()
    radar.record_acquisition(radar.ACQ_OK)
    st = radar.acquisition_status()
    assert st["worst"] == radar.ACQ_OK
    assert st["partial"] is False


FROZEN_NOW_ISO = "2026-11-25T00:00:00+00:00"


def freeze_clock(radar, monkeypatch, iso=FROZEN_NOW_ISO):
    """Pin ``radar.datetime.now()`` to ``iso`` until ``monkeypatch`` unwinds.

    ``iso`` must carry a UTC offset. Returns the pinned, timezone-aware
    ``datetime``. Only the loaded script is pinned; the real clock and every
    other module are untouched.
    """
    real = radar.datetime
    frozen = real.fromisoformat(iso)
    if frozen.tzinfo is None:
        raise ValueError(f"freeze_clock needs a UTC offset, got {iso!r}")

    class FrozenDatetime(real):
        @classmethod
        def now(cls, tz=None):
            return frozen.astimezone(tz) if tz is not None else frozen.replace(tzinfo=None)

    monkeypatch.setattr(radar, "datetime", FrozenDatetime)
    return frozen


def test_freeze_clock_drives_the_cache_ttl(radar, monkeypatch):
    freeze_clock(radar, monkeypatch, "2026-11-25T00:00:00+00:00")
    radar.atomic_write_json(radar.CACHE_FILE, {"seen": {
        "acme/fresh": {"first_seen": "2026-11-20T00:00:00Z", "last_pushed": ""},
        "acme/stale": {"first_seen": "2026-11-01T00:00:00Z", "last_pushed": ""},
    }})
    active, _ = radar.load_cache_v2()
    assert active == {"acme/fresh"}


def test_stale_cache_save_keeps_concurrent_names(radar):
    radar.save_cache_v2({"alpha"}, {})
    radar.save_cache_v2({"alpha", "beta"}, {})
    radar.save_cache_v2({"alpha"}, {})   # stale writer lands late
    seen = json.loads(Path(radar.CACHE_FILE).read_text())["seen"]
    assert "beta" in seen, "a concurrent name was deleted"


def test_merge_respects_ttl_and_drops_expired(radar):
    radar.atomic_write_json(radar.CACHE_FILE, {"seen": {
        "acme/old": {"first_seen": "2020-01-01T00:00:00Z",
                     "last_pushed": "", "last_checked": ""},
        "acme/live": {"first_seen": "2026-11-20T00:00:00Z",
                      "last_pushed": "", "last_checked": ""},
    }})
    radar.save_cache_v2({"acme/live"}, {})
    seen = json.loads(Path(radar.CACHE_FILE).read_text())["seen"]
    assert "acme/live" in seen
    assert "acme/old" not in seen, "merge resurrected expired state"


def test_newer_concurrent_last_pushed_is_preserved(radar):
    radar.save_cache_v2({"acme/a"}, {"acme/a": "2026-11-20T00:00:00Z"})
    radar.save_cache_v2({"acme/a"}, {"acme/a": "2026-01-01T00:00:00Z"})  # older
    seen = json.loads(Path(radar.CACHE_FILE).read_text())["seen"]
    assert seen["acme/a"]["last_pushed"] == "2026-11-20T00:00:00Z"


def test_cache_stats_are_derived_from_the_authoritative_cache(radar):
    """R3: stats cannot disagree with the cache they describe."""
    radar.atomic_write_json(radar.CACHE_FILE, {"seen": {
        "a": {"first_seen": "2026-11-20T00:00:00Z", "last_pushed": "x", "last_checked": ""},
        "b": {"first_seen": "2026-11-20T00:00:00Z", "last_pushed": "", "last_checked": ""},
    }})
    stats = radar.cache_stats()
    assert stats["total"] == 2
    assert stats["pushed_tracked"] == 1

    # A stale companion cannot change what the cache actually holds.
    radar.atomic_write_json(radar.CACHE_STATS_FILE, {"total": 1, "authoritative": False})
    assert radar.cache_stats()["total"] == 2


def test_cache_save_returns_commit_status(radar):
    assert radar.save_cache_v2({"acme/a"}, {}) is True
    real = radar.atomic_write_json

    def explode(path, data, indent=2):
        if path == radar.CACHE_FILE:
            raise OSError("injected cache write failure")
        return real(path, data, indent=indent)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(radar, "atomic_write_json", explode)
        assert radar.save_cache_v2({"acme/b"}, {}) is False


def test_existing_quiet_repo_is_not_stamped_as_checked(radar):
    radar.save_cache_v2({"acme/alpha", "acme/quiet"},
                        {"acme/alpha": "2026-11-20T00:00:00Z"},
                        checked_set={"acme/alpha"})
    quiet_first = json.loads(Path(radar.CACHE_FILE).read_text())["seen"]["acme/quiet"]["last_checked"]
    radar.save_cache_v2({"acme/alpha", "acme/quiet"}, {}, checked_set={"acme/alpha"})
    quiet_second = json.loads(Path(radar.CACHE_FILE).read_text())["seen"]["acme/quiet"]["last_checked"]
    assert quiet_second == quiet_first, "unchecked repo was refreshed for free"


def test_recheck_disabled_without_operator_budget(radar, monkeypatch):
    monkeypatch.delenv(radar.RECHECK_BUDGET_ENV, raising=False)
    out = radar.recheck_tracked()
    assert out["enabled"] is False
    assert "no per-run recheck budget" in out["reason"]
    assert out["checked"] == 0


def test_recheck_is_bounded_and_resumes(radar, monkeypatch):
    freeze_clock(radar, monkeypatch)
    calls = []

    def fetch(ident):
        calls.append(ident)
        return {"pushed_at": "2026-11-21T00:00:00Z"}

    radar.atomic_write_json(radar.CACHE_FILE, {"seen": {
        f"acme/r{i}": {"first_seen": "2026-11-20T00:00:00Z",
                       "last_pushed": "2026-11-01T00:00:00Z",
                       "last_checked": ""} for i in range(5)
    }})
    first = radar.recheck_tracked(budget=2, fetch=fetch)
    assert first["checked"] == 2 and len(calls) == 2
    second = radar.recheck_tracked(budget=2, fetch=fetch)
    assert second["checked"] == 2 and len(calls) == 4
    assert calls[0] != calls[2], "recheck restarted instead of resuming"
    assert second["deferred"] > 0


def test_recheck_separates_not_queried_from_unavailable(radar, monkeypatch):
    freeze_clock(radar, monkeypatch)

    def fetch(ident):
        return None          # queried but unavailable

    radar.atomic_write_json(radar.CACHE_FILE, {"seen": {
        "acme/a": {"first_seen": "2026-11-20T00:00:00Z", "last_pushed": "", "last_checked": ""},
    }})
    out = radar.recheck_tracked(budget=1, fetch=fetch)
    assert out["attempted"] == 1
    assert out["unavailable"] == 1
    assert out["checked"] == 0


def test_unknown_metadata_scores_without_crashing(radar):
    row = {"full_name": "acme/unknown", "description": "", "stars": None, "forks": None,
           "language": "", "topics": [], "created_at": "", "pushed_at": "",
           "open_issues": None, "license": "", "html_url": "", "source": "trending",
           "metadata_status": "unavailable"}
    scored = radar.classify_all([row])[0]
    assert "score" in scored and "classification" in scored


def test_measured_zero_is_still_a_dead_repo(radar):
    row = {"full_name": "a/b", "stars": 0, "forks": 0, "language": "", "topics": [],
           "metadata_status": "complete", "description": "", "created_at": "",
           "pushed_at": "", "open_issues": 0, "license": "", "html_url": "", "source": "api"}
    assert radar.classify_noise(row, radar.DEFAULT_THRESHOLDS) == (True, "dead_repo")


def test_successful_enrichment_metadata_survives(radar):
    scraped = [{"full_name": "acme/rich", "stars": 480, "description": "real",
                "language": "TS", "topics": ["llm"], "source": "trending-daily",
                "metadata_status": "complete"}]
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(radar, "load_cache_v2", lambda: (set(), {}))
        mp.setattr(radar, "save_cache_v2", lambda *a, **k: None)
        mp.setattr(radar, "scrape_all_trending", lambda: list(scraped))
        mp.setattr(radar, "enrich_trending_metadata", lambda r, limit=None: list(r))
        mp.setattr(radar, "github_search", lambda *a, **k: ([], 0))
        repos, _ = radar.collect_daily([{"q": "q", "sort": "stars", "order": "desc"}])
    row = next(r for r in repos if r["full_name"] == "acme/rich")
    assert row["stars"] == 480


def test_weekly_invokes_recheck_only_with_a_budget(radar, monkeypatch):
    """R5: the helper is wired into weekly, and stays off without a budget."""
    monkeypatch.delenv(radar.RECHECK_BUDGET_ENV, raising=False)
    radar.atomic_write_json(radar.CACHE_FILE, {"seen": {
        "acme/quiet": {"first_seen": "2026-11-20T00:00:00Z",
                       "last_pushed": "2026-11-01T00:00:00Z", "last_checked": ""},
    }})
    calls = []
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(radar, "scrape_all_trending", lambda: [])
        mp.setattr(radar, "enrich_trending_metadata", lambda r, limit=None: list(r))
        mp.setattr(radar, "github_search", lambda *a, **k: ([], 0))
        mp.setattr(radar, "github_repo_metadata", lambda i, timeout=10: calls.append(i) or None)
        _, extra = radar.collect_weekly([{"q": "q", "sort": "stars", "order": "desc"}])
    assert extra["recheck"]["enabled"] is False
    assert "no per-run recheck budget" in extra["recheck"]["reason"]
    assert calls == [], "recheck ran without a budget"


def test_weekly_recheck_persists_only_observed_facts(radar, monkeypatch):
    freeze_clock(radar, monkeypatch)
    monkeypatch.setenv(radar.RECHECK_BUDGET_ENV, "2")
    radar.atomic_write_json(radar.CACHE_FILE, {"seen": {
        "acme/r0": {"first_seen": "2026-11-20T00:00:00Z",
                    "last_pushed": "2026-11-01T00:00:00Z", "last_checked": ""},
        "acme/r1": {"first_seen": "2026-11-20T00:00:00Z",
                    "last_pushed": "2026-11-01T00:00:00Z", "last_checked": ""},
        "acme/gone": {"first_seen": "2026-11-20T00:00:00Z",
                      "last_pushed": "", "last_checked": ""},
    }})
    calls = []

    def fetch(ident, timeout=10):
        calls.append(ident)
        # Sorted order is acme/gone then acme/r0; r1 stays deferred.
        if ident == "acme/gone":
            return None                     # attempted but unavailable
        return {"pushed_at": "2026-11-22T00:00:00Z"}

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(radar, "scrape_all_trending", lambda: [])
        mp.setattr(radar, "enrich_trending_metadata", lambda r, limit=None: list(r))
        mp.setattr(radar, "github_search", lambda *a, **k: ([], 0))
        mp.setattr(radar, "github_repo_metadata", fetch)
        _, extra = radar.collect_weekly([{"q": "q", "sort": "stars", "order": "desc"}])

    rc = extra["recheck"]
    assert rc["enabled"] is True
    assert rc["attempted"] == 2 and len(calls) == 2, "budget not honoured"
    assert calls == ["acme/gone", "acme/r0"], calls
    assert rc["checked"] == 1 and rc["unavailable"] == 1

    seen = json.loads(Path(radar.CACHE_FILE).read_text())["seen"]
    # Observed fact persisted: last_pushed advanced and last_checked stamped.
    assert seen["acme/r0"]["last_pushed"] == "2026-11-22T00:00:00Z"
    assert seen["acme/r0"]["last_checked"]
    assert seen["acme/r0"]["first_seen"] == "2026-11-20T00:00:00Z"
    # Attempted-but-unavailable is not stamped as checked.
    assert seen["acme/gone"]["last_checked"] == ""
    # Never queried is neither checked nor called unavailable.
    assert seen["acme/r1"]["last_checked"] == ""
    assert extra["not_queried"] >= 1

    # The backlog is durable and resumes rather than repeating.
    queue = json.loads(Path(radar.RECHECK_QUEUE_FILE).read_text())
    assert queue["pending"], "no durable backlog was recorded"

    calls.clear()
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(radar, "scrape_all_trending", lambda: [])
        mp.setattr(radar, "enrich_trending_metadata", lambda r, limit=None: list(r))
        mp.setattr(radar, "github_search", lambda *a, **k: ([], 0))
        mp.setattr(radar, "github_repo_metadata", fetch)
        radar.collect_weekly([{"q": "q", "sort": "stars", "order": "desc"}])
    assert calls, "resume did not continue the backlog"


def test_declared_listed_count_matches_emitted_blocks(radar):
    rows = []
    for name, cls in (("acme/a", "EXTRACT"), ("acme/b", "EXTRACT"), ("acme/n", "NOISE")):
        rows.append({"full_name": name, "description": "d", "stars": 100, "forks": 1,
                     "language": "Python", "topics": [], "created_at": "", "pushed_at": "",
                     "open_issues": 0, "license": "", "html_url": "", "source": "api",
                     "metadata_status": "complete", "score": 50.0,
                     "classification": cls, "why": "x"})
    text = radar.build_repos_text(rows, {
        "after_dedup": 3, "scored": 3, "active_threshold": 25, "collection_queries": 1,
        "tuning_actions": [],
    }, {})
    assert text.count("[REPO]") == 2
    assert "2 listed" in text
    assert "3 repos" in text


def load_tests(loader, tests, pattern):
    return pytest.suite(globals())
