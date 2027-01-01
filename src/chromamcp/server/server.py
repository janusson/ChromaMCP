"""The stdio MCP server and its tools (W8, evidence contract W13).

The only module in the tree that imports the ``mcp`` SDK.  It exposes the seven
tools listed in the [surface map](../../../docs/m1-implemented-contract.md#mcp-surface)
over **stdio and nothing else** — no HTTP, no REST, no hosted service. The map
marks the unavailable milestone authority and the open scope discrepancy.

Rules the code makes explicit:

- **Refuse, do not guess.**  A tool whose backing unit is not built returns an
  explicit "not implemented in this unit" error, and a bad handle or a bad window
  is a distinct, actionable error — never a plausible number.
- **The diagnosis reaches the model.**  Domain errors (``ChromamcpError``) are
  translated to the SDK's ``ToolError`` at the tool boundary, so the message
  survives the wire.  The translation lives *here*, not in ``errors.py``: the
  domain hierarchy must stay free of the SDK so the compute path keeps its
  boundary. [Wire tests](../../../tests/test_server.py) check the surfaced error;
  the original private brief is unavailable, so its exact wording is not
  established by this implementation.
- **Every number carries its subject.**  A metric row names the peak or pair it
  was measured on (``measurement_id``, ``subject``, ``peaks``), and the peak row
  it refers to carries the integration window, the baseline rule and the apex it
  used — so a value can be reconstructed from the response without a transcript
  (see [the evidence rules](../../../AGENTS.md#1-scientific-and-data-integrity)).
- **The evidence block is deterministic; the clock is not in it.**  ``provenance``
  is built from the request and the input alone, and the handles it mentions are
  digests of those same inputs, so the same request against the same file yields
  byte-identical evidence in any process.  The wall-clock run time rides beside
  it in ``event``, outside the block the determinism rule constrains
  (``AGENTS.md`` §1.7).
- **A missing value is refused, not encoded.**  No non-finite number reaches a
  response: metric values are guarded, and the geometry layer refuses a trace
  with a non-finite sample (``PeakGeometryError``) instead of returning a
  geometry computed around a gap.  So the payload needs no NaN token — every
  float in it is a measured number (``AGENTS.md`` §1.6).

``integrate_peaks`` is not a competing integrator (``AGENTS.md`` §3): it measures
the **caller-supplied** windows through the W2 geometry and detects nothing.
``assess_sequence`` evaluates an explicit bounded sequence definition against a
laboratory criteria file, and ``trend_qc`` evaluates an explicit longitudinal
trend definition over those sequence assessments.

``load_chromatogram`` resolves its path through the **filesystem boundary**
(``chromamcp.security``) and reads the file **once**, so the hash it reports and
the chromatograms it returns describe the same bytes (W12).
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import sys
from dataclasses import asdict
from datetime import UTC, datetime
from typing import Literal

import numpy as np
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import CallToolResult, TextContent
from numpy.typing import NDArray

from chromamcp import EVIDENCE_SCHEMA_VERSION, __version__
from chromamcp.errors import ChromamcpError
from chromamcp.geometry import (
    Baseline,
    BaselineRule,
    find_apex,
    five_percent_width,
    half_height_width,
    resolve_baseline,
)
from chromamcp.io.msmcp_adapter import (
    BACKEND_NAME,
    MAX_SPECTRA,
    read_spectrum_chromatograms,
    reconstructed_reader_scope,
)
from chromamcp.io.mzml import (
    MEASUREMENT_SCOPE,
    Chromatogram,
    read_chromatograms_with_source,
    reader_scope,
)
from chromamcp.metrics import (
    MetricResult,
    capacity_factor,
    peak_area,
    peak_height,
    plate_number,
    resolution,
    rsd_replicates,
    selectivity,
    symmetry_factor,
)
from chromamcp.provenance import library_versions
from chromamcp.security import FilesystemPolicy, policy_from_env, resolve_path
from chromamcp.sequence import evaluate_sequence
from chromamcp.server.store import ReferenceStore
from chromamcp.trend import evaluate_trend

__all__ = ["build_server", "main"]

_INSTRUCTIONS = (
    "ChromaMCP measures chromatography — system-suitability metrics, each with "
    "its cited formula and fixture reference evidence, bounded sequence "
    "evaluation against a laboratory's own written criteria, and deterministic "
    "longitudinal QC against explicit historical baselines.  Every response carries a provenance "
    "block and every metric names the peak or pair it was measured on.  It "
    "reports measurements, never a verdict on a method."
)
_TIMESTAMP_NOTE = "run time, not acquisition time"


def _utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _content_key(*parts: object) -> str:
    """A short digest of the request and its input — a reproducible handle name."""
    joined = "\x1f".join(str(part) for part in parts)
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()[:12]


def _result(payload: dict[str, object]) -> CallToolResult:
    """Serialise a response once as compact UTF-8 JSON in one text block.

    The SDK otherwise pretty-prints a returned mapping into ``content`` and
    repeats the same data in ``structuredContent``, doubling the wire payload.
    Compact single-block serialization keeps the response bounded without
    dropping the evidence fields (``AGENTS.md`` §1.7 keeps serialization
    deterministic: insertion order, fixed separators, no clock inside
    ``provenance``).
    """
    text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return CallToolResult(content=[TextContent(type="text", text=text)])


def _provenance(
    source: str | None,
    sha256: str | None,
    *,
    operation: dict[str, object],
    axes: object,
    reader: str = "chromamcp.io.mzml",
    reconstruction: dict[str, object] | None = None,
) -> dict[str, object]:
    """The deterministic half of the response: no clock, no allocation order.

    Same input file + same parameters + same versions ⇒ byte-identical content
    here (``AGENTS.md`` §1.7).  The run time is in the sibling ``event`` block,
    which is metadata about the call rather than part of the evidence.
    """
    block: dict[str, object] = {
        "input_file": None if source is None else {"path": source, "sha256": sha256},
        "reader": reader,
        "library_versions": asdict(library_versions()),
        "criteria": None,
        "measurement_uncertainty": "not-evaluated",
        "operation": operation,
        "axes": axes,
    }
    if reconstruction is not None:
        block["reconstruction"] = reconstruction
    return block


def _event() -> dict[str, object]:
    """When the call ran.  Outside the evidence block by design."""
    return {"timestamp_utc": _utc_now(), "timestamp_note": _TIMESTAMP_NOTE}


_DUPLICATED_EXTRACTION_KEYS = (
    "intensity_units",
    "mzml_container",
    "max_spectra",
    "resource_limit_counts",
    "source_time_unit_accession",
    "source_time_unit_name",
    "time_conversion_factor_to_min",
)
_SELECTED_COUNTER_PAIRS = (
    ("selected_representation_counts", "representation_counts"),
    ("selected_polarity_counts", "polarity_counts"),
    ("selected_empty_peak_array_spectra", "empty_peak_array_spectra"),
)


def _compact_reconstruction(
    *,
    origin: str,
    extraction_parameters: dict[str, object],
    acquisition: dict[str, object],
    completeness: dict[str, object],
    missing_observations: list[dict[str, object]],
    warnings: list[str],
    mzml_container: str,
) -> dict[str, object]:
    """Keep adapter provenance while removing metadata repeated elsewhere.

    Source time-unit fields and intensity units live in ``provenance.axes``,
    limits live in ``completeness`` and the backend lives at the response top
    level.  Selected acquisition counters identical to their full counters,
    the selected ms-level count derivable from the ms-level histogram and the
    selected level equal to the extraction ``ms_level`` are omitted; the
    histograms themselves are omitted only when they carry the single selected
    level with the complete scanned-spectra count.  When a filter makes these
    differ they remain here.
    """
    extraction = dict(extraction_parameters)
    for key in _DUPLICATED_EXTRACTION_KEYS:
        extraction.pop(key, None)
    selected_acquisition = dict(acquisition)
    # Coverage keys already carry ``_min``; the axis unit catalog carries the unit.
    selected_acquisition.pop("retention_time_units", None)
    for selected_key, complete_key in _SELECTED_COUNTER_PAIRS:
        if selected_acquisition.get(selected_key) == selected_acquisition.get(
            complete_key
        ):
            selected_acquisition.pop(selected_key, None)
    counts = selected_acquisition.get("spectrum_counts_by_ms_level")
    selected_ms_level = selected_acquisition.get("selected_ms_level")
    if isinstance(counts, dict) and selected_acquisition.get(
        "selected_ms_level_spectra"
    ) == counts.get(str(selected_ms_level)):
        selected_acquisition.pop("selected_ms_level_spectra", None)
    if selected_ms_level == extraction.get("ms_level"):
        selected_acquisition.pop("selected_ms_level", None)
        if isinstance(counts, dict) and counts == {
            str(selected_ms_level): selected_acquisition.get("scanned_spectra")
        }:
            selected_acquisition.pop("spectrum_counts_by_ms_level", None)
    compact_completeness = dict(completeness)
    if compact_completeness.get("scanned_spectra") == selected_acquisition.get(
        "scanned_spectra"
    ):
        compact_completeness.pop("scanned_spectra", None)
    return {
        "origin": origin,
        "extraction_parameters": extraction,
        "acquisition": selected_acquisition,
        "completeness": compact_completeness,
        "missing_observations": missing_observations,
        "warnings": warnings,
        "mzml_container": mzml_container,
    }


def _metric(
    result: MetricResult, *, subject: str, peaks: list[str]
) -> dict[str, object]:
    """One metric row, naming the subject it was measured on.

    ``measurement_id`` is ``"<metric id>@<subject>"`` and is reproducible for the
    same request, so two rows for the same subject cannot be confused for each
    other by their position in the list.
    """
    return {
        "measurement_id": f"{result.metric_id}@{subject}",
        "metric_id": result.metric_id,
        "subject": subject,
        "peaks": peaks,
        "value": result.value,
        "unit": result.unit,
        "formula_id": result.formula_id,
        "estimator_fixture_tolerance": (
            None
            if result.estimator_fixture_tolerance is None
            else asdict(result.estimator_fixture_tolerance)
        ),
        "verdict": "not-evaluated",
    }


def _finite_endpoint_range(low: float, high: float) -> list[float] | None:
    low_value = float(low)
    high_value = float(high)
    if not (math.isfinite(low_value) and math.isfinite(high_value)):
        return None
    return [low_value, high_value]


def _axis_parts(
    chromatogram: Chromatogram,
) -> tuple[dict[str, object], dict[str, object]]:
    """Time-unit and intensity-unit metadata, shared across channels."""
    time_meta: dict[str, object] = {
        "unit": "min",
        "source_unit": {
            "accession": chromatogram.source_time_unit_accession,
            "name": chromatogram.source_time_unit_name,
            "cv_ref": chromatogram.source_time_unit_cv_ref,
        },
        "conversion_factor_to_min": chromatogram.time_conversion_factor,
    }
    intensity_meta: dict[str, object] = {
        "unit": chromatogram.intensity_unit,
        "source_unit": {
            "accession": chromatogram.intensity_unit_accession,
            "name": chromatogram.intensity_unit_name,
            "cv_ref": chromatogram.intensity_unit_cv_ref,
        },
    }
    return time_meta, intensity_meta


def _source_range(chromatogram: Chromatogram) -> list[float] | None:
    if not chromatogram.n_points:
        return None
    return _finite_endpoint_range(
        chromatogram.source_time[0], chromatogram.source_time[-1]
    )


def _axes(chromatogram: Chromatogram) -> dict[str, object]:
    """Full source-axis metadata for single-channel tools."""
    time_meta, intensity_meta = _axis_parts(chromatogram)
    return {
        "time": {**time_meta, "source_range": _source_range(chromatogram)},
        "intensity": intensity_meta,
    }


def _axis_catalog(
    chromatograms: tuple[Chromatogram, ...],
) -> tuple[dict[str, list[dict[str, object]]], list[dict[str, object]]]:
    """Deduplicated axis metadata and per-channel references.

    Channels in one response usually share source-unit metadata; it is
    published once in ``provenance.axes`` and each channel keeps its indices
    and its own source time range.
    """
    time_units: list[dict[str, object]] = []
    intensity_units: list[dict[str, object]] = []
    time_index: dict[str, int] = {}
    intensity_index: dict[str, int] = {}
    refs: list[dict[str, object]] = []
    for chromatogram in chromatograms:
        time_meta, intensity_meta = _axis_parts(chromatogram)
        time_key = json.dumps(
            time_meta, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )
        if time_key not in time_index:
            time_index[time_key] = len(time_units)
            time_units.append(time_meta)
        intensity_key = json.dumps(
            intensity_meta, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )
        if intensity_key not in intensity_index:
            intensity_index[intensity_key] = len(intensity_units)
            intensity_units.append(intensity_meta)
        refs.append(
            {
                "time": time_index[time_key],
                "intensity": intensity_index[intensity_key],
                "range": _source_range(chromatogram),
            }
        )
    return {"time": time_units, "intensity": intensity_units}, refs


def _type_terms(chromatogram: Chromatogram) -> list[dict[str, object]]:
    return [
        {
            "accession": term.accession,
            "name": term.name,
            "cv_ref": term.cv_ref,
        }
        for term in chromatogram.chromatogram_type_terms
    ]


def _eligibility(chromatogram: Chromatogram) -> dict[str, object]:
    """Per-channel status and reason; the shared scope is published once."""
    eligibility = chromatogram.measurement_eligibility
    return {"status": eligibility.status, "reason": eligibility.reason}


def _channel_type_metadata(chromatogram: Chromatogram) -> dict[str, object]:
    return {
        "chromatogram_kind": chromatogram.kind.value,
        "chromatogram_type_terms": _type_terms(chromatogram),
        "measurement_eligibility": _eligibility(chromatogram),
    }


def _channel(chromatogram: Chromatogram, axes: dict[str, object]) -> dict[str, object]:
    return {
        "id": chromatogram.id,
        "kind": chromatogram.kind.value,
        "chromatogram_type_terms": _type_terms(chromatogram),
        "measurement_eligibility": _eligibility(chromatogram),
        "n_points": chromatogram.n_points,
        "origin": chromatogram.origin,
        "axes": axes,
    }


def _as_float(value: object) -> float:
    assert isinstance(value, (int, float))
    return float(value)


def _as_mapping(value: object) -> dict[str, object]:
    assert isinstance(value, dict)
    return value


def _as_str(value: object) -> str:
    assert isinstance(value, str)
    return value


def _peak_id(channel: int, left: int, right: int) -> str:
    """A peak's id encodes the channel and the window it was measured over."""
    return f"peak:c{channel}:w{left}-{right}"


