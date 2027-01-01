"""Deterministic longitudinal QC tests for the bounded M3 trend layer."""

from __future__ import annotations

import hashlib
import math
from pathlib import Path
from typing import Any

import pytest
import yaml

from chromamcp.errors import PathEscapeError, TrendError
from chromamcp.security import FilesystemPolicy
from chromamcp.trend import evaluate_trend, parse_trend
from tests.test_io_mzml import (
    _ACC_TEMPERATURE,
    _ACC_TIC,
    _chromatogram,
    _document,
    _write,
)
from tests.test_server import _payload, _Wire

STEP = 0.25
TIME = [round(index * STEP, 10) for index in range(65)]  # 0.0 .. 16.0 min
MAIN_WINDOW = [4, 12]  # 1.0 .. 3.0 min, apex at 2.0
IMPURITY_WINDOW = [28, 36]  # 7.0 .. 9.0 min, apex at 8.0
BLANK_WINDOW = [56, 60]  # 14.0 .. 15.0 min, ptp = 0.5
BLANK_PATTERN = [-0.25, 0.25, -0.25, 0.25, -0.25]
D2 = 1.128


def _triangle(t: float, *, center: float, half_width: float, height: float) -> float:
    distance = abs(t - center)
    if distance >= half_width:
        return 0.0
    return height * (1.0 - distance / half_width)


def _trace(
    *,
    main_height: float,
    impurity_height: float = 20.0,
    main_tr: float = 2.0,
    impurity_tr: float = 8.0,
    main_width: float = 1.0,
    impurity_width: float = 1.0,
    include_blank: bool = True,
    blank_pattern: tuple[float, ...] | None = None,
) -> list[float]:
    values = [
        _triangle(t, center=main_tr, half_width=main_width, height=main_height)
        + _triangle(
            t, center=impurity_tr, half_width=impurity_width, height=impurity_height
        )
        for t in TIME
    ]
    if include_blank:
        pattern = BLANK_PATTERN if blank_pattern is None else blank_pattern
        for offset, value in enumerate(pattern):
            values[BLANK_WINDOW[0] + offset] = value
    return values


def _write_source(
    tmp_path: Path,
    name: str,
    *,
    main_height: float,
    impurity_height: float = 20.0,
    main_tr: float = 2.0,
    impurity_tr: float = 8.0,
    main_width: float = 1.0,
    impurity_width: float = 1.0,
    include_blank: bool = True,
    intensity_unit: tuple[str, str] | None = None,
    blank_pattern: tuple[float, ...] | None = None,
    kind_accession: str = _ACC_TIC,
    kind_name: str = "total ion current chromatogram",
) -> str:
    values = _trace(
        main_height=main_height,
        impurity_height=impurity_height,
        main_tr=main_tr,
        impurity_tr=impurity_tr,
        main_width=main_width,
        impurity_width=impurity_width,
        include_blank=include_blank,
        blank_pattern=blank_pattern,
    )
    text = _document(
        [
            _chromatogram(
                "tic",
                kind_accession=kind_accession,
                kind_name=kind_name,
                time=TIME,
                intensity=values,
                intensity_unit=intensity_unit,
            )
        ]
    )
    _write(tmp_path, text, name=name)
    return name


def _ensure_criteria(
    tmp_path: Path,
    *,
    identifier: str = "TREND-CRIT",
    limits: list[dict[str, object]] | None = None,
    name: str = "criteria.yaml",
) -> str:
    path = tmp_path / name
    if not path.exists():
        document = {
            "criteria": identifier,
            "source": "Synthetic fictional laboratory criteria for trend tests",
            "applies_to": {"technique": "LC", "detection": "UV"},
            "limits": limits
            or [{"metric": "plate_number", "operator": ">=", "value": 0.0}],
        }
        path.write_text(yaml.safe_dump(document, sort_keys=False))
    return name


def _write_sequence(
    tmp_path: Path,
    name: str,
    *,
    injections: list[dict[str, object]],
    criteria_identifier: str = "TREND-CRIT",
    method: str = "method-A",
    replicate_statistics: list[dict[str, object]] | None = None,
) -> str:
    data: dict[str, object] = {
        "sequence": name.replace(".yaml", ""),
        "method": method,
        "criteria": criteria_identifier,
        "injections": injections,
    }
    if replicate_statistics is not None:
        data["replicate_statistics"] = replicate_statistics
    (tmp_path / name).write_text(yaml.safe_dump(data, sort_keys=False))
    return name


def _injection(
    injection_id: str,
    order: int,
    source: str,
    *,
    replicate_group: str = "G1",
    peaks: dict[str, object] | None = None,
    blank: bool = True,
) -> dict[str, object]:
    data: dict[str, object] = {
        "id": injection_id,
        "order": order,
        "source": source,
        "chromatogram": "tic",
        "replicate_group": replicate_group,
        "peak_windows": peaks
        if peaks is not None
        else {
            "main": {"left_index": MAIN_WINDOW[0], "right_index": MAIN_WINDOW[1]},
            "impurity": {
                "left_index": IMPURITY_WINDOW[0],
                "right_index": IMPURITY_WINDOW[1],
            },
        },
    }
    if blank:
        data["blank_window"] = BLANK_WINDOW
    return data


