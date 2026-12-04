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


def load_tests(loader, tests, pattern):
    return pytest.suite(globals())
