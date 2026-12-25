"""Peak geometry: apex and width-at-height (W2).

The panel metrics are **estimators defined on measured widths at defined
heights**, so this module fixes the two measurements they rest on — where the
apex is, and how wide the peak is at a fraction of its height — and states the
convention each one follows.

**Apex.**  :func:`find_apex` reports the peak maximum with **three-point
parabolic interpolation** around the discrete maximum, giving a sub-sample apex
time.  It rejects the **discrete (sample-index) apex**, which snaps the earliest
retention time to the sampling grid; the interpolated apex is the value the
panel's half-height measurements are defined against.

**Width at height.**  :func:`width_at_height` measures, on each side of the
apex, the **first crossing** of a level that lies ``fraction`` of the way from
the baseline to the peak height, using **linear interpolation** between the
last point at or above that level and the next measured sample below it.  The
walk starts at the apex vertex — the interpolated apex when the apex is
interpolated, otherwise the apex sample — and proceeds outward through every
measured sample in time order.  It rejects two other readings: the
**nearest-sample width**, which reports a width quantised to the sampling grid
and overstates a narrow peak, and the **last crossing** (or an integrated
boundary), which a noisy tail or a following peak can push outward.  The width
is measured relative to an explicit :class:`~chromamcp.geometry.baseline.Baseline`
— never against zero by default.

Both functions are pure: they take arrays and return values, with no I/O and no
module state.
"""

from __future__ import annotations

import math
import numbers
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from chromamcp.errors import PeakGeometryError
from chromamcp.geometry.baseline import Baseline

__all__ = [
    "Apex",
    "PeakWidth",
    "find_apex",
    "five_percent_width",
    "half_height_width",
    "width_at_height",
]


@dataclass(frozen=True, slots=True)
class Apex:
    """A peak maximum.

    ``index`` is the discrete sample maximum; ``time`` and ``intensity`` are the
    reported apex, which are the interpolated values when ``interpolated`` is
    ``True`` and the sample values otherwise.
    """

    index: int
    time: float
    intensity: float
    interpolated: bool


@dataclass(frozen=True, slots=True)
class PeakWidth:
    """A peak's width at a fraction of its height above the baseline.

    ``height`` is the peak height above the baseline at the apex (so
    ``fraction`` of it is the measured level).  ``left_time`` and ``right_time``
    are the crossings, and ``front_distance`` / ``back_distance`` are the apex's
    distances to them — the two quantities the symmetry factor is built from.
    """

    fraction: float
    apex_time: float
    height: float
    left_time: float
    right_time: float

    @property
    def width(self) -> float:
        """The width: ``right_time - left_time``."""
        return self.right_time - self.left_time

    @property
    def front_distance(self) -> float:
        """Distance from the leading crossing to the apex."""
        return self.apex_time - self.left_time

    @property
    def back_distance(self) -> float:
        """Distance from the apex to the trailing crossing."""
        return self.right_time - self.apex_time


def _validate_trace(time: NDArray[np.float64], intensity: NDArray[np.float64]) -> None:
    """Refuse a trace that has no defined geometry, rather than guess one.

    A missing intensity is ``NaN`` by convention (``AGENTS.md`` §1.6), and a
    gap has no defined apex or width, so a non-finite trace is refused here
    rather than silently skipped.
    """
    if time.ndim != 1 or intensity.ndim != 1:
        raise PeakGeometryError("time and intensity must be 1-D arrays.")
    if time.size != intensity.size:
        raise PeakGeometryError("time and intensity must be the same length.")
    if time.size < 1:
        raise PeakGeometryError("the trace is empty.")
    if not bool(np.all(np.isfinite(time))):
        raise PeakGeometryError("time contains non-finite values.")
    if time.size > 1:
        with np.errstate(over="ignore", invalid="ignore"):
            steps = np.diff(time)
        if not bool(np.all(np.isfinite(steps) & (steps > 0.0))):
            raise PeakGeometryError(
                "time must be strictly increasing with finite steps."
            )
    if not bool(np.all(np.isfinite(intensity))):
        raise PeakGeometryError(
            "intensity contains non-finite values; a trace with a gap has no "
            "defined geometry."
        )


