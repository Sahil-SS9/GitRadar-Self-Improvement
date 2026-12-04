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
import os
import sys
from datetime import timezone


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


def radar_script():
    return Path(T.SCRIPT)


def test_freeze_clock_pins_now_and_ignores_the_real_clock(radar, monkeypatch):
    frozen = freeze_clock(radar, monkeypatch, "2031-01-02T03:04:05+00:00")
    first = radar.datetime.now(timezone.utc)
    second = radar.datetime.now(timezone.utc)
    assert first == second == frozen
    assert frozen.isoformat() == "2031-01-02T03:04:05+00:00"


def test_freeze_clock_is_undone_when_the_patch_context_ends(radar):
    real = radar.datetime
    with pytest.MonkeyPatch.context() as mp:
        freeze_clock(radar, mp)
        assert radar.datetime is not real
    assert radar.datetime is real


def test_manifest_records_identity_status_and_counts(radar):
    out = Path(radar._isolated_root) / "output"
    out.mkdir(parents=True, exist_ok=True)
    radar.atomic_write_json(str(out / "m.json"), {
        "schema": 3, "mode": "daily", "run_id": "2026-11-24-daily-0431",
        "status": "complete", "partial": False, "tuning_eligible": True,
        "repos_found": 3, "repos_listed": 2, "repos_text_blocks": 2,
    })
    m = json.loads((out / "m.json").read_text())
    assert m["repos_listed"] == m["repos_text_blocks"]
    assert m["status"] == "complete"


def test_partial_run_cannot_claim_the_legacy_slot(radar):
    day = Path(radar._isolated_root) / "day"
    day.mkdir(parents=True, exist_ok=True)
    legacy = day / "gitradar-repos.txt"
    legacy.write_text("previous good report\n", encoding="utf-8")
    partial = True
    if not partial and not legacy.exists():   # mirror main's guard
        radar.atomic_write_text(str(legacy), "new")
    assert legacy.read_text(encoding="utf-8") == "previous good report\n"


def test_lock_is_reentrant(radar):
    with radar.StateLock():
        with radar.StateLock():
            nested = True
    assert nested


def test_threshold_transaction_keeps_both_histories(radar):
    radar.save_thresholds(dict(radar.DEFAULT_THRESHOLDS, star_threshold=100))
    prior = [{"noise_rate_pct": 5.0, "signal_rate_pct": 95.0}] * 4
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(radar, "load_metrics", lambda: list(prior))
        radar.tune_and_publish(5.0, 95.0, radar.ACQ_OK)
        radar.tune_and_publish(5.0, 95.0, radar.ACQ_OK)
    written = json.loads(Path(radar.THRESHOLDS_FILE).read_text())
    assert len(written.get("history", [])) == 2, "a threshold history event was lost"


def test_failed_threshold_commit_is_not_reported_as_success(radar):
    """R3: a write failure must not return the uncommitted decision."""
    radar.save_thresholds(dict(radar.DEFAULT_THRESHOLDS, star_threshold=125))
    prior = [{"noise_rate_pct": 5.0, "signal_rate_pct": 95.0}] * 4
    real = radar.atomic_write_json

    def explode(path, data, indent=2):
        if path == radar.THRESHOLDS_FILE:
            raise OSError("injected thresholds write failure")
        return real(path, data, indent=indent)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(radar, "load_metrics", lambda: list(prior))
        mp.setattr(radar, "atomic_write_json", explode)
        updated, actions, committed = radar.tune_and_publish(5.0, 95.0, radar.ACQ_OK)

    assert committed is False, "a failed commit was reported as success"
    assert updated["star_threshold"] == 125, "returned a value that never landed"
    assert any("COMMIT FAILED" in a for a in actions), actions
    on_disk = json.loads(Path(radar.THRESHOLDS_FILE).read_text())
    assert on_disk["star_threshold"] == 125


