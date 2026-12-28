"""Independent robustness and refusal checks for geometry and panel metrics."""

from __future__ import annotations

import numpy as np
import pytest
from numpy.typing import NDArray

from chromamcp.errors import MetricInputError, PeakGeometryError
from chromamcp.geometry import (
    Apex,
    Baseline,
    BaselineRule,
    find_apex,
    half_height_width,
    resolve_baseline,
    width_at_height,
)
from chromamcp.metrics import (
    capacity_factor,
    peak_area,
    peak_to_valley,
    plate_number,
    resolution,
    rsd_replicates,
    selectivity,
    signal_to_noise,
    symmetry_factor,
)
from tests.independent import reference as ref


def _gaussian_grid(
    start: float = 0.6, stop: float = 1.4, step: float = 0.001
) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    time = ref.regular_grid(start, stop, step)
    intensity = ref.gaussian_profile(time, center=1.0, sigma=0.05, height=1.0)
    return time, intensity


def test_empty_and_flat_traces_have_no_defined_apex() -> None:
    with pytest.raises(PeakGeometryError, match="empty"):
        find_apex(np.asarray([], dtype=np.float64), np.asarray([], dtype=np.float64))
    flat_time = np.arange(5, dtype=np.float64)
    flat_intensity = np.full(5, 3.0, dtype=np.float64)
    with pytest.raises(PeakGeometryError, match=r"constant|flat|maximum"):
        find_apex(flat_time, flat_intensity)
    with pytest.raises(PeakGeometryError):
        half_height_width(
            flat_time,
            flat_intensity,
            baseline=Baseline.constant(0.0),
        )


@pytest.mark.parametrize("plateau_length", [3, 4])
def test_flat_topped_plateau_longer_than_two_samples_is_refused(
    plateau_length: int,
) -> None:
    time = np.arange(plateau_length + 2, dtype=np.float64)
    intensity = np.concatenate(
        (
            np.asarray([0.0], dtype=np.float64),
            np.ones(plateau_length, dtype=np.float64),
            np.asarray([0.0], dtype=np.float64),
        )
    )
    with pytest.raises(PeakGeometryError, match=r"flat|plateau|maximum"):
        find_apex(time, intensity)


def test_a_two_sample_tie_remains_an_interpolable_between_sample_apex() -> None:
    time = np.asarray([0.0, 1.0, 2.0, 3.0], dtype=np.float64)
    intensity = np.asarray([0.0, 1.0, 1.0, 0.0], dtype=np.float64)
    apex = find_apex(time, intensity)
    assert apex.interpolated is True
    assert apex.index == 1
    assert 1.0 < apex.time < 2.0
    assert apex.intensity > 1.0


def test_interpolated_apex_crossings_use_bracketing_samples() -> None:
    baseline = Baseline.constant(0.0)

    # The parabolic vertex (1.5, 1.125) lies to the right of indexed sample 1.
    # Half of its height is 0.5625; the independent piecewise-linear sample
    # crossings are t = 0.5625 on [0, 1] and t = 2.4375 on [2, 3].
    time = np.asarray([0.0, 1.0, 2.0, 3.0], dtype=np.float64)
    intensity = np.asarray([0.0, 1.0, 1.0, 0.0], dtype=np.float64)
    apex = find_apex(time, intensity)
    assert apex.interpolated is True
    assert apex.index == 1
    assert apex.time == pytest.approx(1.5)
    assert apex.intensity == pytest.approx(1.125)
    width = half_height_width(time, intensity, baseline=baseline, apex=apex)
    assert width.left_time == pytest.approx(0.5625, rel=1e-12)
    assert width.right_time == pytest.approx(2.4375, rel=1e-12)
    assert width.width == pytest.approx(1.875, rel=1e-12)

    # The parabolic vertex (1.6, 1.08) lies to the left of indexed sample 2.
    # Half of its height is 0.54; the independent sample crossings are
    # t = 0.6 on [0, 1] and t = 2 + 23/45 on [2, 3].
    left_time = np.asarray([0.0, 1.0, 2.0, 3.0, 4.0], dtype=np.float64)
    left_intensity = np.asarray([0.0, 0.9, 1.0, 0.1, 0.0], dtype=np.float64)
    left_apex = find_apex(left_time, left_intensity)
    assert left_apex.interpolated is True
    assert left_apex.index == 2
    assert left_apex.time == pytest.approx(1.6, rel=1e-12)
    assert left_apex.intensity == pytest.approx(1.08, rel=1e-12)
    left_width = half_height_width(
        left_time, left_intensity, baseline=baseline, apex=left_apex
    )
    assert left_width.left_time == pytest.approx(0.6, rel=1e-12)
    assert left_width.right_time == pytest.approx(2.0 + 23.0 / 45.0, rel=1e-12)
    assert left_width.width == pytest.approx(86.0 / 45.0, rel=1e-12)


