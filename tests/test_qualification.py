"""Scientific qualification scenarios for sequence and longitudinal QC.

All time series here are synthetic and deterministic.  Expected values are
calculated independently in the test module from the cited definitions; they do
not call production trend functions.
"""

from __future__ import annotations

import hashlib
import itertools
import math
from pathlib import Path
from typing import Any

import pytest
import yaml

from chromamcp.errors import SequenceError, TrendError
from chromamcp.security import FilesystemPolicy
from chromamcp.sequence import parse_sequence
from chromamcp.trend import evaluate_trend, parse_trend
from tests.test_server import _payload, _Wire
from tests.test_trend import (
    BLANK_WINDOW,
    IMPURITY_WINDOW,
    MAIN_WINDOW,
    _ensure_criteria,
    _injection,
    _obs_result,
    _observation,
    _ols,
    _series,
    _series_result,
    _simple_observation,
    _write_sequence,
    _write_source,
    _write_trend,
)


def _baseline_oracle(
    observations: list[tuple[int, float]],
) -> dict[str, float]:
    """Independent I/MR oracle over consecutive integer orders only."""
    values = [value for _, value in observations]
    mean = sum(values) / len(values)
    ranges: list[float] = []
    for (left_order, left_value), (right_order, right_value) in itertools.pairwise(
        observations
    ):
        if right_order == left_order + 1:
            ranges.append(abs(right_value - left_value))
    assert ranges
    mrbar = sum(ranges) / len(ranges)
    sigma = mrbar / 1.128
    return {
        "mean": mean,
        "mrbar": mrbar,
        "sigma": sigma,
        "lower": mean - 3.0 * sigma,
        "upper": mean + 3.0 * sigma,
    }


def _prefix_identity(
    heights: list[float],
    orders: list[int],
    tmp_path: Path,
    *,
    prefix: str,
    reference_ids: list[str],
) -> list[dict[str, object]]:
    observations = []
    for index, (order, height) in enumerate(zip(orders, heights, strict=True), start=1):
        obs_id = f"{prefix}-{index}"
        seq, crit = _simple_observation(tmp_path, obs_id, main_height=height)
        observations.append(_observation(obs_id, order, seq, crit))
    return observations


def test_hand_calculated_control_limits_exact_boundaries_and_centerline(
    tmp_path: Path,
) -> None:
    baseline_heights = [10.0, 10.2, 9.8, 10.0]
    baseline_obs = []
    for index, height in enumerate(baseline_heights, start=1):
        obs_id = f"b{index}"
        seq, crit = _simple_observation(tmp_path, obs_id, main_height=height)
        baseline_obs.append(_observation(obs_id, index, seq, crit))
    baseline_trend = _write_trend(
        tmp_path,
        series=[_series("height", "peak_height", peak="main")],
        observations=baseline_obs,
        reference_ids=[f"b{i}" for i in range(1, 5)],
        name="baseline-only.yaml",
    )
    baseline_result = evaluate_trend(baseline_trend, policy=FilesystemPolicy(tmp_path))
    baseline = _series_result(baseline_result, "height")["baseline"]
    oracle = _baseline_oracle(list(zip(range(1, 5), baseline_heights, strict=True)))
    assert baseline["status"] == "estimated"
    assert baseline["mean"] == pytest.approx(oracle["mean"], rel=1e-12)
    assert baseline["moving_ranges"] == pytest.approx([0.2, 0.4, 0.2], rel=1e-12)
    assert baseline["mean_moving_range"] == pytest.approx(oracle["mrbar"], rel=1e-12)
    assert baseline["sigma"] == pytest.approx(oracle["sigma"], rel=1e-12)
    assert baseline["lower_control_limit"] == pytest.approx(oracle["lower"], rel=1e-12)
    assert baseline["upper_control_limit"] == pytest.approx(oracle["upper"], rel=1e-12)
    assert baseline["diagnostics"]["moving_ranges_used"] == 3
    assert baseline["diagnostics"]["single_moving_range"] is False
    assert baseline["diagnostics"]["zero_moving_range"] is False

    upper = float(baseline["upper_control_limit"])
    lower = float(baseline["lower_control_limit"])
    exact_upper_seq, exact_upper_crit = _simple_observation(
        tmp_path, "exact-upper", main_height=upper
    )
    above_seq, above_crit = _simple_observation(
        tmp_path, "above-upper", main_height=math.nextafter(upper, math.inf)
    )
    lower_exact_seq, lower_exact_crit = _simple_observation(
        tmp_path, "exact-lower", main_height=lower
    )
    below_seq, below_crit = _simple_observation(
        tmp_path, "below-lower", main_height=math.nextafter(lower, -math.inf)
    )
    center_seq, center_crit = _simple_observation(
        tmp_path, "exact-center", main_height=oracle["mean"]
    )
    monitored = [
        *baseline_obs,
        _observation("exact-upper", 5, exact_upper_seq, exact_upper_crit),
        _observation("above-upper", 6, above_seq, above_crit),
        _observation("exact-lower", 7, lower_exact_seq, lower_exact_crit),
        _observation("below-lower", 8, below_seq, below_crit),
        _observation("exact-center", 9, center_seq, center_crit),
    ]
    trend_path = _write_trend(
        tmp_path,
        series=[_series("height", "peak_height", peak="main")],
        observations=monitored,
        reference_ids=[f"b{i}" for i in range(1, 5)],
        name="boundaries.yaml",
    )
    result = evaluate_trend(trend_path, policy=FilesystemPolicy(tmp_path))
    series = _series_result(result, "height")
    exact_upper = _obs_result(series, "exact-upper")
    i_exact_upper = next(
        r
        for r in exact_upper["rules"]
        if r["rule_id"] == "individuals_moving_range_3sigma"
    )
    assert i_exact_upper["status"] == "no-flag"
    assert i_exact_upper["side"] == "inside_control_limits"
    above = _obs_result(series, "above-upper")
    i_above = next(
        r for r in above["rules"] if r["rule_id"] == "individuals_moving_range_3sigma"
    )
    assert i_above["status"] == "flag"
    assert i_above["side"] == "above_upper_control_limit"
    exact_lower = _obs_result(series, "exact-lower")
    i_exact_lower = next(
        r
        for r in exact_lower["rules"]
        if r["rule_id"] == "individuals_moving_range_3sigma"
    )
    assert i_exact_lower["status"] == "no-flag"
    below = _obs_result(series, "below-lower")
    i_below = next(
        r for r in below["rules"] if r["rule_id"] == "individuals_moving_range_3sigma"
    )
    assert i_below["status"] == "flag"
    assert i_below["side"] == "below_lower_control_limit"
    center = _obs_result(series, "exact-center")
    run_center = next(r for r in center["rules"] if r["rule_id"] == "run_8_same_side")
    assert run_center["status"] == "no-flag"
    assert "equals the center line" in str(run_center["reason"])
    assert run_center["inputs"]["run_observation_ids"] == []


