"""USP <621> system-suitability arithmetic on a fictional, injected chromatogram set.

Synthetic data only. Every trace is generated below from closed-form peak shapes
with fixed, written-out parameters; no file is read and no instrument is involved.

Per replicate injection (six, explicit parameter table below) this computes:

- resolution Rs between adjacent peaks (half-height widths)
- symmetry factor As (the harmonised name for the tailing factor; 5 %-height form)
- plate number N (half-height form)
- peak area (trapezoid above a straight line through the two boundary samples)
- retention time tR (interpolated apex)

and, across the six injections, the %RSD of peak area and of retention time.

The metric functions are imported from the ChromaMCP package (``chromamcp.metrics``,
``chromamcp.geometry``), not reimplemented here. Their formula ids and sources are in
``SOURCES.md`` at the repository root. This script applies **no acceptance limits**:
it reports values only.

Run from the repository root:
    uv run python examples/usp-621-system-suitability/run_sst.py
"""

from __future__ import annotations

import hashlib
import math
import statistics
import time

import numpy as np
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
    peak_area,
    plate_number,
    resolution,
    rsd_replicates,
    symmetry_factor,
)

FloatArray = NDArray[np.float64]

# --- Fictional geometry (all values written out, none fitted to any data) ---
T_START = 0.0  # min
T_END = 8.0  # min
N_POINTS = 4001  # dt = 0.002 min
BASELINE_INTERCEPT = 5.0  # counts
BASELINE_SLOPE = 0.20  # counts / min

# P1: Gaussian. P2: exponentially modified Gaussian (tailing). P3: Gaussian.
# tR and sigma in min; height in counts at the apex.
PEAKS: list[dict[str, float | str]] = [
    {"name": "P1", "tR": 3.50, "sigma": 0.060, "height": 1000.0, "tau": 0.0},
    {"name": "P2", "tR": 4.00, "sigma": 0.060, "height": 600.0, "tau": 0.120},
    {"name": "P3", "tR": 4.55, "sigma": 0.050, "height": 400.0, "tau": 0.0},
]

# Six replicate injections: injection k shifts every tR by SHIFTS[k] (min) and
# scales every height by GAINS[k]. Written out, not drawn from a random generator.
SHIFTS = [0.000, 0.002, -0.001, 0.003, -0.002, 0.001]
GAINS = [1.000, 0.995, 1.008, 0.990, 1.004, 0.998]

# Area windows: P1 starts at 2.9 min and P3 ends at 5.6 min. The inner edges are
# the valley samples between adjacent apexes.
WINDOW_START_MIN = 2.9
WINDOW_END_MIN = 5.6
APEX_HALF_WINDOW_MIN = 0.25

_erfc = np.vectorize(math.erfc, otypes=[np.float64])


def _gaussian(t: FloatArray, mu: float, sigma: float, height: float) -> FloatArray:
    return height * np.exp(-((t - mu) ** 2) / (2.0 * sigma**2))


def _emg(
    t: FloatArray, mu: float, sigma: float, tau: float, height: float
) -> FloatArray:
    """Exponentially modified Gaussian, scaled so its maximum equals *height*."""
    x = t - mu
    shape = np.exp(sigma**2 / (2.0 * tau**2) - x / tau) * _erfc(
        (sigma**2 / tau - x) / (math.sqrt(2.0) * sigma)
    )
    return height * shape / float(np.max(shape))


def generate_injection(t: FloatArray, shift: float, gain: float) -> FloatArray:
    """One synthetic injection: straight-line baseline plus the three peaks."""
    y = BASELINE_INTERCEPT + BASELINE_SLOPE * t
    for p in PEAKS:
        mu = float(p["tR"]) + shift
        height = float(p["height"]) * gain
        sigma = float(p["sigma"])
        tau = float(p["tau"])
        if tau > 0.0:
            y = y + _emg(t, mu, sigma, tau, height)
        else:
            y = y + _gaussian(t, mu, sigma, height)
    return y


def _index_at(t: FloatArray, minutes: float) -> int:
    return int(np.searchsorted(t, minutes))


def analyse_injection(t: FloatArray, y: FloatArray) -> dict[str, float]:
    """All quantities for one injection, using the ChromaMCP library functions."""
    # Width baseline: the straight line through the two trace ends, which carry no
    # peak signal in this fictional set.
    baseline = Baseline.through(float(t[0]), float(y[0]), float(t[-1]), float(y[-1]))

    apexes = []
    for p in PEAKS:
        nominal = float(p["tR"])
        lo = _index_at(t, nominal - APEX_HALF_WINDOW_MIN)
        hi = _index_at(t, nominal + APEX_HALF_WINDOW_MIN) - 1
        apexes.append(find_apex(t, y, left_index=lo, right_index=hi))

    out: dict[str, float] = {}
    widths = []
    for p, apex in zip(PEAKS, apexes, strict=True):
        name = str(p["name"])
        half = half_height_width(t, y, baseline=baseline, apex=apex)
        five = five_percent_width(t, y, baseline=baseline, apex=apex)
        widths.append(half)
        out[f"tR_{name}"] = apex.time
        out[f"N_{name}"] = plate_number(
            apex_time=apex.time, half_height_width=half.width
        ).value
        out[f"As_{name}"] = symmetry_factor(
            width_at_5pct=five.width, front_distance_at_5pct=five.front_distance
        ).value

    for a, b in ((0, 1), (1, 2)):
        na, nb = str(PEAKS[a]["name"]), str(PEAKS[b]["name"])
        out[f"Rs_{na}{nb}"] = resolution(
            first_apex_time=apexes[a].time,
            first_half_height_width=widths[a].width,
            second_apex_time=apexes[b].time,
            second_half_height_width=widths[b].width,
        ).value

    # Valley sample between each adjacent pair: the lowest sample between apexes.
    valleys = []
    for a, b in ((0, 1), (1, 2)):
        seg_lo, seg_hi = apexes[a].index, apexes[b].index
        valleys.append(seg_lo + int(np.argmin(y[seg_lo : seg_hi + 1])))

    # Area windows: P1 from 2.9 min to valley 12; P2 valley 12 to valley 23;
    # P3 valley 23 to 5.6 min. Each window's baseline is the straight line through
    # its two boundary samples (a convention; see README).
    bounds = [
        (_index_at(t, WINDOW_START_MIN), valleys[0]),
        (valleys[0], valleys[1]),
        (valleys[1], _index_at(t, WINDOW_END_MIN)),
    ]
    for p, (left, right) in zip(PEAKS, bounds, strict=True):
        name = str(p["name"])
        bl = resolve_baseline(
            BaselineRule.LINEAR, t, y, left_index=left, right_index=right
        )
        out[f"area_{name}"] = peak_area(
            t, y, baseline=bl, left_index=left, right_index=right
        ).value
    return out


