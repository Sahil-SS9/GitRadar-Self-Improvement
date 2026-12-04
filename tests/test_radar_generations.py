"""Committed generations, last-good protection and legacy compatibility.

Faults reproduced by an earlier review:
* an equal-count interrupted generation was accepted because only block
  counts were compared;
* an absent or malformed modern marker was treated as legacy (fail-open);
* a partial run overwrote the previous good JSON and text;
* a legitimate complete zero-result run was rejected as "missing".

These tests drive the real producer main().
"""
from __future__ import annotations

import json
from pathlib import Path

import radar_support as T
from radar_support import pytest

REPO_ROOT = T.REPO_ROOT


def _bind_producer(mode, name, run_dir, root):
    """Load the producer with every destination pointed at `run_dir`."""
    m = T.load_radar(name, argv=["probe", "--mode", mode])
    m.OUTPUT_TODAY = str(run_dir)
    m.HTML_FILE = str(run_dir / "report.html")
    m.REPOS_TXT_FILE = str(run_dir / "gitradar-repos.txt")
    m.REPOS_TXT_MODE_FILE = str(run_dir / f"gitradar-repos-{mode}.txt")
    m.DATA_DIR = str(root / "producer-data")
    m.DISCOVERIES_MODE_FILE = str(root / "producer-data" / f"discoveries-{mode}.json")
    m.MANIFEST_FILE = str(run_dir / f"gitradar-manifest-{mode}.json")
    m.COMMIT_FILE = str(run_dir / f"gitradar-commit-{mode}.json")
    m.ATTEMPT_FILE = str(run_dir / f"gitradar-attempt-{mode}.json")
    return m


def _item(name, stars=500):
    return {"full_name": name, "description": "agent tooling mcp server",
            "stargazers_count": stars, "forks_count": 1, "language": "Python",
            "topics": ["llm", "mcp"], "created_at": "2026-11-01T00:00:00Z",
            "pushed_at": "2026-11-20T00:00:00Z", "open_issues_count": 0,
            "license": {"spdx_id": "MIT"}, "html_url": ""}


def _run(m, names, fail=False):
    """Run the real main() with acquisition seams patched."""
    m.gh_auth_token = lambda: ("" if fail else "tok")
    m.wait_for_rate_limit = lambda: None
    m.scrape_all_trending = lambda: []
    m.enrich_why = lambda picks: None

    def search(q, s="stars", o="desc", pp=100, p=1):
        if fail:
            # Patching the seam bypasses the real recorder, so record the
            # failure explicitly: this simulates a transport failure.
            m.record_acquisition(m.ACQ_TIMEOUT, "injected acquisition failure")
            return [], 0
        return ([_item(n) for n in names], len(names)) if p == 1 else ([], len(names))

    m.github_search = search
    import io
    import contextlib
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        m.main()


@pytest.fixture()
def producer(tmp_path):
    def make(mode="daily", name="r2_prod"):
        # The producer stamps its own DATE_STR at import, so the run folder
        # must be named from THAT clock. Pinning a literal date made these
        # tests pass only on the day they were written.
        m = T.load_radar(f"{name}_{mode}_probe", argv=["probe", "--mode", mode])
        run_dir = tmp_path / m.DATE_STR
        run_dir.mkdir(parents=True, exist_ok=True)
        m = _bind_producer(mode, f"{name}_{mode}", run_dir, tmp_path)
        m._run_dir = run_dir
        return m
    return make


def test_commit_pointer_binds_artefact_bytes(producer):
    m = producer()
    _run(m, ["acme/a", "acme/b"])
    commit = json.loads(Path(m.COMMIT_FILE).read_text())
    text = Path(m.REPOS_TXT_MODE_FILE).read_bytes()
    import hashlib
    assert commit["status"] == "complete"
    assert commit["text_sha256"] == hashlib.sha256(text).hexdigest()
    assert commit["generation"]
    assert commit["repos_listed"] == commit["repos_text_blocks"] == 2


# ── The public reader, against real runs ───────────────────────────
#
# The other copy's suite checks these contracts through its own downstream
# script, which stays outside this repo. Here the same faults are driven through
# the real main() and read back with this repo's reader, read_committed_discoveries.
# Each test names the one it stands in for.


def _read(m):
    return m.read_committed_discoveries()


def _names(result):
    return [r["full_name"] for r in result[0]["repos"]]


def test_a_bound_file_changed_after_the_commit_is_refused(producer):
    """Stands in for: test_same_count_interrupted_generation_is_rejected."""
    m = producer()
    _run(m, ["acme/old"])
    first = json.loads(Path(m.COMMIT_FILE).read_text())
    # Same shape and size of result, different content, written after the commit.
    doc = json.loads(Path(m.DISCOVERIES_MODE_FILE).read_text())
    doc["repos"][0]["full_name"] = "acme/new"
    Path(m.DISCOVERIES_MODE_FILE).write_text(json.dumps(doc, indent=2), encoding="utf-8")

    assert _read(m) is None, "an uncommitted same-count result was accepted"
    assert json.loads(Path(m.COMMIT_FILE).read_text())["generation"] == first["generation"]


