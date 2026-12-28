"""Bounded M3 sequence evaluation over explicit peak windows and criteria.

This module reuses ChromaMCP's existing mzML reader, peak geometry, metric
functions, criteria parser and provenance vocabulary.  It never invents limits,
substitutes missing observations, drops outliers or infers replicate identity.
Observed values outside a laboratory-supplied criterion are reported as
``flag``; values that could not be evaluated are ``not-evaluated`` with a reason.
"""

from __future__ import annotations

import hashlib
import math
from dataclasses import asdict
from pathlib import Path
from typing import Any

from chromamcp import EVIDENCE_SCHEMA_VERSION
from chromamcp.criteria import CriteriaFile, Criterion, parse_criteria
from chromamcp.errors import (
    ChromamcpError,
    CriteriaError,
    InaccessiblePathError,
    MetricInputError,
    PathEscapeError,
    SequenceError,
)
from chromamcp.geometry import (
    find_apex,
    five_percent_width,
    half_height_width,
    resolve_baseline,
)
from chromamcp.geometry.baseline import BaselineRule
from chromamcp.io.mzml import (
    Chromatogram,
    SourceSnapshot,
    read_chromatograms_with_source,
)
from chromamcp.metrics import (
    capacity_factor,
    peak_area,
    peak_height,
    plate_number,
    resolution,
    rsd_replicates,
    selectivity,
    signal_to_noise,
    symmetry_factor,
)
from chromamcp.metrics.result import MetricResult
from chromamcp.provenance import library_versions
from chromamcp.security import FilesystemPolicy, policy_from_env, resolve_path
from chromamcp.sequence.file import (
    Injection,
    PeakWindow,
    SequenceDefinition,
    parse_sequence,
)

__all__ = ["evaluate_sequence"]

_VERDICT_PASS = "pass"
_VERDICT_FLAG = "flag"
_VERDICT_NOT_EVALUATED = "not-evaluated"
_MEASUREMENT_CONVENTION = {
    "baseline": "linear through explicit named peak-window endpoint samples",
    "apex": "three-point parabolic interpolation on baseline-subtracted trace "
    "with documented discrete fallback",
    "widths": "first crossing of level above explicit baseline, linear "
    "interpolation between bracketing samples",
    "area": "trapezoid of intensity minus explicit baseline over inclusive window",
    "criterion_comparison": "unrounded observed value compared to laboratory limit",
}
_PEAK_METRICS = (
    "plate_number",
    "symmetry_factor",
    "peak_area",
    "peak_height",
    "capacity_factor",
    "signal_to_noise",
)
_PAIR_METRICS = ("resolution", "selectivity")
_REPLICATE_METRICS = frozenset({"peak_area", "peak_height", "retention_time"})


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _read_text_hashed(path: Path) -> tuple[str, str]:
    if not path.exists():
        raise InaccessiblePathError(f"No such file: '{path}'.")
    if not path.is_file():
        raise InaccessiblePathError(f"Not a regular file: '{path}'.")
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise InaccessiblePathError(f"Could not read '{path}': {exc}") from exc
    try:
        return data.decode("utf-8"), _sha256_bytes(data)
    except UnicodeDecodeError as exc:
        raise SequenceError(f"'{path}' is not valid UTF-8 YAML.") from exc


def _metric_dict(result: MetricResult) -> dict[str, Any]:
    return {
        "value": result.value,
        "unit": result.unit,
        "formula_id": result.formula_id,
        "estimator_fixture_tolerance": (
            None
            if result.estimator_fixture_tolerance is None
            else asdict(result.estimator_fixture_tolerance)
        ),
    }


def _chromatogram_metadata(chromatogram: Chromatogram) -> dict[str, Any]:
    return {
        "id": chromatogram.id,
        "kind": chromatogram.kind.value,
        "chromatogram_type_terms": [
            {
                "accession": term.accession,
                "name": term.name,
                "cv_ref": term.cv_ref,
            }
            for term in chromatogram.chromatogram_type_terms
        ],
        "measurement_eligibility": chromatogram.measurement_eligibility.as_dict(),
    }


def _verdict(observed: float, criterion: Criterion) -> str:
    if criterion.operator == ">=":
        passed = observed >= criterion.value
    elif criterion.operator == ">":
        passed = observed > criterion.value
    elif criterion.operator == "<=":
        passed = observed <= criterion.value
    elif criterion.operator == "<":
        passed = observed < criterion.value
    else:  # pragma: no cover - criteria parser refuses unknown operators
        raise CriteriaError(f"unsupported operator {criterion.operator!r}.")
    return _VERDICT_PASS if passed else _VERDICT_FLAG


def _injection_roles_match(injection: Injection, labels: tuple[str, ...]) -> bool:
    if not labels:
        return True
    roles = set(injection.roles)
    return any(label in roles for label in labels)


def _subject_result(
    *,
    subject: str,
    criterion_index: int,
    criterion: Criterion,
    criteria_file: CriteriaFile,
    criteria_path: Path,
    criteria_sha256: str,
    verdict: str,
    reason: str | None = None,
    metric: dict[str, Any] | None = None,
    peaks: list[str] | None = None,
    provenance: dict[str, Any] | None = None,
    observed_value: float | None = None,
    observed_unit: str | None = None,
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "subject": subject,
        "criterion_index": criterion_index,
        "metric_id": criterion.metric,
        "operator": criterion.operator,
        "limit_value": criterion.value,
        "criterion_n": criterion.n,
        "criterion_between": list(criterion.between)
        if criterion.between is not None
        else None,
        "criterion_on": list(criterion.on),
        "peaks": peaks or [],
        "observed_value": observed_value,
        "observed_unit": observed_unit,
        "verdict": verdict,
        "reason": reason,
        "formula_id": None if metric is None else metric["formula_id"],
        "unit": observed_unit,
        "measurement": metric,
        "criteria": {
            "identifier": criteria_file.identifier,
            "source": criteria_file.source,
            "path": str(criteria_path),
            "sha256": criteria_sha256,
            "criterion_index": criterion_index,
        },
        "provenance": provenance or {},
    }
    return result