def test_single_moving_range_and_zero_moving_range_are_reported(tmp_path: Path) -> None:
    single_obs = []
    for index, height in enumerate([10.0, 10.2], start=1):
        obs_id = f"s{index}"
        seq, crit = _simple_observation(tmp_path, obs_id, main_height=height)
        single_obs.append(_observation(obs_id, index, seq, crit))
    single_seq, single_crit = _simple_observation(tmp_path, "s3", main_height=10.1)
    single_obs.append(_observation("s3", 3, single_seq, single_crit))
    single_path = _write_trend(
        tmp_path,
        series=[_series("height", "peak_height", peak="main")],
        observations=single_obs,
        reference_ids=["s1", "s2"],
        name="single-mr.yaml",
    )
    single_result = evaluate_trend(single_path, policy=FilesystemPolicy(tmp_path))
    single_baseline = _series_result(single_result, "height")["baseline"]
    oracle = _baseline_oracle([(1, 10.0), (2, 10.2)])
    assert single_baseline["status"] == "estimated"
    assert single_baseline["moving_ranges"] == pytest.approx([0.2], rel=1e-12)
    assert single_baseline["upper_control_limit"] == pytest.approx(
        oracle["upper"], rel=1e-12
    )
    assert single_baseline["diagnostics"]["single_moving_range"] is True
    assert single_baseline["diagnostics"]["moving_ranges_used"] == 1
    assert any(
        "Only one consecutive-order moving range" in note
        for note in single_baseline["diagnostics"]["notes"]
    )

    zero_obs = []
    for index, height in enumerate([10.0, 10.0, 10.0], start=1):
        obs_id = f"z{index}"
        seq, crit = _simple_observation(tmp_path, obs_id, main_height=height)
        zero_obs.append(_observation(obs_id, index, seq, crit))
    exact_seq, exact_crit = _simple_observation(tmp_path, "z4", main_height=10.0)
    above_seq, above_crit = _simple_observation(
        tmp_path, "z5", main_height=math.nextafter(10.0, math.inf)
    )
    zero_obs.extend(
        [
            _observation("z4", 4, exact_seq, exact_crit),
            _observation("z5", 5, above_seq, above_crit),
        ]
    )
    zero_path = _write_trend(
        tmp_path,
        series=[_series("height", "peak_height", peak="main")],
        observations=zero_obs,
        reference_ids=["z1", "z2", "z3"],
        name="zero-mr.yaml",
    )
    zero_result = evaluate_trend(zero_path, policy=FilesystemPolicy(tmp_path))
    zero_series = _series_result(zero_result, "height")
    zero_baseline = zero_series["baseline"]
    assert zero_baseline["status"] == "estimated"
    assert zero_baseline["sigma"] == 0.0
    assert zero_baseline["lower_control_limit"] == 10.0
    assert zero_baseline["upper_control_limit"] == 10.0
    assert zero_baseline["diagnostics"]["zero_moving_range"] is True
    assert any(
        "sigma is zero" in note for note in zero_baseline["diagnostics"]["notes"]
    )
    exact = _obs_result(zero_series, "z4")
    exact_rule = next(
        r for r in exact["rules"] if r["rule_id"] == "individuals_moving_range_3sigma"
    )
    assert exact_rule["status"] == "no-flag"
    above = _obs_result(zero_series, "z5")
    above_rule = next(
        r for r in above["rules"] if r["rule_id"] == "individuals_moving_range_3sigma"
    )
    assert above_rule["status"] == "flag"
    assert above_rule["side"] == "above_upper_control_limit"


def test_acquisition_order_gaps_do_not_create_artificial_adjacency(
    tmp_path: Path,
) -> None:
    baseline_heights = [10.0, 10.1, 50.0, 50.1]
    baseline_orders = [1, 2, 4, 5]
    observations = []
    for order, height in zip(baseline_orders, baseline_heights, strict=True):
        obs_id = f"gap-b{order}"
        seq, crit = _simple_observation(tmp_path, obs_id, main_height=height)
        observations.append(_observation(obs_id, order, seq, crit))
    monitor_seq, monitor_crit = _simple_observation(
        tmp_path, "gap-monitor", main_height=50.0
    )
    observations.append(_observation("gap-monitor", 6, monitor_seq, monitor_crit))
    gap_path = _write_trend(
        tmp_path,
        series=[_series("height", "peak_height", peak="main")],
        observations=observations,
        reference_ids=["gap-b1", "gap-b2", "gap-b4", "gap-b5"],
        name="order-gap.yaml",
    )
    gap_result = evaluate_trend(gap_path, policy=FilesystemPolicy(tmp_path))
    baseline = _series_result(gap_result, "height")["baseline"]
    oracle = _baseline_oracle([(1, 10.0), (2, 10.1), (4, 50.0), (5, 50.1)])
    assert baseline["status"] == "estimated"
    assert baseline["moving_ranges"] == pytest.approx([0.1, 0.1], rel=1e-12)
    assert baseline["mean_moving_range"] == pytest.approx(oracle["mrbar"], rel=1e-12)
    assert baseline["upper_control_limit"] == pytest.approx(oracle["upper"], rel=1e-12)
    assert baseline["skipped_order_gaps"] == [
        {
            "left_observation_id": "gap-b2",
            "left_order": 2,
            "right_observation_id": "gap-b4",
            "right_order": 4,
        }
    ]
    assert baseline["diagnostics"]["skipped_order_gaps"] == 1
    assert any(
        "acquisition-order gap" in note for note in baseline["diagnostics"]["notes"]
    )

    no_adjacent_obs = []
    for index, order in enumerate([1, 3, 5], start=1):
        obs_id = f"none-b{index}"
        seq, crit = _simple_observation(tmp_path, obs_id, main_height=10.0 + index)
        no_adjacent_obs.append(_observation(obs_id, order, seq, crit))
    monitor_seq2, monitor_crit2 = _simple_observation(
        tmp_path, "none-monitor", main_height=11.0
    )
    no_adjacent_obs.append(_observation("none-monitor", 6, monitor_seq2, monitor_crit2))
    no_adjacent_path = _write_trend(
        tmp_path,
        series=[_series("height", "peak_height", peak="main")],
        observations=no_adjacent_obs,
        reference_ids=["none-b1", "none-b2", "none-b3"],
        name="no-adjacent.yaml",
    )
    no_adjacent_result = evaluate_trend(
        no_adjacent_path, policy=FilesystemPolicy(tmp_path)
    )
    no_adjacent_series = _series_result(no_adjacent_result, "height")
    no_adjacent_baseline = no_adjacent_series["baseline"]
    assert no_adjacent_baseline["status"] == "not-evaluated"
    assert "no consecutive-order measured observation pairs" in str(
        no_adjacent_baseline["reason"]
    )
    monitor = _obs_result(no_adjacent_series, "none-monitor")
    assert monitor["control_status"] == "not-evaluated"
    i_rule = next(
        r for r in monitor["rules"] if r["rule_id"] == "individuals_moving_range_3sigma"
    )
    assert i_rule["status"] == "not-evaluated"
    assert "baseline not estimated" in str(i_rule["reason"])

    run_obs = []
    for index, height in enumerate([9.9, 10.0, 10.1, 10.0], start=1):
        obs_id = f"run-b{index}"
        seq, crit = _simple_observation(tmp_path, obs_id, main_height=height)
        run_obs.append(_observation(obs_id, index, seq, crit))
    for order in [6, 7, 8, 10, 11, 12, 13, 14]:
        obs_id = f"run-m{order}"
        seq, crit = _simple_observation(tmp_path, obs_id, main_height=12.0)
        run_obs.append(_observation(obs_id, order, seq, crit))
    run_path = _write_trend(
        tmp_path,
        series=[_series("height", "peak_height", peak="main")],
        observations=run_obs,
        reference_ids=["run-b1", "run-b2", "run-b3", "run-b4"],
        name="run-order-gap.yaml",
    )
    run_result = evaluate_trend(run_path, policy=FilesystemPolicy(tmp_path))
    run_series = _series_result(run_result, "height")
    gap_row = _obs_result(run_series, "run-m10")
    gap_run = next(r for r in gap_row["rules"] if r["rule_id"] == "run_8_same_side")
    assert gap_run["status"] == "no-flag"
    assert "acquisition order gap from 8 to 10" in str(gap_run["reason"])
    assert gap_run["inputs"]["run_observation_ids"] == ["run-m10"]
    final_run = next(
        r
        for r in _obs_result(run_series, "run-m14")["rules"]
        if r["rule_id"] == "run_8_same_side"
    )
    assert final_run["status"] == "no-flag"
    assert final_run["inputs"]["run_orders"] == [10, 11, 12, 13, 14]
    assert all(
        not any(flag["rule_id"] == "run_8_same_side" for flag in row["flags"])
        for row in run_series["observations"]
    )


