"""Deterministic longitudinal QC evaluation over sequence assessments.

Historical statistical control limits are estimated only from the explicitly
selected reference period.  Observations are processed in explicit acquisition
order; rules at each point use only observations seen up to that point.  Method
acceptance limits are reported separately from historical statistical control
status, and missing values, condition changes and incompatible units are
reported explicitly without silent re-baselining.
"""

from __future__ import annotations

import hashlib
import math
from dataclasses import asdict
from pathlib import Path
from typing import Any

from chromamcp import EVIDENCE_SCHEMA_VERSION
from chromamcp.errors import (
    ChromamcpError,
    InaccessiblePathError,
    PathEscapeError,
    TrendError,
)
from chromamcp.metrics import resolution
from chromamcp.provenance import library_versions
from chromamcp.security import FilesystemPolicy, policy_from_env, resolve_path
from chromamcp.sequence import evaluate_sequence
from chromamcp.trend.file import (
    ObservationDefinition,
    SeriesDefinition,
    TrendDefinition,
    parse_trend,
)

__all__ = ["evaluate_trend"]

_D2 = 1.128
_SIGMA_MULTIPLIER = 3.0
_RUN_LENGTH = 8
_DRIFT_MIN_OBSERVATIONS = 3

_METHODS: dict[str, dict[str, Any]] = {
    "individuals_moving_range_3sigma": {
        "rule_id": "individuals_moving_range_3sigma",
        "method": "Individuals control chart with moving-range sigma estimate",
        "source": (
            "NIST/SEMATECH e-Handbook of Statistical Methods, 6.3.2.2 "
            "Individuals Control Charts, "
            "https://www.itl.nist.gov/div898/handbook/pmc/section3/pmc322.htm"
        ),
        "formula": (
            "MR_i = |x_i - x_{i-1}|; center = mean(baseline); "
            "sigma = mean(MR)/1.128; limits = center +/- 3*sigma"
        ),
        "parameters": {
            "d2": _D2,
            "sigma_multiplier": _SIGMA_MULTIPLIER,
            "baseline_source": "explicit reference_period only",
        },
    },
    "run_8_same_side": {
        "rule_id": "run_8_same_side",
        "method": (
            "Western Electric (WECO) run rule: 8 consecutive points on one side "
            "of the center line"
        ),
        "source": (
            "NIST/SEMATECH e-Handbook of Statistical Methods, 6.3.2 What are the "
            "WECO rules for signaling 'Out of Control'?, "
            "https://www.itl.nist.gov/div898/handbook/pmc/section3/pmc32.htm"
        ),
        "formula": (
            "flag when the run length ending at the current observation reaches 8 "
            "strictly above or strictly below the reference-period center line"
        ),
        "parameters": {
            "run_length": _RUN_LENGTH,
            "side_comparison": "strict; equality resets the run",
        },
    },
    "least_squares_drift_slope": {
        "rule_id": "least_squares_drift_slope",
        "method": "Ordinary least-squares linear slope per acquisition order",
        "source": (
            "NIST/SEMATECH e-Handbook of Statistical Methods, 4.1.4.1 Linear "
            "Least Squares Regression, "
            "https://www.itl.nist.gov/div898/handbook/pmd/section1/pmd141.htm"
        ),
        "formula": (
            "slope = sum((order - mean_order)*(value - mean_value)) / "
            "sum((order - mean_order)^2) over valid observations up to the "
            "current order; flag when |slope| > drift_limit"
        ),
        "parameters": {
            "drift_limit": "series-supplied explicit value",
            "minimum_observations": _DRIFT_MIN_OBSERVATIONS,
            "evaluation_mode": (
                "sequential_retrospective_expanding_window_through_current_order"
            ),
            "uses_future_observations": False,
            "order_semantics": (
                "x is the explicit integer acquisition order; nonconsecutive "
                "order gaps are preserved, not compressed to observation indices"
            ),
        },
    },
}


_STATISTICAL_LIMITATIONS: dict[str, str] = {
    "process_stability": (
        "Reference-period observations are treated as one stable condition set "
        "because the caller explicitly selected them; stability is not inferred "
        "or tested by this layer."
    ),
    "serial_correlation": (
        "not-evaluated: the individuals/moving-range and OLS formulas assume "
        "uncorrelated observations; no autocorrelation estimate or adjustment "
        "is applied."
    ),
    "baseline_size": (
        "At least two measured reference observations and at least one "
        "consecutive-order moving range are required. Single-moving-range and "
        "zero-sigma baselines are reported in baseline.diagnostics; no universal "
        "minimum reference-period length is asserted."
    ),
    "false_alarm_accumulation": (
        "Each 3-sigma limit, 8-point WECO rule and drift-slope comparison is "
        "reported without multiple-comparison or false-alarm correction across "
        "rules and monitored series."
    ),
    "drift_evaluation_mode": (
        "Sequential/retrospective expanding-window OLS slope from valid "
        "observations seen up to and including the current acquisition order; "
        "it is not a prospective forecast and future observations are excluded."
    ),
    "acquisition_order": (
        "Moving ranges use only reference observations with consecutive integer "
        "acquisition orders; missing/unlisted orders are never treated as "
        "adjacent. WECO runs reset across order gaps, missing outcomes, "
        "condition changes and unit mismatches. OLS uses explicit order values "
        "so nonconsecutive gaps remain meaningful as value change per order."
    ),
    "causality": (
        "Flagged observations report statistical patterns only; no physical "
        "cause is inferred or claimed."
    ),
}


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _read_text_hashed(path: Path) -> tuple[str, str]:
    if not path.exists():
        raise InaccessiblePathError(f"No such trend file: '{path}'.")
    if not path.is_file():
        raise InaccessiblePathError(f"Not a regular file: '{path}'.")
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise InaccessiblePathError(
            f"Could not read trend file '{path}': {exc}"
        ) from exc
    try:
        return data.decode("utf-8"), _sha256_bytes(data)
    except UnicodeDecodeError as exc:
        raise TrendError(f"'{path}' is not valid UTF-8 YAML.") from exc