def find_apex(
    time: NDArray[np.float64],
    intensity: NDArray[np.float64],
    *,
    baseline: Baseline | None = None,
    left_index: int = 0,
    right_index: int | None = None,
) -> Apex:
    """Return the apex of the peak inside ``[left_index, right_index]``.

    With an explicit baseline, selection and interpolation use intensity minus
    that line, rejecting the raw-intensity maximum convention. The returned
    intensity adds the line back at the refined time. Omitting the baseline
    retains the raw-intensity convention for callers measuring raw maxima.

    The maximum is refined by three-point parabolic interpolation when it is an
    interior sample and the three points are concave; otherwise the discrete
    sample maximum is returned with ``interpolated=False``.  If several samples
    tie at the maximum, they must form one contiguous run: a tie of exactly two
    adjacent samples (a peak sampled half-way between two samples) remains
    interpolable.  Separated equal maxima, a constant window, and a flat-topped
    run of three or more equal maxima have no unique apex and are refused rather
    than fitted with a vertex above the observed plateau.
    """
    _validate_trace(time, intensity)
    n = int(time.size)
    right = n - 1 if right_index is None else right_index
    if not 0 <= left_index <= right < n:
        raise PeakGeometryError(
            "the apex window must satisfy 0 <= left_index <= right_index < n."
        )
    with np.errstate(over="ignore", invalid="ignore"):
        adjusted = intensity if baseline is None else intensity - baseline.values(time)
    if not bool(np.all(np.isfinite(adjusted))):
        raise PeakGeometryError("baseline subtraction produced non-finite values.")
    section = adjusted[left_index : right + 1]
    index = left_index + int(np.argmax(section))
    maximum = float(np.max(section))
    maxima = [left_index + int(offset) for offset in np.flatnonzero(section == maximum)]
    if len(maxima) > 1 and maxima[-1] - maxima[0] + 1 != len(maxima):
        raise PeakGeometryError(
            "the apex window contains more than one separated maximum; supply a "
            "window that delimits a single peak."
        )
    if len(maxima) > 2 or (len(maxima) > 1 and len(maxima) == section.size):
        raise PeakGeometryError(
            "the apex window has a flat maximum spanning more than two samples; "
            "no unique apex is defined on that plateau."
        )

    if left_index < index < right:
        vertex = _parabolic_vertex(
            float(time[index - 1]),
            float(adjusted[index - 1]),
            float(time[index]),
            float(adjusted[index]),
            float(time[index + 1]),
            float(adjusted[index + 1]),
        )
        if vertex is not None and float(time[index - 1]) < vertex[0] < float(
            time[index + 1]
        ):
            baseline_at_vertex = 0.0 if baseline is None else baseline.value(vertex[0])
            with np.errstate(over="ignore", invalid="ignore"):
                apex_intensity = float(vertex[1] + baseline_at_vertex)
            if not math.isfinite(apex_intensity):
                raise PeakGeometryError(
                    "apex arithmetic produced a non-finite intensity."
                )
            return Apex(
                index=index,
                time=vertex[0],
                intensity=apex_intensity,
                interpolated=True,
            )

    return Apex(
        index=index,
        time=float(time[index]),
        intensity=float(intensity[index]),
        interpolated=False,
    )