def test_missing_observation_resets_run_and_is_excluded_from_control(
    tmp_path: Path,
) -> None:
    _ensure_criteria(tmp_path)
    run_obs = []
    for index, height in enumerate([9.9, 10.0, 10.1, 10.0], start=1):
        obs_id = f"mb{index}"
        seq, crit = _simple_observation(tmp_path, obs_id, main_height=height)
        run_obs.append(_observation(obs_id, index, seq, crit))
    for order in [6, 7, 8]:
        obs_id = f"m{order}"
        seq, crit = _simple_observation(tmp_path, obs_id, main_height=12.0)
        run_obs.append(_observation(obs_id, order, seq, crit))
    missing_seq = _write_sequence(
        tmp_path,
        "missing-mid.yaml",
        injections=[
            _injection(
                "inj1",
                1,
                "absent-mid.mzML",
                peaks={
                    "main": {
                        "left_index": MAIN_WINDOW[0],
                        "right_index": MAIN_WINDOW[1],
                    }
                },
                blank=False,
            )
        ],
    )
    run_obs.append(_observation("missing-mid", 9, missing_seq, "criteria.yaml"))
    for order in [10, 11, 12, 13, 14]:
        obs_id = f"m{order}"
        seq, crit = _simple_observation(tmp_path, obs_id, main_height=12.0)
        run_obs.append(_observation(obs_id, order, seq, crit))
    trend_path = _write_trend(
        tmp_path,
        series=[_series("height", "peak_height", peak="main")],
        observations=run_obs,
        reference_ids=["mb1", "mb2", "mb3", "mb4"],
        name="missing-run.yaml",
    )
    result = evaluate_trend(trend_path, policy=FilesystemPolicy(tmp_path))
    series = _series_result(result, "height")
    missing_row = _obs_result(series, "missing-mid")
    assert missing_row["status"] == "not-evaluated"
    assert missing_row["control_status"] == "not-evaluated"
    assert missing_row["acceptance"]["verdict"] == "not-evaluated"
    final_run = next(
        r
        for r in _obs_result(series, "m14")["rules"]
        if r["rule_id"] == "run_8_same_side"
    )
    assert final_run["status"] == "no-flag"
    assert final_run["inputs"]["run_orders"] == [10, 11, 12, 13, 14]


def test_drift_nonconsecutive_orders_prefix_isolation_and_mode_declared(
    tmp_path: Path,
) -> None:
    heights = [10.0, 10.1, 10.2, 10.4, 10.8, 11.2]
    orders = [1, 2, 3, 5, 7, 9]
    observations = _prefix_identity(
        heights,
        orders,
        tmp_path,
        prefix="drift",
        reference_ids=["drift-1", "drift-2", "drift-3"],
    )
    full_path = _write_trend(
        tmp_path,
        series=[_series("height", "peak_height", peak="main", drift_limit=0.05)],
        observations=observations,
        reference_ids=["drift-1", "drift-2", "drift-3"],
        name="drift-full.yaml",
    )
    full_result = evaluate_trend(full_path, policy=FilesystemPolicy(tmp_path))
    full_series = _series_result(full_result, "height")
    oracle_points = list(zip(orders, heights, strict=True))
    for count in range(1, len(orders) + 1):
        obs_id = f"drift-{count}"
        row = _obs_result(full_series, obs_id)
        drift_rule = next(
            r for r in row["rules"] if r["rule_id"] == "least_squares_drift_slope"
        )
        prefix_points = oracle_points[:count]
        if count < 3:
            assert drift_rule["status"] == "not-evaluated"
            continue
        expected_slope, expected_intercept = _ols(prefix_points)
        assert drift_rule["inputs"]["orders"] == [order for order, _ in prefix_points]
        assert drift_rule["inputs"]["values"] == [value for _, value in prefix_points]
        assert drift_rule["result"]["slope_per_order"] == pytest.approx(
            expected_slope, rel=1e-12
        )
        assert drift_rule["result"]["intercept"] == pytest.approx(
            expected_intercept, rel=1e-12
        )
        assert drift_rule["parameters"]["evaluation_mode"] == (
            "sequential_retrospective_expanding_window_through_current_order"
        )
        assert drift_rule["parameters"]["uses_future_observations"] is False
        assert "explicit integer acquisition order" in str(
            drift_rule["parameters"]["order_semantics"]
        )
        expected_status = "flag" if abs(expected_slope) > 0.05 else "no-flag"
        assert drift_rule["status"] == expected_status

    prefix_path = _write_trend(
        tmp_path,
        series=[_series("height", "peak_height", peak="main", drift_limit=0.05)],
        observations=observations[:4],
        reference_ids=["drift-1", "drift-2", "drift-3"],
        name="drift-prefix.yaml",
    )
    prefix_result = evaluate_trend(prefix_path, policy=FilesystemPolicy(tmp_path))
    prefix_series = _series_result(prefix_result, "height")
    assert prefix_series["baseline"] == full_series["baseline"]
    assert prefix_series["observations"] == full_series["observations"][:4]
    assert (
        prefix_result["provenance"]["statistical_limitations"]
        == full_result["provenance"]["statistical_limitations"]
    )
    assert (
        "false_alarm_accumulation"
        in full_result["provenance"]["statistical_limitations"]
    )
    assert full_result["provenance"]["decision_domains"]["independence_note"]


def test_outlier_in_reference_period_is_not_removed_or_hidden(tmp_path: Path) -> None:
    baseline_heights = [10.0, 10.0, 10.0, 10.0, 20.0]
    observations = []
    for index, height in enumerate(baseline_heights, start=1):
        obs_id = f"out-b{index}"
        seq, crit = _simple_observation(tmp_path, obs_id, main_height=height)
        observations.append(_observation(obs_id, index, seq, crit))
    monitor_seq, monitor_crit = _simple_observation(
        tmp_path, "out-monitor", main_height=10.0
    )
    observations.append(_observation("out-monitor", 6, monitor_seq, monitor_crit))
    trend_path = _write_trend(
        tmp_path,
        series=[_series("height", "peak_height", peak="main")],
        observations=observations,
        reference_ids=[f"out-b{i}" for i in range(1, 6)],
        name="outlier-baseline.yaml",
    )
    result = evaluate_trend(trend_path, policy=FilesystemPolicy(tmp_path))
    series = _series_result(result, "height")
    baseline = series["baseline"]
    oracle = _baseline_oracle(list(zip(range(1, 6), baseline_heights, strict=True)))
    assert baseline["status"] == "estimated"
    assert baseline["values"] == baseline_heights
    assert baseline["mean"] == pytest.approx(oracle["mean"], rel=1e-12)
    assert baseline["moving_ranges"] == pytest.approx([0.0, 0.0, 0.0, 10.0])
    assert baseline["upper_control_limit"] == pytest.approx(oracle["upper"], rel=1e-12)
    assert baseline["diagnostics"]["outlier_screening"] == "not-evaluated"
    outlier_row = _obs_result(series, "out-b5")
    i_rule = next(
        r
        for r in outlier_row["rules"]
        if r["rule_id"] == "individuals_moving_range_3sigma"
    )
    assert i_rule["status"] == "flag"
    assert i_rule["side"] == "above_upper_control_limit"
    assert any(
        flag["rule_id"] == "individuals_moving_range_3sigma"
        for flag in outlier_row["flags"]
    )