def _measure_peak(
    injection: Injection,
    chromatogram: Chromatogram,
    window: PeakWindow,
    snapshot: SourceSnapshot,
) -> dict[str, Any]:
    left, right = window.left_index, window.right_index
    base_row: dict[str, Any] = {
        "injection_id": injection.identity,
        "acquisition_order": injection.order,
        "replicate_group": injection.replicate_group,
        "roles": list(injection.roles),
        "peak": window.name,
        "required": window.required,
        "chromatogram": _chromatogram_metadata(chromatogram),
        "window": {
            "left_index": left,
            "right_index": right,
            "t_left_min": float(chromatogram.time[left])
            if 0 <= left < chromatogram.n_points
            else None,
            "t_right_min": float(chromatogram.time[right])
            if 0 <= right < chromatogram.n_points
            else None,
        },
        "source": {
            "path": snapshot.path,
            "sha256": snapshot.sha256,
            "n_bytes": snapshot.n_bytes,
            "chromatogram_id": chromatogram.id,
        },
        "baseline_rule": BaselineRule.LINEAR.value,
        "blank_window": None
        if injection.blank_window is None
        else {
            "left_index": injection.blank_window[0],
            "right_index": injection.blank_window[1],
        },
    }
    if not 0 <= left < right < chromatogram.n_points:
        return {
            **base_row,
            "status": _VERDICT_NOT_EVALUATED,
            "reason": (
                f"window [{left}, {right}] is out of range for chromatogram "
                f"'{chromatogram.id}' with {chromatogram.n_points} points."
            ),
            "measurements": {},
            "measurement_errors": {},
        }
    try:
        baseline = resolve_baseline(
            BaselineRule.LINEAR,
            chromatogram.time,
            chromatogram.intensity,
            left_index=left,
            right_index=right,
        )
        apex = find_apex(
            chromatogram.time,
            chromatogram.intensity,
            baseline=baseline,
            left_index=left,
            right_index=right,
        )
        half = half_height_width(
            chromatogram.time,
            chromatogram.intensity,
            baseline=baseline,
            apex=apex,
        )
        five = five_percent_width(
            chromatogram.time,
            chromatogram.intensity,
            baseline=baseline,
            apex=apex,
        )
        area = peak_area(
            chromatogram.time,
            chromatogram.intensity,
            baseline=baseline,
            left_index=left,
            right_index=right,
            intensity_unit=chromatogram.intensity_unit,
        )
        height = peak_height(
            apex_intensity=apex.intensity,
            baseline_at_apex=baseline.value(apex.time),
            intensity_unit=chromatogram.intensity_unit,
        )
        plate = plate_number(
            apex_time=apex.time,
            half_height_width=half.width,
        )
        symmetry = symmetry_factor(
            width_at_5pct=five.width,
            front_distance_at_5pct=five.front_distance,
        )
    except ChromamcpError as exc:
        return {
            **base_row,
            "status": _VERDICT_NOT_EVALUATED,
            "reason": str(exc),
            "error_type": type(exc).__name__,
            "measurements": {},
            "measurement_errors": {},
        }
    measurements: dict[str, Any] = {
        "retention_time": {
            "value": apex.time,
            "unit": "min",
            "formula_id": None,
            "estimator_fixture_tolerance": None,
        },
        "peak_height": _metric_dict(height),
        "peak_area": _metric_dict(area),
        "plate_number": _metric_dict(plate),
        "symmetry_factor": _metric_dict(symmetry),
    }
    measurement_errors: dict[str, str] = {}
    if injection.blank_window is None:
        measurement_errors["signal_to_noise"] = (
            "blank_window is not supplied for this injection; no blank/noise "
            "region is inferred."
        )
    else:
        blank_left, blank_right = injection.blank_window
        if not 0 <= blank_left < blank_right < chromatogram.n_points:
            measurement_errors["signal_to_noise"] = (
                f"blank_window [{blank_left}, {blank_right}] is out of range for "
                f"chromatogram '{chromatogram.id}' with {chromatogram.n_points} points."
            )
        else:
            try:
                sn = signal_to_noise(
                    signal_height=height.value,
                    blank_intensity=chromatogram.intensity[
                        blank_left : blank_right + 1
                    ],
                )
                measurements["signal_to_noise"] = _metric_dict(sn)
            except ChromamcpError as exc:
                measurement_errors["signal_to_noise"] = str(exc)
    if injection.void_time_min is not None:
        try:
            capacity = capacity_factor(
                apex_time=apex.time, void_time=injection.void_time_min
            )
            measurements["capacity_factor"] = _metric_dict(capacity)
        except ChromamcpError as exc:
            measurement_errors["capacity_factor"] = str(exc)
    else:
        measurement_errors["capacity_factor"] = (
            "void_time_min is not supplied for this injection; t0 is never defaulted."
        )
    return {
        **base_row,
        "status": "measured",
        "reason": None,
        "apex": {
            "index": int(apex.index),
            "time_min": apex.time,
            "intensity": apex.intensity,
            "baseline": baseline.value(apex.time),
            "interpolated": bool(apex.interpolated),
        },
        "widths": {
            "half_min": half.width,
            "at_5pct_min": five.width,
            "front_5pct_min": five.front_distance,
        },
        "measurements": measurements,
        "measurement_errors": measurement_errors,
    }


