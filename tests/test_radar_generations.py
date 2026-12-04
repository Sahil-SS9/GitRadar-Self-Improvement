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


def load_tests(loader, tests, pattern):
    return pytest.suite(globals())