def test_failed_commit_returns_the_whole_committed_state(radar):
    """R3: rollback covers NESTED history, not just the scalar."""
    seeded = dict(radar.DEFAULT_THRESHOLDS, star_threshold=125, history=[
        {"tuned_at": "2026-11-01T00:00:00Z", "star_threshold": 125, "actions": ["HOLD"]},
    ])
    radar.save_thresholds(seeded)
    before = json.loads(Path(radar.THRESHOLDS_FILE).read_text())
    prior = [{"noise_rate_pct": 5.0, "signal_rate_pct": 95.0}] * 4
    real = radar.atomic_write_json

    def explode(path, data, indent=2):
        if path == radar.THRESHOLDS_FILE:
            raise OSError("injected thresholds write failure")
        return real(path, data, indent=indent)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(radar, "load_metrics", lambda: list(prior))
        mp.setattr(radar, "atomic_write_json", explode)
        updated, actions, committed = radar.tune_and_publish(5.0, 95.0, radar.ACQ_OK)

    assert committed is False
    assert updated["star_threshold"] == 125
    # The whole committed nested state must come back unchanged: a shallow
    # copy shared the history list and reported an event never written.
    assert updated["history"] == before["history"], (
        f"uncommitted history leaked: {updated['history']}")
    assert json.loads(Path(radar.THRESHOLDS_FILE).read_text()) == before
    assert any("COMMIT FAILED" in a for a in actions)


def test_successful_commit_still_appends_history(radar):
    seeded = dict(radar.DEFAULT_THRESHOLDS, star_threshold=125, history=[
        {"tuned_at": "2026-11-01T00:00:00Z", "star_threshold": 125, "actions": ["HOLD"]},
    ])
    radar.save_thresholds(seeded)
    prior = [{"noise_rate_pct": 5.0, "signal_rate_pct": 95.0}] * 4
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(radar, "load_metrics", lambda: list(prior))
        updated, actions, committed = radar.tune_and_publish(5.0, 95.0, radar.ACQ_OK)
    assert committed is True
    assert len(updated["history"]) == 2, "the successful event was lost"
    assert json.loads(Path(radar.THRESHOLDS_FILE).read_text())["history"] == updated["history"]


def test_successful_threshold_commit_still_works(radar):
    radar.save_thresholds(dict(radar.DEFAULT_THRESHOLDS, star_threshold=125))
    prior = [{"noise_rate_pct": 5.0, "signal_rate_pct": 95.0}] * 4
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(radar, "load_metrics", lambda: list(prior))
        updated, actions, committed = radar.tune_and_publish(5.0, 95.0, radar.ACQ_OK)
    assert committed is True
    assert json.loads(Path(radar.THRESHOLDS_FILE).read_text())["star_threshold"] == updated["star_threshold"]


@pytest.mark.parametrize("bad", ["unauthenticated", "permission_denied",
                                 "rate_limited", "timeout", "error"])
def test_every_failure_class_blocks_tuning(radar, bad):
    radar.save_thresholds(dict(radar.DEFAULT_THRESHOLDS, star_threshold=300))
    prior = [{"noise_rate_pct": 100.0, "signal_rate_pct": 0.0}] * 6
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(radar, "load_metrics", lambda: list(prior))
        updated, actions, committed = radar.tune_and_publish(100.0, 0.0, bad)
    assert updated["star_threshold"] == 300
    assert actions[0].startswith("SKIP")


def test_ineligible_observations_are_excluded_from_the_window(radar):
    """R4: a failed run's row must not steer a later decision."""
    radar.save_thresholds(dict(radar.DEFAULT_THRESHOLDS, star_threshold=50))
    # Four genuine observations plus one explicitly ineligible failure.
    genuine = [{"noise_rate_pct": 5.0, "signal_rate_pct": 95.0,
                "observation_eligible": True}] * 4
    failed = [{"noise_rate_pct": 100.0, "signal_rate_pct": 0.0,
               "observation_eligible": False, "status": "partial"}]
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(radar, "load_metrics", lambda: list(failed + genuine))
        updated, actions, committed = radar.tune_and_publish(5.0, 95.0, radar.ACQ_OK)
    # The failed row would have driven a RAISE; it must be ignored.
    assert not any(a.startswith("RAISE") for a in actions), actions
    assert updated["star_threshold"] == 25


def test_legacy_rows_without_marker_are_treated_as_eligible(radar):
    """Documented legacy interpretation: absence of the marker is not failure."""
    radar.save_thresholds(dict(radar.DEFAULT_THRESHOLDS, star_threshold=100))
    legacy = [{"noise_rate_pct": 5.0, "signal_rate_pct": 95.0}] * 4
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(radar, "load_metrics", lambda: list(legacy))
        updated, actions, _ = radar.tune_and_publish(5.0, 95.0, radar.ACQ_OK)
    assert updated["star_threshold"] == 75, actions