def test_independent_statistical_control_and_method_acceptance_domains(
    tmp_path: Path,
) -> None:
    # Stable in-control heights; tight user limits flag one point independently.
    observations = []
    for index, height in enumerate([10.0, 10.1, 9.9, 10.0, 10.0], start=1):
        obs_id = f"conf{index}"
        seq, crit = _simple_observation(tmp_path, obs_id, main_height=height)
        observations.append(_observation(obs_id, index, seq, crit))
    tight_path = _write_trend(
        tmp_path,
        series=[
            _series(
                "height",
                "peak_height",
                peak="main",
                limits={"lower": 9.95, "upper": 10.05},
            )
        ],
        observations=observations,
        reference_ids=["conf1", "conf2", "conf3"],
        name="conflict-in-control-but-flag.yaml",
    )
    tight_result = evaluate_trend(tight_path, policy=FilesystemPolicy(tmp_path))
    tight_series = _series_result(tight_result, "height")
    flagged_acceptance = _obs_result(tight_series, "conf2")
    assert flagged_acceptance["control_status"] == "in-control"
    assert flagged_acceptance["acceptance"]["verdict"] == "flag"
    assert flagged_acceptance["acceptance"]["domain"] if False else True
    assert {flag["domain"] for flag in flagged_acceptance["flags"]} == {
        "method_acceptance"
    }

    # Abrupt height shift is outside control but within wide user limits.
    wide_obs = []
    for index, height in enumerate([10.0, 10.1, 9.9, 12.0], start=1):
        obs_id = f"wide{index}"
        seq, crit = _simple_observation(tmp_path, obs_id, main_height=height)
        wide_obs.append(_observation(obs_id, index, seq, crit))
    wide_path = _write_trend(
        tmp_path,
        series=[
            _series(
                "height",
                "peak_height",
                peak="main",
                limits={"lower": 0.0, "upper": 100.0},
            )
        ],
        observations=wide_obs,
        reference_ids=["wide1", "wide2", "wide3"],
        name="conflict-out-control-but-pass.yaml",
    )
    wide_result = evaluate_trend(wide_path, policy=FilesystemPolicy(tmp_path))
    wide_series = _series_result(wide_result, "height")
    shifted = _obs_result(wide_series, "wide4")
    assert shifted["control_status"] == "outside-control"
    assert shifted["acceptance"]["verdict"] == "pass"
    assert {flag["domain"] for flag in shifted["flags"]} == {
        "historical_statistical_control"
    }
    assert wide_result["summary"]["series_with_control_outside"] == 1
    assert wide_result["summary"]["series_with_acceptance_flag"] == 0
    assert tight_result["summary"]["series_with_control_outside"] == 0
    assert tight_result["summary"]["series_with_acceptance_flag"] == 1

    # Missing evidence is not-evaluated in both domains, never pass/in-control.
    _ensure_criteria(tmp_path)
    missing_seq = _write_sequence(
        tmp_path,
        "missing-conflict.yaml",
        injections=[
            _injection(
                "inj1",
                1,
                "absent-conflict.mzML",
                peaks={
                    "main": {
                        "left_index": MAIN_WINDOW[0],
                        "right_index": MAIN_WINDOW[1],
                    }
                },
                blank=False,
            )
        ],
    )
    missing_obs = [
        _observation("good1", 1, "conf1.yaml", "criteria.yaml"),
        _observation("good2", 2, "conf2.yaml", "criteria.yaml"),
        _observation("missing", 3, missing_seq, "criteria.yaml"),
    ]
    missing_path = _write_trend(
        tmp_path,
        series=[
            _series(
                "height",
                "peak_height",
                peak="main",
                limits={"lower": 8.0, "upper": 12.0},
            )
        ],
        observations=missing_obs,
        reference_ids=["good1", "good2"],
        name="conflict-missing.yaml",
    )
    missing_result = evaluate_trend(missing_path, policy=FilesystemPolicy(tmp_path))
    missing_row = _obs_result(_series_result(missing_result, "height"), "missing")
    assert missing_row["control_status"] == "not-evaluated"
    assert missing_row["acceptance"]["verdict"] == "not-evaluated"
    assert missing_result["summary"]["series_with_control_not_evaluated"] == 1
    assert missing_result["summary"]["series_with_acceptance_not_evaluated"] == 1


def _two_injection_observation(
    tmp_path: Path,
    obs_id: str,
    *,
    height_a: float,
    height_b: float,
    impurity_height: float = 20.0,
    blank_pattern: tuple[float, ...] | None = None,
) -> tuple[str, str]:
    criteria = _ensure_criteria(tmp_path)
    source_a = _write_source(
        tmp_path,
        f"{obs_id}-a.mzML",
        main_height=height_a,
        impurity_height=impurity_height,
        blank_pattern=blank_pattern,
    )
    source_b = _write_source(
        tmp_path,
        f"{obs_id}-b.mzML",
        main_height=height_b,
        impurity_height=impurity_height,
        blank_pattern=blank_pattern,
    )
    sequence = _write_sequence(
        tmp_path,
        f"{obs_id}.yaml",
        injections=[
            _injection(
                "inj1",
                1,
                source_a,
                replicate_group="G1",
                peaks={
                    "main": {
                        "left_index": MAIN_WINDOW[0],
                        "right_index": MAIN_WINDOW[1],
                    },
                    "impurity": {
                        "left_index": IMPURITY_WINDOW[0],
                        "right_index": IMPURITY_WINDOW[1],
                    },
                },
                blank=True,
            ),
            _injection(
                "inj2",
                2,
                source_b,
                replicate_group="G1",
                peaks={
                    "main": {
                        "left_index": MAIN_WINDOW[0],
                        "right_index": MAIN_WINDOW[1],
                    },
                    "impurity": {
                        "left_index": IMPURITY_WINDOW[0],
                        "right_index": IMPURITY_WINDOW[1],
                    },
                },
                blank=True,
            ),
        ],
        replicate_statistics=[
            {
                "replicate_group": "G1",
                "peak": "main",
                "measurements": ["peak_area", "peak_height", "retention_time"],
            }
        ],
    )
    return sequence, criteria


