"""Baseline models for peak geometry (W2).

A peak's height, width and area are all measured **relative to a baseline**, so
the baseline is not a detail — it is a stated choice.  This module makes that
choice explicit: the caller selects a :class:`BaselineRule`, and the baseline is
a straight line that every downstream measurement subtracts.

**Conventions this module implements, and the ones it rejects.**  For a pair of
overlapping peaks the field uses more than one convention to place that line,
and they give different widths and areas from the same trace:

- :attr:`BaselineRule.LINEAR` — a straight line through two anchor points (a
  peak's baseline start and end).  This is the reading used for a resolved peak
  or a flat baseline; it assumes the baseline is linear between the anchors.
- :attr:`BaselineRule.VALLEY_DROP` — the perpendicular drop: a horizontal line
  at the valley intensity between two unresolved peaks.
- :attr:`BaselineRule.TANGENT_SKIM` — the tangent drawn under a valley.  It is
  **named but not implemented in M1**: requesting it raises rather than
  returning a plausible number, because the tangent construction belongs with
  the integration metric M1 does not ship.

The reading the whole module rejects is the *implicit* one — any measurement
returned without naming the baseline it was measured against.  A number whose
baseline is unstated is not reproducible, and reproducibility is the point of
the record this project emits.
"""

from __future__ import annotations

import math
import numbers
from dataclasses import dataclass
from enum import Enum

import numpy as np
from numpy.typing import NDArray

from chromamcp.errors import PeakGeometryError

__all__ = [
    "Baseline",
    "BaselineRule",
    "resolve_baseline",
]


class BaselineRule(Enum):
    """The named ways of placing the baseline under a peak."""

    LINEAR = "linear"
    VALLEY_DROP = "valley_drop"
    TANGENT_SKIM = "tangent_skim"


@dataclass(frozen=True, slots=True)
class Baseline:
    """A straight-line baseline, ``intercept + slope * time``.

    The line is defined by two numbers rather than by its anchor span, so a flat
    baseline (``slope == 0``) is representable without a degenerate interval.
    Which samples the line was drawn through is the caller's to record; this
    object only evaluates the line.
    """

    intercept: float
    slope: float = 0.0

    def __post_init__(self) -> None:
        if not (math.isfinite(self.intercept) and math.isfinite(self.slope)):
            raise PeakGeometryError(
                "a straight-line baseline needs finite intercept and slope; "
                f"got intercept={self.intercept!r}, slope={self.slope!r}."
            )

    @classmethod
    def constant(cls, level: float) -> Baseline:
        """A horizontal baseline at *level*."""
        return cls(level, 0.0)

    @classmethod
    def through(
        cls,
        left_time: float,
        left_intensity: float,
        right_time: float,
        right_intensity: float,
    ) -> Baseline:
        """The straight line through two anchor points.

        Raises :class:`~chromamcp.errors.PeakGeometryError` if the two anchor
        times coincide, so a slope cannot be defined, or if the anchor
        arithmetic produces a non-finite line.
        """
        if right_time == left_time:
            raise PeakGeometryError(
                "baseline anchors must have distinct times to define a slope."
            )
        with np.errstate(over="ignore", invalid="ignore"):
            slope = float(
                np.float64(right_intensity - left_intensity)
                / np.float64(right_time - left_time)
            )
            intercept = float(
                np.float64(left_intensity) - np.float64(slope) * np.float64(left_time)
            )
        return cls(intercept, slope)

    def value(self, time: float) -> float:
        """The baseline intensity at a single *time*.

        Raises :class:`~chromamcp.errors.PeakGeometryError` if the finite line
        evaluated at *time* overflows or otherwise becomes non-finite.
        """
        with np.errstate(over="ignore", invalid="ignore"):
            value = float(
                np.float64(self.intercept) + np.float64(self.slope) * np.float64(time)
            )
        if not math.isfinite(value):
            raise PeakGeometryError(
                f"baseline evaluation produced a non-finite value at time={time!r}."
            )
        return value

    def values(self, time: NDArray[np.float64]) -> NDArray[np.float64]:
        """The baseline intensity at each point of a *time* array.

        Raises :class:`~chromamcp.errors.PeakGeometryError` if evaluation at
        any point becomes non-finite.
        """
        grid = np.asarray(time, dtype=np.float64)
        with np.errstate(over="ignore", invalid="ignore"):
            values = np.asarray(self.intercept + self.slope * grid, dtype=np.float64)
        if not bool(np.all(np.isfinite(values))):
            raise PeakGeometryError("baseline evaluation produced non-finite values.")
        return values


def _is_index(value: object) -> bool:
    return isinstance(value, numbers.Integral) and not isinstance(value, bool)


def resolve_baseline(
    rule: BaselineRule,
    time: NDArray[np.float64],
    intensity: NDArray[np.float64],
    *,
    left_index: int,
    right_index: int,
    valley_index: int | None = None,
) -> Baseline:
    """Build the :class:`Baseline` named by *rule* from a trace.

    *left_index* and *right_index* are the samples the ``LINEAR`` line spans (a
    peak's baseline start and end).  ``VALLEY_DROP`` needs *valley_index* — the
    sample at the valley between two unresolved peaks.  ``TANGENT_SKIM`` is
    refused, not approximated.

    The trace must be a non-empty finite 1-D pair of equal length with strictly
    increasing time; requested indices must be integers inside that trace.  A
    malformed trace or index is refused rather than wrapped or left to a raw
    indexing error.
    """
    grid = np.asarray(time, dtype=np.float64)
    values = np.asarray(intensity, dtype=np.float64)
    if grid.ndim != 1 or values.ndim != 1 or grid.size != values.size:
        raise PeakGeometryError(
            "time and intensity must be 1-D arrays of the same length."
        )
    if grid.size == 0:
        raise PeakGeometryError("the trace is empty.")
    if not bool(np.all(np.isfinite(grid))):
        raise PeakGeometryError("time contains non-finite values.")
    if grid.size > 1:
        with np.errstate(over="ignore", invalid="ignore"):
            steps = np.diff(grid)
        if not bool(np.all(np.isfinite(steps) & (steps > 0.0))):
            raise PeakGeometryError(
                "time must be strictly increasing with finite steps."
            )
    if not bool(np.all(np.isfinite(values))):
        raise PeakGeometryError(
            "intensity contains non-finite values; a trace with a gap has no "
            "defined baseline."
        )
    if not (_is_index(left_index) and _is_index(right_index)):
        raise PeakGeometryError("baseline anchor indices must be integers.")
    left = int(left_index)
    right = int(right_index)
    if not 0 <= left < right < grid.size:
        raise PeakGeometryError(
            "baseline anchor indices must satisfy 0 <= left_index < "
            "right_index < len(time)."
        )
    if rule is BaselineRule.LINEAR:
        return Baseline.through(
            float(grid[left]),
            float(values[left]),
            float(grid[right]),
            float(values[right]),
        )
    if rule is BaselineRule.VALLEY_DROP:
        if valley_index is None:
            raise PeakGeometryError(
                "VALLEY_DROP needs the valley sample (valley_index)."
            )
        if not _is_index(valley_index):
            raise PeakGeometryError("valley_index must be an integer.")
        valley = int(valley_index)
        if not 0 <= valley < grid.size:
            raise PeakGeometryError(
                "valley_index must satisfy 0 <= valley_index < len(time)."
            )
        return Baseline.constant(float(values[valley]))
    raise PeakGeometryError(
        "TANGENT_SKIM is not implemented in M1 and is refused rather than "
        "approximated. The tangent-skim baseline belongs with the integration "
        "metric, which M1 does not ship."
    )