def _sha256_if_regular_file(path: Path) -> str | None:
    if not path.is_file():
        return None
    try:
        return _sha256_bytes(path.read_bytes())
    except OSError:
        return None


def _relative_path(base_file: Path, raw: str) -> Path:
    candidate = Path(raw)
    return candidate if candidate.is_absolute() else base_file.parent / candidate


def _criteria_matches(
    sequence_result: dict[str, Any] | None,
    *,
    metric_id: str,
    subject: str,
) -> list[dict[str, Any]]:
    if sequence_result is None:
        return []
    rows: list[dict[str, Any]] = []
    for row in sequence_result.get("criteria_evaluations", []):
        if row.get("metric_id") != metric_id:
            continue
        if row.get("subject") != subject:
            continue
        rows.append(
            {
                "criterion_index": row.get("criterion_index"),
                "operator": row.get("operator"),
                "limit_value": row.get("limit_value"),
                "criterion_n": row.get("criterion_n"),
                "verdict": row.get("verdict"),
                "reason": row.get("reason"),
                "observed_value": row.get("observed_value"),
                "observed_unit": row.get("observed_unit"),
                "formula_id": row.get("formula_id"),
                "criteria": row.get("criteria"),
            }
        )
    return rows


def _select_injection(
    series: SeriesDefinition, sequence_result: dict[str, Any]
) -> tuple[dict[str, Any] | None, str | None]:
    injections = sequence_result.get("injections", [])
    if series.injection is not None:
        matches = [row for row in injections if row.get("id") == series.injection]
        if not matches:
            return None, (
                f"injection {series.injection!r} is not present in the sequence "
                f"assessment; available ids are {[row.get('id') for row in injections]}."
            )
        return matches[0], None
    if len(injections) == 1:
        return injections[0], None
    if not injections:
        return None, "sequence assessment contains no injections."
    return None, (
        f"sequence assessment contains {len(injections)} injections; series "
        "'injection' must be specified explicitly to avoid inferring one."
    )


def _point_provenance(
    observation: ObservationDefinition,
    observation_record: dict[str, Any],
) -> dict[str, Any]:
    return {
        "observation_id": observation.identifier,
        "observation_order": observation.order,
        "conditions": observation.conditions.as_dict(),
        "sequence_path": observation_record.get("sequence_path"),
        "sequence_sha256": observation_record.get("sequence_sha256"),
        "sequence_method": observation_record.get("sequence_method"),
        "criteria_path": observation_record.get("criteria_path"),
        "criteria_sha256": observation_record.get("criteria_sha256"),
        "criteria_identifier": observation_record.get("criteria_identifier"),
    }