def test_separated_equal_maxima_and_tangent_skim_are_refused() -> None:
    time = np.arange(5, dtype=np.float64)
    intensity = np.asarray([0.0, 1.0, 0.0, 1.0, 0.0], dtype=np.float64)
    with pytest.raises(PeakGeometryError, match="separated"):
        find_apex(time, intensity)
    with pytest.raises(PeakGeometryError, match="TANGENT_SKIM"):
        resolve_baseline(
            BaselineRule.TANGENT_SKIM,
            np.asarray([0.0, 1.0, 2.0], dtype=np.float64),
            np.asarray([1.0, 2.0, 3.0], dtype=np.float64),
            left_index=0,
            right_index=2,
        )


def test_non_finite_baselines_and_anchor_arithmetic_are_refused() -> None:
    for intercept, slope in (
        (float("nan"), 0.0),
        (0.0, float("nan")),
        (float("inf"), 0.0),
        (0.0, float("-inf")),
    ):
        with pytest.raises(PeakGeometryError):
            Baseline(intercept, slope)
    with pytest.raises(PeakGeometryError):
        Baseline.through(0.0, 0.0, 1.0, float("nan"))
    with pytest.raises(PeakGeometryError):
        Baseline.through(0.0, 0.0, 1.0, float("inf"))
    with pytest.raises(PeakGeometryError):
        # Slope arithmetic overflows to a non-finite line coefficient.
        Baseline.through(0.0, 1.0e308, 1.0e-300, 0.0)
    with pytest.raises(PeakGeometryError, match="baseline evaluation"):
        Baseline(1.0e308, 1.0e308).value(1.0)
    with pytest.raises(PeakGeometryError, match="baseline evaluation"):
        Baseline(-1.0e308, -1.0e308).values(
            np.asarray([0.0, 1.0, 2.0], dtype=np.float64)
        )

    time, intensity = _gaussian_grid()
    intensity[0] = float("nan")
    with pytest.raises(PeakGeometryError):
        resolve_baseline(
            BaselineRule.LINEAR,
            time,
            intensity,
            left_index=0,
            right_index=int(time.size) - 1,
        )


def test_geometry_refuses_overflowing_apex_and_width_arithmetic() -> None:
    time = np.asarray([0.0, 1.0, 2.0], dtype=np.float64)
    with pytest.raises(PeakGeometryError, match="parabolic interpolation"):
        find_apex(
            time,
            np.asarray([-5.0e307, 1.0e308, -5.0e307], dtype=np.float64),
            baseline=Baseline.constant(0.0),
        )
    with pytest.raises(PeakGeometryError, match="baseline subtraction"):
        find_apex(
            time,
            np.asarray([0.0, 1.0e308, 0.0], dtype=np.float64),
            baseline=Baseline.constant(-1.0e308),
        )
    with pytest.raises(PeakGeometryError, match="baseline evaluation"):
        find_apex(
            time,
            np.asarray([0.0, 1.0, 0.0], dtype=np.float64),
            baseline=Baseline(-1.0e308, -1.0e308),
        )

    with pytest.raises(PeakGeometryError, match="peak height"):
        width_at_height(
            time,
            np.asarray([0.0, 1.0, 0.0], dtype=np.float64),
            fraction=0.5,
            baseline=Baseline.constant(-1.0e308),
            apex=Apex(index=1, time=1.0, intensity=1.0e308, interpolated=False),
        )

    wide_time = np.asarray([-1.0e308, 0.0, 1.0e308], dtype=np.float64)
    wide_intensity = np.asarray([-1.0e308, 1.0e308, -1.0e308], dtype=np.float64)
    with pytest.raises(PeakGeometryError, match="non-finite span"):
        width_at_height(
            wide_time,
            wide_intensity,
            fraction=0.5,
            baseline=Baseline.constant(0.0),
            apex=Apex(index=1, time=0.0, intensity=1.0e308, interpolated=False),
        )

    with pytest.raises(MetricInputError, match="baseline is non-finite"):
        peak_area(
            time,
            np.asarray([0.0, 1.0, 0.0], dtype=np.float64),
            baseline=Baseline(-1.0e308, -1.0e308),
            left_index=0,
            right_index=2,
        )