def width_at_height(
    time: NDArray[np.float64],
    intensity: NDArray[np.float64],
    *,
    fraction: float,
    baseline: Baseline,
    apex: Apex | None = None,
) -> PeakWidth:
    """Return the peak width at *fraction* of the height above *baseline*.

    *fraction* is a number in ``(0, 1)``: ``0.5`` is the half-height width, and
    ``0.05`` the 5 %-height width the symmetry factor is defined on.  The
    baseline is required — the width is never measured against zero by default.
    If no apex is supplied, selection uses this same baseline-adjusted trace.
    A level above the discrete apex sample is refused: sample-to-sample linear
    interpolation cannot bracket it on both sides without an additional model.
    """
    _validate_trace(time, intensity)
    if not 0.0 < fraction < 1.0:
        raise PeakGeometryError("fraction must be strictly between 0 and 1.")
    if apex is None:
        apex = find_apex(time, intensity, baseline=baseline)
    else:
        _validate_apex(apex, time)

    with np.errstate(over="ignore", invalid="ignore"):
        above = intensity - baseline.values(time)
    if not bool(np.all(np.isfinite(above))):
        raise PeakGeometryError("baseline subtraction produced non-finite values.")
    baseline_at_apex = baseline.value(apex.time)
    with np.errstate(over="ignore", invalid="ignore"):
        height = float(apex.intensity - baseline_at_apex)
    if not math.isfinite(height):
        raise PeakGeometryError("peak height arithmetic produced a non-finite value.")
    if height <= 0.0:
        raise PeakGeometryError(
            "the apex is not above the baseline, so no height is defined."
        )
    level = fraction * height
    if not math.isfinite(level):
        raise PeakGeometryError("peak level arithmetic produced a non-finite value.")
    with np.errstate(over="ignore", invalid="ignore"):
        apex_above = float(apex.intensity - baseline_at_apex)
    if not math.isfinite(apex_above):
        raise PeakGeometryError("apex height arithmetic produced a non-finite value.")
    if above[apex.index] < level:
        raise PeakGeometryError(
            "the measured level exceeds the apex sample; linear crossings "
            "cannot be bracketed on both sides without another model."
        )
    if not float(time[0]) <= apex.time <= float(time[-1]):
        raise PeakGeometryError(
            "the apex must lie strictly between the leading and trailing crossings."
        )
    # Crossings are linearly interpolated between the apex vertex (interpolated
    # apex, or apex sample) and the outer bracket, walking outward through every
    # measured sample in time order.  Every measured sample between the vertex
    # and the crossing is visited; the traversal does not jump from the vertex
    # directly to a far sample and skip an intervening one.
    crossing_above = apex_above if apex.interpolated else float(above[apex.index])
    left_time = _left_crossing(time, above, apex.time, crossing_above, level)
    right_time = _right_crossing(time, above, apex.time, crossing_above, level)
    if not left_time < apex.time < right_time:
        raise PeakGeometryError(
            "the apex must lie strictly between the leading and trailing crossings."
        )
    with np.errstate(over="ignore", invalid="ignore"):
        width = float(right_time - left_time)
    if not math.isfinite(width):
        raise PeakGeometryError("peak width arithmetic produced a non-finite value.")
    return PeakWidth(
        fraction=fraction,
        apex_time=apex.time,
        height=height,
        left_time=left_time,
        right_time=right_time,
    )


def half_height_width(
    time: NDArray[np.float64],
    intensity: NDArray[np.float64],
    *,
    baseline: Baseline,
    apex: Apex | None = None,
) -> PeakWidth:
    """The width at half height — ``width_at_height(fraction=0.5)``."""
    return width_at_height(time, intensity, fraction=0.5, baseline=baseline, apex=apex)


def five_percent_width(
    time: NDArray[np.float64],
    intensity: NDArray[np.float64],
    *,
    baseline: Baseline,
    apex: Apex | None = None,
) -> PeakWidth:
    """The width at 5 % of height — ``width_at_height(fraction=0.05)``.

    This is the height the harmonised symmetry factor is measured at, not the
    older 10 %-height convention; ``SOURCES.md`` records the convention.
    """
    return width_at_height(time, intensity, fraction=0.05, baseline=baseline, apex=apex)


# ---------------------------------------------------------------------------
# Internals
# ---------------------------------------------------------------------------
def _validate_apex(apex: Apex, time: NDArray[np.float64]) -> None:
    if not (
        isinstance(apex.index, numbers.Integral) and not isinstance(apex.index, bool)
    ):
        raise PeakGeometryError("apex.index must be an integer.")
    if not 0 <= int(apex.index) < time.size:
        raise PeakGeometryError("apex.index must satisfy 0 <= index < len(time).")
    if not (math.isfinite(apex.time) and math.isfinite(apex.intensity)):
        raise PeakGeometryError("apex time and intensity must be finite.")
    if not apex.interpolated:
        index = int(apex.index)
        if apex.time != float(time[index]):
            raise PeakGeometryError(
                "a non-interpolated apex time must match the time at its index."
            )