def _load_injections(
    sequence: SequenceDefinition,
    sequence_path: Path,
    policy: FilesystemPolicy,
) -> dict[str, dict[str, Any]]:
    cache: dict[Path, tuple[SourceSnapshot, tuple[Chromatogram, ...]] | Exception] = {}
    records: dict[str, dict[str, Any]] = {}
    for injection in sequence.injections:
        raw_source = Path(injection.source)
        candidate = (
            raw_source
            if raw_source.is_absolute()
            else sequence_path.parent / raw_source
        )
        try:
            resolved_source = resolve_path(candidate, policy=policy)
        except PathEscapeError:
            raise
        source_record: dict[str, Any] = {
            "path": str(resolved_source),
            "sha256": None,
            "n_bytes": None,
            "chromatogram_id": injection.chromatogram,
        }
        if resolved_source not in cache:
            if not resolved_source.exists():
                cache[resolved_source] = InaccessiblePathError(
                    f"No such injection source: '{resolved_source}'."
                )
            elif not resolved_source.is_file():
                cache[resolved_source] = InaccessiblePathError(
                    f"Not a regular injection source file: '{resolved_source}'."
                )
            else:
                try:
                    cache[resolved_source] = read_chromatograms_with_source(
                        resolved_source
                    )
                except ChromamcpError as exc:
                    cache[resolved_source] = exc
        loaded = cache[resolved_source]
        injection_row: dict[str, Any] = {
            "id": injection.identity,
            "order": injection.order,
            "source": source_record,
            "chromatogram_id": injection.chromatogram,
            "chromatogram": None,
            "replicate_group": injection.replicate_group,
            "roles": list(injection.roles),
            "void_time_min": injection.void_time_min,
            "blank_window": None
            if injection.blank_window is None
            else list(injection.blank_window),
            "peak_windows": [
                {
                    "name": window.name,
                    "left_index": window.left_index,
                    "right_index": window.right_index,
                    "required": window.required,
                }
                for window in injection.peak_windows
            ],
            "status": "complete",
            "reason": None,
            "peaks": {},
            "required_missing": [],
            "optional_missing": [],
        }
        if isinstance(loaded, Exception):
            reason = str(loaded)
            injection_row["status"] = "missing"
            injection_row["reason"] = reason
            injection_row["error_type"] = type(loaded).__name__
            for window in injection.peak_windows:
                row = {
                    "injection_id": injection.identity,
                    "acquisition_order": injection.order,
                    "replicate_group": injection.replicate_group,
                    "roles": list(injection.roles),
                    "peak": window.name,
                    "required": window.required,
                    "chromatogram": None,
                    "window": {
                        "left_index": window.left_index,
                        "right_index": window.right_index,
                        "t_left_min": None,
                        "t_right_min": None,
                    },
                    "source": source_record,
                    "baseline_rule": BaselineRule.LINEAR.value,
                    "status": _VERDICT_NOT_EVALUATED,
                    "reason": reason,
                    "error_type": type(loaded).__name__,
                    "measurements": {},
                    "measurement_errors": {},
                }
                injection_row["peaks"][window.name] = row
                if window.required:
                    injection_row["required_missing"].append(window.name)
                else:
                    injection_row["optional_missing"].append(window.name)
            records[injection.identity] = injection_row
            continue
        snapshot, chromatograms = loaded
        source_record["sha256"] = snapshot.sha256
        source_record["n_bytes"] = snapshot.n_bytes
        matches = [
            channel for channel in chromatograms if channel.id == injection.chromatogram
        ]
        if not matches:
            reason = (
                f"chromatogram id {injection.chromatogram!r} is not present in "
                f"'{snapshot.path}'; available ids are "
                f"{[channel.id for channel in chromatograms]}."
            )
            injection_row["status"] = "missing"
            injection_row["reason"] = reason
            injection_row["error_type"] = "ChannelResolutionError"
            for window in injection.peak_windows:
                row = {
                    "injection_id": injection.identity,
                    "acquisition_order": injection.order,
                    "replicate_group": injection.replicate_group,
                    "roles": list(injection.roles),
                    "peak": window.name,
                    "required": window.required,
                    "chromatogram": None,
                    "window": {
                        "left_index": window.left_index,
                        "right_index": window.right_index,
                        "t_left_min": None,
                        "t_right_min": None,
                    },
                    "source": source_record,
                    "baseline_rule": BaselineRule.LINEAR.value,
                    "status": _VERDICT_NOT_EVALUATED,
                    "reason": reason,
                    "error_type": "ChannelResolutionError",
                    "measurements": {},
                    "measurement_errors": {},
                }
                injection_row["peaks"][window.name] = row
                if window.required:
                    injection_row["required_missing"].append(window.name)
                else:
                    injection_row["optional_missing"].append(window.name)
            records[injection.identity] = injection_row
            continue
        if len(matches) > 1:
            reason = (
                f"chromatogram id {injection.chromatogram!r} is duplicated in "
                f"'{snapshot.path}'; the peak assignment is ambiguous."
            )
            injection_row["status"] = "incomplete"
            injection_row["reason"] = reason
            injection_row["error_type"] = "SequenceError"
            for window in injection.peak_windows:
                row = {
                    "injection_id": injection.identity,
                    "acquisition_order": injection.order,
                    "replicate_group": injection.replicate_group,
                    "roles": list(injection.roles),
                    "peak": window.name,
                    "required": window.required,
                    "chromatogram": None,
                    "window": {
                        "left_index": window.left_index,
                        "right_index": window.right_index,
                        "t_left_min": None,
                        "t_right_min": None,
                    },
                    "source": source_record,
                    "baseline_rule": BaselineRule.LINEAR.value,
                    "status": _VERDICT_NOT_EVALUATED,
                    "reason": reason,
                    "error_type": "SequenceError",
                    "measurements": {},
                    "measurement_errors": {},
                }
                injection_row["peaks"][window.name] = row
                if window.required:
                    injection_row["required_missing"].append(window.name)
                else:
                    injection_row["optional_missing"].append(window.name)
            records[injection.identity] = injection_row
            continue
        chromatogram = matches[0]
        channel_metadata = _chromatogram_metadata(chromatogram)
        injection_row["chromatogram"] = channel_metadata
        eligibility = chromatogram.measurement_eligibility
        if not eligibility.eligible:
            reason = (
                f"chromatogram '{chromatogram.id}' ({chromatogram.kind.value}) is "
                f"{eligibility.status} for chromatographic peak measurements: "
                f"{eligibility.reason}"
            )
            for window in injection.peak_windows:
                row = {
                    "injection_id": injection.identity,
                    "acquisition_order": injection.order,
                    "replicate_group": injection.replicate_group,
                    "roles": list(injection.roles),
                    "peak": window.name,
                    "required": window.required,
                    "chromatogram": channel_metadata,
                    "window": {
                        "left_index": window.left_index,
                        "right_index": window.right_index,
                        "t_left_min": float(chromatogram.time[window.left_index])
                        if 0 <= window.left_index < chromatogram.n_points
                        else None,
                        "t_right_min": float(chromatogram.time[window.right_index])
                        if 0 <= window.right_index < chromatogram.n_points
                        else None,
                    },
                    "source": source_record,
                    "baseline_rule": BaselineRule.LINEAR.value,
                    "blank_window": None
                    if injection.blank_window is None
                    else {
                        "left_index": injection.blank_window[0],
                        "right_index": injection.blank_window[1],
                    },
                    "status": _VERDICT_NOT_EVALUATED,
                    "reason": reason,
                    "measurements": {},
                    "measurement_errors": {},
                }
                injection_row["peaks"][window.name] = row
                if window.required:
                    injection_row["required_missing"].append(window.name)
                else:
                    injection_row["optional_missing"].append(window.name)
            if injection_row["required_missing"]:
                injection_row["status"] = "incomplete"
                injection_row["reason"] = (
                    "required peak measurement(s) were not evaluated: "
                    f"{injection_row['required_missing']} ({reason})."
                )
            records[injection.identity] = injection_row
            continue
        for window in injection.peak_windows:
            row = _measure_peak(injection, chromatogram, window, snapshot)
            injection_row["peaks"][window.name] = row
            if row["status"] != "measured":
                if window.required:
                    injection_row["required_missing"].append(window.name)
                else:
                    injection_row["optional_missing"].append(window.name)
        if injection_row["required_missing"]:
            injection_row["status"] = "incomplete"
            injection_row["reason"] = (
                "required peak measurement(s) were not evaluated: "
                f"{injection_row['required_missing']}."
            )
        records[injection.identity] = injection_row
    return records