@pytest.mark.parametrize(
    "apex",
    [
        Apex(index=3, time=1.0, intensity=1.0, interpolated=False),
        Apex(index=-1, time=1.0, intensity=1.0, interpolated=False),
        Apex(index=1, time=float("nan"), intensity=1.0, interpolated=False),
        Apex(index=1, time=1.0, intensity=float("inf"), interpolated=False),
    ],
)
def test_width_at_height_validates_a_supplied_apex(apex: Apex) -> None:
    time = np.asarray([0.0, 1.0, 2.0], dtype=np.float64)
    intensity = np.asarray([0.0, 1.0, 0.0], dtype=np.float64)
    with pytest.raises(PeakGeometryError):
        width_at_height(
            time,
            intensity,
            fraction=0.5,
            baseline=Baseline.constant(0.0),
            apex=apex,
        )


def test_supplied_non_interpolated_apex_must_describe_this_trace() -> None:
    time = np.asarray([0.0, 1.0, 2.0], dtype=np.float64)
    intensity = np.asarray([0.0, 1.0, 0.0], dtype=np.float64)
    baseline = Baseline.constant(0.0)

    # Independently, the half-height crossings of this triangular trace are
    # halfway from the apex sample to each zero-valued neighbour: 0.5 and 1.5.
    expected_left = 0.5
    expected_right = 1.5
    expected_width = expected_right - expected_left
    width = half_height_width(
        time,
        intensity,
        baseline=baseline,
        apex=Apex(index=1, time=1.0, intensity=1.0, interpolated=False),
    )
    assert width.left_time == expected_left
    assert width.right_time == expected_right
    assert width.width == expected_width

    with pytest.raises(PeakGeometryError, match="must match the time at its index"):
        half_height_width(
            time,
            intensity,
            baseline=baseline,
            apex=Apex(index=1, time=100.0, intensity=1.0, interpolated=False),
        )


def test_width_refuses_impossible_supplied_apex_geometry() -> None:
    time = np.asarray([0.0, 1.0, 2.0], dtype=np.float64)
    intensity = np.asarray([0.0, 1.0, 0.0], dtype=np.float64)
    baseline = Baseline.constant(0.0)

    # The trace's independent half-height crossings are 0.5 and 1.5.  An
    # inconsistent supplied height of 2.0 makes both calculated crossings
    # coincide at the apex sample, so it cannot define a positive width.
    with pytest.raises(PeakGeometryError, match="strictly between"):
        half_height_width(
            time,
            intensity,
            baseline=baseline,
            apex=Apex(index=1, time=1.0, intensity=2.0, interpolated=False),
        )

    # An interpolated apex far outside the trace cannot lie between the
    # calculated leading and trailing crossings.
    with pytest.raises(PeakGeometryError, match="strictly between"):
        half_height_width(
            time,
            intensity,
            baseline=baseline,
            apex=Apex(index=1, time=100.0, intensity=1.0, interpolated=True),
        )


def test_geometry_and_baseline_refuse_overflowing_time_steps() -> None:
    time = np.asarray([-1.0e308, 1.0e308], dtype=np.float64)
    intensity = np.asarray([0.0, 1.0], dtype=np.float64)
    with pytest.raises(PeakGeometryError, match="finite steps"):
        find_apex(time, intensity)
    with pytest.raises(PeakGeometryError, match="finite steps"):
        resolve_baseline(
            BaselineRule.LINEAR,
            time,
            intensity,
            left_index=0,
            right_index=1,
        )


