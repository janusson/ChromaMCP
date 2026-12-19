"""Independent analytical and numerical references for chromatographic checks.

Nothing in this package calls production geometry or metric functions to build
an expected value.  Closed-form peaks are evaluated here from analytic formulas;
crossings and extrema are located by scalar bisection or golden-section search;
integrals use analytic Gaussian/EMG expressions rather than production
``numpy.trapezoid`` arithmetic.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Protocol

import numpy as np
from numpy.typing import NDArray

__all__ = [
    "GaussianPeak",
    "bisect_root",
    "emg_area",
    "emg_cdf",
    "emg_density",
    "emg_parameters",
    "emg_percent_width",
    "emg_profile",
    "gaussian_area",
    "gaussian_profile",
    "gaussian_widths",
    "golden_maximum",
    "irregular_grid",
    "line_integral",
    "regular_grid",
    "trapezoid_fsum",
    "two_gaussian_derivative_roots",
    "two_gaussian_percent_widths",
    "two_gaussian_profile",
    "two_gaussian_value",
]

_SQRT_2 = math.sqrt(2.0)
_FWHM_FACTOR = 2.0 * math.sqrt(2.0 * math.log(2.0))
_FIVE_PERCENT_FACTOR = 2.0 * math.sqrt(2.0 * math.log(20.0))


class _ScalarFunction(Protocol):
    def __call__(self, value: float) -> float: ...


@dataclass(frozen=True, slots=True)
class GaussianPeak:
    """One Gaussian component of a synthetic trace."""

    center: float
    sigma: float
    height: float


def regular_grid(start: float, stop: float, step: float) -> NDArray[np.float64]:
    """Samples ``start, start + step, ...`` below *stop*."""
    return np.arange(start, stop, step, dtype=np.float64)


def irregular_grid(start: float, stop: float, base_step: float) -> NDArray[np.float64]:
    """A deterministic strictly increasing grid with steps in [0.75, 1.25] base."""
    points = [float(start)]
    index = 0
    while True:
        fraction = 0.75 + 0.5 * (((index * 37) % 11) / 10.0)
        candidate = points[-1] + base_step * fraction
        if candidate >= stop:
            break
        points.append(candidate)
        index += 1
    return np.asarray(points, dtype=np.float64)


def gaussian_profile(
    time: NDArray[np.float64],
    *,
    center: float,
    sigma: float,
    height: float = 1.0,
) -> NDArray[np.float64]:
    """A Gaussian with continuous maximum *height* at *center*."""
    values: NDArray[np.float64] = height * np.exp(-0.5 * ((time - center) / sigma) ** 2)
    return values


def gaussian_widths(*, sigma: float, fraction: float) -> tuple[float, float]:
    """Exact left/right offsets from the centre at *fraction* of Gaussian height."""
    if fraction == 0.5:
        half = 0.5 * _FWHM_FACTOR * sigma
    elif fraction == 0.05:
        half = 0.5 * _FIVE_PERCENT_FACTOR * sigma
    else:
        half = sigma * math.sqrt(2.0 * math.log(1.0 / fraction))
    return -half, half


def gaussian_area(
    left: float,
    right: float,
    *,
    center: float,
    sigma: float,
    height: float,
) -> float:
    """Exact integral of a Gaussian on ``[left, right]`` using ``math.erf``."""
    scale = 1.0 / (_SQRT_2 * sigma)
    return (
        height
        * sigma
        * math.sqrt(math.pi / 2.0)
        * (math.erf((right - center) * scale) - math.erf((left - center) * scale))
    )


def line_integral(
    left: float, right: float, *, intercept: float, slope: float
) -> float:
    """Exact integral of ``intercept + slope * time`` on ``[left, right]``."""
    return intercept * (right - left) + 0.5 * slope * (right * right - left * left)


def emg_density(time: float, *, center: float, sigma: float, tau: float) -> float:
    """Unnormalised exponentially modified Gaussian density (unit full area)."""
    rate = 1.0 / tau
    exponent = 0.5 * rate * (2.0 * center + rate * sigma * sigma - 2.0 * time)
    argument = (center + rate * sigma * sigma - time) / (_SQRT_2 * sigma)
    return 0.5 * rate * math.exp(exponent) * math.erfc(argument)


def _normal_cdf(value: float) -> float:
    return 0.5 * math.erfc(-value / _SQRT_2)


def emg_cdf(value: float, *, center: float, sigma: float, tau: float) -> float:
    """Closed-form CDF of the exponentially modified Gaussian."""
    rate = 1.0 / tau
    z = (value - center) / sigma
    shifted = math.exp(
        -rate * (value - center) + 0.5 * rate * rate * sigma * sigma
    ) * _normal_cdf(z - rate * sigma)
    return _normal_cdf(z) - shifted


def bisect_root(
    function: _ScalarFunction,
    low: float,
    high: float,
    *,
    iterations: int = 120,
) -> float:
    """Root of a continuous sign-changing function on ``[low, high]``."""
    low_value = function(low)
    high_value = function(high)
    if low_value == 0.0:
        return low
    if high_value == 0.0:
        return high
    if low_value * high_value > 0.0:
        raise ValueError(f"root is not bracketed on [{low!r}, {high!r}]")
    for _ in range(iterations):
        middle = 0.5 * (low + high)
        middle_value = function(middle)
        if middle_value == 0.0:
            return middle
        if low_value * middle_value < 0.0:
            high = middle
        else:
            low = middle
            low_value = middle_value
    return 0.5 * (low + high)


def golden_maximum(
    function: _ScalarFunction,
    low: float,
    high: float,
    *,
    iterations: int = 160,
) -> tuple[float, float]:
    """Return ``(location, value)`` of a unimodal maximum on ``[low, high]``."""
    ratio = (math.sqrt(5.0) - 1.0) / 2.0
    left = low
    right = high
    first = right - ratio * (right - left)
    second = left + ratio * (right - left)
    first_value = function(first)
    second_value = function(second)
    for _ in range(iterations):
        if first_value < second_value:
            left = first
            first = second
            first_value = second_value
            second = left + ratio * (right - left)
            second_value = function(second)
        else:
            right = second
            second = first
            second_value = first_value
            first = right - ratio * (right - left)
            first_value = function(first)
    location = 0.5 * (left + right)
    return location, function(location)


def emg_parameters(*, center: float, sigma: float, tau: float) -> tuple[float, float]:
    """Continuous peak location and unit-area density at the maximum."""
    low = center - 10.0 * sigma
    high = center + 10.0 * sigma + 10.0 * tau
    return golden_maximum(
        lambda value: emg_density(value, center=center, sigma=sigma, tau=tau),
        low,
        high,
    )


def emg_profile(
    time: NDArray[np.float64],
    *,
    center: float,
    sigma: float,
    tau: float,
    height: float,
) -> NDArray[np.float64]:
    """Height-normalised EMG samples; continuous maximum equals *height*."""
    _, peak_density = emg_parameters(center=center, sigma=sigma, tau=tau)
    values = np.asarray(
        [
            height
            * emg_density(float(value), center=center, sigma=sigma, tau=tau)
            / peak_density
            for value in time
        ],
        dtype=np.float64,
    )
    return values


def emg_area(
    left: float,
    right: float,
    *,
    center: float,
    sigma: float,
    tau: float,
    height: float,
) -> float:
    """Exact finite-window integral of the height-normalised EMG profile."""
    _, peak_density = emg_parameters(center=center, sigma=sigma, tau=tau)
    probability = emg_cdf(right, center=center, sigma=sigma, tau=tau) - emg_cdf(
        left, center=center, sigma=sigma, tau=tau
    )
    return height * probability / peak_density


def emg_percent_width(
    *,
    center: float,
    sigma: float,
    tau: float,
    height: float,
    fraction: float,
) -> tuple[float, float, float, float, float]:
    """Return apex time, apex height, left crossing, right crossing, width."""
    low = center - 12.0 * sigma
    high = center + 12.0 * sigma + 15.0 * tau
    apex_time, peak_density = emg_parameters(center=center, sigma=sigma, tau=tau)

    def profile(value: float) -> float:
        return (
            height
            * emg_density(value, center=center, sigma=sigma, tau=tau)
            / peak_density
        )

    apex_height = profile(apex_time)
    level = fraction * apex_height
    left = bisect_root(lambda value: profile(value) - level, low, apex_time)
    right = bisect_root(lambda value: profile(value) - level, apex_time, high)
    return apex_time, apex_height, left, right, right - left


def two_gaussian_profile(
    time: NDArray[np.float64],
    first: GaussianPeak,
    second: GaussianPeak,
) -> NDArray[np.float64]:
    """Two Gaussian components on a shared zero baseline."""
    values: NDArray[np.float64] = gaussian_profile(
        time, center=first.center, sigma=first.sigma, height=first.height
    ) + gaussian_profile(
        time, center=second.center, sigma=second.sigma, height=second.height
    )
    return values


def _two_gaussian_derivative_scalar(
    time: float, first: GaussianPeak, second: GaussianPeak
) -> float:
    first_term = (
        -(time - first.center)
        / (first.sigma * first.sigma)
        * first.height
        * math.exp(-0.5 * ((time - first.center) / first.sigma) ** 2)
    )
    second_term = (
        -(time - second.center)
        / (second.sigma * second.sigma)
        * second.height
        * math.exp(-0.5 * ((time - second.center) / second.sigma) ** 2)
    )
    return first_term + second_term


def two_gaussian_derivative_roots(
    first: GaussianPeak,
    second: GaussianPeak,
    *,
    low: float | None = None,
    high: float | None = None,
    scan_points: int = 20001,
) -> list[float]:
    """Stationary points of a two-Gaussian sum, located independently."""
    lower = (
        min(first.center - 8.0 * first.sigma, second.center - 8.0 * second.sigma)
        if low is None
        else low
    )
    upper = (
        max(first.center + 8.0 * first.sigma, second.center + 8.0 * second.sigma)
        if high is None
        else high
    )
    grid = np.linspace(lower, upper, scan_points, dtype=np.float64)
    values = np.asarray(
        [
            _two_gaussian_derivative_scalar(float(point), first, second)
            for point in grid
        ],
        dtype=np.float64,
    )
    roots: list[float] = []
    for index in range(grid.size - 1):
        left_value = float(values[index])
        right_value = float(values[index + 1])
        if left_value == 0.0:
            roots.append(float(grid[index]))
        elif left_value * right_value < 0.0:
            roots.append(
                bisect_root(
                    lambda value: _two_gaussian_derivative_scalar(value, first, second),
                    float(grid[index]),
                    float(grid[index + 1]),
                )
            )
    return roots


def two_gaussian_value(
    value: float, first: GaussianPeak, second: GaussianPeak
) -> float:
    """Value of the sum of two Gaussians at one scalar time."""
    first_value = first.height * math.exp(
        -0.5 * ((value - first.center) / first.sigma) ** 2
    )
    second_value = second.height * math.exp(
        -0.5 * ((value - second.center) / second.sigma) ** 2
    )
    return first_value + second_value


def two_gaussian_percent_widths(
    first: GaussianPeak,
    second: GaussianPeak,
    *,
    fraction: float,
    low: float,
    high: float,
) -> tuple[float, float, float, float, float, float, float, float, float]:
    """Continuous apexes, valley and percent widths for two distinct peaks."""
    roots = two_gaussian_derivative_roots(first, second, low=low, high=high)
    if len(roots) != 3:
        raise ValueError(f"expected two maxima and one valley, got roots {roots!r}")
    first_apex, valley, second_apex = roots
    first_height = two_gaussian_value(first_apex, first, second)
    second_height = two_gaussian_value(second_apex, first, second)
    valley_height = two_gaussian_value(valley, first, second)

    def profile(value: float) -> float:
        return two_gaussian_value(value, first, second)

    first_level = fraction * first_height
    second_level = fraction * second_height
    if valley_height >= min(first_level, second_level):
        raise ValueError("valley is above a requested percent-height level")
    first_left = bisect_root(
        lambda value: profile(value) - first_level, low, first_apex
    )
    first_right = bisect_root(
        lambda value: profile(value) - first_level, first_apex, valley
    )
    second_left = bisect_root(
        lambda value: profile(value) - second_level, valley, second_apex
    )
    second_right = bisect_root(
        lambda value: profile(value) - second_level, second_apex, high
    )
    return (
        first_apex,
        first_height,
        second_apex,
        second_height,
        valley,
        valley_height,
        first_right - first_left,
        second_right - second_left,
        first_apex - first_left,
    )


def trapezoid_fsum(time: NDArray[np.float64], intensity: NDArray[np.float64]) -> float:
    """Trapezoidal integral by an explicit ``math.fsum`` reduction."""
    terms = [
        float(time[index + 1] - time[index])
        * (float(intensity[index]) + float(intensity[index + 1]))
        / 2.0
        for index in range(time.size - 1)
    ]
    return math.fsum(terms)
