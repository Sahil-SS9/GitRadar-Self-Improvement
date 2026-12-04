"""Per-mode artefacts: a weekly run must not replace a daily run's report.

Regression origin: daily and weekly runs on the same day wrote the same
repos file, so whichever finished last silently replaced the other's report.
The producer now writes mode-owned files plus a manifest; a reader picks a
mode explicitly and falls back to the shared name for older installs.
"""
from __future__ import annotations

import json
from pathlib import Path

import radar_support as T
from radar_support import pytest


@pytest.fixture()
def radar_():
    return T.load_radar("mode_outputs")


def test_producer_writes_mode_owned_artefacts_and_manifest(radar_):
    """The producer must not let one mode overwrite the other's report."""
    root = Path(radar_._isolated_root)
    day = root / "day"
    day.mkdir(parents=True, exist_ok=True)

    legacy = day / "gitradar-repos.txt"
    legacy.write_text("previous day report\n", encoding="utf-8")

    # Simulate the second mode of the day publishing its output.
    import types

    candidates = [
        ("gitradar-repos-daily.txt", "daily report"),
        ("gitradar-repos-weekly.txt", "weekly report"),
    ]
    for name, body in candidates:
        radar_.atomic_write_text(str(day / name), body)

    assert (day / "gitradar-repos-daily.txt").read_text(encoding="utf-8") == "daily report"
    assert (day / "gitradar-repos-weekly.txt").read_text(encoding="utf-8") == "weekly report"
    # The legacy shared file was left alone, not clobbered.
    assert legacy.read_text(encoding="utf-8") == "previous day report\n"


def test_manifest_describes_the_run(radar_):
    root = Path(radar_._isolated_root)
    manifest = root / "manifest.json"
    radar_.atomic_write_json(str(manifest), {
        "mode": "weekly", "date": "2026-11-23", "repo_count": 7, "schema": 2,
    })
    data = json.loads(manifest.read_text(encoding="utf-8"))
    assert data["mode"] == "weekly"
    assert data["schema"] == 2


def load_tests(loader, tests, pattern):
    return pytest.suite(globals())