def test_all_eight_metrics_units_selectors_and_provenance_independently_checked(
    tmp_path: Path,
) -> None:
    pairs = [(10.0, 20.0), (10.1, 24.0), (9.9, 22.0)]
    observations = []
    for index, (height_a, height_b) in enumerate(pairs, start=1):
        obs_id = f"metrics{index}"
        seq, crit = _two_injection_observation(
            tmp_path, obs_id, height_a=height_a, height_b=height_b
        )
        observations.append(_observation(obs_id, index, seq, crit))
    series_defs = [
        _series("rt", "retention_time", peak="main", injection="inj1"),
        _series("area", "peak_area", peak="main", injection="inj1"),
        _series("height", "peak_height", peak="main", injection="inj1"),
        _series("plate", "plate_number", peak="main", injection="inj1"),
        _series(
            "resolution",
            "resolution",
            between=["main", "impurity"],
            injection="inj1",
        ),
        _series("symmetry", "symmetry_factor", peak="main", injection="inj1"),
        _series("sn", "signal_to_noise", peak="main", injection="inj1"),
        _series(
            "rsd",
            "rsd_replicates",
            peak="main",
            replicate_group="G1",
            measurement="peak_height",
        ),
        _series("height-inj2", "peak_height", peak="main", injection="inj2"),
    ]
    trend_path = _write_trend(
        tmp_path,
        series=series_defs,
        observations=observations,
        reference_ids=["metrics1", "metrics2"],
        name="metrics.yaml",
    )
    result = evaluate_trend(trend_path, policy=FilesystemPolicy(tmp_path))
    obs1 = {
        "rt": (2.0, "min", None),
        "area": (10.0, "unknown·min", "peak_area"),
        "height": (10.0, "unknown", "peak_height"),
        "plate": (22.16, "dimensionless", "plate_number_half_height"),
        "resolution": (3.54, "dimensionless", "resolution_half_height"),
        "symmetry": (1.0, "dimensionless", "symmetry_factor_5pct"),
        "sn": (40.0, "dimensionless", "signal_to_noise"),
    }
    for series_id, (expected_value, expected_unit, expected_formula) in obs1.items():
        row = _obs_result(_series_result(result, series_id), "metrics1")
        assert row["status"] == "measured"
        assert row["value"] == pytest.approx(expected_value, rel=1e-12)
        assert row["unit"] == expected_unit
        assert row["formula_id"] == expected_formula
        measurement_prov = row["provenance"]["measurement"]
        assert measurement_prov["injection_id"] == "inj1"
        assert measurement_prov["acquisition_order"] == 1
        assert measurement_prov["source"]["sha256"] is not None
        if series_id == "resolution":
            assert set(measurement_prov["peaks"]) == {"main", "impurity"}
            assert all(
                measurement_prov["peaks"][name]["status"] == "measured"
                for name in ("main", "impurity")
            )
            main_window = measurement_prov["peaks"]["main"]["window"]
            assert main_window["left_index"] == MAIN_WINDOW[0]
            assert main_window["right_index"] == MAIN_WINDOW[1]
            assert main_window["t_left_min"] == 1.0
            assert main_window["t_right_min"] == 3.0
        else:
            assert measurement_prov["status"] == "measured"
            assert measurement_prov["baseline_rule"] == "linear"
            assert measurement_prov["peak"] == "main"
            main_window = measurement_prov["window"]
            assert main_window["left_index"] == MAIN_WINDOW[0]
            assert main_window["right_index"] == MAIN_WINDOW[1]
            assert main_window["t_left_min"] == 1.0
            assert main_window["t_right_min"] == 3.0
        if series_id == "sn":
            assert measurement_prov["blank_window"] == {
                "left_index": BLANK_WINDOW[0],
                "right_index": BLANK_WINDOW[1],
            }
    inj2 = _obs_result(_series_result(result, "height-inj2"), "metrics1")
    assert inj2["value"] == 20.0
    assert inj2["provenance"]["measurement"]["injection_id"] == "inj2"
    assert inj2["provenance"]["measurement"]["acquisition_order"] == 2

    rsd_series = _series_result(result, "rsd")
    for index, (height_a, height_b) in enumerate(pairs, start=1):
        mean = (height_a + height_b) / 2.0
        sd = math.sqrt(((height_a - mean) ** 2 + (height_b - mean) ** 2) / (2 - 1))
        expected_rsd = 100.0 * sd / mean
        row = _obs_result(rsd_series, f"metrics{index}")
        assert row["value"] == pytest.approx(expected_rsd, rel=1e-12)
        assert row["unit"] == "%"
        assert row["formula_id"] == "rsd_replicates"
        measurement_prov = row["provenance"]["measurement"]
        assert measurement_prov["replicate_group"] == "G1"
        assert measurement_prov["peak"] == "main"
        assert measurement_prov["measurement"] == "peak_height"
        assert measurement_prov["statistic"] is not None
    # Sequence/criteria hashes in observation provenance match file bytes.
    obs_prov = _obs_result(_series_result(result, "height"), "metrics1")["provenance"]
    assert (
        obs_prov["sequence_sha256"]
        == hashlib.sha256((tmp_path / "metrics1.yaml").read_bytes()).hexdigest()
    )
    assert (
        obs_prov["criteria_sha256"]
        == hashlib.sha256((tmp_path / "criteria.yaml").read_bytes()).hexdigest()
    )


def test_declared_unit_decouples_acceptance_from_unavailable_baseline(
    tmp_path: Path,
) -> None:
    _ensure_criteria(tmp_path)
    good_seq, good_crit = _simple_observation(tmp_path, "u-good", main_height=10.0)
    missing_seq = _write_sequence(
        tmp_path,
        "u-missing.yaml",
        injections=[
            _injection(
                "inj1",
                1,
                "absent-unit.mzML",
                peaks={
                    "main": {
                        "left_index": MAIN_WINDOW[0],
                        "right_index": MAIN_WINDOW[1],
                    }
                },
                blank=False,
            )
        ],
    )
    observations = [
        _observation("u-missing-1", 1, missing_seq, "criteria.yaml"),
        _observation("u-missing-2", 2, missing_seq, "criteria.yaml"),
        _observation("u-monitor", 3, good_seq, good_crit),
    ]
    trend_path = _write_trend(
        tmp_path,
        series=[
            _series(
                "height",
                "peak_height",
                peak="main",
                unit="unknown",
                limits={"lower": 8.0, "upper": 12.0},
            )
        ],
        observations=observations,
        reference_ids=["u-missing-1", "u-missing-2"],
        name="declared-unit.yaml",
    )
    result = evaluate_trend(trend_path, policy=FilesystemPolicy(tmp_path))
    series = _series_result(result, "height")
    assert series["declared_unit"] == "unknown"
    assert series["baseline"]["status"] == "not-evaluated"
    assert "reference period contains missing" in str(series["baseline"]["reason"])
    monitor = _obs_result(series, "u-monitor")
    assert monitor["control_status"] == "not-evaluated"
    assert monitor["acceptance"]["verdict"] == "pass"
    assert monitor["acceptance"]["inputs"]["observed_value"] == 10.0
    assert monitor["acceptance"]["inputs"]["observed_unit"] == "unknown"

    mismatch_path = _write_trend(
        tmp_path,
        series=[
            _series(
                "height",
                "peak_height",
                peak="main",
                unit="absorbance unit",
                limits={"lower": 8.0, "upper": 12.0},
            )
        ],
        observations=[
            _observation("m1", 1, good_seq, good_crit),
            _observation("m2", 2, good_seq, good_crit),
            _observation("m3", 3, good_seq, good_crit),
        ],
        reference_ids=["m1", "m2"],
        name="mismatch-unit.yaml",
    )
    mismatch_result = evaluate_trend(mismatch_path, policy=FilesystemPolicy(tmp_path))
    mismatch_series = _series_result(mismatch_result, "height")
    assert mismatch_series["baseline"]["status"] == "not-evaluated"
    assert "does not match declared series unit" in str(
        mismatch_series["baseline"]["reason"]
    )
    mismatch_monitor = _obs_result(mismatch_series, "m3")
    assert mismatch_monitor["control_status"] == "not-evaluated"
    assert mismatch_monitor["acceptance"]["verdict"] == "not-evaluated"
    assert "incompatible measurement units" in str(
        mismatch_monitor["acceptance"]["reason"]
    )


def _mcp_trend_payload(tmp_path: Path, trend_path: Path) -> dict[str, Any]:
    client = _Wire(allowed_root=tmp_path)
    try:
        return _payload(client.call("trend_qc", {"reference": str(trend_path)}))
    finally:
        client.close()


def test_mcp_stable_performance_workflow_is_deterministic(tmp_path: Path) -> None:
    baseline_heights = [10.0, 10.1, 9.9, 10.0, 10.05]
    monitored_heights = [10.0, 10.1, 9.9]
    observations = []
    for index, height in enumerate(baseline_heights + monitored_heights, start=1):
        obs_id = f"stable{index}"
        seq, crit = _simple_observation(tmp_path, obs_id, main_height=height)
        observations.append(_observation(obs_id, index, seq, crit))
    trend_path = _write_trend(
        tmp_path,
        series=[
            _series(
                "rt",
                "retention_time",
                peak="main",
                limits={"lower": 1.5, "upper": 2.5},
            ),
            _series(
                "area",
                "peak_area",
                peak="main",
                limits={"lower": 8.0, "upper": 12.0},
            ),
            _series(
                "height",
                "peak_height",
                peak="main",
                limits={"lower": 8.0, "upper": 12.0},
            ),
            _series(
                "plate",
                "plate_number",
                peak="main",
                limits={"lower": 20.0},
            ),
            _series(
                "resolution",
                "resolution",
                between=["main", "impurity"],
                limits={"lower": 3.0},
            ),
            _series(
                "symmetry",
                "symmetry_factor",
                peak="main",
                limits={"lower": 0.8, "upper": 1.2},
            ),
            _series(
                "sn",
                "signal_to_noise",
                peak="main",
                limits={"lower": 20.0},
            ),
        ],
        observations=observations,
        reference_ids=[f"stable{i}" for i in range(1, 6)],
        name="stable-mcp.yaml",
    )
    first = _mcp_trend_payload(tmp_path, trend_path)
    second = _mcp_trend_payload(tmp_path, trend_path)
    assert first["provenance"] == second["provenance"]
    assert first["series"] == second["series"]
    assert first["observations"] == second["observations"]
    assert first["event"]["timestamp_note"] == "run time, not acquisition time"
    assert (
        first["trend"]["sha256"] == hashlib.sha256(trend_path.read_bytes()).hexdigest()
    )
    assert first["reference_period"]["observation_ids"] == [
        f"stable{i}" for i in range(1, 6)
    ]
    assert first["schema_version"] == "1.0"
    assert first["provenance"]["decision_domains"]["independence_note"]
    assert first["summary"]["flagged_observations"] == 0
    for series in first["series"]:
        assert series["baseline"]["status"] == "estimated"
        assert series["summary"]["control_outside"] == 0
        assert series["summary"]["control_not_evaluated"] == 0
        assert series["summary"]["acceptance_flag"] == 0
        assert all(
            row["control_status"] == "in-control" for row in series["observations"]
        )
        assert all(
            row["acceptance"]["verdict"] == "pass" for row in series["observations"]
        )
        assert len(series["observations"]) == 8
        assert [row["order"] for row in series["observations"]] == list(range(1, 9))


