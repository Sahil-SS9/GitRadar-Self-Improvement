"""Shared-state write coordination.

Regression origin: metrics, thresholds and the cache are read, changed and
written back. Atomic replacement alone does not stop two overlapping runs (a
weekly and a daily run starting a minute apart) from each reading the file as
it was before either ran, so that one of them silently discards the other's
history entry. These tests prove the critical section is serialised and that
appended history survives concurrent writers.
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import radar_support as T
from radar_support import pytest


@pytest.fixture()
def radar():
    return T.load_radar("state_coordination")


def test_state_lock_is_exclusive(radar):
    """A second acquirer must block while the first holds the lock."""
    acquired = threading.Event()

    with radar.StateLock():
        def contender():
            with radar.StateLock():
                acquired.set()

        t = threading.Thread(target=contender, daemon=True)
        t.start()
        # While we hold the lock the contender must not get in.
        assert not acquired.wait(timeout=0.5), "lock allowed a concurrent holder"
    # Once released, the contender proceeds.
    assert acquired.wait(timeout=5.0), "lock never released to the contender"


def test_concurrent_metric_appends_are_not_lost(radar):
    """Every concurrent append must survive; none may be overwritten."""
    runs = 8
    errors: list[BaseException] = []

    def worker(i: int) -> None:
        try:
            radar.append_metrics_entry(
                {"date": f"2026-11-{i + 1:02d}", "mode": "daily", "run": i}
            )
        except BaseException as exc:  # noqa: BLE001 - surfaced below
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(runs)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    assert not errors, f"append raised: {errors}"

    written = json.loads(Path(radar.METRICS_FILE).read_text(encoding="utf-8"))
    got = sorted(entry["run"] for entry in written)
    assert got == list(range(runs)), f"lost updates — recorded runs: {got}"


def test_concurrent_metric_appends_never_publish_invalid_json(radar):
    """A reader during concurrent writes must always see a valid document."""
    stop = threading.Event()
    problems: list[str] = []

    def writer(i: int) -> None:
        for n in range(15):
            radar.append_metrics_entry({"run": f"{i}-{n}", "mode": "daily"})

    def reader() -> None:
        path = Path(radar.METRICS_FILE)
        while not stop.is_set():
            if path.exists():
                try:
                    json.loads(path.read_text(encoding="utf-8"))
                except json.JSONDecodeError as exc:
                    problems.append(str(exc))
            time.sleep(0.001)

    r = threading.Thread(target=reader, daemon=True)
    r.start()
    ws = [threading.Thread(target=writer, args=(i,)) for i in range(3)]
    for t in ws:
        t.start()
    for t in ws:
        t.join(timeout=60)
    stop.set()
    r.join(timeout=10)

    assert problems == [], f"reader observed invalid JSON: {problems[:3]}"


def test_metrics_history_is_ordered_and_complete(radar):
    """Serialised appends keep every entry in write order."""
    for i in range(5):
        radar.append_metrics_entry({"run": i})
    written = json.loads(Path(radar.METRICS_FILE).read_text(encoding="utf-8"))
    assert [e["run"] for e in written] == [0, 1, 2, 3, 4]


def load_tests(loader, tests, pattern):
    return pytest.suite(globals())