def _extract_point(
    series: SeriesDefinition,
    observation: ObservationDefinition,
    observation_record: dict[str, Any],
    sequence_result: dict[str, Any] | None,
) -> dict[str, Any]:
    provenance = _point_provenance(observation, observation_record)
    base: dict[str, Any] = {
        "observation_id": observation.identifier,
        "order": observation.order,
        "conditions": observation.conditions.as_dict(),
        "status": "not-evaluated",
        "value": None,
        "unit": None,
        "formula_id": None,
        "estimator_fixture_tolerance": None,
        "reason": None,
        "sequence_criteria": [],
        "provenance": provenance,
    }
    if sequence_result is None:
        base["reason"] = (
            f"sequence assessment was not evaluated: {observation_record.get('reason')}"
        )
        return base
    if series.metric == "rsd_replicates":
        assert series.replicate_group is not None
        assert series.peak is not None
        assert series.measurement is not None
        matches = [
            row
            for row in sequence_result.get("replicate_statistics", [])
            if row.get("replicate_group") == series.replicate_group
            and row.get("peak") == series.peak
            and row.get("measurement") == series.measurement
        ]
        if not matches:
            base["reason"] = (
                "requested replicate statistic "
                f"({series.replicate_group!r}, {series.peak!r}, "
                f"{series.measurement!r}) is not present in the sequence assessment."
            )
            return base
        stat = matches[0]
        subject = f"{series.replicate_group}:{series.peak}:{series.measurement}"
        base["sequence_criteria"] = _criteria_matches(
            sequence_result, metric_id="rsd_replicates", subject=subject
        )
        provenance["measurement"] = {
            "replicate_group": series.replicate_group,
            "peak": series.peak,
            "measurement": series.measurement,
            "statistic": stat.get("provenance"),
        }
        if stat.get("status") != "measured":
            base["reason"] = str(stat.get("reason"))
            return base
        rsd_value = float(stat["rsd_percent"])
        if not math.isfinite(rsd_value):
            base["reason"] = "rsd_replicates observed value is non-finite."
            return base
        base.update(
            {
                "status": "measured",
                "value": rsd_value,
                "unit": "%",
                "formula_id": stat.get("formula_id"),
                "estimator_fixture_tolerance": stat.get("estimator_fixture_tolerance"),
            }
        )
        return base
    if series.metric == "resolution":
        assert series.between is not None
        injection, reason = _select_injection(series, sequence_result)
        if injection is None:
            base["reason"] = reason
            return base
        first_name, second_name = series.between
        peaks = injection.get("peaks", {})
        first_row = peaks.get(first_name)
        second_row = peaks.get(second_name)
        subject = f"{injection['id']}:{first_name}|{second_name}"
        base["sequence_criteria"] = _criteria_matches(
            sequence_result, metric_id="resolution", subject=subject
        )
        if first_row is None or second_row is None:
            missing = [
                name
                for name, row in ((first_name, first_row), (second_name, second_row))
                if row is None
            ]
            base["reason"] = (
                "ambiguous/unresolved peak assignment: peak(s) "
                f"{missing} are not defined for injection {injection['id']!r}."
            )
            return base
        provenance["measurement"] = {
            "injection_id": injection["id"],
            "acquisition_order": injection["order"],
            "source": injection.get("source"),
            "chromatogram": injection.get("chromatogram"),
            "peaks": {
                first_name: {
                    "window": first_row.get("window"),
                    "status": first_row.get("status"),
                    "reason": first_row.get("reason"),
                },
                second_name: {
                    "window": second_row.get("window"),
                    "status": second_row.get("status"),
                    "reason": second_row.get("reason"),
                },
            },
        }
        if (
            first_row.get("status") != "measured"
            or second_row.get("status") != "measured"
        ):
            base["reason"] = (
                f"peak measurement unavailable for resolution pair: "
                f"{first_name}={first_row.get('reason')}; "
                f"{second_name}={second_row.get('reason')}."
            )
            return base
        try:
            first_t = float(first_row["measurements"]["retention_time"]["value"])
            second_t = float(second_row["measurements"]["retention_time"]["value"])
            first_w = float(first_row["widths"]["half_min"])
            second_w = float(second_row["widths"]["half_min"])
            if second_t <= first_t:
                raise TrendError(
                    "peak elution order conflicts with the resolution series "
                    "'between' order."
                )
            result = resolution(
                first_apex_time=first_t,
                first_half_height_width=first_w,
                second_apex_time=second_t,
                second_half_height_width=second_w,
            )
        except ChromamcpError as exc:
            base["reason"] = str(exc)
            return base
        if not math.isfinite(result.value):
            base["reason"] = "resolution observed value is non-finite."
            return base
        base.update(
            {
                "status": "measured",
                "value": result.value,
                "unit": result.unit,
                "formula_id": result.formula_id,
                "estimator_fixture_tolerance": (
                    None
                    if result.estimator_fixture_tolerance is None
                    else asdict(result.estimator_fixture_tolerance)
                ),
            }
        )
        return base
    # Single named-peak metrics.
    assert series.peak is not None
    injection, reason = _select_injection(series, sequence_result)
    if injection is None:
        base["reason"] = reason
        return base
    subject = f"{injection['id']}:{series.peak}"
    base["sequence_criteria"] = _criteria_matches(
        sequence_result, metric_id=series.metric, subject=subject
    )
    row = injection.get("peaks", {}).get(series.peak)
    if row is None:
        base["reason"] = (
            f"ambiguous/unresolved peak assignment: peak {series.peak!r} is not "
            f"defined for injection {injection['id']!r}."
        )
        return base
    provenance["measurement"] = {
        "injection_id": injection["id"],
        "acquisition_order": injection["order"],
        "source": injection.get("source"),
        "chromatogram": injection.get("chromatogram"),
        "peak": series.peak,
        "window": row.get("window"),
        "blank_window": row.get("blank_window"),
        "baseline_rule": row.get("baseline_rule"),
        "status": row.get("status"),
        "reason": row.get("reason"),
    }
    if row.get("status") != "measured":
        base["reason"] = (
            f"peak measurement unavailable for {series.peak!r}: {row.get('reason')}"
        )
        return base
    measurement = row.get("measurements", {}).get(series.metric)
    if measurement is None:
        error = row.get("measurement_errors", {}).get(series.metric)
        base["reason"] = error or (
            f"{series.metric} is not available for peak {series.peak!r}."
        )
        return base
    value = float(measurement["value"])
    if not math.isfinite(value):
        base["reason"] = f"{series.metric} observed value is non-finite."
        return base
    base.update(
        {
            "status": "measured",
            "value": value,
            "unit": str(measurement["unit"]),
            "formula_id": measurement.get("formula_id"),
            "estimator_fixture_tolerance": measurement.get(
                "estimator_fixture_tolerance"
            ),
        }
    )
    return base


