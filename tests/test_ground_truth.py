"""W4 tests — the ground-truth suite.

For each panel metric this compares the package's working-rate estimator (W2/W3)
against an **estimator-level expected value** computed by an independent route
(``tests.synthetic.measure``) on a dense trace, on a **noisy** fixture, at the
two working rates.  The tolerance is the derived, recorded one from
``TOLERANCES.md`` — never a value chosen to make the test pass.

It also checks intensity scaling, time shifts, time-unit scaling and sampling-rate
stability. The time-shift docstring below preserves an unresolved private-brief
discrepancy; the available [metric register](../SOURCES.md#metric-register) states the equations.
"""

from __future__ import annotations

import math

import numpy as np
import pytest
from numpy.typing import NDArray

from chromamcp.geometry import find_apex, five_percent_width, half_height_width
from chromamcp.metrics import (
    peak_area,
    peak_height,
    plate_number,
    resolution,
    symmetry_factor,
)
from tests.synthetic import fixtures
from tests.synthetic.derive_tolerances import Residual, experiment, report, residuals

_RATES = [fixtures.RATE_COARSE, fixtures.RATE_FINE]
_BASELINE = fixtures.BASELINE


def _relative(expected: float, actual: float) -> float:
    return abs(actual - expected) / abs(expected)


def _sharpness_metrics(
    trace: tuple[NDArray[np.float64], NDArray[np.float64]],
) -> dict[str, float]:
    """``N`` and the height, measured on *trace* with the package's own W2/W3."""
    time, intensity = trace
    apex = find_apex(time, intensity)
    width = half_height_width(time, intensity, baseline=_BASELINE, apex=apex)
    return {
        "N": plate_number(apex_time=apex.time, half_height_width=width.width).value,
        "height": peak_height(
            apex_intensity=apex.intensity, baseline_at_apex=0.0
        ).value,
    }


def _symmetry_at(time: NDArray[np.float64], intensity: NDArray[np.float64]) -> float:
    width = five_percent_width(time, intensity, baseline=_BASELINE)
    return symmetry_factor(
        width_at_5pct=width.width, front_distance_at_5pct=width.front_distance
    ).value


def _resolution_at(
    time: NDArray[np.float64], intensity: NDArray[np.float64], midpoint: float
) -> float:
    middle = int(np.searchsorted(time, midpoint))
    first = find_apex(time, intensity, left_index=0, right_index=middle - 1)
    second = find_apex(time, intensity, left_index=middle, right_index=len(time) - 1)
    width_1 = half_height_width(time, intensity, baseline=_BASELINE, apex=first)
    width_2 = half_height_width(time, intensity, baseline=_BASELINE, apex=second)
    return resolution(
        first_apex_time=first.time,
        first_half_height_width=width_1.width,
        second_apex_time=second.time,
        second_half_height_width=width_2.width,
    ).value


# --- full eight-seed, two-rate estimator disagreement experiment ------------
@pytest.mark.parametrize("step", _RATES)
@pytest.mark.parametrize("seed", fixtures.SEEDS)
def test_all_metrics_recover_independent_expectations(step: float, seed: int) -> None:
    """Expected equations do not call the production panel under test."""
    comparisons = residuals(step, seed)
    assert {row.metric_id for row in comparisons} == set(fixtures.TOLERANCE)
    for row in comparisons:
        assert row.relative <= fixtures.TOLERANCE[row.metric_id], row


def test_full_experiment_preserves_the_recorded_margin() -> None:
    rows = experiment()
    assert len(rows) == 2 * (8 + 1) * len(fixtures.TOLERANCE)
    for metric_id, reference in fixtures.TOLERANCE.items():
        noisy = [
            row for row in rows if row.metric_id == metric_id and row.seed is not None
        ]
        assert len(noisy) == 16
        if metric_id == "rsd_replicates":
            # Historical floor, not an output of the residual-times-margin recipe.
            assert max(row.relative for row in noisy) == 0.0
        else:
            assert 2 * max(row.relative for row in noisy) <= reference