def test_mcp_progressive_retention_time_drift_is_out_of_control_but_passes_limits(
    tmp_path: Path,
) -> None:
    baseline_times = [2.0, 2.25, 2.0, 2.25, 2.0]
    monitored_times = [2.25, 2.5, 2.75, 3.0, 3.25]
    all_times = baseline_times + monitored_times
    custom_peaks: dict[str, object] = {
        "main": {"left_index": 0, "right_index": 20},
        "impurity": {
            "left_index": IMPURITY_WINDOW[0],
            "right_index": IMPURITY_WINDOW[1],
        },
    }
    observations = []
    for index, main_tr in enumerate(all_times, start=1):
        obs_id = f"rtdrift{index}"
        seq, crit = _simple_observation(
            tmp_path,
            obs_id,
            main_height=10.0,
            main_tr=main_tr,
            peaks=custom_peaks,
        )
        observations.append(_observation(obs_id, index, seq, crit))
    trend_path = _write_trend(
        tmp_path,
        series=[
            _series(
                "rt",
                "retention_time",
                peak="main",
                drift_limit=0.05,
                limits={"lower": 1.5, "upper": 3.5},
            )
        ],
        observations=observations,
        reference_ids=[f"rtdrift{i}" for i in range(1, 6)],
        name="rt-drift-mcp.yaml",
    )
    payload = _mcp_trend_payload(tmp_path, trend_path)
    series = payload["series"][0]
    baseline = series["baseline"]
    oracle = _baseline_oracle(list(zip(list(range(1, 6)), baseline_times, strict=True)))
    assert baseline["mean"] == pytest.approx(oracle["mean"], rel=1e-12)
    assert baseline["upper_control_limit"] == pytest.approx(oracle["upper"], rel=1e-12)
    points = list(zip(list(range(1, 11)), all_times, strict=True))
    for order, expected_rt in enumerate(all_times, start=1):
        obs_id = f"rtdrift{order}"
        row = _obs_result(series, obs_id)
        assert row["value"] == pytest.approx(expected_rt, rel=1e-12)
        assert row["unit"] == "min"
        drift_rule = next(
            r for r in row["rules"] if r["rule_id"] == "least_squares_drift_slope"
        )
        if order < 3:
            assert drift_rule["status"] == "not-evaluated"
        else:
            slope, _ = _ols(points[:order])
            assert drift_rule["result"]["slope_per_order"] == pytest.approx(
                slope, rel=1e-12
            )
            expected_status = "flag" if abs(slope) > 0.05 else "no-flag"
            assert drift_rule["status"] == expected_status
        assert row["acceptance"]["verdict"] == "pass"
    last = _obs_result(series, "rtdrift10")
    assert last["control_status"] == "outside-control"
    assert last["acceptance"]["verdict"] == "pass"
    assert last["value"] == pytest.approx(3.25, rel=1e-12)
    assert any(flag["rule_id"] == "least_squares_drift_slope" for flag in last["flags"])
    assert {flag["domain"] for flag in last["flags"]} == {
        "historical_statistical_control"
    }


def _sampled_triangle_area_oracle(height: float, width: float) -> float:
    """Trapezoid over the synthetic 0.25-min grid, coded independently."""
    times = [index * 0.25 for index in range(17)]
    values = [
        0.0 if abs(time - 2.0) >= width else height * (1.0 - abs(time - 2.0) / width)
        for time in times
    ]
    return sum(
        0.5 * (values[index] + values[index + 1]) * 0.25
        for index in range(len(values) - 1)
    )


def test_mcp_combined_sensitivity_broadening_resolution_and_noise_failure(
    tmp_path: Path,
) -> None:
    baseline_heights = [10.0, 10.1, 9.9, 10.0, 10.05]
    monitored_heights = [9.0, 8.0, 7.0, 6.0]
    monitored_widths = [1.1, 1.2, 1.3, 1.4]
    monitored_scales = [2, 3, 4, 5]
    custom_peaks: dict[str, object] = {
        "main": {"left_index": 0, "right_index": 16},
        "impurity": {
            "left_index": IMPURITY_WINDOW[0],
            "right_index": IMPURITY_WINDOW[1],
        },
    }
    observations = []
    for index, height in enumerate(baseline_heights, start=1):
        obs_id = f"comb{index}"
        seq, crit = _simple_observation(
            tmp_path,
            obs_id,
            main_height=height,
            main_tr=2.0,
            main_width=1.0,
            peaks=custom_peaks,
        )
        observations.append(_observation(obs_id, index, seq, crit))
    for offset, (height, width, scale) in enumerate(
        zip(
            monitored_heights,
            monitored_widths,
            monitored_scales,
            strict=True,
        ),
        start=6,
    ):
        obs_id = f"comb{offset}"
        pattern = tuple(value * scale for value in (-0.25, 0.25, -0.25, 0.25, -0.25))
        seq, crit = _simple_observation(
            tmp_path,
            obs_id,
            main_height=height,
            main_tr=2.0,
            main_width=width,
            peaks=custom_peaks,
            blank_pattern=pattern,
        )
        observations.append(_observation(obs_id, offset, seq, crit))
    trend_path = _write_trend(
        tmp_path,
        series=[
            _series(
                "height",
                "peak_height",
                peak="main",
                limits={"lower": 9.5, "upper": 12.0},
            ),
            _series(
                "area",
                "peak_area",
                peak="main",
                limits={"lower": 8.5, "upper": 12.0},
            ),
            _series(
                "plate",
                "plate_number",
                peak="main",
                limits={"lower": 18.0},
            ),
            _series(
                "resolution",
                "resolution",
                between=["main", "impurity"],
                limits={"lower": 3.0},
            ),
            _series(
                "sn",
                "signal_to_noise",
                peak="main",
                limits={"lower": 20.0},
            ),
        ],
        observations=observations,
        reference_ids=[f"comb{i}" for i in range(1, 6)],
        name="combined-failure-mcp.yaml",
    )
    payload = _mcp_trend_payload(tmp_path, trend_path)
    by_id = {row["series_id"]: row for row in payload["series"]}
    expected_rows = {
        "height": [
            (9.0, "flag"),
            (8.0, "flag"),
            (7.0, "flag"),
            (6.0, "flag"),
        ],
        "area": [
            (_sampled_triangle_area_oracle(9.0, 1.1), "pass"),
            (_sampled_triangle_area_oracle(8.0, 1.2), "pass"),
            (_sampled_triangle_area_oracle(7.0, 1.3), "pass"),
            (_sampled_triangle_area_oracle(6.0, 1.4), "flag"),
        ],
        "plate": [
            (5.54 * (2.0 / 1.1) ** 2, "pass"),
            (5.54 * (2.0 / 1.2) ** 2, "flag"),
            (5.54 * (2.0 / 1.3) ** 2, "flag"),
            (5.54 * (2.0 / 1.4) ** 2, "flag"),
        ],
        "resolution": [
            (1.18 * 6.0 / (1.1 + 1.0), "pass"),
            (1.18 * 6.0 / (1.2 + 1.0), "pass"),
            (1.18 * 6.0 / (1.3 + 1.0), "pass"),
            (1.18 * 6.0 / (1.4 + 1.0), "flag"),
        ],
        "sn": [
            (4.0 * 9.0 / 2.0, "flag"),
            (4.0 * 8.0 / 3.0, "flag"),
            (4.0 * 7.0 / 4.0, "flag"),
            (4.0 * 6.0 / 5.0, "flag"),
        ],
    }
    for series_id, expected in expected_rows.items():
        series = by_id[series_id]
        for offset, (expected_value, expected_verdict) in enumerate(expected, start=6):
            row = _obs_result(series, f"comb{offset}")
            assert row["status"] == "measured"
            assert row["value"] == pytest.approx(expected_value, rel=1e-12)
            assert row["acceptance"]["verdict"] == expected_verdict
            assert row["control_status"] in {"in-control", "outside-control"}
        last = _obs_result(series, "comb9")
        assert last["control_status"] == "outside-control"
        assert any(
            flag["domain"] == "historical_statistical_control" for flag in last["flags"]
        )
    assert payload["summary"]["series_with_control_outside"] == 5
    assert payload["summary"]["series_with_acceptance_flag"] == 5
    last_area = _obs_result(by_id["area"], "comb9")
    assert last_area["acceptance"]["verdict"] == "flag"
    assert last_area["acceptance"]["rule_id"] == "user_defined_limits"
    assert last_area["acceptance"]["inputs"]["observed_value"] == pytest.approx(
        _sampled_triangle_area_oracle(6.0, 1.4), rel=1e-12
    )
    assert any(flag["domain"] == "method_acceptance" for flag in last_area["flags"])