def _role_provenance(
    injection: Injection,
) -> dict[str, Any]:
    return {
        "injection_id": injection.identity,
        "acquisition_order": injection.order,
        "replicate_group": injection.replicate_group,
        "roles": list(injection.roles),
    }


def _evaluate_criterion_injections(
    criterion_index: int,
    criterion: Criterion,
    criteria_file: CriteriaFile,
    criteria_path: Path,
    criteria_sha256: str,
    sequence: SequenceDefinition,
    injection_records: dict[str, dict[str, Any]],
) -> tuple[list[dict[str, Any]], bool]:
    results: list[dict[str, Any]] = []
    selected = [
        injection
        for injection in sequence.injections
        if _injection_roles_match(injection, criterion.on)
    ]
    if not selected:
        results.append(
            _subject_result(
                subject="sequence",
                criterion_index=criterion_index,
                criterion=criterion,
                criteria_file=criteria_file,
                criteria_path=criteria_path,
                criteria_sha256=criteria_sha256,
                verdict=_VERDICT_NOT_EVALUATED,
                reason=(
                    "no injection declares any of the criterion 'on' roles "
                    f"{list(criterion.on)}."
                ),
                provenance={
                    "sequence_id": sequence.identifier,
                    "roles_requested": list(criterion.on),
                },
            )
        )
        return results, True

    def injection_source(
        injection: Injection,
    ) -> dict[str, Any]:
        record = injection_records[injection.identity]
        return {
            "injection": _role_provenance(injection),
            "source": record["source"],
            "chromatogram": record.get("chromatogram"),
            "peak_windows": record["peak_windows"],
        }

    if criterion.metric == "peak_to_valley":
        for injection in selected:
            results.append(
                _subject_result(
                    subject=injection.identity,
                    criterion_index=criterion_index,
                    criterion=criterion,
                    criteria_file=criteria_file,
                    criteria_path=criteria_path,
                    criteria_sha256=criteria_sha256,
                    verdict=_VERDICT_NOT_EVALUATED,
                    reason=(
                        f"{criterion.metric} needs a blank/valley observation "
                        "not defined by named peak windows in this bounded sequence layer."
                    ),
                    provenance=injection_source(injection),
                )
            )
        return results, True

    if criterion.metric in _PAIR_METRICS:
        first_peak, second_peak = criterion.between or ("", "")
        for injection in selected:
            record = injection_records[injection.identity]
            provenance = injection_source(injection)
            first_row = record["peaks"].get(first_peak)
            second_row = record["peaks"].get(second_peak)
            if first_row is None or second_row is None:
                missing = [
                    name
                    for name, row in (
                        (first_peak, first_row),
                        (second_peak, second_row),
                    )
                    if row is None
                ]
                results.append(
                    _subject_result(
                        subject=f"{injection.identity}:{first_peak}|{second_peak}",
                        criterion_index=criterion_index,
                        criterion=criterion,
                        criteria_file=criteria_file,
                        criteria_path=criteria_path,
                        criteria_sha256=criteria_sha256,
                        verdict=_VERDICT_NOT_EVALUATED,
                        reason=(
                            "ambiguous/unresolved peak assignment: named peak(s) "
                            f"{missing} are not defined for this injection."
                        ),
                        peaks=[first_peak, second_peak],
                        provenance=provenance,
                    )
                )
                continue
            if (
                first_row.get("status") != "measured"
                or second_row.get("status") != "measured"
            ):
                results.append(
                    _subject_result(
                        subject=f"{injection.identity}:{first_peak}|{second_peak}",
                        criterion_index=criterion_index,
                        criterion=criterion,
                        criteria_file=criteria_file,
                        criteria_path=criteria_path,
                        criteria_sha256=criteria_sha256,
                        verdict=_VERDICT_NOT_EVALUATED,
                        reason=(
                            "peak measurement unavailable for criterion pair: "
                            f"{first_peak}={first_row.get('reason')}; "
                            f"{second_peak}={second_row.get('reason')}."
                        ),
                        peaks=[first_peak, second_peak],
                        provenance=provenance,
                    )
                )
                continue
            try:
                first_t = float(first_row["measurements"]["retention_time"]["value"])
                second_t = float(second_row["measurements"]["retention_time"]["value"])
                first_w = float(first_row["widths"]["half_min"])
                second_w = float(second_row["widths"]["half_min"])
                if second_t <= first_t:
                    raise SequenceError(
                        "peak elution order conflicts with the criterion's "
                        "'between' order; the pair is not silently swapped."
                    )
                if criterion.metric == "resolution":
                    metric_result = resolution(
                        first_apex_time=first_t,
                        first_half_height_width=first_w,
                        second_apex_time=second_t,
                        second_half_height_width=second_w,
                    )
                else:
                    if injection.void_time_min is None:
                        raise MetricInputError(
                            "selectivity needs void_time_min, which is not supplied."
                        )
                    metric_result = selectivity(
                        first_apex_time=first_t,
                        second_apex_time=second_t,
                        void_time=injection.void_time_min,
                    )
                metric = _metric_dict(metric_result)
                verdict = _verdict(metric_result.value, criterion)
                results.append(
                    _subject_result(
                        subject=f"{injection.identity}:{first_peak}|{second_peak}",
                        criterion_index=criterion_index,
                        criterion=criterion,
                        criteria_file=criteria_file,
                        criteria_path=criteria_path,
                        criteria_sha256=criteria_sha256,
                        verdict=verdict,
                        metric=metric,
                        peaks=[first_peak, second_peak],
                        provenance=provenance,
                        observed_value=metric_result.value,
                        observed_unit=metric_result.unit,
                    )
                )
            except ChromamcpError as exc:
                results.append(
                    _subject_result(
                        subject=f"{injection.identity}:{first_peak}|{second_peak}",
                        criterion_index=criterion_index,
                        criterion=criterion,
                        criteria_file=criteria_file,
                        criteria_path=criteria_path,
                        criteria_sha256=criteria_sha256,
                        verdict=_VERDICT_NOT_EVALUATED,
                        reason=str(exc),
                        peaks=[first_peak, second_peak],
                        provenance=provenance,
                    )
                )
        return results, True

    if criterion.metric in _PEAK_METRICS:
        for injection in selected:
            record = injection_records[injection.identity]
            provenance = injection_source(injection)
            for window in injection.peak_windows:
                peak = window.name
                row = record["peaks"].get(peak)
                subject = f"{injection.identity}:{peak}"
                if row is None:
                    results.append(
                        _subject_result(
                            subject=subject,
                            criterion_index=criterion_index,
                            criterion=criterion,
                            criteria_file=criteria_file,
                            criteria_path=criteria_path,
                            criteria_sha256=criteria_sha256,
                            verdict=_VERDICT_NOT_EVALUATED,
                            reason=f"peak {peak!r} is not defined for this injection.",
                            peaks=[peak],
                            provenance=provenance,
                        )
                    )
                    continue
                if row["status"] != "measured":
                    results.append(
                        _subject_result(
                            subject=subject,
                            criterion_index=criterion_index,
                            criterion=criterion,
                            criteria_file=criteria_file,
                            criteria_path=criteria_path,
                            criteria_sha256=criteria_sha256,
                            verdict=_VERDICT_NOT_EVALUATED,
                            reason=(
                                f"measurement unavailable for required/optional "
                                f"measurement {peak!r}: {row.get('reason')}."
                            ),
                            peaks=[peak],
                            provenance=provenance,
                        )
                    )
                    continue
                measurements: dict[str, Any] = row["measurements"]
                measurement = measurements.get(criterion.metric)
                if measurement is None:
                    error = row.get("measurement_errors", {}).get(criterion.metric)
                    results.append(
                        _subject_result(
                            subject=subject,
                            criterion_index=criterion_index,
                            criterion=criterion,
                            criteria_file=criteria_file,
                            criteria_path=criteria_path,
                            criteria_sha256=criteria_sha256,
                            verdict=_VERDICT_NOT_EVALUATED,
                            reason=error
                            or f"{criterion.metric} is not available for peak {peak!r}.",
                            peaks=[peak],
                            provenance=provenance,
                        )
                    )
                    continue
                assert isinstance(measurement, dict)
                value = float(measurement["value"])
                verdict = _verdict(value, criterion)
                results.append(
                    _subject_result(
                        subject=subject,
                        criterion_index=criterion_index,
                        criterion=criterion,
                        criteria_file=criteria_file,
                        criteria_path=criteria_path,
                        criteria_sha256=criteria_sha256,
                        verdict=verdict,
                        metric=measurement,
                        peaks=[peak],
                        provenance=provenance,
                        observed_value=value,
                        observed_unit=str(measurement["unit"]),
                    )
                )
        return results, True

    results.append(
        _subject_result(
            subject="sequence",
            criterion_index=criterion_index,
            criterion=criterion,
            criteria_file=criteria_file,
            criteria_path=criteria_path,
            criteria_sha256=criteria_sha256,
            verdict=_VERDICT_NOT_EVALUATED,
            reason=f"metric {criterion.metric!r} is not evaluated by the sequence layer.",
            provenance={"sequence_id": sequence.identifier},
        )
    )
    return results, True