def _estimate_baseline(
    series: SeriesDefinition,
    trend: TrendDefinition,
    points: dict[str, dict[str, Any]],
    observation_records: dict[str, dict[str, Any]],
) -> tuple[dict[str, Any], dict[str, Any] | None, str | None]:
    observation_by_id = {item.identifier: item for item in trend.observations}
    reference_observations = sorted(
        (observation_by_id[item] for item in trend.reference_observation_ids),
        key=lambda item: item.order,
    )
    reference_points = [points[item.identifier] for item in reference_observations]
    record: dict[str, Any] = {
        "status": "not-evaluated",
        "reason": None,
        "observation_ids": [item.identifier for item in reference_observations],
        "orders": [item.order for item in reference_observations],
        "observations": [
            {
                "observation_id": point["observation_id"],
                "order": point["order"],
                "conditions": point["conditions"],
                "status": point["status"],
                "value": point["value"],
                "unit": point["unit"],
                "reason": point["reason"],
            }
            for point in reference_points
        ],
        "values": [point["value"] for point in reference_points],
        "unit": None,
        "conditions": None,
        "mean": None,
        "moving_ranges": None,
        "moving_range_pairs": None,
        "skipped_order_gaps": None,
        "mean_moving_range": None,
        "d2": _D2,
        "sigma": None,
        "center_line": None,
        "lower_control_limit": None,
        "upper_control_limit": None,
        "sigma_multiplier": _SIGMA_MULTIPLIER,
        "diagnostics": {
            "minimum_observations_for_formula": 2,
            "minimum_moving_ranges_for_formula": 1,
            "outlier_screening": "not-evaluated",
            "notes": [],
        },
        "method": dict(_METHODS["individuals_moving_range_3sigma"]),
    }
    units = {point["unit"] for point in reference_points if point["unit"] is not None}
    if series.unit is not None:
        record["unit"] = series.unit
    if len(units) > 1:
        record["reason"] = f"incompatible units in reference period: {sorted(units)}."
        return record, None, record["unit"]
    if len(units) == 1:
        measured_unit = next(iter(units))
        if series.unit is None:
            record["unit"] = measured_unit
        elif measured_unit != series.unit:
            record["reason"] = (
                f"reference period unit {measured_unit!r} does not match declared "
                f"series unit {series.unit!r}."
            )
            return record, None, record["unit"]

    conditions = {
        (
            item.conditions.instrument,
            item.conditions.column,
            item.conditions.method,
        )
        for item in reference_observations
    }
    if len(conditions) == 1:
        condition_tuple = next(iter(conditions))
        record["conditions"] = {
            "instrument": condition_tuple[0],
            "column": condition_tuple[1],
            "method": condition_tuple[2],
        }
    else:
        record["reason"] = (
            "reference period mixes instrument/column/method conditions; "
            "baseline is not estimated across a condition change."
        )
        return record, None, record["unit"]
    known_methods: set[str] = set()
    for item in reference_observations:
        method = observation_records[item.identifier].get("sequence_method")
        if method is not None:
            known_methods.add(str(method))
    missing = [point for point in reference_points if point["status"] != "measured"]
    if missing:
        record["reason"] = (
            "reference period contains missing/not-evaluated observation(s): "
            + "; ".join(
                f"{point['observation_id']}: {point['reason']}" for point in missing
            )
            + "."
        )
        return (
            record,
            {
                "condition": condition_tuple,
                "sequence_method": (
                    next(iter(known_methods)) if len(known_methods) == 1 else None
                ),
            },
            record["unit"],
        )
    sequence_methods = {
        observation_records[item.identifier].get("sequence_method")
        for item in reference_observations
    }
    if len(sequence_methods) > 1:
        record["reason"] = (
            "reference period mixes sequence method identities "
            f"{sorted(str(item) for item in sequence_methods)}; baseline is not estimated."
        )
        return record, None, record["unit"]
    reference_sequence_method = next(iter(sequence_methods))
    if len(reference_points) < 2:
        record["reason"] = (
            "reference period needs at least two measured observations for "
            "moving-range sigma estimation."
        )
        return (
            record,
            {
                "condition": condition_tuple,
                "sequence_method": reference_sequence_method,
            },
            record["unit"],
        )
    values = [float(point["value"]) for point in reference_points]
    if not all(math.isfinite(value) for value in values):
        record["reason"] = "reference period contains a non-finite observed value."
        return (
            record,
            {
                "condition": condition_tuple,
                "sequence_method": reference_sequence_method,
            },
            record["unit"],
        )
    context = {
        "condition": condition_tuple,
        "sequence_method": reference_sequence_method,
    }
    try:
        mean = math.fsum(values) / len(values)
    except OverflowError:
        record["reason"] = "baseline arithmetic overflowed float64."
        return record, context, record["unit"]
    moving_ranges: list[float] = []
    moving_range_pairs: list[dict[str, Any]] = []
    skipped_order_gaps: list[dict[str, Any]] = []
    for index in range(1, len(reference_points)):
        previous = reference_observations[index - 1]
        current = reference_observations[index]
        pair_meta = {
            "left_observation_id": previous.identifier,
            "left_order": previous.order,
            "right_observation_id": current.identifier,
            "right_order": current.order,
        }
        if current.order != previous.order + 1:
            skipped_order_gaps.append(pair_meta)
            continue
        moving_range = abs(values[index] - values[index - 1])
        moving_ranges.append(moving_range)
        moving_range_pairs.append({**pair_meta, "moving_range": moving_range})
    record["moving_range_pairs"] = moving_range_pairs
    record["skipped_order_gaps"] = skipped_order_gaps
    if not moving_ranges:
        record["reason"] = (
            "reference period has no consecutive-order measured observation pairs; "
            "moving-range sigma cannot be estimated without treating nonconsecutive "
            "acquisition orders as adjacent."
        )
        return (
            record,
            {
                "condition": condition_tuple,
                "sequence_method": reference_sequence_method,
            },
            record["unit"],
        )
    try:
        mean_moving_range = math.fsum(moving_ranges) / len(moving_ranges)
        sigma = mean_moving_range / _D2
        lower = mean - _SIGMA_MULTIPLIER * sigma
        upper = mean + _SIGMA_MULTIPLIER * sigma
    except OverflowError:
        record["reason"] = "baseline arithmetic overflowed float64."
        return record, context, record["unit"]
    if not all(
        math.isfinite(item) for item in (mean, mean_moving_range, sigma, lower, upper)
    ):
        record["reason"] = "baseline arithmetic produced a non-finite control limit."
        return (
            record,
            {
                "condition": condition_tuple,
                "sequence_method": reference_sequence_method,
            },
            record["unit"],
        )
    notes: list[str] = []
    if len(moving_ranges) == 1:
        notes.append(
            "Only one consecutive-order moving range is available; sigma and "
            "control limits rest on a single pair and are unstable."
        )
    if mean_moving_range == 0.0:
        notes.append(
            "Moving-range sigma is zero; control limits collapse to the center "
            "line and any unequal observation is outside the limits."
        )
    if skipped_order_gaps:
        notes.append(
            "Reference-period acquisition-order gap(s) were excluded from moving "
            "ranges; nonconsecutive orders were not treated as adjacent."
        )
    diagnostics = {
        "minimum_observations_for_formula": 2,
        "minimum_moving_ranges_for_formula": 1,
        "observations_used": len(reference_points),
        "moving_ranges_used": len(moving_ranges),
        "single_moving_range": len(moving_ranges) == 1,
        "zero_moving_range": mean_moving_range == 0.0,
        "skipped_order_gaps": len(skipped_order_gaps),
        "outlier_screening": "not-evaluated",
        "notes": notes,
    }
    record.update(
        {
            "status": "estimated",
            "reason": None,
            "mean": mean,
            "moving_ranges": moving_ranges,
            "mean_moving_range": mean_moving_range,
            "sigma": sigma,
            "center_line": mean,
            "lower_control_limit": lower,
            "upper_control_limit": upper,
            "diagnostics": diagnostics,
        }
    )
    return (
        record,
        {
            "condition": condition_tuple,
            "sequence_method": reference_sequence_method,
        },
        record["unit"],
    )