def test_resolve_baseline_refuses_bad_trace_shape_and_indices() -> None:
    time = np.asarray([0.0, 1.0, 2.0], dtype=np.float64)
    intensity = np.asarray([1.0, 2.0, 3.0], dtype=np.float64)
    bad_cases: list[
        tuple[
            BaselineRule,
            NDArray[np.float64],
            NDArray[np.float64],
            int,
            int,
            int | None,
        ]
    ] = [
        (BaselineRule.LINEAR, time, intensity, -1, 1, None),
        (BaselineRule.LINEAR, time, intensity, 0, 5, None),
        (BaselineRule.LINEAR, time, intensity, 2, 0, None),
        (BaselineRule.VALLEY_DROP, time, intensity, 0, 2, -1),
        (BaselineRule.VALLEY_DROP, time, intensity, 0, 2, 3),
        (BaselineRule.VALLEY_DROP, time, intensity, 0, 2, None),
        (
            BaselineRule.LINEAR,
            np.asarray([0.0, 2.0, 1.0], dtype=np.float64),
            intensity,
            0,
            2,
            None,
        ),
        (
            BaselineRule.LINEAR,
            np.asarray([0.0, np.nan, 2.0], dtype=np.float64),
            intensity,
            0,
            2,
            None,
        ),
        (
            BaselineRule.LINEAR,
            time,
            np.asarray([1.0, 2.0], dtype=np.float64),
            0,
            1,
            None,
        ),
        (
            BaselineRule.VALLEY_DROP,
            time,
            np.asarray([1.0, 2.0], dtype=np.float64),
            0,
            1,
            0,
        ),
    ]
    for rule, case_time, case_intensity, left, right, valley in bad_cases:
        with pytest.raises(PeakGeometryError):
            resolve_baseline(
                rule,
                case_time,
                case_intensity,
                left_index=left,
                right_index=right,
                valley_index=valley,
            )


def test_signal_to_noise_refuses_non_vector_blank() -> None:
    with pytest.raises(MetricInputError, match=r"1-D|blank"):
        signal_to_noise(
            signal_height=1.0,
            blank_intensity=np.asarray([[0.0, 1.0], [2.0, 3.0]], dtype=np.float64),
        )
    with pytest.raises(MetricInputError):
        signal_to_noise(
            signal_height=1.0,
            blank_intensity=np.asarray(2.0, dtype=np.float64),
        )


@pytest.mark.parametrize(
    "bad_time",
    [
        [0.0, 1.0, 1.0],
        [0.0, 2.0, 1.0],
        [0.0, float("nan"), 2.0],
        [0.0, float("inf"), 2.0],
    ],
)
def test_geometry_refuses_non_increasing_or_non_finite_time(
    bad_time: list[float],
) -> None:
    intensity = np.asarray([0.0, 1.0, 0.0], dtype=np.float64)
    time = np.asarray(bad_time, dtype=np.float64)
    with pytest.raises(PeakGeometryError):
        find_apex(time, intensity)
    with pytest.raises(PeakGeometryError):
        half_height_width(
            time,
            intensity,
            baseline=Baseline.constant(0.0),
        )
    with pytest.raises(MetricInputError):
        peak_area(
            time,
            intensity,
            baseline=Baseline.constant(0.0),
            left_index=0,
            right_index=2,
        )


@pytest.mark.parametrize("bad_value", [float("nan"), float("inf"), float("-inf")])
def test_geometry_and_area_refuse_non_finite_intensity_in_window(
    bad_value: float,
) -> None:
    time = np.asarray([0.0, 1.0, 2.0], dtype=np.float64)
    intensity = np.asarray([0.0, bad_value, 0.0], dtype=np.float64)
    with pytest.raises(PeakGeometryError):
        find_apex(time, intensity)
    with pytest.raises(PeakGeometryError):
        half_height_width(
            time,
            intensity,
            baseline=Baseline.constant(0.0),
            apex=find_apex(time, np.asarray([0.0, 1.0, 0.0], dtype=np.float64)),
        )
    with pytest.raises(MetricInputError):
        peak_area(
            time,
            intensity,
            baseline=Baseline.constant(0.0),
            left_index=0,
            right_index=2,
        )