def _simple_observation(
    tmp_path: Path,
    obs_id: str,
    *,
    main_height: float = 10.0,
    impurity_height: float = 20.0,
    main_tr: float = 2.0,
    main_width: float = 1.0,
    include_blank: bool = True,
    intensity_unit: tuple[str, str] | None = None,
    method: str = "method-A",
    criteria_identifier: str = "TREND-CRIT",
    criteria_file: str = "criteria.yaml",
    peaks: dict[str, object] | None = None,
    blank: bool = True,
    replicate_heights: list[float] | None = None,
    replicate_measurements: list[str] | None = None,
    blank_pattern: tuple[float, ...] | None = None,
    kind_accession: str = _ACC_TIC,
    kind_name: str = "total ion current chromatogram",
) -> tuple[str, str]:
    _ensure_criteria(tmp_path, identifier=criteria_identifier, name=criteria_file)
    if replicate_heights is not None:
        injections = []
        for index, height in enumerate(replicate_heights):
            source = _write_source(
                tmp_path,
                f"{obs_id}-inj{index + 1}.mzML",
                main_height=height,
                impurity_height=0.0,
                include_blank=False,
            )
            injections.append(
                _injection(
                    f"inj{index + 1}",
                    index + 1,
                    source,
                    peaks={
                        "main": {
                            "left_index": MAIN_WINDOW[0],
                            "right_index": MAIN_WINDOW[1],
                        }
                    },
                    blank=False,
                )
            )
        seq_name = _write_sequence(
            tmp_path,
            f"{obs_id}.yaml",
            injections=injections,
            criteria_identifier=criteria_identifier,
            method=method,
            replicate_statistics=[
                {
                    "replicate_group": "G1",
                    "peak": "main",
                    "measurements": replicate_measurements
                    if replicate_measurements is not None
                    else ["peak_area"],
                }
            ],
        )
        return seq_name, criteria_file
    source = _write_source(
        tmp_path,
        f"{obs_id}.mzML",
        main_height=main_height,
        impurity_height=impurity_height,
        main_tr=main_tr,
        main_width=main_width,
        include_blank=include_blank,
        intensity_unit=intensity_unit,
        blank_pattern=blank_pattern,
        kind_accession=kind_accession,
        kind_name=kind_name,
    )
    seq_name = _write_sequence(
        tmp_path,
        f"{obs_id}.yaml",
        injections=[
            _injection(
                "inj1",
                1,
                source,
                peaks=peaks,
                blank=blank and include_blank,
            )
        ],
        criteria_identifier=criteria_identifier,
        method=method,
    )
    return seq_name, criteria_file


def _observation(
    obs_id: str,
    order: int,
    sequence: str,
    criteria: str,
    *,
    instrument: str = "HPLC-1",
    column: str = "C18-A",
    method: str = "method-A",
) -> dict[str, object]:
    return {
        "id": obs_id,
        "order": order,
        "sequence": sequence,
        "criteria": criteria,
        "conditions": {
            "instrument": instrument,
            "column": column,
            "method": method,
        },
    }


def _write_trend(
    tmp_path: Path,
    *,
    series: list[dict[str, object]],
    observations: list[dict[str, object]],
    reference_ids: list[str],
    identifier: str = "TREND-01",
    name: str = "trend.yaml",
) -> Path:
    path = tmp_path / name
    path.write_text(
        yaml.safe_dump(
            {
                "trend": identifier,
                "series": series,
                "observations": observations,
                "reference_period": {"observation_ids": reference_ids},
            },
            sort_keys=False,
        )
    )
    return path


def _expected_baseline(values: list[float]) -> dict[str, Any]:
    mean = math.fsum(values) / len(values)
    moving_ranges = [
        abs(values[index] - values[index - 1]) for index in range(1, len(values))
    ]
    mrbar = math.fsum(moving_ranges) / len(moving_ranges)
    sigma = mrbar / D2
    return {
        "mean": mean,
        "moving_ranges": moving_ranges,
        "mean_moving_range": mrbar,
        "sigma": sigma,
        "lower": mean - 3.0 * sigma,
        "upper": mean + 3.0 * sigma,
    }


def _ols(points: list[tuple[int, float]]) -> tuple[float, float]:
    xs = [item[0] for item in points]
    ys = [item[1] for item in points]
    x_mean = math.fsum(xs) / len(xs)
    y_mean = math.fsum(ys) / len(ys)
    sxx = math.fsum((x - x_mean) ** 2 for x in xs)
    sxy = math.fsum((x - x_mean) * (y - y_mean) for x, y in zip(xs, ys, strict=True))
    slope = sxy / sxx
    return slope, y_mean - slope * x_mean


def _series(
    series_id: str,
    metric: str,
    **kwargs: object,
) -> dict[str, object]:
    return {"id": series_id, "metric": metric, **kwargs}


def _series_result(result: dict[str, Any], series_id: str) -> dict[str, Any]:
    return next(row for row in result["series"] if row["series_id"] == series_id)


def _obs_result(series: dict[str, Any], obs_id: str) -> dict[str, Any]:
    return next(
        row for row in series["observations"] if row["observation_id"] == obs_id
    )


# --- definition contract ----------------------------------------------------