def _measure(
    time: NDArray[np.float64],
    intensity: NDArray[np.float64],
    left: int,
    right: int,
    *,
    channel: int,
    intensity_unit: str = "unknown",
) -> dict[str, object]:
    """Measure one caller-supplied window, against a linear baseline.

    The row carries everything a reader needs to redo the measurement: the
    window in indices and in retention time, the baseline rule, the apex, the
    widths, and the area as a metric row with its formula id and tolerance.
    Apex selection and interpolation use intensity above the same anchored line
    as height, widths and area; the raw-intensity maximum is not used.
    """
    if not 0 <= left < right < int(time.size):
        raise ToolError(
            f"window [{left}, {right}] must satisfy 0 <= left < right < n_points."
        )
    peak = _peak_id(channel, left, right)
    baseline: Baseline = resolve_baseline(
        BaselineRule.LINEAR, time, intensity, left_index=left, right_index=right
    )
    apex = find_apex(
        time,
        intensity,
        baseline=baseline,
        left_index=left,
        right_index=right,
    )
    half = half_height_width(time, intensity, baseline=baseline, apex=apex)
    five = five_percent_width(time, intensity, baseline=baseline, apex=apex)
    area = peak_area(
        time,
        intensity,
        baseline=baseline,
        left_index=left,
        right_index=right,
        intensity_unit=intensity_unit,
    )
    height = peak_height(
        apex_intensity=apex.intensity,
        baseline_at_apex=baseline.value(apex.time),
        intensity_unit=intensity_unit,
    )
    return {
        "id": peak,
        "channel": channel,
        "intensity_unit": intensity_unit,
        "window": {
            "left_index": left,
            "right_index": right,
            "t_left_min": float(time[left]),
            "t_right_min": float(time[right]),
        },
        "baseline_rule": BaselineRule.LINEAR.value,
        "baseline_anchors": {
            "left": {
                "index": left,
                "time_min": float(time[left]),
                "intensity": float(intensity[left]),
            },
            "right": {
                "index": right,
                "time_min": float(time[right]),
                "intensity": float(intensity[right]),
            },
        },
        "apex": {
            "index": apex.index,
            "time_min": apex.time,
            "intensity": apex.intensity,
            "baseline": baseline.value(apex.time),
            "height": height.value,
        },
        "widths": {
            "half_min": half.width,
            "at_5pct_min": five.width,
            "front_5pct_min": five.front_distance,
        },
        "measurements": {
            "area": _metric(area, subject=peak, peaks=[peak]),
            "height": _metric(height, subject=peak, peaks=[peak]),
        },
    }