def test_an_absent_commit_marker_fails_closed(producer):
    """Stands in for: test_absent_commit_marker_fails_closed."""
    m = producer()
    _run(m, ["acme/a"])
    Path(m.COMMIT_FILE).unlink()
    assert _read(m) is None, "a missing commit marker was treated as committed"


def test_a_malformed_commit_marker_fails_closed(producer):
    """Stands in for: test_malformed_commit_marker_fails_closed."""
    m = producer()
    _run(m, ["acme/a"])
    Path(m.COMMIT_FILE).write_text("{", encoding="utf-8")
    assert _read(m) is None, "a malformed commit marker was treated as committed"


def test_a_partial_run_leaves_the_last_good_generation_readable(producer):
    """Stands in for: test_partial_run_preserves_last_good_and_marker."""
    m = producer()
    _run(m, ["acme/good"])
    kept = {name: Path(getattr(m, name)).read_bytes()
            for name in ("REPOS_TXT_MODE_FILE", "COMMIT_FILE", "DISCOVERIES_MODE_FILE", "OUTPUT_FILE")}

    _run(m, [], fail=True)          # acquisition failure

    for name, raw in kept.items():
        assert Path(getattr(m, name)).read_bytes() == raw, f"{name} changed after a failed run"
    assert Path(m.ATTEMPT_FILE).exists(), "attempt diagnostics were not written"
    result = _read(m)
    assert result is not None, "the still-committed good generation was not readable"
    assert _names(result) == ["acme/good"]


def test_a_complete_run_that_found_nothing_is_a_valid_scan(producer):
    """Stands in for: test_complete_zero_results_is_a_valid_completed_scan."""
    m = producer()
    _run(m, [])                     # clean acquisition, nothing found
    commit = json.loads(Path(m.COMMIT_FILE).read_text())
    assert commit["status"] == "complete"
    assert commit["repos_text_blocks"] == 0
    result = _read(m)
    assert result is not None, "a completed empty scan was rejected"
    assert result[0]["repos"] == []


def test_daily_and_weekly_generations_are_read_independently(producer):
    """Stands in for: test_daily_and_weekly_generations_are_independent."""
    daily = producer("daily", "pd")
    _run(daily, ["acme/day"])
    weekly = producer("weekly", "pw")
    _run(weekly, ["acme/week"])
    assert _names(_read(daily)) == ["acme/day"]
    assert _names(_read(weekly)) == ["acme/week"]


def test_a_generation_on_a_pinned_date_is_read(producer, monkeypatch):
    """Stands in for: test_generation_works_on_a_controlled_non_today_date."""
    pinned = "2026-11-05"
    m = producer()
    for attr in ("DATE_STR", "TODAY_ISO"):
        monkeypatch.setattr(m, attr, pinned)
    monkeypatch.setattr(m, "DAY_LABEL", "05/11/2026")
    run_dir = Path(m._isolated_root) / pinned
    run_dir.mkdir(parents=True, exist_ok=True)
    m.OUTPUT_TODAY = str(run_dir)
    m.REPOS_TXT_MODE_FILE = str(run_dir / "gitradar-repos-daily.txt")
    m.MANIFEST_FILE = str(run_dir / "gitradar-manifest-daily.json")
    m.COMMIT_FILE = str(run_dir / "gitradar-commit-daily.json")
    m.ATTEMPT_FILE = str(run_dir / "gitradar-attempt-daily.json")

    _run(m, ["acme/a"])
    assert json.loads(Path(m.COMMIT_FILE).read_text())["date"] == pinned
    assert _read(m) is not None, "a non-today generation was rejected"


def test_a_list_typed_count_in_the_manifest_is_refused(producer):
    """Stands in for: test_malformed_manifest_counts_are_refused."""
    import hashlib
    m = producer()
    _run(m, ["acme/a"])
    manifest_path = Path(m.MANIFEST_FILE)
    manifest = json.loads(manifest_path.read_text())
    manifest["repos_listed"] = [2]
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    # Keep the pointer consistent with the new manifest bytes, so only the type is wrong.
    commit_path = Path(m.COMMIT_FILE)
    commit = json.loads(commit_path.read_text())
    commit["manifest_sha256"] = hashlib.sha256(manifest_path.read_bytes()).hexdigest()
    commit_path.write_text(json.dumps(commit), encoding="utf-8")
    assert _read(m) is None, "a list-typed count was accepted"


def load_tests(loader, tests, pattern):
    return pytest.suite(globals())