def test_trend_parser_requires_explicit_baseline_and_series_selectors() -> None:
    base = {
        "trend": "T-1",
        "series": [{"id": "s1", "metric": "peak_area", "peak": "main"}],
        "observations": [
            _observation("o1", 1, "s1.yaml", "c.yaml"),
            _observation("o2", 2, "s2.yaml", "c.yaml"),
        ],
        "reference_period": {"observation_ids": ["o1"]},
    }
    parsed = parse_trend(yaml.safe_dump(base, sort_keys=False))
    assert [item.identifier for item in parsed.observations] == ["o1", "o2"]
    assert parsed.reference_observation_ids == ("o1",)
    with pytest.raises(TrendError, match="duplicate trend mapping key"):
        parse_trend("trend: A\ntrend: B\n")
    for mutation, match in [
        ({**base, "extra": 1}, "unknown key"),
        ({**base, "observations": []}, "non-empty list"),
        ({**base, "series": []}, "non-empty list"),
        (
            {**base, "series": [{"id": "s1", "metric": "bogus", "peak": "main"}]},
            "metric must be one of",
        ),
        (
            {**base, "series": [{"id": "s1", "metric": "resolution"}]},
            "needs 'between'",
        ),
        (
            {
                **base,
                "series": [{"id": "s1", "metric": "resolution", "between": ["a", "a"]}],
            },
            "distinct",
        ),
        (
            {**base, "series": [{"id": "s1", "metric": "peak_area"}]},
            "needs 'peak'",
        ),
        (
            {
                **base,
                "series": [
                    {
                        "id": "s1",
                        "metric": "rsd_replicates",
                        "peak": "main",
                        "replicate_group": "G1",
                        "measurement": "width",
                    }
                ],
            },
            "measurement must be one of",
        ),
        (
            {
                **base,
                "series": [
                    {
                        "id": "s1",
                        "metric": "peak_area",
                        "peak": "main",
                        "limits": {"lower": 2.0, "upper": 1.0},
                    }
                ],
            },
            "cannot exceed",
        ),
        (
            {
                **base,
                "series": [
                    {
                        "id": "s1",
                        "metric": "peak_area",
                        "peak": "main",
                        "drift_limit": -1.0,
                    }
                ],
            },
            "non-negative",
        ),
        (
            {
                **base,
                "observations": [
                    _observation("o1", 1, "s1.yaml", "c.yaml"),
                    _observation("o1", 2, "s2.yaml", "c.yaml"),
                ],
            },
            "duplicate observation id",
        ),
        (
            {
                **base,
                "observations": [
                    _observation("o1", 1, "s1.yaml", "c.yaml"),
                    _observation("o2", 1, "s2.yaml", "c.yaml"),
                ],
            },
            "duplicate observation order",
        ),
        (
            {
                **base,
                "observations": [
                    {
                        "id": "o1",
                        "order": 1,
                        "sequence": "s.yaml",
                        "criteria": "c.yaml",
                        "conditions": {"instrument": "A", "column": "B"},
                    },
                    _observation("o2", 2, "s2.yaml", "c.yaml"),
                ],
            },
            "method",
        ),
        (
            {**base, "reference_period": {"observation_ids": ["o1", "o1"]}},
            "must not repeat",
        ),
        (
            {**base, "reference_period": {"observation_ids": ["missing"]}},
            "unknown observation",
        ),
        (
            {**base, "reference_period": {"observation_ids": ["o2"]}},
            "must precede monitored observations",
        ),
    ]:
        with pytest.raises(TrendError, match=match):
            parse_trend(yaml.safe_dump(mutation, sort_keys=False))


# --- stable behaviour and metric selectors ---------------------------------


def test_stable_series_control_limits_all_metrics_and_provenance(
    tmp_path: Path,
) -> None:
    baseline_heights = [10.0, 10.2, 9.8, 10.1, 9.9]
    monitored_heights = [10.05, 9.95, 10.0]
    observations: list[dict[str, object]] = []
    for index, height in enumerate(baseline_heights + monitored_heights, start=1):
        obs_id = f"obs{index}"
        seq_name, criteria_file = _simple_observation(
            tmp_path, obs_id, main_height=height, impurity_height=20.0
        )
        observations.append(_observation(obs_id, index, seq_name, criteria_file))
    series = [
        _series("rt", "retention_time", peak="main"),
        _series("area", "peak_area", peak="main"),
        _series("height", "peak_height", peak="main"),
        _series("plate", "plate_number", peak="main"),
        _series("resolution", "resolution", between=["main", "impurity"]),
        _series("symmetry", "symmetry_factor", peak="main"),
        _series("sn", "signal_to_noise", peak="main"),
    ]
    trend_path = _write_trend(
        tmp_path,
        series=series,
        observations=observations,
        reference_ids=["obs1", "obs2", "obs3", "obs4", "obs5"],
    )
    result = evaluate_trend(trend_path, policy=FilesystemPolicy(tmp_path))
    baseline_values = baseline_heights
    expected = _expected_baseline(baseline_values)
    area_series = _series_result(result, "area")
    baseline = area_series["baseline"]
    assert baseline["status"] == "estimated"
    assert baseline["observation_ids"] == [f"obs{i}" for i in range(1, 6)]
    assert baseline["orders"] == [1, 2, 3, 4, 5]
    assert baseline["values"] == baseline_values
    assert baseline["mean"] == pytest.approx(expected["mean"], rel=1e-12)
    assert baseline["moving_ranges"] == pytest.approx(
        expected["moving_ranges"], rel=1e-12
    )
    assert baseline["mean_moving_range"] == pytest.approx(
        expected["mean_moving_range"], rel=1e-12
    )
    assert baseline["sigma"] == pytest.approx(expected["sigma"], rel=1e-12)
    assert baseline["d2"] == D2
    assert baseline["lower_control_limit"] == pytest.approx(
        expected["lower"], rel=1e-12
    )
    assert baseline["upper_control_limit"] == pytest.approx(
        expected["upper"], rel=1e-12
    )
    assert baseline["method"]["rule_id"] == "individuals_moving_range_3sigma"
    for series_id in ("rt", "area", "height", "plate", "resolution", "symmetry", "sn"):
        row = _series_result(result, series_id)
        assert row["baseline"]["status"] == "estimated"
        assert row["summary"]["observations_with_flags"] == 0
        assert all(obs["control_status"] == "in-control" for obs in row["observations"])
    # Exact synthetic values for every selector.
    rt_obs = _obs_result(_series_result(result, "rt"), "obs3")
    assert rt_obs["value"] == 2.0
    assert rt_obs["unit"] == "min"
    area_obs = _obs_result(area_series, "obs4")
    assert area_obs["value"] == 10.1
    assert area_obs["unit"] == "unknown·min"
    height_obs = _obs_result(_series_result(result, "height"), "obs4")
    assert height_obs["value"] == 10.1
    plate_obs = _obs_result(_series_result(result, "plate"), "obs4")
    assert plate_obs["value"] == pytest.approx(22.16, rel=1e-12)
    resolution_obs = _obs_result(_series_result(result, "resolution"), "obs4")
    assert resolution_obs["value"] == pytest.approx(3.54, rel=1e-12)
    symmetry_obs = _obs_result(_series_result(result, "symmetry"), "obs4")
    assert symmetry_obs["value"] == pytest.approx(1.0, rel=1e-12)
    sn_obs = _obs_result(_series_result(result, "sn"), "obs4")
    assert sn_obs["value"] == pytest.approx(4.0 * 10.1, rel=1e-12)
    # Sequence-level provenance and statistical method register.
    assert (
        result["provenance"]["trend"]["sha256"]
        == hashlib.sha256(trend_path.read_bytes()).hexdigest()
    )
    assert result["provenance"]["reference_period"]["observation_ids"] == [
        "obs1",
        "obs2",
        "obs3",
        "obs4",
        "obs5",
    ]
    assert (
        "individuals_moving_range_3sigma" in result["provenance"]["statistical_methods"]
    )
    assert result["summary"]["flagged_observations"] == 0