def _condition_change(
    observation: ObservationDefinition,
    observation_record: dict[str, Any],
    baseline_context: dict[str, Any] | None,
) -> tuple[dict[str, Any] | None, list[str]]:
    if baseline_context is None:
        return None, []
    condition_tuple = baseline_context["condition"]
    reference = {
        "instrument": condition_tuple[0],
        "column": condition_tuple[1],
        "method": condition_tuple[2],
        "sequence_method": baseline_context["sequence_method"],
    }
    observed = {
        **observation.conditions.as_dict(),
        "sequence_method": observation_record.get("sequence_method"),
    }
    changed = [
        key
        for key in ("instrument", "column", "method")
        if observed.get(key) != reference.get(key)
    ]
    if (
        reference.get("sequence_method") is not None
        and observed.get("sequence_method") is not None
        and observed.get("sequence_method") != reference.get("sequence_method")
    ):
        changed.append("sequence_method")
    if not changed:
        return None, []
    return (
        {
            "changed_fields": changed,
            "reference": reference,
            "observed": observed,
        },
        changed,
    )


def _acceptance_evaluation(
    series: SeriesDefinition,
    point: dict[str, Any],
    *,
    unit_compatible: bool,
    incompatible_reason: str | None,
) -> dict[str, Any]:
    limits_present = series.lower_limit is not None or series.upper_limit is not None
    acceptance: dict[str, Any] = {
        "verdict": "not-evaluated",
        "reason": None,
        "rule_id": None,
        "source": (
            "series definition (laboratory-supplied)"
            if limits_present
            else "sequence criteria referenced by observation"
        ),
        "parameters": {
            "lower": series.lower_limit,
            "upper": series.upper_limit,
            "bounds": "inclusive" if limits_present else None,
        },
        "limits": {
            "lower": series.lower_limit,
            "upper": series.upper_limit,
            "bounds": "inclusive" if limits_present else None,
            "source": "series definition (laboratory-supplied)"
            if limits_present
            else None,
        },
        "sequence_criteria": point.get("sequence_criteria", []),
    }
    if point["status"] != "measured":
        acceptance["reason"] = f"observed value unavailable: {point['reason']}"
        return acceptance
    value = float(point["value"])
    if limits_present:
        if not unit_compatible:
            acceptance["reason"] = (
                incompatible_reason or "incompatible measurement units."
            )
            return acceptance
        lower = series.lower_limit
        upper = series.upper_limit
        outside_lower = lower is not None and value < lower
        outside_upper = upper is not None and value > upper
        if outside_lower or outside_upper:
            acceptance["verdict"] = "flag"
            sides = []
            if outside_lower:
                sides.append("below lower limit")
            if outside_upper:
                sides.append("above upper limit")
            acceptance["reason"] = ", ".join(sides)
        else:
            acceptance["verdict"] = "pass"
        acceptance["rule_id"] = "user_defined_limits"
        acceptance["inputs"] = {
            "observed_value": value,
            "observed_unit": point.get("unit"),
            "lower_limit": lower,
            "upper_limit": upper,
            "bounds": "inclusive",
        }
        return acceptance
    rows = point.get("sequence_criteria", [])
    if rows:
        verdicts = [str(row.get("verdict")) for row in rows]
        if "flag" in verdicts:
            acceptance["verdict"] = "flag"
        elif all(verdict == "pass" for verdict in verdicts):
            acceptance["verdict"] = "pass"
        else:
            acceptance["verdict"] = "not-evaluated"
            acceptance["reason"] = (
                "; ".join(
                    str(row.get("reason"))
                    for row in rows
                    if row.get("reason") is not None
                )
                or "one or more sequence criteria were not evaluated."
            )
        acceptance["rule_id"] = "sequence_criteria"
        acceptance["source"] = "sequence criteria referenced by observation"
        acceptance["parameters"] = {
            "criteria_count": len(rows),
            "verdict_policy": "flag if any criterion flags; pass only if all pass",
        }
        acceptance["inputs"] = {
            "observed_value": value,
            "observed_unit": point.get("unit"),
            "criteria": rows,
        }
        return acceptance
    acceptance["reason"] = (
        "no user-defined acceptance limits supplied for this series and no "
        "matching sequence criteria were found."
    )
    return acceptance