def _per_peak(
    rows: list[dict[str, object]], void_time: float | None
) -> list[dict[str, object]]:
    out: list[dict[str, object]] = []
    for row in rows:
        peak = _as_str(row["id"])
        apex = _as_mapping(row["apex"])
        widths = _as_mapping(row["widths"])
        apex_time = _as_float(apex["time_min"])
        out.append(
            _metric(
                plate_number(
                    apex_time=apex_time,
                    half_height_width=_as_float(widths["half_min"]),
                ),
                subject=peak,
                peaks=[peak],
            )
        )
        out.append(
            _metric(
                symmetry_factor(
                    width_at_5pct=_as_float(widths["at_5pct_min"]),
                    front_distance_at_5pct=_as_float(widths["front_5pct_min"]),
                ),
                subject=peak,
                peaks=[peak],
            )
        )
        out.append(
            _metric(
                peak_height(
                    apex_intensity=_as_float(apex["intensity"]),
                    baseline_at_apex=_as_float(apex["baseline"]),
                    intensity_unit=_as_str(row["intensity_unit"]),
                ),
                subject=peak,
                peaks=[peak],
            )
        )
        if void_time is not None:
            out.append(
                _metric(
                    capacity_factor(apex_time=apex_time, void_time=void_time),
                    subject=peak,
                    peaks=[peak],
                )
            )
        area_row = _as_mapping(_as_mapping(row["measurements"])["area"])
        out.append(dict(area_row))
    return out