def run() -> tuple[list[dict[str, float]], list[str]]:
    t = np.linspace(T_START, T_END, N_POINTS, dtype=np.float64)
    results: list[dict[str, float]] = []
    digests: list[str] = []
    for shift, gain in zip(SHIFTS, GAINS, strict=True):
        y = generate_injection(t, shift, gain)
        digests.append(
            hashlib.sha256(
                np.ascontiguousarray(t).tobytes() + np.ascontiguousarray(y).tobytes()
            ).hexdigest()
        )
        results.append(analyse_injection(t, y))
    return results, digests


def main() -> None:
    # Timing: dataset generation plus analysis of all six injections, five repeats.
    timings = []
    results: list[dict[str, float]] = []
    digests: list[str] = []
    for _ in range(5):
        t0 = time.perf_counter()
        results, digests = run()
        timings.append(time.perf_counter() - t0)

    names = [str(p["name"]) for p in PEAKS]
    print("USP <621> system-suitability arithmetic - FICTIONAL synthetic data")
    print(f"grid: {T_START:.3f}-{T_END:.3f} min, {N_POINTS} points, dt=0.002 min")
    print(
        f"baseline (trace ends): intercept={BASELINE_INTERCEPT} counts, "
        f"slope={BASELINE_SLOPE} counts/min"
    )
    print(f"replicate injections: {len(results)}")
    print()

    print("Per-injection values")
    print(
        f"{'inj':>3} {'tR_P1':>9} {'tR_P2':>9} {'tR_P3':>9} "
        f"{'area_P1':>11} {'area_P2':>11} {'area_P3':>11} "
        f"{'Rs_P1P2':>8} {'Rs_P2P3':>8} "
        f"{'N_P1':>9} {'N_P2':>9} {'N_P3':>9} "
        f"{'As_P1':>7} {'As_P2':>7} {'As_P3':>7}"
    )
    for k, r in enumerate(results, start=1):
        print(
            f"{k:>3} {r['tR_P1']:>9.5f} {r['tR_P2']:>9.5f} {r['tR_P3']:>9.5f} "
            f"{r['area_P1']:>11.4f} {r['area_P2']:>11.4f} {r['area_P3']:>11.4f} "
            f"{r['Rs_P1P2']:>8.4f} {r['Rs_P2P3']:>8.4f} "
            f"{r['N_P1']:>9.1f} {r['N_P2']:>9.1f} {r['N_P3']:>9.1f} "
            f"{r['As_P1']:>7.4f} {r['As_P2']:>7.4f} {r['As_P3']:>7.4f}"
        )
    print()

    print(
        "Replicate summary (n = 6; sample sd, n-1; %RSD from chromamcp rsd_replicates)"
    )
    print(f"{'quantity':<12} {'mean':>14} {'sd':>12} {'%RSD':>10}  unit")
    for label in [f"area_{n}" for n in names] + [f"tR_{n}" for n in names]:
        vals = [r[label] for r in results]
        unit = "counts*min" if label.startswith("area") else "min"
        print(
            f"{label:<12} {statistics.fmean(vals):>14.6f} "
            f"{statistics.stdev(vals):>12.6f} {rsd_replicates(vals).value:>10.4f}  {unit}"
        )
    print()

    print("Replicate summary, other injection-level quantities (n = 6)")
    print(f"{'quantity':<12} {'mean':>14} {'sd':>12} {'%RSD':>10}")
    for label in [
        "Rs_P1P2",
        "Rs_P2P3",
        "N_P1",
        "N_P2",
        "N_P3",
        "As_P1",
        "As_P2",
        "As_P3",
    ]:
        vals = [r[label] for r in results]
        print(
            f"{label:<12} {statistics.fmean(vals):>14.6f} "
            f"{statistics.stdev(vals):>12.6f} {rsd_replicates(vals).value:>10.4f}"
        )
    print()

    print("Trace digests (sha256 of float64 t || y, per injection)")
    for k, d in enumerate(digests, start=1):
        print(f"inj {k}: {d}")
    print()

    print("Compute runtime (dataset generation + analysis, 6 injections)")
    print(f"repeats: {len(timings)}")
    print(f"min    : {min(timings):.4f} s")
    print(f"median : {statistics.median(timings):.4f} s")
    print(f"max    : {max(timings):.4f} s")


if __name__ == "__main__":
    main()