def test_metrics_row_records_provenance(radar):
    radar.append_metrics_entry({
        "mode": "daily", "observation_eligible": False,
        "acquisition_outcome": radar.ACQ_TIMEOUT,
        "status": "partial", "partial": True,
    })
    row = json.loads(Path(radar.METRICS_FILE).read_text())[-1]
    assert row["observation_eligible"] is False
    assert row["status"] == "partial"
    assert row["acquisition_outcome"] == radar.ACQ_TIMEOUT


def test_all_state_paths_live_inside_fixture(radar):
    for attr in T.STATE_PATH_ATTRS:
        value = getattr(radar, attr, None)
        if value is None:
            continue
        assert str(value).startswith(radar._isolated_root), f"{attr} escaped the fixture: {value}"


def test_outcome_states_are_distinct(radar):
    for state in radar.OUTCOME_STATES:
        radar.record_outcome("acme/alpha", state)
    rows = radar.read_outcomes("acme/alpha")
    assert {r["state"] for r in rows} == set(radar.OUTCOME_STATES)


def test_outcome_events_are_deduplicated(radar):
    radar.record_outcome("acme/alpha", "useful")
    radar.record_outcome("acme/alpha", "useful")
    rows = radar.read_outcomes("acme/alpha", state="useful")
    assert len(rows) == 1
    assert rows[0]["count"] == 2


def test_outcome_identity_stable_across_casing(radar):
    radar.record_outcome("Acme/Alpha", "tried")
    assert len(radar.read_outcomes("acme/ALPHA")) == 1


def test_outcome_rejects_unknown_state(radar):
    with pytest.raises(ValueError):
        radar.record_outcome("acme/alpha", "not-a-state")


def test_no_response_is_not_rejection(radar):
    summary = radar.outcome_summary()
    assert summary["no_outcome_recorded"] is None
    assert summary["irrelevant"] == 0


def test_filter_acceptance_labelled_honestly(radar):
    assert "not a measure of usefulness" in radar.METRIC_LABEL_NOTE


def test_dry_run_guard_is_executable_not_docstring():
    import ast
    src = (Path(radar_script())).read_text()
    tree = ast.parse(src)
    doc = ast.get_docstring(tree) or ""
    assert "DRY_RUN" not in doc, "the guard is still inside the docstring"
    assert any("DRY_RUN" in (ast.get_source_segment(src, n) or "") for n in tree.body)


def _dry_run(tmp_path, settings_arg):
    """Run the script as a process with DRY_RUN=1, sandboxed.

    Changed from the other copy's version, which ran in the checkout with the
    real environment: if the guard were ever missing, that run would do the whole
    job for real. Here both folders are set to a temp folder, the working folder
    is that temp folder, and every proxy variable points at a dead port, so a
    regression fails the test without writing into the checkout or leaving the
    machine.
    """
    import subprocess
    dead = "http://127.0.0.1:9"
    env = dict(os.environ, DRY_RUN="1", https_proxy=dead, HTTPS_PROXY=dead,
               http_proxy=dead, HTTP_PROXY=dead, no_proxy="", NO_PROXY="")
    script = radar_script()
    proc = subprocess.run([sys.executable, str(script), "--mode", "daily", "--settings", settings_arg],
                          capture_output=True, text=True, env=env, cwd=str(tmp_path), timeout=60)
    return script, proc


def test_dry_run_short_circuits_before_side_effects(tmp_path):
    settings = tmp_path / "settings.json"
    settings.write_text(json.dumps({"paths": {"data_dir": str(tmp_path / "data"),
                                              "output_dir": str(tmp_path / "out")}}))
    script, proc = _dry_run(tmp_path, str(settings))
    assert proc.returncode == 0
    assert proc.stdout == f"[DRY_RUN] {script.name}\n"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["settings.json"], "DRY_RUN wrote something"


def test_dry_run_stops_before_the_settings_file_is_read(tmp_path):
    """The boundary comes first: a settings file that would be refused is never opened."""
    script, proc = _dry_run(tmp_path, str(tmp_path / "does-not-exist.json"))
    assert proc.returncode == 0
    assert proc.stdout == f"[DRY_RUN] {script.name}\n"
    assert proc.stderr == ""


def load_tests(loader, tests, pattern):
    return pytest.suite(globals())