# Portable evidence-verification contract.  The checked artifact is serialised
# deterministically from the reference environment, but near-zero noiseless
# residuals and the last printed digit of rounded values can move by a few ULPs
# across platforms/libm/BLAS builds.  These tolerances cover that floating-point
# variation; the scientific acceptance bounds are enforced separately on the
# unrounded Residual.relative values.
_EVIDENCE_REL_TOL = 2.0e-6
_EVIDENCE_NOISELESS_ABS_TOL = 1.0e-9
_EVIDENCE_NOISY_ABS_TOL = 1.0e-12


def _evidence_cells(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def _evidence_number_matches(
    actual: float,
    recorded_text: str,
    *,
    rel_tol: float,
    abs_tol: float,
    where: str,
) -> None:
    recorded = float(recorded_text)
    if recorded == 0.0:
        assert actual == 0.0, f"{where}: expected exact zero, got {actual!r}"
        return
    assert math.isclose(actual, recorded, rel_tol=rel_tol, abs_tol=abs_tol), (
        f"{where}: computed {actual!r} differs from recorded {recorded!r} "
        f"(rel_tol={rel_tol}, abs_tol={abs_tol})"
    )


def test_checked_evidence_is_the_full_experiment_replay() -> None:
    from pathlib import Path

    path = Path(__file__).parent / "synthetic" / "tolerance-evidence.md"
    assert path.is_file(), "the complete experiment needs its checked evidence artifact"
    recorded = path.read_text(encoding="utf-8")
    computed = report()
    recorded_lines = recorded.splitlines()
    computed_lines = computed.splitlines()
    header_line = (
        "| Metric | Noiseless maximum | Noisy maximum | 2x noisy maximum | "
        "Worst rate | Worst seed | Historical reference bound |"
    )
    assert recorded.endswith("\n")
    assert header_line in recorded_lines
    header_index = recorded_lines.index(header_line)
    assert recorded_lines[: header_index + 2] == computed_lines[: header_index + 2]
    recorded_rows = recorded_lines[header_index + 2 :]
    computed_rows = computed_lines[header_index + 2 :]
    assert len(recorded_rows) == len(computed_rows) == len(fixtures.TOLERANCE)
    for recorded_line, computed_line in zip(recorded_rows, computed_rows, strict=True):
        recorded_cells = _evidence_cells(recorded_line)
        computed_cells = _evidence_cells(computed_line)
        assert len(recorded_cells) == len(computed_cells) == 7
        metric_id = recorded_cells[0]
        assert metric_id == computed_cells[0]
        assert metric_id in fixtures.TOLERANCE
        # Structure, metric order, winning rate/seed, and the historical bound
        # are exact; only the floating-point statistics use the portable bounds.
        assert recorded_cells[4:7] == computed_cells[4:7]
        if metric_id == "rsd_replicates":
            # The fixed positive-response vector has no platform-dependent route.
            assert recorded_cells[1:4] == computed_cells[1:4]
            assert recorded_cells[1:3] == ["0.000000e+00", "0.000000e+00"]
            assert recorded_cells[3] == "not-derived"
            continue
        _evidence_number_matches(
            float(computed_cells[1]),
            recorded_cells[1],
            rel_tol=_EVIDENCE_REL_TOL,
            abs_tol=_EVIDENCE_NOISELESS_ABS_TOL,
            where=f"{metric_id} noiseless maximum",
        )
        _evidence_number_matches(
            float(computed_cells[2]),
            recorded_cells[2],
            rel_tol=_EVIDENCE_REL_TOL,
            abs_tol=_EVIDENCE_NOISY_ABS_TOL,
            where=f"{metric_id} noisy maximum",
        )
        if recorded_cells[3] == "not-derived":
            assert computed_cells[3] == "not-derived"
        else:
            _evidence_number_matches(
                float(computed_cells[3]),
                recorded_cells[3],
                rel_tol=_EVIDENCE_REL_TOL,
                abs_tol=_EVIDENCE_NOISY_ABS_TOL,
                where=f"{metric_id} 2x noisy maximum",
            )


def test_evidence_report_serialisation_is_deterministic() -> None:
    from tests.synthetic import derive_tolerances as replay

    first = report()
    replay.experiment.cache_clear()
    replay.dense_expectations.cache_clear()
    assert report() == first


def test_relative_error_at_zero_expected_value_is_refused() -> None:
    with pytest.raises(ValueError, match="undefined at zero expected"):
        _ = Residual("peak_height", 0.002, 20261011, 0.0, 0.0).relative


# --- property tests: scaling, shifts and sampling-rate stability -------------
def test_intensity_scaling_leaves_shape_metrics_unchanged() -> None:
    time, intensity = fixtures.single_gaussian(fixtures.RATE_FINE)
    scaled = _sharpness_metrics((time, intensity * 10.0))
    base = _sharpness_metrics((time, intensity))
    assert scaled["N"] == pytest.approx(base["N"], rel=1e-9)
    assert scaled["height"] == pytest.approx(10.0 * base["height"], rel=1e-9)

    time_d, intensity_d = fixtures.single_gaussian(fixtures.DENSE)
    base_area = peak_area(
        time_d,
        intensity_d,
        baseline=_BASELINE,
        left_index=0,
        right_index=len(time_d) - 1,
    ).value
    scaled_area = peak_area(
        time_d,
        intensity_d * 10.0,
        baseline=_BASELINE,
        left_index=0,
        right_index=len(time_d) - 1,
    ).value
    assert scaled_area == pytest.approx(10.0 * base_area, rel=1e-9)


def test_intensity_scaling_leaves_symmetry_factor_unchanged() -> None:
    time, intensity = fixtures.tailing(fixtures.RATE_FINE)
    assert _symmetry_at(time, intensity * 10.0) == pytest.approx(
        _symmetry_at(time, intensity), rel=1e-9
    )


def test_time_shift_moves_retention_time_but_not_shape_ratios() -> None:
    """A constant time offset moves tR but leaves the shape ratios unchanged.

    The plate number is **not** in this set: ``N = 5.54 (tR / w½)²`` contains the
    absolute retention time, so shifting the origin changes ``N``.  That
    was recorded as diverging from a private milestone brief that listed ``N``
    among shift-invariant metrics. That brief is not distributed, so its exact
    requirement cannot be checked here. The available equation is in
    [the register](../SOURCES.md#metric-register). Per ``AGENTS.md`` §10 this remains a finding,
    not silently resolved.  ``Rs`` and the symmetry factor are ratios of widths
    only, and are shift-invariant.
    """
    shift = 0.1
    time, intensity = fixtures.single_gaussian(fixtures.RATE_COARSE)
    apex = find_apex(time, intensity)
    assert find_apex(time + shift, intensity).time == pytest.approx(
        apex.time + shift, abs=1e-12
    )

    time_t, intensity_t = fixtures.tailing(fixtures.RATE_FINE)
    assert _symmetry_at(time_t + shift, intensity_t) == pytest.approx(
        _symmetry_at(time_t, intensity_t), rel=1e-9
    )

    midpoint = fixtures.separated_midpoint()
    time_p, intensity_p = fixtures.separated_pair(fixtures.RATE_FINE)
    assert _resolution_at(
        time_p + shift, intensity_p, midpoint + shift
    ) == pytest.approx(_resolution_at(time_p, intensity_p, midpoint), rel=1e-9)


def test_time_unit_scaling_leaves_plate_number_and_resolution_unchanged() -> None:
    time, intensity = fixtures.single_gaussian(fixtures.RATE_FINE)
    factor = 60.0
    base = _sharpness_metrics((time, intensity))
    rescaled = _sharpness_metrics((time * factor, intensity))
    assert rescaled["N"] == pytest.approx(base["N"], rel=1e-9)

    midpoint = fixtures.separated_midpoint()
    time_p, intensity_p = fixtures.separated_pair(fixtures.RATE_FINE)
    assert _resolution_at(
        time_p * factor, intensity_p, midpoint * factor
    ) == pytest.approx(_resolution_at(time_p, intensity_p, midpoint), rel=1e-9)


def test_plate_number_is_stable_across_the_two_sampling_rates() -> None:
    coarse = _sharpness_metrics(fixtures.single_gaussian(fixtures.RATE_COARSE))["N"]
    fine = _sharpness_metrics(fixtures.single_gaussian(fixtures.RATE_FINE))["N"]
    assert _relative(coarse, fine) <= fixtures.TOLERANCE["plate_number"]