# --- abrupt shift and run rule ---------------------------------------------


def test_abrupt_shift_and_run_rule_preserve_every_flagged_observation(
    tmp_path: Path,
) -> None:
    baseline_heights = [10.0, 10.1, 9.9, 10.0, 10.05, 9.95]
    shifted_heights = [12.0] * 8
    observations: list[dict[str, object]] = []
    for index, height in enumerate(baseline_heights + shifted_heights, start=1):
        obs_id = f"obs{index:02d}"
        seq_name, criteria_file = _simple_observation(
            tmp_path, obs_id, main_height=height
        )
        observations.append(_observation(obs_id, index, seq_name, criteria_file))
    trend_path = _write_trend(
        tmp_path,
        series=[
            _series(
                "height",
                "peak_height",
                peak="main",
                limits={"lower": 8.0, "upper": 11.0},
            )
        ],
        observations=observations,
        reference_ids=[f"obs{i:02d}" for i in range(1, 7)],
    )
    result = evaluate_trend(trend_path, policy=FilesystemPolicy(tmp_path))
    series = _series_result(result, "height")
    expected = _expected_baseline(baseline_heights)
    baseline = series["baseline"]
    assert baseline["upper_control_limit"] == pytest.approx(
        expected["upper"], rel=1e-12
    )
    first_shift = _obs_result(series, "obs07")
    assert first_shift["control_status"] == "outside-control"
    i_rule = next(
        rule
        for rule in first_shift["rules"]
        if rule["rule_id"] == "individuals_moving_range_3sigma"
    )
    assert i_rule["status"] == "flag"
    assert i_rule["side"] == "above_upper_control_limit"
    assert i_rule["inputs"]["observed_value"] == 12.0
    assert i_rule["inputs"]["upper_control_limit"] == pytest.approx(
        expected["upper"], rel=1e-12
    )
    assert i_rule["inputs"]["baseline_observation_ids"] == [
        f"obs{i:02d}" for i in range(1, 7)
    ]
    assert i_rule["parameters"]["d2"] == D2
    assert i_rule["parameters"]["sigma_multiplier"] == 3.0
    run_first = next(
        rule for rule in first_shift["rules"] if rule["rule_id"] == "run_8_same_side"
    )
    assert run_first["status"] == "no-flag"
    assert run_first["inputs"]["run_observation_ids"] == ["obs07"]

    shift_rows = [_obs_result(series, f"obs{i:02d}") for i in range(7, 15)]
    # Earlier shifted points are not retroactively flagged by the run rule.
    for index, row in enumerate(shift_rows[:-1], start=1):
        run_rule = next(
            rule for rule in row["rules"] if rule["rule_id"] == "run_8_same_side"
        )
        assert run_rule["status"] == "no-flag"
        assert len(run_rule["inputs"]["run_observation_ids"]) == index
        assert row["control_status"] == "outside-control"
        assert row["acceptance"]["verdict"] == "flag"
        assert row["flags"]
    final = shift_rows[-1]
    run_final = next(
        rule for rule in final["rules"] if rule["rule_id"] == "run_8_same_side"
    )
    assert run_final["status"] == "flag"
    assert run_final["inputs"]["run_observation_ids"] == [
        f"obs{i:02d}" for i in range(7, 15)
    ]
    assert run_final["inputs"]["run_orders"] == list(range(7, 15))
    assert run_final["inputs"]["run_values"] == shifted_heights
    assert run_final["inputs"]["side"] == "above"
    assert run_final["parameters"]["run_length"] == 8
    domains = {flag["domain"] for flag in final["flags"]}
    assert domains == {"historical_statistical_control", "method_acceptance"}
    for flag in final["flags"]:
        assert flag["provenance"]["observation_id"] == final["observation_id"]
        assert flag["provenance"]["sequence_sha256"] is not None
        assert flag["provenance"]["criteria_sha256"] is not None
        assert "inputs" in flag
        assert "parameters" in flag
        assert flag["source"]
    acceptance_flags = [
        flag for flag in final["flags"] if flag["domain"] == "method_acceptance"
    ]
    assert acceptance_flags[0]["rule_id"] == "user_defined_limits"
    assert acceptance_flags[0]["inputs"]["observed_value"] == 12.0
    assert acceptance_flags[0]["inputs"]["upper_limit"] == 11.0


# --- gradual drift ----------------------------------------------------------


