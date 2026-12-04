"""Tuner: an outage is not an observation, and a saturated tuner says so.

The tuner moves the star threshold from the recent run history. A failed
acquisition yields zero repos, which looks exactly like a bad query policy;
fed to the controller, it would steer the threshold on a measurement that was
never taken. These tests pin that failed runs are skipped, that a bound that is
already reached is reported as such and not as a move, and that real changes
and holds are still reported plainly.
"""
from __future__ import annotations

from unittest import mock

import radar_support as T
from radar_support import pytest


@pytest.fixture()
def radar():
    return T.load_radar("acquisition_outcomes")


def test_failed_acquisition_does_not_tune(radar):
    """FIXED (Phase 1C): an outage must not move the selection threshold."""
    thresholds = dict(radar.DEFAULT_THRESHOLDS)
    thresholds["star_threshold"] = 300      # well above both bounds

    updated, actions = radar.self_tune(
        dict(thresholds), noise_rate_pct=100.0, signal_rate_pct=0.0,
        acquisition_outcome=radar.ACQ_RATE_LIMITED,
    )

    assert updated["star_threshold"] == 300, "threshold moved on a failed scan"
    assert actions[0].startswith("SKIP")
    assert not any(a.startswith(("RAISE", "LOWER")) for a in actions), actions


def test_clean_empty_scan_can_still_tune(radar):
    """A real empty scan IS an observation and may still inform the tuner."""
    thresholds = dict(radar.DEFAULT_THRESHOLDS)
    thresholds["star_threshold"] = 300
    prior = [{"noise_rate_pct": 100.0, "signal_rate_pct": 0.0}] * 4

    with mock.patch.object(radar, "load_metrics", return_value=list(prior)):
        updated, actions = radar.self_tune(
            dict(thresholds), noise_rate_pct=100.0, signal_rate_pct=0.0,
            acquisition_outcome=radar.ACQ_OK,
        )

    assert updated["star_threshold"] > 300, "a clean scan should still be able to tune"
    assert any(a.startswith("RAISE") for a in actions), actions


@pytest.mark.parametrize("outcome", ["unauthenticated", "permission_denied",
                                     "rate_limited", "timeout", "error"])
def test_every_failure_class_is_excluded(radar, outcome):
    thresholds = dict(radar.DEFAULT_THRESHOLDS)
    thresholds["star_threshold"] = 300
    updated, actions = radar.self_tune(
        dict(thresholds), 100.0, 0.0, acquisition_outcome=outcome
    )
    assert updated["star_threshold"] == 300
    assert actions[0].startswith("SKIP")


def test_sequential_failure_runs_never_move_the_threshold(radar):
    """Several consecutive failures must leave the threshold untouched."""
    thresholds = dict(radar.DEFAULT_THRESHOLDS)
    thresholds["star_threshold"] = 300
    history = [{k: 10 for k in ("noise_rate_pct", "signal_rate_pct")}] * 6
    history = [{"noise_rate_pct": 100.0, "signal_rate_pct": 0.0}] * 6

    with mock.patch.object(radar, "load_metrics", return_value=list(history)):
        for _ in range(5):
            updated, actions = radar.self_tune(
                dict(thresholds), 100.0, 0.0, acquisition_outcome=radar.ACQ_TIMEOUT
            )
            assert updated["star_threshold"] == 300
            assert actions[0].startswith("SKIP")


def test_tuner_reports_at_limit_instead_of_false_lower(radar):
    """FIXED (Phase 1E): an unchanged bounded value must not report LOWER.

    Previously, at the floor of 25 with good signal, the tuner logged
    "LOWER ... → star_threshold=25" — an action that changed nothing, on
    every run, making a saturated tuner look like it was still adapting.
    The public variant already reported HOLD correctly here.
    """
    thresholds = dict(radar.DEFAULT_THRESHOLDS)
    floor = thresholds["min_star_threshold"]
    thresholds["star_threshold"] = floor

    prior = [{"noise_rate_pct": 5.0, "signal_rate_pct": 95.0}] * 4
    with mock.patch.object(radar, "load_metrics", return_value=list(prior)):
        updated, actions = radar.self_tune(dict(thresholds), 5.0, 95.0)

    assert updated["star_threshold"] == floor, "threshold must not move at the floor"
    assert not any("LOWER" in a for a in actions), f"false LOWER still reported: {actions}"
    assert any("AT LIMIT" in a for a in actions), actions
    assert actions[0].startswith("AT LIMIT")

    entry = updated["history"][-1]
    assert entry["changed"] is False
    assert entry["star_threshold_before"] == floor
    assert entry["star_threshold_after"] == floor


def test_tuner_still_reports_a_real_change(radar):
    """The AT LIMIT fix must not suppress genuine adjustments."""
    thresholds = dict(radar.DEFAULT_THRESHOLDS)
    thresholds["star_threshold"] = 100

    prior = [{"noise_rate_pct": 5.0, "signal_rate_pct": 95.0}] * 4
    with mock.patch.object(radar, "load_metrics", return_value=list(prior)):
        updated, actions = radar.self_tune(dict(thresholds), 5.0, 95.0)

    step = thresholds["star_adjust_step"]
    assert updated["star_threshold"] == 100 - step
    assert any("100 →" in a for a in actions), actions
    entry = updated["history"][-1]
    assert entry["changed"] is True
    assert entry["star_threshold_before"] == 100
    assert entry["star_threshold_after"] == 100 - step


def test_tuner_holds_when_no_rule_fires(radar):
    thresholds = dict(radar.DEFAULT_THRESHOLDS)
    thresholds["star_threshold"] = 200
    prior = [{"noise_rate_pct": 30.0, "signal_rate_pct": 40.0}] * 2
    with mock.patch.object(radar, "load_metrics", return_value=list(prior)):
        updated, actions = radar.self_tune(dict(thresholds), 30.0, 40.0)
    assert actions[0].startswith("HOLD")
    assert updated["star_threshold"] == 200
    assert updated["history"][-1]["changed"] is False


def load_tests(loader, tests, pattern):
    return pytest.suite(globals())