def _evaluate_series(
    series: SeriesDefinition,
    trend: TrendDefinition,
    observation_records: dict[str, dict[str, Any]],
    sequence_results: dict[str, dict[str, Any] | None],
) -> dict[str, Any]:
    observations = list(trend.observations)
    points = {
        item.identifier: _extract_point(
            series,
            item,
            observation_records[item.identifier],
            sequence_results[item.identifier],
        )
        for item in observations
    }
    baseline, baseline_context, baseline_unit = _estimate_baseline(
        series, trend, points, observation_records
    )
    baseline_observation_ids = list(baseline["observation_ids"])
    center_line = baseline["center_line"]
    lower_limit = baseline["lower_control_limit"]
    upper_limit = baseline["upper_control_limit"]
    run_stack: list[dict[str, Any]] = []
    drift_points: list[dict[str, Any]] = []
    evaluated_observations: list[dict[str, Any]] = []

    for item in observations:
        point = points[item.identifier]
        point_provenance = point["provenance"]
        condition_change, changed = _condition_change(
            item, observation_records[item.identifier], baseline_context
        )
        if baseline_unit is not None:
            unit_compatible = point["unit"] == baseline_unit
            incompatible_reason = (
                None
                if unit_compatible
                else (
                    f"incompatible measurement units: reference baseline unit "
                    f"{baseline_unit!r}, observation unit {point['unit']!r}."
                )
            )
        else:
            unit_compatible = False
            incompatible_reason = (
                baseline["reason"]
                or "reference-period units are unavailable or incompatible."
            )
        condition_blocked = bool(changed)

        # Individual control chart rule.
        i_inputs = {
            "observed_value": point["value"],
            "center_line": center_line,
            "lower_control_limit": lower_limit,
            "upper_control_limit": upper_limit,
            "baseline_observation_ids": baseline_observation_ids,
        }
        i_rule: dict[str, Any] = {
            "rule_id": "individuals_moving_range_3sigma",
            "domain": "historical_statistical_control",
            "status": "not-evaluated",
            "reason": None,
            "inputs": i_inputs,
            "parameters": dict(
                _METHODS["individuals_moving_range_3sigma"]["parameters"]
            ),
            "method": _METHODS["individuals_moving_range_3sigma"]["method"],
            "source": _METHODS["individuals_moving_range_3sigma"]["source"],
            "formula": _METHODS["individuals_moving_range_3sigma"]["formula"],
        }
        if condition_blocked:
            i_rule["reason"] = (
                "condition changed relative to reference baseline: "
                f"{changed}; historical control limits are not re-baselined automatically."
            )
        elif point["status"] != "measured":
            i_rule["reason"] = f"observed value unavailable: {point['reason']}"
        elif baseline["status"] != "estimated":
            i_rule["reason"] = f"baseline not estimated: {baseline['reason']}"
        elif not unit_compatible:
            i_rule["reason"] = incompatible_reason
        else:
            value = float(point["value"])
            assert lower_limit is not None and upper_limit is not None
            if value > upper_limit:
                i_rule["status"] = "flag"
                i_rule["reason"] = "observed value is above the upper control limit."
                i_rule["side"] = "above_upper_control_limit"
            elif value < lower_limit:
                i_rule["status"] = "flag"
                i_rule["reason"] = "observed value is below the lower control limit."
                i_rule["side"] = "below_lower_control_limit"
            else:
                i_rule["status"] = "no-flag"
                i_rule["side"] = "inside_control_limits"

        # Run rule of 8 consecutive observations on one side of center line.
        run_rule: dict[str, Any] = {
            "rule_id": "run_8_same_side",
            "domain": "historical_statistical_control",
            "status": "not-evaluated",
            "reason": None,
            "inputs": {
                "run_observation_ids": [],
                "run_orders": [],
                "run_values": [],
                "side": None,
                "center_line": center_line,
            },
            "parameters": dict(_METHODS["run_8_same_side"]["parameters"]),
            "method": _METHODS["run_8_same_side"]["method"],
            "source": _METHODS["run_8_same_side"]["source"],
            "formula": _METHODS["run_8_same_side"]["formula"],
        }
        if condition_blocked:
            run_stack = []
            run_rule["reason"] = (
                "condition changed relative to reference baseline; run rule is "
                "not evaluated across conditions."
            )
        elif point["status"] != "measured":
            run_stack = []
            run_rule["reason"] = f"observed value unavailable: {point['reason']}"
        elif baseline["status"] != "estimated":
            run_stack = []
            run_rule["reason"] = f"baseline not estimated: {baseline['reason']}"
        elif not unit_compatible:
            run_stack = []
            run_rule["reason"] = incompatible_reason
        else:
            value = float(point["value"])
            assert center_line is not None
            if value == center_line:
                run_stack = []
                run_rule["status"] = "no-flag"
                run_rule["reason"] = (
                    "observed value equals the center line; the run resets."
                )
            else:
                side = "above" if value > center_line else "below"
                reset_reason: str | None = None
                if run_stack and item.order != run_stack[-1]["order"] + 1:
                    reset_reason = (
                        f"acquisition order gap from {run_stack[-1]['order']} to "
                        f"{item.order}; consecutive run resets."
                    )
                    run_stack = []
                if run_stack and run_stack[-1]["side"] == side:
                    run_stack.append(
                        {
                            "id": item.identifier,
                            "order": item.order,
                            "value": value,
                            "side": side,
                        }
                    )
                else:
                    run_stack = [
                        {
                            "id": item.identifier,
                            "order": item.order,
                            "value": value,
                            "side": side,
                        }
                    ]
                run_inputs = run_rule["inputs"]
                assert isinstance(run_inputs, dict)
                run_inputs.update(
                    {
                        "run_observation_ids": [entry["id"] for entry in run_stack],
                        "run_orders": [entry["order"] for entry in run_stack],
                        "run_values": [entry["value"] for entry in run_stack],
                        "side": side,
                    }
                )
                if len(run_stack) >= _RUN_LENGTH:
                    run_rule["status"] = "flag"
                    run_rule["reason"] = (
                        f"{len(run_stack)} consecutive observations are {side} "
                        "the reference-period center line."
                    )
                else:
                    run_rule["status"] = "no-flag"
                    run_rule["reason"] = reset_reason

        # Least-squares drift slope rule.
        drift_rule: dict[str, Any] = {
            "rule_id": "least_squares_drift_slope",
            "domain": "historical_statistical_control",
            "status": "not-requested",
            "reason": "drift_limit is not supplied for this series.",
            "inputs": {
                "observation_ids_used": [],
                "orders": [],
                "values": [],
            },
            "parameters": {
                "drift_limit": series.drift_limit,
                "minimum_observations": _DRIFT_MIN_OBSERVATIONS,
                "slope_unit": "value_unit per acquisition_order",
                "evaluation_mode": (
                    "sequential_retrospective_expanding_window_through_current_order"
                ),
                "uses_future_observations": False,
                "order_semantics": (
                    "x is the explicit integer acquisition order; nonconsecutive "
                    "order gaps are preserved, not compressed to observation indices"
                ),
            },
            "method": _METHODS["least_squares_drift_slope"]["method"],
            "source": _METHODS["least_squares_drift_slope"]["source"],
            "formula": _METHODS["least_squares_drift_slope"]["formula"],
        }
        if series.drift_limit is not None:
            if condition_blocked:
                drift_rule["status"] = "not-evaluated"
                drift_rule["reason"] = (
                    "condition changed relative to reference baseline; drift slope "
                    "is not evaluated across conditions."
                )
            elif point["status"] != "measured":
                drift_rule["status"] = "not-evaluated"
                drift_rule["reason"] = f"observed value unavailable: {point['reason']}"
            elif baseline["status"] != "estimated":
                drift_rule["status"] = "not-evaluated"
                drift_rule["reason"] = f"baseline not estimated: {baseline['reason']}"
            elif not unit_compatible:
                drift_rule["status"] = "not-evaluated"
                drift_rule["reason"] = incompatible_reason
            else:
                drift_points.append(
                    {
                        "id": item.identifier,
                        "order": item.order,
                        "value": float(point["value"]),
                    }
                )
                if len(drift_points) < _DRIFT_MIN_OBSERVATIONS:
                    drift_rule["status"] = "not-evaluated"
                    drift_rule["reason"] = (
                        f"insufficient observations for drift slope: need at least "
                        f"{_DRIFT_MIN_OBSERVATIONS}, have {len(drift_points)}."
                    )
                else:
                    xs = [entry["order"] for entry in drift_points]
                    ys = [entry["value"] for entry in drift_points]
                    overflow = False
                    try:
                        x_mean = math.fsum(xs) / len(xs)
                        y_mean = math.fsum(ys) / len(ys)
                        sxx = math.fsum((x - x_mean) ** 2 for x in xs)
                        sxy = math.fsum(
                            (x - x_mean) * (y - y_mean)
                            for x, y in zip(xs, ys, strict=True)
                        )
                    except OverflowError:
                        overflow = True
                        x_mean = y_mean = sxx = sxy = 0.0
                    if overflow:
                        drift_rule["status"] = "not-evaluated"
                        drift_rule["reason"] = (
                            "drift slope arithmetic overflowed float64."
                        )
                    elif sxx <= 0.0:
                        drift_rule["status"] = "not-evaluated"
                        drift_rule["reason"] = "acquisition orders have no variance."
                    else:
                        slope = sxy / sxx
                        intercept = y_mean - slope * x_mean
                        if not all(math.isfinite(v) for v in (slope, intercept)):
                            drift_rule["status"] = "not-evaluated"
                            drift_rule["reason"] = (
                                "drift slope arithmetic produced a non-finite value."
                            )
                        else:
                            drift_rule["inputs"] = {
                                "observation_ids_used": [
                                    entry["id"] for entry in drift_points
                                ],
                                "orders": xs,
                                "values": ys,
                            }
                            drift_rule["result"] = {
                                "slope_per_order": slope,
                                "intercept": intercept,
                                "n_observations": len(drift_points),
                                "absolute_slope": abs(slope),
                            }
                            if abs(slope) > series.drift_limit:
                                drift_rule["status"] = "flag"
                                drift_rule["reason"] = (
                                    f"absolute slope {abs(slope)!r} exceeds "
                                    f"drift_limit {series.drift_limit!r} per acquisition order."
                                )
                            else:
                                drift_rule["status"] = "no-flag"
                                drift_rule["reason"] = None
        else:
            drift_rule["inputs"] = {
                "observation_ids_used": [],
                "orders": [],
                "values": [],
            }

        acceptance = _acceptance_evaluation(
            series,
            point,
            unit_compatible=unit_compatible,
            incompatible_reason=incompatible_reason,
        )
        rules = [i_rule, run_rule, drift_rule]
        flags: list[dict[str, Any]] = []
        for rule in rules:
            if rule["status"] == "flag":
                flags.append({**rule, "provenance": point_provenance})
        if acceptance["verdict"] == "flag":
            flags.append(
                {
                    **acceptance,
                    "domain": "method_acceptance",
                    "provenance": point_provenance,
                }
            )
        active_rules = [rule for rule in rules if rule["status"] != "not-requested"]
        if any(rule["status"] == "flag" for rule in active_rules):
            control_status = "outside-control"
        elif any(rule["status"] == "not-evaluated" for rule in active_rules):
            control_status = "not-evaluated"
        else:
            control_status = "in-control"
        evaluated_observations.append(
            {
                "observation_id": item.identifier,
                "order": item.order,
                "conditions": item.conditions.as_dict(),
                "status": point["status"],
                "value": point["value"],
                "unit": point["unit"],
                "formula_id": point["formula_id"],
                "estimator_fixture_tolerance": point["estimator_fixture_tolerance"],
                "reason": point["reason"],
                "condition_change": condition_change,
                "control_status": control_status,
                "rules": rules,
                "acceptance": acceptance,
                "flags": flags,
                "provenance": point_provenance,
            }
        )
    observations_with_flags = [row for row in evaluated_observations if row["flags"]]
    return {
        "series_id": series.identifier,
        "metric": series.metric,
        "declared_unit": series.unit,
        "selector": {
            "peak": series.peak,
            "between": list(series.between) if series.between is not None else None,
            "injection": series.injection,
            "replicate_group": series.replicate_group,
            "measurement": series.measurement,
        },
        "limits": {
            "lower": series.lower_limit,
            "upper": series.upper_limit,
            "bounds": "inclusive"
            if series.lower_limit is not None or series.upper_limit is not None
            else None,
        },
        "drift_limit": series.drift_limit,
        "baseline": baseline,
        "observations": evaluated_observations,
        "summary": {
            "observations_total": len(evaluated_observations),
            "observations_measured": sum(
                1 for row in evaluated_observations if row["status"] == "measured"
            ),
            "observations_not_evaluated": sum(
                1 for row in evaluated_observations if row["status"] != "measured"
            ),
            "observations_with_flags": len(observations_with_flags),
            "control_outside": sum(
                1
                for row in evaluated_observations
                if row["control_status"] == "outside-control"
            ),
            "control_in_control": sum(
                1
                for row in evaluated_observations
                if row["control_status"] == "in-control"
            ),
            "control_not_evaluated": sum(
                1
                for row in evaluated_observations
                if row["control_status"] == "not-evaluated"
            ),
            "acceptance_pass": sum(
                1
                for row in evaluated_observations
                if row["acceptance"]["verdict"] == "pass"
            ),
            "acceptance_flag": sum(
                1
                for row in evaluated_observations
                if row["acceptance"]["verdict"] == "flag"
            ),
            "acceptance_not_evaluated": sum(
                1
                for row in evaluated_observations
                if row["acceptance"]["verdict"] == "not-evaluated"
            ),
            "condition_change_observations": sum(
                1
                for row in evaluated_observations
                if row["condition_change"] is not None
            ),
        },
    }