def test_drift_slope_flags_use_only_observations_seen_up_to_each_point(
    tmp_path: Path,
) -> None:
    baseline_heights = [9.9, 10.0, 10.1, 10.0]
    drift_heights = [10.2, 10.4, 10.6, 10.8, 11.0]
    all_heights = baseline_heights + drift_heights
    observations: list[dict[str, object]] = []
    for index, height in enumerate(all_heights, start=1):
        obs_id = f"obs{index}"
        seq_name, criteria_file = _simple_observation(
            tmp_path, obs_id, main_height=height
        )
        observations.append(_observation(obs_id, index, seq_name, criteria_file))
    trend_path = _write_trend(
        tmp_path,
        series=[_series("height", "peak_height", peak="main", drift_limit=0.05)],
        observations=observations,
        reference_ids=["obs1", "obs2", "obs3", "obs4"],
    )
    result = evaluate_trend(trend_path, policy=FilesystemPolicy(tmp_path))
    series = _series_result(result, "height")
    # First drift point has only 5 observations total (>= 3), slope is computed.
    for row_index in range(1, len(all_heights) + 1):
        obs_id = f"obs{row_index}"
        row = _obs_result(series, obs_id)
        drift_rule = next(
            rule
            for rule in row["rules"]
            if rule["rule_id"] == "least_squares_drift_slope"
        )
        if row_index < 3:
            assert drift_rule["status"] == "not-evaluated"
            assert "insufficient observations" in str(drift_rule["reason"])
            continue
        used_points = [
            (order, all_heights[order - 1]) for order in range(1, row_index + 1)
        ]
        expected_slope, expected_intercept = _ols(used_points)
        assert drift_rule["inputs"]["observation_ids_used"] == [
            f"obs{order}" for order in range(1, row_index + 1)
        ]
        assert drift_rule["inputs"]["orders"] == list(range(1, row_index + 1))
        assert drift_rule["result"]["slope_per_order"] == pytest.approx(
            expected_slope, rel=1e-12
        )
        assert drift_rule["result"]["intercept"] == pytest.approx(
            expected_intercept, rel=1e-12
        )
        if abs(expected_slope) > 0.05:
            assert drift_rule["status"] == "flag"
            assert drift_rule["parameters"]["drift_limit"] == 0.05
            assert any(
                flag["rule_id"] == "least_squares_drift_slope" for flag in row["flags"]
            )
        else:
            assert drift_rule["status"] == "no-flag"
    # The last observation's rule inputs never mention a future observation.
    last = _obs_result(series, "obs9")
    last_drift = next(
        rule for rule in last["rules"] if rule["rule_id"] == "least_squares_drift_slope"
    )
    assert last_drift["inputs"]["observation_ids_used"] == [
        f"obs{i}" for i in range(1, 10)
    ]
    assert result["summary"]["flagged_observations"] > 0


# --- replicate precision, missing observations, conditions, units ----------