def _parabolic_vertex(
    t0: float, y0: float, t1: float, y1: float, t2: float, y2: float
) -> tuple[float, float] | None:
    """The vertex of the parabola through three points, or ``None``.

    ``None`` is returned when the triple is not concave (no maximum), so the
    caller falls back to the discrete apex rather than reporting a minimum.
    Non-finite intermediate or final arithmetic is refused rather than
    reported as a vertex or silently accepted as a fallback.
    """
    with np.errstate(over="ignore", invalid="ignore"):
        d1 = (y1 - y0) / (t1 - t0)
        d2 = (y2 - y1) / (t2 - t1)
        a = (d2 - d1) / (t2 - t0)
    if not (math.isfinite(d1) and math.isfinite(d2) and math.isfinite(a)):
        raise PeakGeometryError(
            "parabolic interpolation arithmetic produced a non-finite value."
        )
    if a >= 0.0:
        return None
    with np.errstate(over="ignore", invalid="ignore"):
        vertex_time = 0.5 * (t0 + t1) - d1 / (2.0 * a)
        vertex_intensity = (
            y0 + d1 * (vertex_time - t0) + a * (vertex_time - t0) * (vertex_time - t1)
        )
    if not (math.isfinite(vertex_time) and math.isfinite(vertex_intensity)):
        raise PeakGeometryError(
            "parabolic interpolation arithmetic produced a non-finite vertex."
        )
    return vertex_time, vertex_intensity


def _left_crossing(
    time: NDArray[np.float64],
    above: NDArray[np.float64],
    apex_time: float,
    apex_above: float,
    level: float,
) -> float:
    current_time = apex_time
    current_above = apex_above
    start = int(np.searchsorted(time, apex_time, side="left"))
    for j in range(start - 1, -1, -1):
        sample_time = float(time[j])
        sample_above = float(above[j])
        if current_above >= level >= sample_above:
            return _interpolated_crossing(
                current_time,
                current_above,
                sample_time,
                sample_above,
                level,
            )
        current_time = sample_time
        current_above = sample_above
    raise PeakGeometryError(
        "the peak's leading edge does not fall to the measured height within the trace."
    )


def _right_crossing(
    time: NDArray[np.float64],
    above: NDArray[np.float64],
    apex_time: float,
    apex_above: float,
    level: float,
) -> float:
    current_time = apex_time
    current_above = apex_above
    start = int(np.searchsorted(time, apex_time, side="right"))
    for j in range(start, int(time.size)):
        sample_time = float(time[j])
        sample_above = float(above[j])
        if current_above >= level >= sample_above:
            return _interpolated_crossing(
                current_time,
                current_above,
                sample_time,
                sample_above,
                level,
            )
        current_time = sample_time
        current_above = sample_above
    raise PeakGeometryError(
        "the peak's trailing edge does not fall to the measured height within "
        "the trace."
    )


def _interpolated_crossing(
    time_high: float,
    above_high: float,
    time_low: float,
    above_low: float,
    level: float,
) -> float:
    with np.errstate(over="ignore", invalid="ignore"):
        span = above_high - above_low
    if not math.isfinite(span):
        raise PeakGeometryError(
            "crossing interpolation arithmetic produced a non-finite span."
        )
    fraction = 0.0 if span == 0.0 else float((above_high - level) / span)
    with np.errstate(over="ignore", invalid="ignore"):
        crossing = float(time_high + fraction * (time_low - time_high))
    if not (math.isfinite(fraction) and math.isfinite(crossing)):
        raise PeakGeometryError(
            "crossing interpolation arithmetic produced a non-finite value."
        )
    return crossing