def evaluate_trend(
    trend_path: str | Path,
    *,
    policy: FilesystemPolicy | None = None,
) -> dict[str, Any]:
    """Evaluate one longitudinal trend definition against sequence assessments."""
    effective_policy = policy if policy is not None else policy_from_env()
    resolved_trend = resolve_path(trend_path, policy=effective_policy)
    trend_text, trend_sha = _read_text_hashed(resolved_trend)
    trend = parse_trend(trend_text)
    observation_records: dict[str, dict[str, Any]] = {}
    sequence_results: dict[str, dict[str, Any] | None] = {}
    for observation in trend.observations:
        sequence_path = resolve_path(
            _relative_path(resolved_trend, observation.sequence),
            policy=effective_policy,
        )
        criteria_path = resolve_path(
            _relative_path(resolved_trend, observation.criteria),
            policy=effective_policy,
        )
        record: dict[str, Any] = {
            "id": observation.identifier,
            "order": observation.order,
            "conditions": observation.conditions.as_dict(),
            "sequence_path": str(sequence_path),
            "criteria_path": str(criteria_path),
            "sequence_sha256": None,
            "criteria_sha256": None,
            "sequence_method": None,
            "criteria_identifier": None,
            "status": "not-evaluated",
            "reason": None,
            "sequence_summary": None,
            "sources": [],
        }
        try:
            result = evaluate_sequence(
                sequence_path, criteria_path, policy=effective_policy
            )
        except PathEscapeError:
            raise
        except ChromamcpError as exc:
            record["reason"] = str(exc)
            record["error_type"] = type(exc).__name__
            record["sequence_sha256"] = _sha256_if_regular_file(sequence_path)
            record["criteria_sha256"] = _sha256_if_regular_file(criteria_path)
            sequence_results[observation.identifier] = None
            observation_records[observation.identifier] = record
            continue
        record.update(
            {
                "sequence_sha256": result["sequence"]["sequence_sha256"],
                "criteria_sha256": result["criteria"]["sha256"],
                "sequence_method": result["sequence"]["method"],
                "criteria_identifier": result["criteria"]["identifier"],
                "status": "evaluated",
                "reason": None,
                "sequence_summary": result["summary"],
                "sources": result["provenance"]["sources"],
            }
        )
        observation_records[observation.identifier] = record
        sequence_results[observation.identifier] = result
    series_results = [
        _evaluate_series(series, trend, observation_records, sequence_results)
        for series in trend.series
    ]
    provenance: dict[str, Any] = {
        "operation": {
            "tool": "trend_qc",
            "arguments": {"reference": str(resolved_trend)},
        },
        "trend": {
            "identifier": trend.identifier,
            "path": str(resolved_trend),
            "sha256": trend_sha,
        },
        "reference_period": {
            "observation_ids": list(trend.reference_observation_ids),
            "orders": [
                {item.identifier: item for item in trend.observations}[identifier].order
                for identifier in sorted(
                    trend.reference_observation_ids,
                    key=lambda identifier: (
                        {item.identifier: item for item in trend.observations}[
                            identifier
                        ].order
                    ),
                )
            ],
        },
        "observations": [
            observation_records[item.identifier] for item in trend.observations
        ],
        "statistical_methods": _METHODS,
        "statistical_limitations": _STATISTICAL_LIMITATIONS,
        "library_versions": asdict(library_versions()),
        "measurement_uncertainty": "not-evaluated",
        "decision_domains": {
            "historical_statistical_control": (
                "Historical control limits, WECO run and drift rules from the "
                "declared reference period and observations seen up to each order."
            ),
            "method_acceptance": (
                "Laboratory-supplied series limits or matching sequence criteria; "
                "reported independently of historical statistical control."
            ),
            "independence_note": (
                "A finding in one domain does not imply a finding in the other; "
                "no combined pass/fail verdict is produced."
            ),
        },
        "control_rule_vocabulary": {
            "flag": "statistical control rule flagged the observation",
            "no-flag": "rule evaluated and did not flag the observation",
            "not-evaluated": "rule could not be evaluated; reason recorded",
            "not-requested": "optional rule was not configured for this series",
        },
        "acceptance_verdict_vocabulary": {
            "pass": "observed unrounded value meets the supplied criterion",
            "flag": "observed unrounded value is outside the supplied criterion",
            "not-evaluated": "acceptance could not be evaluated; reason recorded",
        },
    }
    summary = {
        "observations_total": len(trend.observations),
        "series_total": len(series_results),
        "series_with_flags": sum(
            1 for row in series_results if row["summary"]["observations_with_flags"] > 0
        ),
        "series_with_control_outside": sum(
            1 for row in series_results if row["summary"]["control_outside"] > 0
        ),
        "series_with_control_not_evaluated": sum(
            1 for row in series_results if row["summary"]["control_not_evaluated"] > 0
        ),
        "series_with_acceptance_flag": sum(
            1 for row in series_results if row["summary"]["acceptance_flag"] > 0
        ),
        "series_with_acceptance_not_evaluated": sum(
            1
            for row in series_results
            if row["summary"]["acceptance_not_evaluated"] > 0
        ),
        "flagged_observations": sum(
            row["summary"]["observations_with_flags"] for row in series_results
        ),
    }
    return {
        "schema_version": EVIDENCE_SCHEMA_VERSION,
        "trend": {
            "identifier": trend.identifier,
            "path": str(resolved_trend),
            "sha256": trend_sha,
        },
        "reference_period": {
            "observation_ids": list(trend.reference_observation_ids),
            "orders": provenance["reference_period"]["orders"],
        },
        "observations": [
            observation_records[item.identifier] for item in trend.observations
        ],
        "series": series_results,
        "summary": summary,
        "provenance": provenance,
    }