def test_replicate_precision_series_and_missing_observations(tmp_path: Path) -> None:
    replicate_values = [
        [10.0, 10.0, 10.0],
        [10.0, 10.2, 9.8],
        [10.0, 10.1, 9.9],
        [10.0, 10.0, 10.0],
        [10.0, 10.0, 10.0],
    ]
    expected_rsd = []
    for values in replicate_values:
        mean = math.fsum(values) / len(values)
        sd = math.sqrt(
            math.fsum((value - mean) ** 2 for value in values) / (len(values) - 1)
        )
        expected_rsd.append(100.0 * sd / mean)
    baseline_rsd = expected_rsd[:3]
    observations: list[dict[str, object]] = []
    for index, heights in enumerate(replicate_values, start=1):
        obs_id = f"obs{index}"
        seq_name, criteria_file = _simple_observation(
            tmp_path,
            obs_id,
            replicate_heights=heights,
            replicate_measurements=["peak_area", "peak_height", "retention_time"],
        )
        observations.append(_observation(obs_id, index, seq_name, criteria_file))
    # Add a missing observation by pointing at a missing source file inside a
    # still-valid sequence definition.
    missing_source_seq = _write_sequence(
        tmp_path,
        "missing.yaml",
        injections=[
            _injection(
                "inj1",
                1,
                "absent-source.mzML",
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
    observations.insert(
        4,
        _observation("missing", 5, missing_source_seq, "criteria.yaml"),
    )
    for obs in observations:
        if obs["id"] == "missing":
            continue
        current_order = obs["order"]
        assert isinstance(current_order, int)
        if current_order >= 5:
            obs["order"] = current_order + 1
    _write_criteria = _ensure_criteria(tmp_path)
    trend_path = _write_trend(
        tmp_path,
        series=[
            _series(
                "rsd",
                "rsd_replicates",
                replicate_group="G1",
                peak="main",
                measurement="peak_area",
                limits={"lower": 0.0, "upper": 5.0},
            )
        ],
        observations=observations,
        reference_ids=["obs1", "obs2", "obs3"],
    )
    result = evaluate_trend(trend_path, policy=FilesystemPolicy(tmp_path))
    series = _series_result(result, "rsd")
    assert _write_criteria == "criteria.yaml"
    assert series["baseline"]["status"] == "estimated"
    assert series["baseline"]["values"] == pytest.approx(baseline_rsd, rel=1e-12)
    for index, expected in enumerate(expected_rsd, start=1):
        row = _obs_result(series, f"obs{index}")
        assert row["status"] == "measured"
        assert row["value"] == pytest.approx(expected, rel=1e-12)
        assert row["unit"] == "%"
        assert row["formula_id"] == "rsd_replicates"
    missing = _obs_result(series, "missing")
    assert missing["status"] == "not-evaluated"
    assert "not present in the sequence assessment" in str(missing["reason"])
    assert missing["value"] is None
    assert missing["control_status"] in {"not-evaluated", "outside-control"}
    assert missing["acceptance"]["verdict"] == "not-evaluated"
    assert missing["provenance"]["sequence_sha256"] is not None


def test_missing_baseline_observation_prevents_baseline_and_control(
    tmp_path: Path,
) -> None:
    _ensure_criteria(tmp_path)
    seq_good, criteria_file = _simple_observation(tmp_path, "good", main_height=10.0)
    missing_seq = _write_sequence(
        tmp_path,
        "missing-base.yaml",
        injections=[
            _injection(
                "inj1",
                1,
                "absent.mzML",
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
        _observation("base1", 1, seq_good, criteria_file),
        _observation("base-missing", 2, missing_seq, criteria_file),
        _observation("monitor", 3, seq_good, criteria_file),
    ]
    trend_path = _write_trend(
        tmp_path,
        series=[_series("height", "peak_height", peak="main")],
        observations=observations,
        reference_ids=["base1", "base-missing"],
    )
    result = evaluate_trend(trend_path, policy=FilesystemPolicy(tmp_path))
    series = _series_result(result, "height")
    assert series["baseline"]["status"] == "not-evaluated"
    assert "reference period contains missing" in str(series["baseline"]["reason"])
    monitor = _obs_result(series, "monitor")
    assert monitor["status"] == "measured"
    assert monitor["control_status"] == "not-evaluated"
    i_rule = next(
        rule
        for rule in monitor["rules"]
        if rule["rule_id"] == "individuals_moving_range_3sigma"
    )
    assert i_rule["status"] == "not-evaluated"
    assert "baseline" in str(i_rule["reason"]).lower()


def test_ineligible_temperature_channel_leaves_trend_series_not_evaluated(
    tmp_path: Path,
) -> None:
    _ensure_criteria(tmp_path)
    seq_a, criteria_file = _simple_observation(
        tmp_path,
        "temp-a",
        main_height=10.0,
        kind_accession=_ACC_TEMPERATURE,
        kind_name="temperature chromatogram",
    )
    seq_b, _ = _simple_observation(
        tmp_path,
        "temp-b",
        main_height=10.0,
        kind_accession=_ACC_TEMPERATURE,
        kind_name="temperature chromatogram",
    )
    seq_c, _ = _simple_observation(
        tmp_path,
        "temp-c",
        main_height=10.0,
        kind_accession=_ACC_TEMPERATURE,
        kind_name="temperature chromatogram",
    )
    observations = [
        _observation("base-a", 1, seq_a, criteria_file),
        _observation("base-b", 2, seq_b, criteria_file),
        _observation("monitor", 3, seq_c, criteria_file),
    ]
    trend_path = _write_trend(
        tmp_path,
        series=[_series("height", "peak_height", peak="main")],
        observations=observations,
        reference_ids=["base-a", "base-b"],
    )
    result = evaluate_trend(trend_path, policy=FilesystemPolicy(tmp_path))
    series = _series_result(result, "height")

    assert series["baseline"]["status"] == "not-evaluated"
    assert "reference period contains missing/not-evaluated" in str(
        series["baseline"]["reason"]
    )
    assert "not-applicable" in str(series["baseline"]["reason"])
    monitor = _obs_result(series, "monitor")
    assert monitor["status"] == "not-evaluated"
    assert monitor["value"] is None
    assert "not-applicable" in str(monitor["reason"])
    assert monitor["provenance"]["measurement"]["chromatogram"]["kind"] == (
        "temperature"
    )
    assert monitor["acceptance"]["verdict"] == "not-evaluated"
    assert all(
        rule["status"] in {"not-evaluated", "not-requested"}
        for rule in monitor["rules"]
    )


def test_failed_sequence_in_reference_period_is_reported_as_missing(
    tmp_path: Path,
) -> None:
    _ensure_criteria(tmp_path)
    seq_good, criteria_file = _simple_observation(tmp_path, "good", main_height=10.0)
    observations = [
        _observation("base1", 1, seq_good, criteria_file),
        _observation("base-failed", 2, "missing-sequence.yaml", criteria_file),
        _observation("monitor", 3, seq_good, criteria_file),
    ]
    trend_path = _write_trend(
        tmp_path,
        series=[_series("height", "peak_height", peak="main")],
        observations=observations,
        reference_ids=["base1", "base-failed"],
    )
    result = evaluate_trend(trend_path, policy=FilesystemPolicy(tmp_path))
    series = _series_result(result, "height")
    baseline = series["baseline"]
    assert baseline["status"] == "not-evaluated"
    assert "reference period contains missing/not-evaluated" in str(baseline["reason"])
    assert "mixes sequence method" not in str(baseline["reason"])
    monitor = _obs_result(series, "monitor")
    assert monitor["condition_change"] is None
    i_rule = next(
        rule
        for rule in monitor["rules"]
        if rule["rule_id"] == "individuals_moving_range_3sigma"
    )
    assert "baseline not estimated" in str(i_rule["reason"])


def test_failed_monitored_sequence_does_not_claim_a_sequence_method_change(
    tmp_path: Path,
) -> None:
    _ensure_criteria(tmp_path)
    seq_good, criteria_file = _simple_observation(tmp_path, "good", main_height=10.0)
    observations = [
        _observation("base1", 1, seq_good, criteria_file),
        _observation("base2", 2, seq_good, criteria_file),
        _observation("monitor-failed", 3, "missing-sequence.yaml", criteria_file),
    ]
    trend_path = _write_trend(
        tmp_path,
        series=[_series("height", "peak_height", peak="main")],
        observations=observations,
        reference_ids=["base1", "base2"],
    )
    result = evaluate_trend(trend_path, policy=FilesystemPolicy(tmp_path))
    series = _series_result(result, "height")
    row = _obs_result(series, "monitor-failed")
    assert row["status"] == "not-evaluated"
    assert row["condition_change"] is None
    i_rule = next(
        rule
        for rule in row["rules"]
        if rule["rule_id"] == "individuals_moving_range_3sigma"
    )
    assert "observed value unavailable" in str(i_rule["reason"])


def test_condition_and_unit_changes_are_explicit_not_silently_rebaselined(
    tmp_path: Path,
) -> None:
    observations = []
    seq_names = {}
    for index, (instrument, column, method) in enumerate(
        [
            ("HPLC-1", "C18-A", "method-A"),
            ("HPLC-1", "C18-A", "method-A"),
            ("HPLC-1", "C18-A", "method-A"),
            ("HPLC-1", "C18-A", "method-A"),
            ("HPLC-1", "C18-A", "method-A"),
            ("HPLC-2", "C18-B", "method-B"),
        ],
        start=1,
    ):
        obs_id = f"obs{index}"
        seq_name, criteria_file = _simple_observation(
            tmp_path, obs_id, main_height=10.0, method=method
        )
        seq_names[obs_id] = seq_name
        observations.append(
            _observation(
                obs_id,
                index,
                seq_name,
                criteria_file,
                instrument=instrument,
                column=column,
                method=method,
            )
        )
    # An observation with a different intensity unit for peak_area comparison.
    unit_seq, criteria_file = _simple_observation(
        tmp_path,
        "obs-unit",
        main_height=10.0,
        intensity_unit=("UO:0000269", "absorbance unit"),
    )
    observations.append(_observation("obs-unit", 7, unit_seq, criteria_file))
    # Change observation 7 to original condition metadata (unit mismatch only).
    observations[-1]["conditions"] = {
        "instrument": "HPLC-1",
        "column": "C18-A",
        "method": "method-A",
    }
    trend_path = _write_trend(
        tmp_path,
        series=[
            _series(
                "area",
                "peak_area",
                peak="main",
                limits={"lower": 0.0, "upper": 100.0},
            )
        ],
        observations=observations,
        reference_ids=["obs1", "obs2", "obs3"],
    )
    result = evaluate_trend(trend_path, policy=FilesystemPolicy(tmp_path))
    series = _series_result(result, "area")
    baseline = series["baseline"]
    baseline_ids_before = list(baseline["observation_ids"])
    assert baseline["observation_ids"] == ["obs1", "obs2", "obs3"]
    changed = _obs_result(series, "obs6")
    assert changed["status"] == "measured"
    assert changed["condition_change"] is not None
    assert set(changed["condition_change"]["changed_fields"]) == {
        "instrument",
        "column",
        "method",
        "sequence_method",
    }
    assert changed["control_status"] == "not-evaluated"
    for rule in changed["rules"]:
        if rule["status"] != "not-requested":
            assert rule["status"] == "not-evaluated"
            assert "condition changed" in str(rule["reason"])
    # The baseline is not re-estimated after the condition change.
    assert series["baseline"]["observation_ids"] == baseline_ids_before
    unit_changed = _obs_result(series, "obs-unit")
    assert unit_changed["status"] == "measured"
    assert unit_changed["value"] == 10.0
    assert unit_changed["unit"] == "absorbance unit·min"
    assert unit_changed["control_status"] == "not-evaluated"
    assert "incompatible measurement units" in str(
        next(
            rule["reason"]
            for rule in unit_changed["rules"]
            if rule["rule_id"] == "individuals_moving_range_3sigma"
        )
    )
    assert unit_changed["acceptance"]["verdict"] == "not-evaluated"
    assert "incompatible measurement units" in str(unit_changed["acceptance"]["reason"])


# --- acceptance limits and sequence-criteria fallback ----------------------


def test_acceptance_limits_are_separate_and_sequence_criteria_fallback(
    tmp_path: Path,
) -> None:
    observations = []
    for index, (height, tr) in enumerate(
        [(10.0, 2.0), (10.1, 2.0), (9.9, 2.0), (10.2, 2.05), (9.8, 1.95)],
        start=1,
    ):
        obs_id = f"obs{index}"
        seq_name, criteria_file = _simple_observation(
            tmp_path, obs_id, main_height=height, main_tr=tr
        )
        observations.append(_observation(obs_id, index, seq_name, criteria_file))
    _ensure_criteria(tmp_path)
    # Series 1: user-defined inclusive bounds and unrounded boundary.
    trend_path = _write_trend(
        tmp_path,
        series=[
            _series(
                "rt",
                "retention_time",
                peak="main",
                limits={"lower": 2.0, "upper": 2.0},
            ),
            _series(
                "height",
                "peak_height",
                peak="main",
                limits={"lower": 10.0, "upper": 10.0},
            ),
        ],
        observations=observations,
        reference_ids=["obs1", "obs2", "obs3"],
    )
    result = evaluate_trend(trend_path, policy=FilesystemPolicy(tmp_path))
    rt_series = _series_result(result, "rt")
    assert _obs_result(rt_series, "obs1")["acceptance"]["verdict"] == "pass"
    assert _obs_result(rt_series, "obs4")["acceptance"]["verdict"] == "flag"
    flag = _obs_result(rt_series, "obs4")["acceptance"]
    assert flag["rule_id"] == "user_defined_limits"
    assert flag["inputs"]["observed_value"] == pytest.approx(2.02734375, rel=1e-12)
    assert flag["reason"] == "above upper limit"
    height_series = _series_result(result, "height")
    # obs1 exactly 10.0 passes both inclusive bounds; obs2 10.1 flags.
    assert _obs_result(height_series, "obs1")["acceptance"]["verdict"] == "pass"
    assert _obs_result(height_series, "obs2")["acceptance"]["verdict"] == "flag"

    # Sequence-criteria fallback for a series without explicit limits.
    fallback_observations = []
    fallback_dir = tmp_path / "fallback"
    fallback_dir.mkdir()
    _ensure_criteria(
        fallback_dir,
        identifier="SYM-CRIT",
        limits=[{"metric": "symmetry_factor", "operator": "<=", "value": 1.0}],
    )
    for index, height in enumerate([10.0, 10.1, 9.9], start=1):
        obs_id = f"f{index}"
        seq_name, criteria_file = _simple_observation(
            fallback_dir,
            obs_id,
            main_height=height,
            criteria_identifier="SYM-CRIT",
        )
        fallback_observations.append(
            _observation(obs_id, index, seq_name, criteria_file)
        )
    fallback_trend = _write_trend(
        fallback_dir,
        series=[_series("symmetry", "symmetry_factor", peak="main")],
        observations=fallback_observations,
        reference_ids=["f1", "f2"],
    )
    fallback_result = evaluate_trend(
        fallback_trend, policy=FilesystemPolicy(fallback_dir)
    )
    fallback_series = _series_result(fallback_result, "symmetry")
    for obs_id in ("f1", "f2", "f3"):
        row = _obs_result(fallback_series, obs_id)
        assert row["acceptance"]["rule_id"] == "sequence_criteria"
        assert row["acceptance"]["verdict"] == "flag"  # unrounded > 1.0
        assert row["acceptance"]["sequence_criteria"]


# --- chronology, reference selection, security, installed MCP workflow -----


def test_out_of_order_input_is_evaluated_by_explicit_order_and_root_is_checked(
    tmp_path: Path,
) -> None:
    observations = []
    for index in (3, 1, 2, 4):
        obs_id = f"o{index}"
        seq_name, criteria_file = _simple_observation(
            tmp_path, obs_id, main_height=10.0 + index
        )
        observations.append(_observation(obs_id, index, seq_name, criteria_file))
    trend_path = _write_trend(
        tmp_path,
        series=[_series("height", "peak_height", peak="main")],
        observations=observations,
        reference_ids=["o1", "o2"],
    )
    result = evaluate_trend(trend_path, policy=FilesystemPolicy(tmp_path))
    assert [row["id"] for row in result["observations"]] == ["o1", "o2", "o3", "o4"]
    series = _series_result(result, "height")
    assert [row["observation_id"] for row in series["observations"]] == [
        "o1",
        "o2",
        "o3",
        "o4",
    ]
    assert series["baseline"]["observation_ids"] == ["o1", "o2"]
    assert [row["value"] for row in series["observations"]] == [11.0, 12.0, 13.0, 14.0]
    outside = tmp_path.parent / "outside-trend.yaml"
    outside.write_text(trend_path.read_text())
    with pytest.raises(PathEscapeError):
        evaluate_trend(outside, policy=FilesystemPolicy(tmp_path))


def test_reference_period_ids_and_orders_are_chronological_and_parallel(
    tmp_path: Path,
) -> None:
    observations = []
    for index in (1, 2, 3):
        obs_id = f"o{index}"
        seq_name, criteria_file = _simple_observation(
            tmp_path, obs_id, main_height=10.0 + index
        )
        observations.append(_observation(obs_id, index, seq_name, criteria_file))
    trend_path = _write_trend(
        tmp_path,
        series=[_series("height", "peak_height", peak="main")],
        observations=observations,
        reference_ids=["o2", "o1"],
    )
    result = evaluate_trend(trend_path, policy=FilesystemPolicy(tmp_path))
    expected = {"observation_ids": ["o1", "o2"], "orders": [1, 2]}
    assert result["reference_period"] == expected
    assert result["provenance"]["reference_period"] == expected
    baseline = _series_result(result, "height")["baseline"]
    assert baseline["observation_ids"] == ["o1", "o2"]
    assert baseline["orders"] == [1, 2]
    assert baseline["values"] == [11.0, 12.0]


def test_trend_qc_installed_mcp_workflow(tmp_path: Path) -> None:
    observations = []
    for index, height in enumerate([10.0, 10.1, 9.9, 10.0, 12.0], start=1):
        obs_id = f"obs{index}"
        seq_name, criteria_file = _simple_observation(
            tmp_path, obs_id, main_height=height
        )
        observations.append(_observation(obs_id, index, seq_name, criteria_file))
    trend_path = _write_trend(
        tmp_path,
        series=[
            _series(
                "height",
                "peak_height",
                peak="main",
                limits={"lower": 8.0, "upper": 11.0},
            )
        ],
        observations=observations,
        reference_ids=["obs1", "obs2", "obs3", "obs4"],
    )
    client = _Wire(allowed_root=tmp_path)
    try:
        first = _payload(client.call("trend_qc", {"reference": str(trend_path)}))
        second = _payload(client.call("trend_qc", {"reference": str(trend_path)}))
    finally:
        client.close()
    assert first["trend"]["identifier"] == "TREND-01"
    assert first["reference_period"]["observation_ids"] == [
        "obs1",
        "obs2",
        "obs3",
        "obs4",
    ]
    series = first["series"][0]
    assert series["baseline"]["status"] == "estimated"
    assert series["summary"]["observations_with_flags"] >= 1
    flagged = series["observations"][-1]
    assert flagged["observation_id"] == "obs5"
    assert flagged["control_status"] == "outside-control"
    assert flagged["acceptance"]["verdict"] == "flag"
    assert {flag["domain"] for flag in flagged["flags"]} == {
        "historical_statistical_control",
        "method_acceptance",
    }
    assert first["provenance"]["operation"]["tool"] == "trend_qc"
    assert first["event"]["timestamp_note"] == "run time, not acquisition time"
    assert first["provenance"] == second["provenance"]
    assert first["series"] == second["series"]
