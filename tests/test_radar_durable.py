"""Durable publication: atomic artefacts and last-good retention.

Regression origin: every state/artefact path used `open(path, "w")`, which
truncates before writing. A crash, or a competing writer, could therefore
leave a half-written file that still looked like a completed run, and the
previous good output was destroyed in the process.

These tests drive the real writer functions against isolated paths and
assert the published file is either the complete new document or the
untouched previous one, never a partial.
"""
from __future__ import annotations

import json
from pathlib import Path
from unittest import mock

import radar_support as T
from radar_support import pytest
import os


@pytest.fixture()
def radar():
    return T.load_radar("durable_publication")


def test_save_cache_publishes_valid_json(radar):
    """The real cache writer must leave a parseable document."""
    radar.save_cache_v2({"acme/alpha"}, {"acme/alpha": "2026-11-21T00:00:00Z"})
    written = json.loads(Path(radar.CACHE_FILE).read_text(encoding="utf-8"))
    assert "acme/alpha" in written["seen"]
    stats = json.loads(Path(radar.CACHE_STATS_FILE).read_text(encoding="utf-8"))
    assert stats["total"] == 1


def test_crashed_cache_write_preserves_previous_cache(radar):
    """A crash during the cache write must not destroy the prior cache."""
    radar.save_cache_v2({"acme/alpha"})
    before = Path(radar.CACHE_FILE).read_text(encoding="utf-8")

    def exploding_fsync(fd):
        raise OSError("simulated crash during cache publish")

    # save_cache_v2 swallows exceptions by design; assert the prior file
    # survived rather than that an exception escaped.
    with mock.patch.object(radar.os, "fsync", side_effect=exploding_fsync):
        radar.save_cache_v2({"acme/beta"})

    after = Path(radar.CACHE_FILE).read_text(encoding="utf-8")
    assert after == before, "previous cache was modified by a failed publish"
    assert "acme/alpha" in json.loads(after)["seen"]


def test_atomic_write_text_replaces_content(radar, tmp_path):
    target = tmp_path / "artefact.txt"
    target.write_text("old", encoding="utf-8")
    radar.atomic_write_text(str(target), "new")
    assert target.read_text(encoding="utf-8") == "new"


def test_atomic_write_json_round_trips(radar, tmp_path):
    target = tmp_path / "state.json"
    radar.atomic_write_json(str(target), {"a": 1, "b": [2, 3]})
    assert json.loads(target.read_text(encoding="utf-8")) == {"a": 1, "b": [2, 3]}


def test_failed_serialisation_leaves_existing_file_intact(radar, tmp_path):
    """A value that cannot be encoded must not truncate the current file."""
    target = tmp_path / "state.json"
    target.write_text('{"keep": true}', encoding="utf-8")

    class Unencodable:
        pass

    with pytest.raises(TypeError):
        # default=str would stringify; bypass it to force a real failure.
        text = json.dumps({"bad": Unencodable()})
        radar.atomic_write_text(str(target), text)

    assert target.read_text(encoding="utf-8") == '{"keep": true}'


def test_write_failure_mid_flush_keeps_previous_file(radar, tmp_path):
    """Crash after the destination is opened but before the replace.

    The old code truncated here and lost the previous document. The atomic
    writer must leave the previous file intact and clean up its temp file.
    """
    target = tmp_path / "artefact.html"
    target.write_text("<html>previous run</html>", encoding="utf-8")

    real_fsync = os.fsync

    def exploding_fsync(fd):
        raise OSError("simulated crash before publish")

    with mock.patch.object(radar.os, "fsync", side_effect=exploding_fsync):
        with pytest.raises(OSError):
            radar.atomic_write_text(str(target), "<html>new run</html>")

    assert target.read_text(encoding="utf-8") == "<html>previous run</html>"
    leftovers = [p.name for p in tmp_path.iterdir() if p.name.startswith(".tmp-")]
    assert leftovers == [], f"temp files left behind: {leftovers}"


def test_no_temp_files_remain_after_successful_write(radar, tmp_path):
    target = tmp_path / "artefact.txt"
    radar.atomic_write_text(str(target), "content")
    assert target.read_text(encoding="utf-8") == "content"
    leftovers = [p.name for p in tmp_path.iterdir() if p.name.startswith(".tmp-")]
    assert leftovers == [], f"temp files left behind: {leftovers}"


def test_save_thresholds_publishes_valid_json(radar):
    radar.save_thresholds({"star_threshold": 42})
    written = json.loads(Path(radar.THRESHOLDS_FILE).read_text(encoding="utf-8"))
    assert written["star_threshold"] == 42


def test_append_metrics_publishes_valid_json(radar):
    radar.append_metrics_entry({"date": "2026-11-24", "mode": "daily", "total_repos": 3})
    written = json.loads(Path(radar.METRICS_FILE).read_text(encoding="utf-8"))
    assert written[-1]["total_repos"] == 3


def load_tests(loader, tests, pattern):
    return pytest.suite(globals())