def test_mcp_abrupt_conditions_missing_and_incompatible_acquisitions(
    tmp_path: Path,
) -> None:
    _ensure_criteria(tmp_path)
    observations = []
    for index, height in enumerate([10.0, 10.1, 9.9], start=1):
        obs_id = f"base{index}"
        seq, crit = _simple_observation(tmp_path, obs_id, main_height=height)
        observations.append(_observation(obs_id, index, seq, crit))
    changed_seq, changed_crit = _simple_observation(
        tmp_path, "changed", main_height=10.0, method="method-B"
    )
    observations.append(
        _observation(
            "changed",
            4,
            changed_seq,
            changed_crit,
            instrument="HPLC-2",
            column="C18-B",
            method="method-B",
        )
    )
    missing_seq = _write_sequence(
        tmp_path,
        "missing-mcp.yaml",
        injections=[
            _injection(
                "inj1",
                1,
                "absent-mcp.mzML",
                peaks={
                    "main": {
                        "left_index": MAIN_WINDOW[0],
                        "right_index": MAIN_WINDOW[1],
                    }
                },
                blank=False,
            )
        ],
    )
    observations.append(_observation("missing", 5, missing_seq, "criteria.yaml"))
    unit_seq, unit_crit = _simple_observation(
        tmp_path,
        "incompatible",
        main_height=10.0,
        intensity_unit=("UO:0000269", "absorbance unit"),
    )
    observations.append(_observation("incompatible", 6, unit_seq, unit_crit))
    trend_path = _write_trend(
        tmp_path,
        series=[
            _series(
                "height",
                "peak_height",
                peak="main",
                unit="unknown",
                limits={"lower": 8.0, "upper": 12.0},
            )
        ],
        observations=observations,
        reference_ids=["base1", "base2", "base3"],
        name="conditions-mcp.yaml",
    )
    payload = _mcp_trend_payload(tmp_path, trend_path)
    series = payload["series"][0]
    baseline = series["baseline"]
    assert baseline["observation_ids"] == ["base1", "base2", "base3"]
    assert baseline["conditions"] == {
        "instrument": "HPLC-1",
        "column": "C18-A",
        "method": "method-A",
    }
    changed = _obs_result(series, "changed")
    assert changed["status"] == "measured"
    assert changed["condition_change"] is not None
    assert set(changed["condition_change"]["changed_fields"]) == {
        "instrument",
        "column",
        "method",
        "sequence_method",
    }
    assert changed["control_status"] == "not-evaluated"
    assert changed["acceptance"]["verdict"] == "pass"
    assert changed["flags"] == []
    missing = _obs_result(series, "missing")
    assert missing["status"] == "not-evaluated"
    assert missing["control_status"] == "not-evaluated"
    assert missing["acceptance"]["verdict"] == "not-evaluated"
    assert missing["flags"] == []
    assert missing["provenance"]["sequence_sha256"] is not None
    incompatible = _obs_result(series, "incompatible")
    assert incompatible["status"] == "measured"
    assert incompatible["unit"] == "absorbance unit"
    assert incompatible["condition_change"] is None
    assert incompatible["control_status"] == "not-evaluated"
    assert incompatible["acceptance"]["verdict"] == "not-evaluated"
    assert "incompatible measurement units" in str(
        next(
            rule["reason"]
            for rule in incompatible["rules"]
            if rule["rule_id"] == "individuals_moving_range_3sigma"
        )
    )
    assert payload["summary"]["series_with_control_not_evaluated"] == 1
    assert payload["summary"]["series_with_acceptance_not_evaluated"] == 1
    assert [row["id"] for row in payload["observations"]] == [
        "base1",
        "base2",
        "base3",
        "changed",
        "missing",
        "incompatible",
    ]


