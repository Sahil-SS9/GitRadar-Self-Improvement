"""Contract regressions: each test pins a fault that was reproduced against the
script, so the corrected behaviour is asserted and not just described.

The groups, in file order: acquisition and tuning, caches and their expiry,
thresholds and their history, rechecks, outcomes, and the state-path guard.
"""
from __future__ import annotations


import radar_support as T
from radar_support import pytest


@pytest.fixture()
def radar():
    return T.load_radar("contracts_private")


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


def load_tests(loader, tests, pattern):
    return pytest.suite(globals())