def _indices(pair: list[int], n_rows: int) -> tuple[int, int]:
    if len(pair) != 2:
        raise ToolError(f"a pair must be two peak indices, got {pair!r}.")
    first, second = pair
    if not 0 <= first < second < n_rows:
        raise ToolError(
            f"pair {pair!r} must satisfy 0 <= first < second < {n_rows} peaks."
        )
    return first, second


def _per_pair(
    rows: list[dict[str, object]],
    pairs: list[list[int]],
    void_time: float | None,
) -> list[dict[str, object]]:
    out: list[dict[str, object]] = []
    for pair in pairs:
        first, second = _indices(pair, len(rows))
        low, high = rows[first], rows[second]
        low_id = _as_str(low["id"])
        high_id = _as_str(high["id"])
        subject = f"{low_id}|{high_id}"
        low_apex, high_apex = _as_mapping(low["apex"]), _as_mapping(high["apex"])
        low_widths = _as_mapping(low["widths"])
        high_widths = _as_mapping(high["widths"])
        out.append(
            _metric(
                resolution(
                    first_apex_time=_as_float(low_apex["time_min"]),
                    first_half_height_width=_as_float(low_widths["half_min"]),
                    second_apex_time=_as_float(high_apex["time_min"]),
                    second_half_height_width=_as_float(high_widths["half_min"]),
                ),
                subject=subject,
                peaks=[low_id, high_id],
            )
        )
        if void_time is not None:
            out.append(
                _metric(
                    selectivity(
                        first_apex_time=_as_float(low_apex["time_min"]),
                        second_apex_time=_as_float(high_apex["time_min"]),
                        void_time=void_time,
                    ),
                    subject=subject,
                    peaks=[low_id, high_id],
                )
            )
    return out