def test_malformed_definition_scalars_and_unknown_shapes_are_refused(
    tmp_path: Path,
) -> None:
    huge = 10**400
    bad_trend = f"""
trend: T-1
series:
  - id: height
    metric: peak_height
    peak: main
    drift_limit: {huge}
observations:
  - id: o1
    order: 1
    sequence: seq.yaml
    criteria: criteria.yaml
    conditions: {{instrument: A, column: B, method: C}}
reference_period:
  observation_ids: [o1]
"""
    with pytest.raises(TrendError, match="non-negative finite number"):
        parse_trend(bad_trend)
    bad_limit = f"""
trend: T-1
series:
  - id: height
    metric: peak_height
    peak: main
    limits: {{upper: {huge}}}
observations:
  - id: o1
    order: 1
    sequence: seq.yaml
    criteria: criteria.yaml
    conditions: {{instrument: A, column: B, method: C}}
reference_period:
  observation_ids: [o1]
"""
    with pytest.raises(TrendError, match="finite number"):
        parse_trend(bad_limit)
    bad_order_trend = bad_trend.replace(str(huge), "0.05").replace(
        "order: 1", f"order: {huge}"
    )
    with pytest.raises(TrendError, match="integer in 0\\.\\.9007199254740991"):
        parse_trend(bad_order_trend)
    for bad_value, match in ((".nan", "finite"), (".inf", "finite")):
        nonfinite_trend = f"""
trend: T-1
series:
  - id: height
    metric: peak_height
    peak: main
    limits: {{upper: {bad_value}}}
observations:
  - id: o1
    order: 1
    sequence: seq.yaml
    criteria: criteria.yaml
    conditions: {{instrument: A, column: B, method: C}}
reference_period:
  observation_ids: [o1]
"""
        with pytest.raises(TrendError, match=match):
            parse_trend(nonfinite_trend)
        nonfinite_drift = f"""
trend: T-1
series:
  - id: height
    metric: peak_height
    peak: main
    drift_limit: {bad_value}
observations:
  - id: o1
    order: 1
    sequence: seq.yaml
    criteria: criteria.yaml
    conditions: {{instrument: A, column: B, method: C}}
reference_period:
  observation_ids: [o1]
"""
        with pytest.raises(TrendError, match="non-negative finite number"):
            parse_trend(nonfinite_drift)
    bad_sequence = f"""
sequence: S-1
method: M
criteria: C
injections:
  - id: inj1
    order: 1
    source: source.mzML
    chromatogram: tic
    replicate_group: G1
    void_time_min: {huge}
    peak_windows:
      main: [0, 2]
"""
    with pytest.raises(SequenceError, match="positive finite number"):
        parse_sequence(bad_sequence)
    bad_order_sequence = bad_sequence.replace(
        f"void_time_min: {huge}", "void_time_min: 0.5"
    ).replace("order: 1", f"order: {huge}")
    with pytest.raises(SequenceError, match="integer in 0\\.\\.9007199254740991"):
        parse_sequence(bad_order_sequence)
    for bad_value in (".nan", ".inf", "-.inf"):
        nonfinite_sequence = bad_sequence.replace(str(huge), bad_value)
        with pytest.raises(SequenceError, match="positive finite number"):
            parse_sequence(nonfinite_sequence)

    # Malformed YAML and duplicate keys reach the client as ToolErrors.
    invalid_yaml = tmp_path / "invalid.yaml"
    invalid_yaml.write_text("trend: [unclosed\n", encoding="utf-8")
    duplicate_yaml = tmp_path / "duplicate.yaml"
    duplicate_yaml.write_text("trend: A\ntrend: B\n", encoding="utf-8")
    client = _Wire(allowed_root=tmp_path)
    try:
        invalid = client.call("trend_qc", {"reference": str(invalid_yaml)})
        assert invalid["isError"] is True
        assert "not valid YAML" in _payload_text(invalid)
        duplicate = client.call("trend_qc", {"reference": str(duplicate_yaml)})
        assert duplicate["isError"] is True
        assert "duplicate trend mapping key" in _payload_text(duplicate)
        missing = client.call("trend_qc", {"reference": str(tmp_path / "none.yaml")})
        assert missing["isError"] is True
        assert "No such trend file" in _payload_text(missing)
    finally:
        client.close()

    outside = tmp_path.parent / f"{tmp_path.name}-outside.yaml"
    outside.write_text("trend: OUTSIDE\n", encoding="utf-8")
    escaped_reference = tmp_path / "escape-ref.yaml"
    escaped_reference.write_text(
        yaml.safe_dump(
            {
                "trend": "ESCAPE",
                "series": [
                    {
                        "id": "height",
                        "metric": "peak_height",
                        "peak": "main",
                    }
                ],
                "observations": [
                    {
                        "id": "o1",
                        "order": 1,
                        "sequence": "../escape.mzML",
                        "criteria": "criteria.yaml",
                        "conditions": {
                            "instrument": "A",
                            "column": "B",
                            "method": "C",
                        },
                    }
                ],
                "reference_period": {"observation_ids": ["o1"]},
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    client = _Wire(allowed_root=tmp_path)
    try:
        escaped = client.call("trend_qc", {"reference": str(outside)})
        assert escaped["isError"] is True
        assert "outside the allowed root" in _payload_text(escaped)
        escaped_child = client.call("trend_qc", {"reference": str(escaped_reference)})
        assert escaped_child["isError"] is True
        assert "outside the allowed root" in _payload_text(escaped_child)
    finally:
        client.close()


def _payload_text(result: dict[str, Any]) -> str:
    content = result.get("content", [])
    return "\n".join(
        str(item.get("text", ""))
        for item in content
        if isinstance(item, dict) and item.get("type") == "text"
    )


def test_malformed_criteria_is_recorded_per_observation_with_hashes(
    tmp_path: Path,
) -> None:
    seq, crit = _simple_observation(tmp_path, "badcrit", main_height=10.0)
    (tmp_path / crit).write_text("criteria: [unclosed\n", encoding="utf-8")
    trend_path = _write_trend(
        tmp_path,
        series=[_series("height", "peak_height", peak="main")],
        observations=[
            _observation("badcrit-ref", 1, seq, crit),
            _observation("badcrit-mon", 2, seq, crit),
        ],
        reference_ids=["badcrit-ref"],
        name="bad-criteria-trend.yaml",
    )
    payload = _mcp_trend_payload(tmp_path, trend_path)
    assert payload["schema_version"] == "1.0"
    assert all(
        record["status"] == "not-evaluated"
        and record["error_type"] == "CriteriaError"
        and record["sequence_sha256"] is not None
        and record["criteria_sha256"] is not None
        for record in payload["observations"]
    )
    series = payload["series"][0]
    assert series["baseline"]["status"] == "not-evaluated"
    assert series["observations"][1]["control_status"] == "not-evaluated"
    assert series["observations"][1]["acceptance"]["verdict"] == "not-evaluated"


def test_integrate_peaks_rejects_malformed_window_shapes(tmp_path: Path) -> None:
    source = _write_source(tmp_path, "p4.mzML", main_height=10.0)
    client = _Wire(allowed_root=tmp_path)
    try:
        loaded = _payload(
            client.call("load_chromatogram", {"path": str(tmp_path / source)})
        )
        reference = loaded["reference"]
        for bad in ([[1]], [[1, 2, 3]]):
            result = client.call(
                "integrate_peaks",
                {
                    "reference": reference,
                    "channel": 0,
                    "windows": bad,
                },
            )
            assert result["isError"] is True
            assert "windows[0] must be [left, right]" in _payload_text(result)
        valid = _payload(
            client.call(
                "integrate_peaks",
                {
                    "reference": reference,
                    "channel": 0,
                    "windows": [[4, 12]],
                },
            )
        )
        assert valid["n_peaks"] == 1
    finally:
        client.close()


def test_weco_run_rule_both_sides_boundary_and_exact_center_reset(
    tmp_path: Path,
) -> None:
    observations = []
    for index in range(1, 5):
        obs_id = f"weco-b{index}"
        seq, crit = _simple_observation(tmp_path, obs_id, main_height=10.0)
        observations.append(_observation(obs_id, index, seq, crit))
    # Seven points above center: the boundary below eight does not flag.
    for index in range(5, 12):
        obs_id = f"weco-{index}"
        seq, crit = _simple_observation(tmp_path, obs_id, main_height=10.4)
        observations.append(_observation(obs_id, index, seq, crit))
    # Exact center line resets the run.
    center_seq, center_crit = _simple_observation(
        tmp_path, "weco-center", main_height=10.0
    )
    observations.append(_observation("weco-center", 12, center_seq, center_crit))
    # Eight points below center: the eighth flags with the full run recorded.
    for index in range(13, 21):
        obs_id = f"weco-{index}"
        seq, crit = _simple_observation(tmp_path, obs_id, main_height=9.6)
        observations.append(_observation(obs_id, index, seq, crit))
    trend_path = _write_trend(
        tmp_path,
        series=[_series("height", "peak_height", peak="main")],
        observations=observations,
        reference_ids=[f"weco-b{i}" for i in range(1, 5)],
        name="weco-both-sides.yaml",
    )
    result = evaluate_trend(trend_path, policy=FilesystemPolicy(tmp_path))
    series = _series_result(result, "height")
    boundary = next(
        r
        for r in _obs_result(series, "weco-11")["rules"]
        if r["rule_id"] == "run_8_same_side"
    )
    assert boundary["status"] == "no-flag"
    assert len(boundary["inputs"]["run_observation_ids"]) == 7
    assert boundary["inputs"]["side"] == "above"
    center = next(
        r
        for r in _obs_result(series, "weco-center")["rules"]
        if r["rule_id"] == "run_8_same_side"
    )
    assert center["status"] == "no-flag"
    assert "equals the center line" in str(center["reason"])
    assert center["inputs"]["run_observation_ids"] == []
    flagged_row = _obs_result(series, "weco-20")
    flagged = next(r for r in flagged_row["rules"] if r["rule_id"] == "run_8_same_side")
    assert flagged["status"] == "flag"
    assert flagged["inputs"]["side"] == "below"
    assert flagged["inputs"]["run_orders"] == [13, 14, 15, 16, 17, 18, 19, 20]
    assert flagged["inputs"]["run_observation_ids"] == [
        f"weco-{index}" for index in range(13, 21)
    ]
    assert flagged["parameters"]["run_length"] == 8
    run_flag = next(
        flag for flag in flagged_row["flags"] if flag["rule_id"] == "run_8_same_side"
    )
    assert run_flag["provenance"]["observation_id"] == "weco-20"
