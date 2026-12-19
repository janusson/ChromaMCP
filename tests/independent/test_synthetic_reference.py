"""Independent synthetic checks for peak geometry and the suitability panel.

Expected values come from ``tests.independent.reference`` (closed-form Gaussian
and EMG expressions, scalar bisection/golden searches, analytic integrals), not
from production geometry or metrics.  Tolerances are written as functions of
the sampling interval, the peak width, the integration rule and the stated
noise scale; they are synthetic qualification bounds, not laboratory criteria.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from decimal import Decimal, getcontext
from fractions import Fraction

import numpy as np
import pytest
from numpy.typing import NDArray

from chromamcp.geometry import (
    Baseline,
    BaselineRule,
    find_apex,
    five_percent_width,
    half_height_width,
    resolve_baseline,
)
from chromamcp.metrics import (
    capacity_factor,
    peak_area,
    peak_height,
    peak_to_valley,
    plate_number,
    resolution,
    rsd_replicates,
    selectivity,
    signal_to_noise,
    symmetry_factor,
)
from tests.independent import reference as ref

_CENTER = 1.0037
_SIGMA = 0.05
_HEIGHT = 1.2
_VOID_TIME = 0.3
_FIVE_PERCENT_FACTOR = 2.0 * math.sqrt(2.0 * math.log(20.0))


def _grid(kind: str, start: float, stop: float, step: float) -> NDArray[np.float64]:
    if kind == "regular":
        return ref.regular_grid(start, stop, step)
    return ref.irregular_grid(start, stop, step)


def _relative_error(observed: float, expected: float) -> float:
    return abs(observed - expected) / abs(expected)


def _grid_ratio(time: NDArray[np.float64]) -> float:
    return float(np.max(np.diff(time))) / _SIGMA


def _time_tolerance(time: NDArray[np.float64]) -> float:
    """Parabolic apex error scales as O(dc^2 / sigma) on a smooth peak."""
    step = float(np.max(np.diff(time)))
    return 0.02 * step * step / _SIGMA


def _height_relative_tolerance(time: NDArray[np.float64]) -> float:
    """Curvature error at the interpolated apex scales as O((dc/sigma)^2)."""
    return 0.05 * _grid_ratio(time) ** 2


def _width_relative_tolerance(time: NDArray[np.float64]) -> float:
    """Linear crossing interpolation error scales as O((dc/sigma)^2)."""
    return 0.25 * _grid_ratio(time) ** 2


def _emg_width_relative_tolerance(time: NDArray[np.float64]) -> float:
    """The steep leading EMG side is linear in dc/sigma; include a quadratic term."""
    ratio = _grid_ratio(time)
    return max(0.01 * ratio, 0.05 * ratio * ratio)


def _trapezoid_absolute_bound(
    time: NDArray[np.float64], max_abs_second_derivative: float
) -> float:
    """Euler-Maclaurin bound for a composite trapezoid at spacing <= max step."""
    step = float(np.max(np.diff(time)))
    span = float(time[-1] - time[0])
    return span * step * step / 12.0 * max_abs_second_derivative


def _max_second_derivative(
    function: Callable[[float], float], low: float, high: float
) -> float:
    """Independent central-difference estimate of max |f''| on [low, high]."""
    sample_step = 1.0e-5
    points = np.linspace(low, high, 2401, dtype=np.float64)
    values = [
        abs(
            (
                function(float(point) + sample_step)
                - 2.0 * function(float(point))
                + function(float(point) - sample_step)
            )
            / (sample_step * sample_step)
        )
        for point in points
    ]
    return float(max(values))


_GRID_CASES: list[tuple[str, str, float]] = [
    ("regular-0.002", "regular", 0.002),
    ("regular-0.001", "regular", 0.001),
    ("irregular-0.002", "irregular", 0.002),
]


@pytest.mark.parametrize(("label", "kind", "step"), _GRID_CASES)
def test_gaussian_geometry_and_area_against_closed_form(
    label: str, kind: str, step: float
) -> None:
    del label
    time = _grid(kind, 0.6, 1.4, step)
    intensity = ref.gaussian_profile(time, center=_CENTER, sigma=_SIGMA, height=_HEIGHT)
    baseline = Baseline.constant(0.0)
    apex = find_apex(time, intensity, baseline=baseline)
    half = half_height_width(time, intensity, baseline=baseline, apex=apex)
    five = five_percent_width(time, intensity, baseline=baseline, apex=apex)

    half_left, half_right = ref.gaussian_widths(sigma=_SIGMA, fraction=0.5)
    five_left, five_right = ref.gaussian_widths(sigma=_SIGMA, fraction=0.05)
    half_width = half_right - half_left
    five_width = five_right - five_left

    assert abs(apex.time - _CENTER) <= _time_tolerance(time)
    assert _relative_error(apex.intensity, _HEIGHT) <= _height_relative_tolerance(time)
    assert _relative_error(half.width, half_width) <= _width_relative_tolerance(time)
    assert _relative_error(five.width, five_width) <= _width_relative_tolerance(time)
    assert half.left_time < apex.time < half.right_time
    assert five.left_time < half.left_time < apex.time
    assert apex.time < half.right_time < five.right_time

    symmetry = symmetry_factor(
        width_at_5pct=five.width,
        front_distance_at_5pct=five.front_distance,
    ).value
    width_tolerance = _width_relative_tolerance(time)
    # A = w5 / (2 d_front); relative errors add under division.
    assert _relative_error(symmetry, 1.0) <= 2.0 * width_tolerance

    observed_plate = plate_number(
        apex_time=apex.time, half_height_width=half.width
    ).value
    expected_plate = 5.54 * (_CENTER / half_width) ** 2
    expected_plate_tolerance = 2.0 * width_tolerance + _time_tolerance(time) / _CENTER
    assert _relative_error(observed_plate, expected_plate) <= expected_plate_tolerance

    expected_area = ref.gaussian_area(
        float(time[0]),
        float(time[-1]),
        center=_CENTER,
        sigma=_SIGMA,
        height=_HEIGHT,
    )
    observed_area = peak_area(
        time,
        intensity,
        baseline=baseline,
        left_index=0,
        right_index=int(time.size) - 1,
    ).value
    max_second = _HEIGHT / (_SIGMA * _SIGMA)
    assert abs(observed_area - expected_area) <= _trapezoid_absolute_bound(
        time, max_second
    )

    # A window cut through both flanks checks the caller's selected boundaries.
    left_index = int(np.searchsorted(time, 0.94))
    right_index = int(np.searchsorted(time, 1.06)) - 1
    partial_time = time[left_index : right_index + 1]
    partial_expected = ref.gaussian_area(
        float(time[left_index]),
        float(time[right_index]),
        center=_CENTER,
        sigma=_SIGMA,
        height=_HEIGHT,
    )
    partial_observed = peak_area(
        time,
        intensity,
        baseline=baseline,
        left_index=left_index,
        right_index=right_index,
    ).value
    assert abs(partial_observed - partial_expected) <= _trapezoid_absolute_bound(
        partial_time, max_second
    )


@pytest.mark.parametrize(("label", "kind", "step"), _GRID_CASES)
def test_emg_tailing_geometry_against_independent_continuous_route(
    label: str, kind: str, step: float
) -> None:
    del label
    tau = 0.08
    time = _grid(kind, 0.6, 1.6, step)
    intensity = ref.emg_profile(
        time,
        center=_CENTER,
        sigma=_SIGMA,
        tau=tau,
        height=_HEIGHT,
    )
    baseline = Baseline.constant(0.0)
    apex = find_apex(time, intensity, baseline=baseline)
    half = half_height_width(time, intensity, baseline=baseline, apex=apex)
    five = five_percent_width(time, intensity, baseline=baseline, apex=apex)

    apex_t, apex_h, _, _, half_width = ref.emg_percent_width(
        center=_CENTER,
        sigma=_SIGMA,
        tau=tau,
        height=_HEIGHT,
        fraction=0.5,
    )
    apex_five, _, left_five, right_five, five_width = ref.emg_percent_width(
        center=_CENTER,
        sigma=_SIGMA,
        tau=tau,
        height=_HEIGHT,
        fraction=0.05,
    )
    assert apex_t == pytest.approx(apex_five, rel=1e-12)
    width_tolerance = _emg_width_relative_tolerance(time)
    step_max = float(np.max(np.diff(time)))

    assert abs(apex.time - apex_t) <= 0.1 * step_max
    assert _relative_error(apex.intensity, apex_h) <= 0.02 * _grid_ratio(time) ** 2
    assert _relative_error(half.width, half_width) <= width_tolerance
    assert _relative_error(five.width, five_width) <= width_tolerance
    expected_front = apex_five - left_five
    assert _relative_error(five.front_distance, expected_front) <= width_tolerance
    assert five.right_time == pytest.approx(right_five, rel=width_tolerance)

    expected_symmetry = five_width / (2.0 * expected_front)
    observed_symmetry = symmetry_factor(
        width_at_5pct=five.width,
        front_distance_at_5pct=five.front_distance,
    ).value
    assert expected_symmetry > 1.05
    assert (
        _relative_error(observed_symmetry, expected_symmetry) <= 2.0 * width_tolerance
    )

    expected_area = ref.emg_area(
        float(time[0]),
        float(time[-1]),
        center=_CENTER,
        sigma=_SIGMA,
        tau=tau,
        height=_HEIGHT,
    )
    observed_area = peak_area(
        time,
        intensity,
        baseline=baseline,
        left_index=0,
        right_index=int(time.size) - 1,
    ).value
    peak_density = ref.emg_parameters(center=_CENTER, sigma=_SIGMA, tau=tau)[1]

    def normalized_profile(value: float) -> float:
        return (
            _HEIGHT
            * ref.emg_density(value, center=_CENTER, sigma=_SIGMA, tau=tau)
            / peak_density
        )

    max_second = _max_second_derivative(
        normalized_profile, float(time[0]), float(time[-1])
    )
    assert abs(observed_area - expected_area) <= _trapezoid_absolute_bound(
        time, max_second
    )


@pytest.mark.parametrize(("label", "kind", "step"), _GRID_CASES)
def test_separated_pair_resolution_and_selectivity(
    label: str, kind: str, step: float
) -> None:
    del label
    first = ref.GaussianPeak(center=1.0, sigma=0.05, height=1.0)
    second = ref.GaussianPeak(center=1.25, sigma=0.05, height=1.0)
    (
        first_apex_t,
        _,
        second_apex_t,
        _,
        _,
        _,
        first_width,
        second_width,
        _,
    ) = ref.two_gaussian_percent_widths(first, second, fraction=0.5, low=0.6, high=1.7)
    expected_resolution = (
        1.18 * (second_apex_t - first_apex_t) / (first_width + second_width)
    )
    expected_selectivity = (second_apex_t - _VOID_TIME) / (first_apex_t - _VOID_TIME)

    time = _grid(kind, 0.6, 1.7, step)
    intensity = ref.two_gaussian_profile(time, first, second)
    baseline = Baseline.constant(0.0)
    middle = int(np.searchsorted(time, 1.125))
    first_apex = find_apex(
        time, intensity, baseline=baseline, left_index=0, right_index=middle - 1
    )
    second_apex = find_apex(
        time,
        intensity,
        baseline=baseline,
        left_index=middle,
        right_index=int(time.size) - 1,
    )
    first_half = half_height_width(time, intensity, baseline=baseline, apex=first_apex)
    second_half = half_height_width(
        time, intensity, baseline=baseline, apex=second_apex
    )

    time_tolerance = _time_tolerance(time)
    width_tolerance = _width_relative_tolerance(time)
    assert abs(first_apex.time - first_apex_t) <= time_tolerance
    assert abs(second_apex.time - second_apex_t) <= time_tolerance
    assert _relative_error(first_half.width, first_width) <= width_tolerance
    assert _relative_error(second_half.width, second_width) <= width_tolerance

    observed_resolution = resolution(
        first_apex_time=first_apex.time,
        first_half_height_width=first_half.width,
        second_apex_time=second_apex.time,
        second_half_height_width=second_half.width,
    ).value
    resolution_tolerance = width_tolerance + 2.0 * time_tolerance / (
        second_apex_t - first_apex_t
    )
    assert (
        _relative_error(observed_resolution, expected_resolution)
        <= resolution_tolerance
    )

    observed_selectivity = selectivity(
        first_apex_time=first_apex.time,
        second_apex_time=second_apex.time,
        void_time=_VOID_TIME,
    ).value
    selectivity_tolerance = time_tolerance * (
        1.0 / (second_apex_t - _VOID_TIME) + 1.0 / (first_apex_t - _VOID_TIME)
    )
    assert (
        _relative_error(observed_selectivity, expected_selectivity)
        <= selectivity_tolerance
    )


@pytest.mark.parametrize(("label", "kind", "step"), _GRID_CASES)
def test_overlapped_pair_peak_to_valley(label: str, kind: str, step: float) -> None:
    del label
    first = ref.GaussianPeak(center=1.0, sigma=0.05, height=1.2)
    second = ref.GaussianPeak(center=1.15, sigma=0.05, height=0.8)
    roots = ref.two_gaussian_derivative_roots(first, second, low=0.6, high=1.6)
    assert len(roots) == 3
    first_apex_t, valley_t, second_apex_t = roots
    first_height = ref.two_gaussian_value(first_apex_t, first, second)
    valley_height = ref.two_gaussian_value(valley_t, first, second)
    second_height = ref.two_gaussian_value(second_apex_t, first, second)
    expected_pv = min(first_height, second_height) / valley_height

    time = _grid(kind, 0.6, 1.6, step)
    intensity = ref.two_gaussian_profile(time, first, second)
    candidates = np.flatnonzero((time >= first.center) & (time <= second.center))
    valley_index = int(candidates[int(np.argmin(intensity[candidates]))])
    baseline = Baseline.constant(0.0)
    first_apex = find_apex(
        time, intensity, baseline=baseline, left_index=0, right_index=valley_index
    )
    second_apex = find_apex(
        time,
        intensity,
        baseline=baseline,
        left_index=valley_index + 1,
        right_index=int(time.size) - 1,
    )
    observed_pv = peak_to_valley(
        first_apex_intensity=first_apex.intensity,
        second_apex_intensity=second_apex.intensity,
        valley_intensity=float(intensity[valley_index]),
        baseline_intensity=0.0,
    ).value
    valley_tolerance = 0.5 * _grid_ratio(time) ** 2
    pv_tolerance = _height_relative_tolerance(time) + valley_tolerance
    assert _relative_error(observed_pv, expected_pv) <= pv_tolerance


@pytest.mark.parametrize(
    ("kind", "step"), [("regular", 0.002), ("regular", 0.001), ("irregular", 0.002)]
)
def test_sloping_baseline_is_subtracted_from_height_width_and_area(
    kind: str, step: float
) -> None:
    intercept = 3.0
    slope = 0.7
    time = _grid(kind, 0.5, 1.5, step)
    gaussian = ref.gaussian_profile(time, center=_CENTER, sigma=_SIGMA, height=_HEIGHT)
    intensity = intercept + slope * time + gaussian
    resolved = resolve_baseline(
        BaselineRule.LINEAR,
        time,
        intensity,
        left_index=0,
        right_index=int(time.size) - 1,
    )
    # The Gaussian tails at the anchors are below 1e-21 of the peak height.
    assert resolved.intercept == pytest.approx(intercept, abs=1e-12)
    assert resolved.slope == pytest.approx(slope, abs=1e-12)

    apex = find_apex(time, intensity, baseline=resolved)
    half = half_height_width(time, intensity, baseline=resolved, apex=apex)
    peak_height_result = peak_height(
        apex_intensity=apex.intensity,
        baseline_at_apex=resolved.value(apex.time),
    )
    half_left, half_right = ref.gaussian_widths(sigma=_SIGMA, fraction=0.5)
    half_width = half_right - half_left

    assert abs(apex.time - _CENTER) <= _time_tolerance(time)
    assert abs(peak_height_result.value - _HEIGHT) / _HEIGHT <= (
        _height_relative_tolerance(time)
    )
    assert _relative_error(half.width, half_width) <= _width_relative_tolerance(time)

    expected_area = (
        ref.line_integral(
            float(time[0]), float(time[-1]), intercept=intercept, slope=slope
        )
        - ref.line_integral(
            float(time[0]),
            float(time[-1]),
            intercept=resolved.intercept,
            slope=resolved.slope,
        )
        + ref.gaussian_area(
            float(time[0]),
            float(time[-1]),
            center=_CENTER,
            sigma=_SIGMA,
            height=_HEIGHT,
        )
    )
    observed_area = peak_area(
        time,
        intensity,
        baseline=resolved,
        left_index=0,
        right_index=int(time.size) - 1,
    ).value
    max_second = _HEIGHT / (_SIGMA * _SIGMA)
    assert abs(observed_area - expected_area) <= _trapezoid_absolute_bound(
        time, max_second
    )


@pytest.mark.parametrize(("kind", "step"), [("regular", 0.002), ("irregular", 0.002)])
def test_controlled_noise_perturbation_is_bounded(kind: str, step: float) -> None:
    noise_sd = 0.002 * _HEIGHT
    seed = 20261219
    time = _grid(kind, 0.6, 1.4, step)
    clean = ref.gaussian_profile(time, center=_CENTER, sigma=_SIGMA, height=_HEIGHT)
    generator = np.random.default_rng(seed)
    noisy = clean + generator.normal(0.0, noise_sd, size=clean.shape)
    baseline = Baseline.constant(0.0)
    apex = find_apex(time, noisy, baseline=baseline)
    half = half_height_width(time, noisy, baseline=baseline, apex=apex)
    half_left, half_right = ref.gaussian_widths(sigma=_SIGMA, fraction=0.5)
    exact_width = half_right - half_left
    exact_area = ref.gaussian_area(
        float(time[0]),
        float(time[-1]),
        center=_CENTER,
        sigma=_SIGMA,
        height=_HEIGHT,
    )
    observed_area = peak_area(
        time,
        noisy,
        baseline=baseline,
        left_index=0,
        right_index=int(time.size) - 1,
    ).value

    # A six-sigma local perturbation bound on a sample height; the selected apex
    # adds a small extreme-value allowance, stated as eight sigma here.
    assert abs(apex.intensity - _HEIGHT) <= 8.0 * noise_sd
    assert abs(apex.time - _CENTER) <= 5.0 * float(np.max(np.diff(time)))
    width_tolerance = 0.02 + _width_relative_tolerance(time)
    assert _relative_error(half.width, exact_width) <= width_tolerance
    # Noise on neighbouring grid samples enters an area with weight ~dc/2, so
    # the area perturbation is O(noise_sd * sqrt(dc * span)); allow ample margin.
    area_tolerance = 0.01
    assert _relative_error(observed_area, exact_area) <= area_tolerance

    # Same seed and grid give the same synthetic trace and the same measurement.
    repeat = _grid(kind, 0.6, 1.4, step)
    repeat_noisy = ref.gaussian_profile(
        repeat, center=_CENTER, sigma=_SIGMA, height=_HEIGHT
    ) + np.random.default_rng(seed).normal(0.0, noise_sd, size=clean.shape)
    repeat_apex = find_apex(repeat, repeat_noisy, baseline=baseline)
    repeat_half = half_height_width(
        repeat, repeat_noisy, baseline=baseline, apex=repeat_apex
    )
    assert repeat_apex == apex
    assert repeat_half == half


def test_signal_to_noise_on_a_controlled_blank_against_scalar_range() -> None:
    time = ref.regular_grid(0.6, 1.4, 0.002)
    signal = ref.gaussian_profile(time, center=_CENTER, sigma=_SIGMA, height=_HEIGHT)
    baseline = Baseline.constant(0.0)
    apex = find_apex(time, signal, baseline=baseline)
    measured_height = peak_height(
        apex_intensity=apex.intensity,
        baseline_at_apex=baseline.value(apex.time),
    ).value
    blank = np.random.default_rng(20261219).normal(0.0, 0.005, size=128)
    scalar_values = [float(value) for value in blank]
    scalar_range = max(scalar_values) - min(scalar_values)
    expected = 2.0 * measured_height / scalar_range
    observed = signal_to_noise(
        signal_height=measured_height, blank_intensity=blank
    ).value
    assert observed == pytest.approx(expected, rel=1e-15)

    # Doubling the blank's amplitude doubles its noise range and halves S/N.
    doubled = signal_to_noise(
        signal_height=measured_height, blank_intensity=2.0 * blank
    ).value
    assert doubled == pytest.approx(0.5 * observed, rel=1e-15)

    # With the peak height measured off the trace, the bound is the same
    # relative height tolerance as the other height checks.
    analytic_expected = 2.0 * _HEIGHT / scalar_range
    assert _relative_error(observed, analytic_expected) <= (
        _height_relative_tolerance(time)
    )


def test_low_and_high_amplitude_traces_scale_linearly() -> None:
    time = ref.regular_grid(0.6, 1.4, 0.002)
    baseline = Baseline.constant(0.0)
    half_left, half_right = ref.gaussian_widths(sigma=_SIGMA, fraction=0.5)
    exact_width = half_right - half_left
    low_height = 1.0e-9
    high_height = 1.0e6
    low = ref.gaussian_profile(time, center=_CENTER, sigma=_SIGMA, height=low_height)
    high = ref.gaussian_profile(time, center=_CENTER, sigma=_SIGMA, height=high_height)
    low_apex = find_apex(time, low, baseline=baseline)
    high_apex = find_apex(time, high, baseline=baseline)
    low_half = half_height_width(time, low, baseline=baseline, apex=low_apex)
    high_half = half_height_width(time, high, baseline=baseline, apex=high_apex)
    low_area = peak_area(
        time,
        low,
        baseline=baseline,
        left_index=0,
        right_index=int(time.size) - 1,
    ).value
    high_area = peak_area(
        time,
        high,
        baseline=baseline,
        left_index=0,
        right_index=int(time.size) - 1,
    ).value
    width_tolerance = _width_relative_tolerance(time)
    for amplitude, apex, half, area in (
        (low_height, low_apex, low_half, low_area),
        (high_height, high_apex, high_half, high_area),
    ):
        assert _relative_error(apex.intensity, amplitude) <= (
            _height_relative_tolerance(time)
        )
        assert _relative_error(half.width, exact_width) <= width_tolerance
        assert _relative_error(
            area,
            ref.gaussian_area(
                float(time[0]),
                float(time[-1]),
                center=_CENTER,
                sigma=_SIGMA,
                height=amplitude,
            ),
        ) <= (
            _trapezoid_absolute_bound(time, amplitude / (_SIGMA * _SIGMA))
            / ref.gaussian_area(
                float(time[0]),
                float(time[-1]),
                center=_CENTER,
                sigma=_SIGMA,
                height=amplitude,
            )
        )
    assert low_apex.time == pytest.approx(high_apex.time, abs=1e-12)
    assert low_half.width == pytest.approx(high_half.width, rel=1e-12)


def test_exact_metric_arithmetic_against_independent_expressions() -> None:
    assert plate_number(apex_time=1.0, half_height_width=0.1).value == pytest.approx(
        554.0, rel=1e-15
    )
    assert resolution(
        first_apex_time=1.0,
        first_half_height_width=0.1,
        second_apex_time=1.25,
        second_half_height_width=0.1,
    ).value == pytest.approx(1.18 * 0.25 / 0.2, rel=1e-15)
    assert symmetry_factor(
        width_at_5pct=0.3, front_distance_at_5pct=0.1
    ).value == pytest.approx(1.5, rel=1e-15)
    assert capacity_factor(apex_time=1.0, void_time=0.3).value == pytest.approx(
        7.0 / 3.0, rel=1e-15
    )
    assert selectivity(
        first_apex_time=1.0, second_apex_time=1.25, void_time=0.3
    ).value == pytest.approx(0.95 / 0.7, rel=1e-15)
    assert peak_to_valley(
        first_apex_intensity=1.2,
        second_apex_intensity=0.8,
        valley_intensity=0.4,
        baseline_intensity=0.1,
    ).value == pytest.approx(0.7 / 0.3, rel=1e-15)
    assert peak_height(apex_intensity=2.5, baseline_at_apex=0.5).value == pytest.approx(
        2.0, rel=1e-15
    )

    blank = np.asarray([0.01, -0.02, 0.015, 0.005, -0.01, 0.0], dtype=np.float64)
    expected_ptp = max(blank.tolist()) - min(blank.tolist())
    assert signal_to_noise(
        signal_height=1.234, blank_intensity=blank
    ).value == pytest.approx(2.0 * 1.234 / expected_ptp, rel=1e-15)

    # Exact rational sample variance, then a 60-digit square root.
    getcontext().prec = 60
    replicates = [1.0, 1.5, 2.0, 2.5]
    rationals = [Fraction(value) for value in replicates]
    mean: Fraction = sum(rationals, Fraction(0)) / Fraction(len(rationals))
    variance: Fraction = sum(
        ((item - mean) ** 2 for item in rationals), Fraction(0)
    ) / Fraction(len(rationals) - 1)
    standard_deviation = (
        Decimal(variance.numerator) / Decimal(variance.denominator)
    ).sqrt()
    expected_rsd = float(
        Decimal(100)
        * standard_deviation
        / Decimal(mean.numerator)
        * Decimal(mean.denominator)
    )
    assert rsd_replicates(replicates).value == pytest.approx(expected_rsd, rel=1e-12)