def build_server(*, policy: FilesystemPolicy | None = None) -> MCPServer:
    """Build the server: its tool set, a reference store and a path policy.

    *policy* defaults to :func:`~chromamcp.security.policy_from_env`, i.e. the
    root named by ``CHROMAMCP_ALLOWED_ROOT`` or the working directory.
    """
    server: MCPServer = MCPServer(
        name="chromamcp", version=__version__, instructions=_INSTRUCTIONS
    )
    store = ReferenceStore()
    policy = policy_from_env() if policy is None else policy

    @server.tool(
        name="load_chromatogram",
        description=(
            "Read stored mzML chromatogram channels, or explicitly reconstruct "
            "TIC/BPC/XIC from spectra through the released MSMCP adapter."
        ),
    )
    def load_chromatogram(
        path: str,
        reconstruct_from_spectra: bool = False,
        targets_mz: list[float] | None = None,
        tolerance: float = 5.0,
        tolerance_unit: Literal["ppm", "Da"] = "ppm",
        ms_level: int = 1,
        retention_time_range_min: list[float] | None = None,
        max_spectra: int = MAX_SPECTRA,
    ) -> CallToolResult:
        if not reconstruct_from_spectra and (
            targets_mz
            or tolerance != 5.0
            or tolerance_unit != "ppm"
            or ms_level != 1
            or retention_time_range_min is not None
            or max_spectra != MAX_SPECTRA
        ):
            raise ToolError(
                "reconstruction parameters require reconstruct_from_spectra=true; "
                "stored mzML chromatogramList mode was requested."
            )
        reconstruction: dict[str, object] | None = None
        try:
            if reconstruct_from_spectra:
                if retention_time_range_min is not None:
                    if len(retention_time_range_min) != 2:
                        raise ToolError(
                            "retention_time_range_min must be [start, end]."
                        )
                    rt_range = (
                        retention_time_range_min[0],
                        retention_time_range_min[1],
                    )
                else:
                    rt_range = None
                adapter_result = read_spectrum_chromatograms(
                    path,
                    policy=policy,
                    targets_mz=targets_mz or [],
                    tolerance=tolerance,
                    tolerance_unit=tolerance_unit,
                    ms_level=ms_level,
                    retention_time_range_min=rt_range,
                    max_spectra=max_spectra,
                )
                snapshot = adapter_result.source
                chromatograms = adapter_result.chromatograms
                reader = BACKEND_NAME
                backend_version = adapter_result.backend_version
                reconstruction = _compact_reconstruction(
                    origin="reconstructed_from_spectra",
                    extraction_parameters=adapter_result.extraction_parameters,
                    acquisition=adapter_result.acquisition,
                    completeness=adapter_result.completeness,
                    missing_observations=list(adapter_result.missing_observations),
                    warnings=list(adapter_result.warnings),
                    mzml_container=adapter_result.mzml_container,
                )
                scope = reconstructed_reader_scope()
            else:
                allowed = resolve_path(path, policy=policy)
                snapshot, chromatograms = read_chromatograms_with_source(allowed)
                reader = "chromamcp.io.mzml"
                backend_version = __version__
                scope = reader_scope()
        except ChromamcpError as exc:
            raise ToolError(str(exc)) from exc
        resolved = snapshot.path
        key_parts: tuple[object, ...] = (
            "chromatograms",
            snapshot.sha256,
            resolved,
            __version__,
        )
        if reconstruct_from_spectra:
            key_parts += (
                BACKEND_NAME,
                backend_version,
                tuple(targets_mz or []),
                tolerance,
                tolerance_unit,
                ms_level,
                tuple(retention_time_range_min)
                if retention_time_range_min is not None
                else None,
                max_spectra,
            )
        reference = store.put(
            "chromatograms",
            {
                "channels": chromatograms,
                "source": resolved,
                "sha256": snapshot.sha256,
                "n_bytes": snapshot.n_bytes,
                "reader": reader,
                "backend_version": backend_version,
                "reconstruction": reconstruction,
                "reader_scope": scope,
            },
            key=_content_key(*key_parts),
        )
        axes_catalog, axes_refs = _axis_catalog(chromatograms)
        return _result(
            {
                "schema_version": EVIDENCE_SCHEMA_VERSION,
                "reference": reference,
                "reader_scope": scope,
                "backend": {"name": reader, "version": backend_version},
                "reconstruction": reconstruction,
                "measurement_scope": MEASUREMENT_SCOPE,
                "n_channels": len(chromatograms),
                "n_bytes": snapshot.n_bytes,
                "channels": [
                    _channel(item, ref)
                    for item, ref in zip(chromatograms, axes_refs, strict=True)
                ],
                "provenance": _provenance(
                    resolved,
                    snapshot.sha256,
                    reader=reader,
                    axes=axes_catalog,
                    operation={"tool": "load_chromatogram"},
                ),
                "event": _event(),
            }
        )

    @server.tool(
        name="summarise_chromatogram",
        description="A compact description of a loaded handle; never the raw trace.",
    )
    def summarise_chromatogram(reference: str) -> CallToolResult:
        try:
            payload = store.get(reference, expect="chromatograms")
        except ChromamcpError as exc:
            raise ToolError(str(exc)) from exc
        chromatograms = payload["channels"]
        spans = [
            (float(item.time[0]), float(item.time[-1]))
            for item in chromatograms
            if item.n_points
        ]
        time_min: list[float] | None = None
        if spans and all(
            math.isfinite(low) and math.isfinite(high) for low, high in spans
        ):
            time_min = [min(low for low, _ in spans), max(high for _, high in spans)]
        axes_catalog, axes_refs = _axis_catalog(chromatograms)
        return _result(
            {
                "schema_version": EVIDENCE_SCHEMA_VERSION,
                "reference": reference,
                "reader_scope": payload.get("reader_scope", reader_scope()),
                "backend": {
                    "name": payload.get("reader", "chromamcp.io.mzml"),
                    "version": payload.get("backend_version", __version__),
                },
                "reconstruction": payload.get("reconstruction"),
                "measurement_scope": MEASUREMENT_SCOPE,
                "n_channels": len(chromatograms),
                "n_points_total": sum(item.n_points for item in chromatograms),
                "n_bytes": payload["n_bytes"],
                "time_min": time_min,
                "channels": [
                    _channel(item, ref)
                    for item, ref in zip(chromatograms, axes_refs, strict=True)
                ],
                "provenance": _provenance(
                    payload["source"],
                    payload["sha256"],
                    reader=payload.get("reader", "chromamcp.io.mzml"),
                    axes=axes_catalog,
                    operation={"tool": "summarise_chromatogram"},
                ),
                "event": _event(),
            }
        )

    @server.tool(
        name="integrate_peaks",
        description=(
            "Measure the caller-supplied [left, right] windows through the W2 "
            "geometry; detects nothing."
        ),
    )
    def integrate_peaks(
        reference: str, channel: int, windows: list[list[int]]
    ) -> CallToolResult:
        try:
            payload = store.get(reference, expect="chromatograms")
        except ChromamcpError as exc:
            raise ToolError(str(exc)) from exc
        chromatograms = payload["channels"]
        if not 0 <= channel < len(chromatograms):
            raise ToolError(
                f"channel {channel} is out of range; the handle has "
                f"{len(chromatograms)} channel(s)."
            )
        chromatogram = chromatograms[channel]
        eligibility = chromatogram.measurement_eligibility
        if not eligibility.eligible:
            raise ToolError(
                f"channel {channel} ({chromatogram.id!r}) is {eligibility.status} "
                f"for chromatographic peak measurements: {eligibility.reason}"
            )
        time, intensity = chromatogram.time, chromatogram.intensity
        checked_windows: list[tuple[int, int]] = []
        for index, window in enumerate(windows):
            if (
                len(window) != 2
                or isinstance(window[0], bool)
                or isinstance(window[1], bool)
                or not isinstance(window[0], int)
                or not isinstance(window[1], int)
            ):
                raise ToolError(
                    f"windows[{index}] must be [left, right] as two integers; "
                    f"got {window!r}."
                )
            checked_windows.append((window[0], window[1]))
        try:
            rows = [
                _measure(
                    time,
                    intensity,
                    left,
                    right,
                    channel=channel,
                    intensity_unit=chromatogram.intensity_unit,
                )
                for left, right in checked_windows
            ]
        except ChromamcpError as exc:
            raise ToolError(str(exc)) from exc
        axes = _axes(chromatogram)
        for row, (left, right) in zip(rows, windows, strict=True):
            row["axes"] = axes
            row["source_window"] = {
                "time": [
                    float(chromatogram.source_time[left]),
                    float(chromatogram.source_time[right]),
                ],
                "unit_accession": chromatogram.source_time_unit_accession,
            }
        peaks_ref = store.put(
            "peaks",
            {
                "rows": rows,
                "axes": axes,
                "baseline_rule": BaselineRule.LINEAR.value,
                "channel": channel,
                "windows": windows,
                "source": payload["source"],
                "sha256": payload["sha256"],
                "reader": payload.get("reader", "chromamcp.io.mzml"),
                "reconstruction": payload.get("reconstruction"),
                **_channel_type_metadata(chromatogram),
            },
            key=_content_key(
                "peaks",
                reference,
                channel,
                windows,
                BaselineRule.LINEAR.value,
            ),
        )
        return _result(
            {
                "schema_version": EVIDENCE_SCHEMA_VERSION,
                "reference": peaks_ref,
                "n_peaks": len(rows),
                "channel": channel,
                "baseline_rule": BaselineRule.LINEAR.value,
                "windows": windows,
                "peaks": rows,
                **_channel_type_metadata(chromatogram),
                "measurement_scope": MEASUREMENT_SCOPE,
                "provenance": _provenance(
                    payload["source"],
                    payload["sha256"],
                    reader=payload.get("reader", "chromamcp.io.mzml"),
                    reconstruction=payload.get("reconstruction"),
                    axes=[axes],
                    operation={
                        "tool": "integrate_peaks",
                        "arguments": {
                            "channel": channel,
                            "windows": windows,
                            "baseline_rule": BaselineRule.LINEAR.value,
                            "source_reference": reference,
                        },
                    },
                ),
                "event": _event(),
            }
        )

    @server.tool(
        name="compute_suitability",
        description=(
            "The metric panel for a peak table, each value with its formula id, "
            "fixture tolerance reference and the peak or pair it was measured on."
        ),
    )
    def compute_suitability(
        peaks: str,
        void_time: float | None = None,
        pairs: list[list[int]] | None = None,
        replicate_areas: list[float] | None = None,
    ) -> CallToolResult:
        try:
            payload = store.get(peaks, expect="peaks")
        except ChromamcpError as exc:
            raise ToolError(str(exc)) from exc
        rows = payload["rows"]
        pairs = pairs or []
        try:
            metrics = _per_peak(rows, void_time)
            metrics.extend(_per_pair(rows, pairs, void_time))
            if replicate_areas:
                subject = f"replicates:n={len(replicate_areas)}"
                metrics.append(
                    _metric(
                        rsd_replicates(replicate_areas),
                        subject=subject,
                        peaks=[],
                    )
                )
        except ChromamcpError as exc:
            raise ToolError(str(exc)) from exc
        has_peaks = bool(rows)
        not_evaluated: list[dict[str, object]] = [
            {
                "metric_id": "peak_to_valley",
                "reason": "p/v needs an unresolved pair's valley intensity, which "
                "the peak table does not carry in this unit.",
            },
            {
                "metric_id": "signal_to_noise",
                "reason": "S/N needs a blank region, which the peak table does not "
                "carry. Supply one: h is peak-to-peak noise over 20× the peak's "
                "half-height width, with 5× the permitted fallback where a 20× "
                "baseline is unobtainable.",
            },
        ]
        if not has_peaks:
            no_peaks_reason = (
                "no peaks were measured; supply at least one caller-supplied "
                "index window to integrate_peaks."
            )
            for metric_id in (
                "plate_number",
                "symmetry_factor",
                "peak_height",
                "peak_area",
                "capacity_factor",
            ):
                not_evaluated.append(
                    {"metric_id": metric_id, "reason": no_peaks_reason}
                )
        elif void_time is None:
            not_evaluated.append(
                {"metric_id": "capacity_factor", "reason": "supply void_time."}
            )
        if not pairs:
            pair_reason = (
                "no peaks were measured; supply a peak table and pairs of peak indices."
                if not has_peaks
                else "supply pairs of peak indices."
            )
            not_evaluated.append({"metric_id": "resolution", "reason": pair_reason})
            not_evaluated.append({"metric_id": "selectivity", "reason": pair_reason})
        elif void_time is None:
            not_evaluated.append(
                {"metric_id": "selectivity", "reason": "supply void_time."}
            )
        if not replicate_areas:
            not_evaluated.append(
                {"metric_id": "rsd_replicates", "reason": "supply replicate_areas."}
            )
        return _result(
            {
                "schema_version": EVIDENCE_SCHEMA_VERSION,
                "peaks": peaks,
                "n_peaks": len(rows),
                "chromatogram_kind": payload.get("chromatogram_kind"),
                "chromatogram_type_terms": payload.get("chromatogram_type_terms", []),
                "measurement_eligibility": payload.get("measurement_eligibility"),
                "measurement_scope": MEASUREMENT_SCOPE,
                "metrics": metrics,
                "not_evaluated": not_evaluated,
                "provenance": _provenance(
                    payload["source"],
                    payload["sha256"],
                    reader=payload.get("reader", "chromamcp.io.mzml"),
                    reconstruction=payload.get("reconstruction"),
                    axes=[payload["axes"]],
                    operation={
                        "tool": "compute_suitability",
                        "arguments": {
                            "peaks": peaks,
                            "void_time": void_time,
                            "pairs": pairs,
                            "replicate_areas": replicate_areas,
                            "baseline_rule": payload["baseline_rule"],
                        },
                    },
                ),
                "event": _event(),
            }
        )

    @server.tool(
        name="assess_sequence",
        description=(
            "Evaluate an explicit YAML sequence definition against a "
            "laboratory-supplied criteria YAML file; reports pass, flag and "
            "not-evaluated results with provenance."
        ),
    )
    def assess_sequence(reference: str, criteria_path: str) -> CallToolResult:
        try:
            result = evaluate_sequence(
                reference,
                criteria_path,
                policy=policy,
            )
        except ChromamcpError as exc:
            raise ToolError(str(exc)) from exc
        result["schema_version"] = EVIDENCE_SCHEMA_VERSION
        result["event"] = _event()
        return _result(result)

    @server.tool(
        name="trend_qc",
        description=(
            "Evaluate an explicit YAML longitudinal trend definition from a "
            "declared reference period; reports control-chart, run-rule, "
            "drift-slope and acceptance evidence without re-baselining."
        ),
    )
    def trend_qc(reference: str) -> CallToolResult:
        try:
            result = evaluate_trend(reference, policy=policy)
        except ChromamcpError as exc:
            raise ToolError(str(exc)) from exc
        result["schema_version"] = EVIDENCE_SCHEMA_VERSION
        result["event"] = _event()
        return _result(result)

    @server.tool(
        name="release_reference",
        description="Free a handle; it is not decorative.",
    )
    def release_reference(reference: str) -> CallToolResult:
        try:
            store.release(reference)
        except ChromamcpError as exc:
            raise ToolError(str(exc)) from exc
        return _result(
            {
                "schema_version": EVIDENCE_SCHEMA_VERSION,
                "reference": reference,
                "released": True,
                "event": _event(),
            }
        )

    return server


def main() -> None:
    """Run the server over stdio.  stdout carries protocol frames and nothing else."""
    logging.basicConfig(stream=sys.stderr)
    build_server().run("stdio")