def _replicate_statistics(
    sequence: SequenceDefinition,
    injection_records: dict[str, dict[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, list[dict[str, Any]]]]:
    statistics: list[dict[str, Any]] = []
    by_group: dict[str, list[dict[str, Any]]] = {}
    for request in sequence.replicate_statistics:
        group_injections = [
            injection
            for injection in sequence.injections
            if injection.replicate_group == request.replicate_group
        ]
        for measurement_name in request.measurements:
            values: list[dict[str, Any]] = []
            units: list[str] = []
            missing: list[str] = []
            for injection in group_injections:
                record = injection_records[injection.identity]
                row = record["peaks"].get(request.peak)
                if record["status"] == "missing":
                    values.append(
                        {
                            "injection_id": injection.identity,
                            "acquisition_order": injection.order,
                            "status": _VERDICT_NOT_EVALUATED,
                            "value": None,
                            "unit": None,
                            "reason": record.get("reason"),
                        }
                    )
                    missing.append(injection.identity)
                    continue
                if row is None:
                    values.append(
                        {
                            "injection_id": injection.identity,
                            "acquisition_order": injection.order,
                            "status": _VERDICT_NOT_EVALUATED,
                            "value": None,
                            "unit": None,
                            "reason": "peak is not defined for this injection.",
                        }
                    )
                    missing.append(injection.identity)
                    continue
                if (
                    row["status"] != "measured"
                    or measurement_name not in row["measurements"]
                ):
                    reason = row.get("reason") or row.get("measurement_errors", {}).get(
                        measurement_name
                    )
                    values.append(
                        {
                            "injection_id": injection.identity,
                            "acquisition_order": injection.order,
                            "status": _VERDICT_NOT_EVALUATED,
                            "value": None,
                            "unit": None,
                            "reason": reason or "measurement unavailable.",
                        }
                    )
                    missing.append(injection.identity)
                    continue
                metric = row["measurements"][measurement_name]
                unit = str(metric["unit"])
                values.append(
                    {
                        "injection_id": injection.identity,
                        "acquisition_order": injection.order,
                        "status": "measured",
                        "value": float(metric["value"]),
                        "unit": unit,
                        "reason": None,
                    }
                )
                units.append(unit)
            provenance = {
                "replicate_group": request.replicate_group,
                "peak": request.peak,
                "measurement": measurement_name,
                "injections": [
                    {
                        "id": injection.identity,
                        "order": injection.order,
                        "source": injection_records[injection.identity]["source"],
                        "chromatogram": injection_records[injection.identity].get(
                            "chromatogram"
                        ),
                    }
                    for injection in group_injections
                ],
                "peak_windows": {
                    injection.identity: injection_records[injection.identity][
                        "peak_windows"
                    ]
                    for injection in group_injections
                },
            }
            stat: dict[str, Any] = {
                "replicate_group": request.replicate_group,
                "peak": request.peak,
                "measurement": measurement_name,
                "n_injections_defined": len(group_injections),
                "n_values": len(group_injections) - len(missing),
                "values": values,
                "unit": units[0] if units and len(set(units)) == 1 else None,
                "status": "measured",
                "reason": None,
                "mean": None,
                "sample_sd": None,
                "rsd_percent": None,
                "rsd_unit": "%",
                "formula_id": "rsd_replicates",
                "estimator_fixture_tolerance": None,
                "provenance": provenance,
            }
            if missing:
                stat["status"] = _VERDICT_NOT_EVALUATED
                stat["reason"] = (
                    "missing measurement(s) in replicate group; observations are "
                    f"not substituted or dropped (missing injections: {missing})."
                )
            elif len(set(units)) > 1:
                stat["status"] = _VERDICT_NOT_EVALUATED
                stat["reason"] = (
                    f"incompatible units across replicate group: {sorted(set(units))}."
                )
            elif len(group_injections) < 2:
                stat["status"] = _VERDICT_NOT_EVALUATED
                stat["reason"] = (
                    "insufficient replicates for sample standard deviation (n < 2)."
                )
            else:
                numbers = [
                    float(item["value"]) for item in values if item["value"] is not None
                ]
                try:
                    if not all(math.isfinite(value) for value in numbers):
                        raise ValueError("non-finite replicate value")
                    mean = math.fsum(numbers) / len(numbers)
                    variance = math.fsum((value - mean) ** 2 for value in numbers) / (
                        len(numbers) - 1
                    )
                    sample_sd = math.sqrt(variance)
                except (OverflowError, ValueError):
                    stat["status"] = _VERDICT_NOT_EVALUATED
                    stat["reason"] = (
                        "replicate statistic arithmetic overflowed float64 or "
                        "encountered a non-finite value."
                    )
                else:
                    if not (math.isfinite(mean) and math.isfinite(sample_sd)):
                        stat["status"] = _VERDICT_NOT_EVALUATED
                        stat["reason"] = (
                            "replicate statistic arithmetic produced a non-finite value."
                        )
                    else:
                        try:
                            rsd = rsd_replicates(numbers)
                        except ChromamcpError as exc:
                            stat["status"] = _VERDICT_NOT_EVALUATED
                            stat["reason"] = str(exc)
                        else:
                            stat["mean"] = mean
                            stat["sample_sd"] = sample_sd
                            stat["rsd_percent"] = rsd.value
                            stat["formula_id"] = rsd.formula_id
                            stat["estimator_fixture_tolerance"] = (
                                None
                                if rsd.estimator_fixture_tolerance is None
                                else asdict(rsd.estimator_fixture_tolerance)
                            )
            statistics.append(stat)
            by_group.setdefault(request.replicate_group, []).append(stat)
    return statistics, by_group


def _evaluate_replicate_criteria(
    criterion_index: int,
    criterion: Criterion,
    criteria_file: CriteriaFile,
    criteria_path: Path,
    criteria_sha256: str,
    sequence: SequenceDefinition,
    replicate_statistics: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    if not replicate_statistics:
        results.append(
            _subject_result(
                subject="sequence",
                criterion_index=criterion_index,
                criterion=criterion,
                criteria_file=criteria_file,
                criteria_path=criteria_path,
                criteria_sha256=criteria_sha256,
                verdict=_VERDICT_NOT_EVALUATED,
                reason=(
                    "no replicate statistics are requested in the sequence definition."
                ),
                provenance={"sequence_id": sequence.identifier},
            )
        )
        return results
    selected_stats: list[dict[str, Any]] = []
    for stat in replicate_statistics:
        group_name = str(stat["replicate_group"])
        group_injections = [
            injection
            for injection in sequence.injections
            if injection.replicate_group == group_name
        ]
        if criterion.on and not all(
            _injection_roles_match(injection, criterion.on)
            for injection in group_injections
        ):
            continue
        selected_stats.append(stat)
    if not selected_stats:
        results.append(
            _subject_result(
                subject="sequence",
                criterion_index=criterion_index,
                criterion=criterion,
                criteria_file=criteria_file,
                criteria_path=criteria_path,
                criteria_sha256=criteria_sha256,
                verdict=_VERDICT_NOT_EVALUATED,
                reason=(
                    "no requested replicate statistic belongs to a group with "
                    f"injection roles matching criterion 'on' {list(criterion.on)}."
                ),
                provenance={"sequence_id": sequence.identifier},
            )
        )
        return results
    assert criterion.n is not None
    for stat in selected_stats:
        subject = f"{stat['replicate_group']}:{stat['peak']}:{stat['measurement']}"
        if stat["status"] != "measured":
            results.append(
                _subject_result(
                    subject=subject,
                    criterion_index=criterion_index,
                    criterion=criterion,
                    criteria_file=criteria_file,
                    criteria_path=criteria_path,
                    criteria_sha256=criteria_sha256,
                    verdict=_VERDICT_NOT_EVALUATED,
                    reason=str(stat["reason"]),
                    peaks=[str(stat["peak"])],
                    provenance=stat["provenance"],
                )
            )
            continue
        n_values = int(stat["n_values"])
        if n_values < criterion.n:
            results.append(
                _subject_result(
                    subject=subject,
                    criterion_index=criterion_index,
                    criterion=criterion,
                    criteria_file=criteria_file,
                    criteria_path=criteria_path,
                    criteria_sha256=criteria_sha256,
                    verdict=_VERDICT_NOT_EVALUATED,
                    reason=(
                        f"insufficient replicates: criterion requires n>={criterion.n}, "
                        f"group {stat['replicate_group']!r} supplies {n_values}."
                    ),
                    peaks=[str(stat["peak"])],
                    provenance=stat["provenance"],
                )
            )
            continue
        value = float(stat["rsd_percent"])
        metric = {
            "value": value,
            "unit": "%",
            "formula_id": stat["formula_id"],
            "estimator_fixture_tolerance": stat["estimator_fixture_tolerance"],
        }
        verdict = _verdict(value, criterion)
        results.append(
            _subject_result(
                subject=subject,
                criterion_index=criterion_index,
                criterion=criterion,
                criteria_file=criteria_file,
                criteria_path=criteria_path,
                criteria_sha256=criteria_sha256,
                verdict=verdict,
                metric=metric,
                peaks=[str(stat["peak"])],
                provenance={
                    **stat["provenance"],
                    "n_values": n_values,
                    "required_n": criterion.n,
                },
                observed_value=value,
                observed_unit="%",
            )
        )
    return results


def evaluate_sequence(
    sequence_path: str | Path,
    criteria_path: str | Path,
    *,
    policy: FilesystemPolicy | None = None,
) -> dict[str, Any]:
    """Evaluate one explicit sequence definition against one criteria file."""
    effective_policy = policy if policy is not None else policy_from_env()
    resolved_sequence = resolve_path(sequence_path, policy=effective_policy)
    resolved_criteria = resolve_path(criteria_path, policy=effective_policy)
    sequence_text, sequence_sha = _read_text_hashed(resolved_sequence)
    criteria_text, criteria_sha = _read_text_hashed(resolved_criteria)
    sequence = parse_sequence(sequence_text)
    criteria = parse_criteria(criteria_text)
    if sequence.criteria_identifier != criteria.identifier:
        raise CriteriaError(
            f"sequence {sequence.identifier!r} names criteria "
            f"{sequence.criteria_identifier!r}, but criteria file "
            f"'{resolved_criteria}' declares {criteria.identifier!r}."
        )
    injection_records = _load_injections(sequence, resolved_sequence, effective_policy)
    replicate_statistics, _by_group = _replicate_statistics(sequence, injection_records)
    criteria_evaluations: list[dict[str, Any]] = []
    for index, criterion in enumerate(criteria.limits):
        if criterion.metric == "rsd_replicates":
            criteria_evaluations.extend(
                _evaluate_replicate_criteria(
                    index,
                    criterion,
                    criteria,
                    resolved_criteria,
                    criteria_sha,
                    sequence,
                    replicate_statistics,
                )
            )
        else:
            rows, _handled = _evaluate_criterion_injections(
                index,
                criterion,
                criteria,
                resolved_criteria,
                criteria_sha,
                sequence,
                injection_records,
            )
            criteria_evaluations.extend(rows)
    verdict_counts = {
        _VERDICT_PASS: sum(
            1 for row in criteria_evaluations if row["verdict"] == _VERDICT_PASS
        ),
        _VERDICT_FLAG: sum(
            1 for row in criteria_evaluations if row["verdict"] == _VERDICT_FLAG
        ),
        _VERDICT_NOT_EVALUATED: sum(
            1
            for row in criteria_evaluations
            if row["verdict"] == _VERDICT_NOT_EVALUATED
        ),
    }
    injections = [
        injection_records[injection.identity] for injection in sequence.injections
    ]
    sources = []
    seen_sources: set[tuple[str | None, str | None]] = set()
    for row in injections:
        source = row["source"]
        key = (source["path"], source["sha256"])
        if key not in seen_sources:
            seen_sources.add(key)
            sources.append(dict(source))
    provenance = {
        "operation": {
            "tool": "assess_sequence",
            "arguments": {
                "reference": str(resolved_sequence),
                "criteria_path": str(resolved_criteria),
            },
        },
        "sequence": {
            "path": str(resolved_sequence),
            "sha256": sequence_sha,
            "identifier": sequence.identifier,
            "method": sequence.method,
        },
        "criteria": {
            "path": str(resolved_criteria),
            "sha256": criteria_sha,
            "identifier": criteria.identifier,
            "source": criteria.source,
        },
        "sources": sources,
        "library_versions": asdict(library_versions()),
        "measurement_uncertainty": "not-evaluated",
        "measurement_convention": _MEASUREMENT_CONVENTION,
        "verdict_vocabulary": {
            "pass": "observed unrounded value meets the laboratory-supplied limit",
            "flag": "observed unrounded value is outside the laboratory-supplied limit",
            "not-evaluated": "value could not be evaluated; reason recorded",
        },
    }
    return {
        "schema_version": EVIDENCE_SCHEMA_VERSION,
        "sequence": {
            "identifier": sequence.identifier,
            "method": sequence.method,
            "criteria_identifier": sequence.criteria_identifier,
            "sequence_file": str(resolved_sequence),
            "sequence_sha256": sequence_sha,
        },
        "criteria": {
            "identifier": criteria.identifier,
            "source": criteria.source,
            "path": str(resolved_criteria),
            "sha256": criteria_sha,
            "applies_to": {
                "technique": criteria.applies_to.technique,
                "detection": criteria.applies_to.detection,
            },
        },
        "injections": injections,
        "replicate_statistics": replicate_statistics,
        "criteria_evaluations": criteria_evaluations,
        "summary": {
            "injections_total": len(injections),
            "injections_complete": sum(
                1 for row in injections if row["status"] == "complete"
            ),
            "injections_incomplete": sum(
                1 for row in injections if row["status"] == "incomplete"
            ),
            "injections_missing": sum(
                1 for row in injections if row["status"] == "missing"
            ),
            "replicate_statistics_total": len(replicate_statistics),
            "replicate_statistics_measured": sum(
                1 for row in replicate_statistics if row["status"] == "measured"
            ),
            "replicate_statistics_not_evaluated": sum(
                1 for row in replicate_statistics if row["status"] != "measured"
            ),
            "criteria_evaluations_total": len(criteria_evaluations),
            "pass": verdict_counts[_VERDICT_PASS],
            "flag": verdict_counts[_VERDICT_FLAG],
            "not_evaluated": verdict_counts[_VERDICT_NOT_EVALUATED],
        },
        "provenance": provenance,
    }