def test_shape_mismatch_and_bad_windows_are_refused() -> None:
    time = np.asarray([0.0, 1.0, 2.0], dtype=np.float64)
    intensity = np.asarray([1.0, 2.0, 3.0], dtype=np.float64)
    with pytest.raises(PeakGeometryError):
        find_apex(time, np.asarray([1.0, 2.0], dtype=np.float64))
    with pytest.raises(PeakGeometryError):
        find_apex(time.reshape(3, 1), intensity.reshape(3, 1))
    with pytest.raises(PeakGeometryError):
        find_apex(time, intensity, left_index=-1)
    with pytest.raises(PeakGeometryError):
        find_apex(time, intensity, left_index=2, right_index=1)
    with pytest.raises(PeakGeometryError):
        find_apex(time, intensity, left_index=0, right_index=3)
    with pytest.raises(MetricInputError):
        peak_area(
            time,
            intensity,
            baseline=Baseline.constant(0.0),
            left_index=1,
            right_index=1,
        )
    with pytest.raises(MetricInputError):
        peak_area(
            time,
            intensity,
            baseline=Baseline.constant(0.0),
            left_index=2,
            right_index=1,
        )
    with pytest.raises(MetricInputError):
        peak_area(
            time,
            np.asarray([1.0, 2.0], dtype=np.float64),
            baseline=Baseline.constant(0.0),
            left_index=0,
            right_index=1,
        )


@pytest.mark.parametrize("fraction", [0.0, 1.0, -0.1, 1.1, float("nan")])
def test_width_fraction_must_lie_strictly_in_the_unit_interval(
    fraction: float,
) -> None:
    time, intensity = _gaussian_grid()
    with pytest.raises(PeakGeometryError):
        width_at_height(
            time,
            intensity,
            fraction=fraction,
            baseline=Baseline.constant(0.0),
        )


def test_truncated_flank_and_apex_at_or_below_baseline_are_refused() -> None:
    right_truncated_time, right_truncated = _gaussian_grid(0.6, 1.02, 0.001)
    with pytest.raises(PeakGeometryError, match="trailing edge"):
        half_height_width(
            right_truncated_time,
            right_truncated,
            baseline=Baseline.constant(0.0),
        )
    left_truncated_time, left_truncated = _gaussian_grid(0.98, 1.4, 0.001)
    with pytest.raises(PeakGeometryError, match="leading edge"):
        half_height_width(
            left_truncated_time,
            left_truncated,
            baseline=Baseline.constant(0.0),
        )

    single_time = np.asarray([1.0], dtype=np.float64)
    single_intensity = np.asarray([2.0], dtype=np.float64)
    apex = find_apex(single_time, single_intensity)
    with pytest.raises(PeakGeometryError, match="leading edge"):
        half_height_width(
            single_time,
            single_intensity,
            baseline=Baseline.constant(0.0),
            apex=apex,
        )

    time, intensity = _gaussian_grid()
    apex = find_apex(time, intensity, baseline=Baseline.constant(0.0))
    with pytest.raises(PeakGeometryError, match="not above the baseline"):
        half_height_width(
            time,
            intensity,
            baseline=Baseline.constant(2.0),
            apex=apex,
        )


def test_metric_undefined_inputs_are_refused() -> None:
    with pytest.raises(MetricInputError):
        plate_number(apex_time=0.0, half_height_width=0.1)
    with pytest.raises(MetricInputError):
        plate_number(apex_time=1.0, half_height_width=float("nan"))
    with pytest.raises(MetricInputError):
        resolution(
            first_apex_time=1.2,
            first_half_height_width=0.1,
            second_apex_time=1.1,
            second_half_height_width=0.1,
        )
    with pytest.raises(MetricInputError):
        symmetry_factor(width_at_5pct=0.2, front_distance_at_5pct=0.21)
    with pytest.raises(MetricInputError):
        capacity_factor(apex_time=1.0, void_time=0.0)
    with pytest.raises(MetricInputError):
        capacity_factor(apex_time=0.9, void_time=1.0)
    with pytest.raises(MetricInputError):
        selectivity(
            first_apex_time=0.2,
            second_apex_time=1.0,
            void_time=0.3,
        )
    with pytest.raises(MetricInputError):
        peak_to_valley(
            first_apex_intensity=1.0,
            second_apex_intensity=0.8,
            valley_intensity=0.85,
            baseline_intensity=0.0,
        )
    with pytest.raises(MetricInputError):
        signal_to_noise(
            signal_height=1.0,
            blank_intensity=np.asarray([0.0, float("inf")], dtype=np.float64),
        )
    with pytest.raises(MetricInputError):
        signal_to_noise(
            signal_height=1.0,
            blank_intensity=np.asarray([2.0, 2.0], dtype=np.float64),
        )
    with pytest.raises(MetricInputError):
        rsd_replicates([1.0])
    with pytest.raises(MetricInputError):
        rsd_replicates([1.0, float("nan")])
    with pytest.raises(MetricInputError):
        rsd_replicates([-2.0, -1.0])
