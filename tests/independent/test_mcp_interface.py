"""Over-the-wire checks of the real stdio MCP server against synthetic traces.

The server is spawned as a subprocess and driven with newline-delimited
JSON-RPC, so these checks cover tool registration, input schema, handle
lifecycle, unit metadata, refusal messages and deterministic provenance.  The
trace is synthetic and the expected chromatographic values come from
``tests.independent.reference``, not from production geometry or metrics.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import subprocess
import sys
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from chromamcp.security import ENV_ALLOWED_ROOT
from tests.independent import reference as ref
from tests.test_io_mzml import (
    _ACC_ABSORPTION,
    _ACC_TEMPERATURE,
    _ACC_TIC,
    _chromatogram,
    _document,
    _write,
)

_TOOLS = [
    "assess_sequence",
    "compute_suitability",
    "integrate_peaks",
    "load_chromatogram",
    "release_reference",
    "summarise_chromatogram",
    "trend_qc",
]


class _StdioServer:
    """Spawn ``python -m chromamcp.server`` and speak newline-delimited JSON-RPC."""

    def __init__(self, *, allowed_root: Path | None = None) -> None:
        env = dict(os.environ)
        if allowed_root is not None:
            env[ENV_ALLOWED_ROOT] = str(allowed_root)
        self._proc = subprocess.Popen(
            [sys.executable, "-m", "chromamcp.server"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
            env=env,
        )
        self._next_id = 0
        self._rpc(
            "initialize",
            {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "independent-check", "version": "0"},
            },
        )
        self._send(
            {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}}
        )

    def close(self) -> None:
        if self._proc.stdin is not None:
            self._proc.stdin.close()
        try:
            self._proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self._proc.kill()

    def _send(self, message: Mapping[str, object]) -> None:
        assert self._proc.stdin is not None
        self._proc.stdin.write(json.dumps(message) + "\n")
        self._proc.stdin.flush()

    def _read(self) -> dict[str, Any]:
        assert self._proc.stdout is not None
        line = self._proc.stdout.readline()
        assert line.strip(), "the server closed stdout before answering"
        frame = json.loads(line)
        assert frame["jsonrpc"] == "2.0"
        return frame

    def _rpc(self, method: str, params: Mapping[str, object]) -> dict[str, Any]:
        self._next_id += 1
        self._send(
            {
                "jsonrpc": "2.0",
                "id": self._next_id,
                "method": method,
                "params": dict(params),
            }
        )
        return self._read()

    def list_tools(self) -> list[dict[str, Any]]:
        frame = self._rpc("tools/list", {})
        result = frame["result"]
        assert isinstance(result, dict)
        return list(result["tools"])

    def call(self, name: str, arguments: Mapping[str, object]) -> dict[str, Any]:
        frame = self._rpc("tools/call", {"name": name, "arguments": dict(arguments)})
        result = frame["result"]
        assert isinstance(result, dict)
        return result


@contextmanager
def _server(tmp_path: Path) -> Iterator[_StdioServer]:
    server = _StdioServer(allowed_root=tmp_path)
    try:
        yield server
    finally:
        server.close()


def _text(result: Mapping[str, Any]) -> str:
    content = result["content"]
    assert isinstance(content, list)
    return str(content[0]["text"])


def _payload(result: Mapping[str, Any]) -> dict[str, Any]:
    assert result["isError"] is False, _text(result)
    decoded = json.loads(_text(result))
    assert isinstance(decoded, dict)
    return decoded


def _evidence_without_event(payload: Mapping[str, Any]) -> str:
    record = dict(payload)
    record.pop("event", None)
    return json.dumps(record, sort_keys=True, separators=(",", ":"))


def _channel_axes(payload: Mapping[str, Any], channel_index: int = 0) -> dict[str, Any]:
    channel = payload["channels"][channel_index]
    catalog = payload["provenance"]["axes"]
    time_unit = catalog["time"][channel["axes"]["time"]]
    intensity_unit = catalog["intensity"][channel["axes"]["intensity"]]
    return {
        "time": {**time_unit, "source_range": channel["axes"]["range"]},
        "intensity": intensity_unit,
    }


def _single_gaussian_mzml(tmp_path: Path) -> tuple[Path, Any, Any]:
    time = ref.irregular_grid(0.6, 1.4, 0.002)
    intensity = ref.gaussian_profile(time, center=1.0037, sigma=0.05, height=1.2)
    document = _document(
        [
            _chromatogram(
                "tic",
                kind_accession=_ACC_TIC,
                kind_name="total ion chromatogram",
                time=time.tolist(),
                intensity=intensity.tolist(),
                intensity_unit=("UO:0000269", "absorbance unit"),
            )
        ]
    )
    return _write(tmp_path, document, "gaussian.mzML"), time, intensity


def test_the_seven_tools_and_their_input_schemas_are_published(
    tmp_path: Path,
) -> None:
    with _server(tmp_path) as server:
        tools = server.list_tools()
    assert sorted(tool["name"] for tool in tools) == _TOOLS
    schemas = {tool["name"]: tool["inputSchema"] for tool in tools}
    expected_required = {
        "load_chromatogram": {"path"},
        "summarise_chromatogram": {"reference"},
        "integrate_peaks": {"reference", "channel", "windows"},
        "compute_suitability": {"peaks"},
        "assess_sequence": {"reference", "criteria_path"},
        "trend_qc": {"reference"},
        "release_reference": {"reference"},
    }
    for name, required in expected_required.items():
        schema = schemas[name]
        assert schema["type"] == "object"
        assert required <= set(schema["properties"])
        assert required <= set(schema.get("required", []))
    for tool in tools:
        assert str(tool["description"]).strip()


def test_single_gaussian_round_trip_units_values_and_reproducibility(
    tmp_path: Path,
) -> None:
    path, time, _ = _single_gaussian_mzml(tmp_path)
    expected_sha = hashlib.sha256(path.read_bytes()).hexdigest()
    center, sigma, height = 1.0037, 0.05, 1.2
    left_index, right_index = 0, int(time.size) - 1

    def run_pipeline() -> list[str]:
        with _server(tmp_path) as server:
            loaded = _payload(server.call("load_chromatogram", {"path": str(path)}))
            assert loaded["schema_version"] == "1.0"
            assert loaded["n_channels"] == 1
            assert loaded["channels"][0]["kind"] == "tic"
            assert loaded["channels"][0]["n_points"] == time.size
            assert "event" in loaded
            assert "timestamp_utc" not in loaded["provenance"]
            assert loaded["provenance"]["input_file"]["sha256"] == expected_sha
            axes = _channel_axes(loaded)
            assert axes["time"]["unit"] == "min"
            assert axes["time"]["conversion_factor_to_min"] == 1.0
            assert axes["time"]["source_unit"]["accession"] == "UO:0000031"
            assert axes["time"]["source_range"] == [
                float(time[0]),
                float(time[-1]),
            ]
            assert axes["intensity"]["unit"] == "absorbance unit"
            assert axes["intensity"]["source_unit"]["accession"] == "UO:0000269"
            assert (
                "indexedmzML wrapper and index" in loaded["reader_scope"]["omissions"]
            )
            summary = _payload(
                server.call(
                    "summarise_chromatogram",
                    {"reference": str(loaded["reference"])},
                )
            )
            assert summary["schema_version"] == "1.0"
            assert summary["n_points_total"] == time.size
            assert summary["time_min"] == [float(time[0]), float(time[-1])]
            assert summary["reader_scope"] == loaded["reader_scope"]

            peaks = _payload(
                server.call(
                    "integrate_peaks",
                    {
                        "reference": str(loaded["reference"]),
                        "channel": 0,
                        "windows": [[left_index, right_index]],
                    },
                )
            )
            assert peaks["n_peaks"] == 1
            assert peaks["baseline_rule"] == "linear"
            assert peaks["provenance"]["axes"] == [axes]
            row = peaks["peaks"][0]
            assert row["source_window"]["time"] == [
                float(time[0]),
                float(time[-1]),
            ]
            assert row["source_window"]["unit_accession"] == "UO:0000031"
            assert row["measurements"]["height"]["unit"] == "absorbance unit"
            assert row["measurements"]["area"]["unit"] == "absorbance unit·min"
            panel = _payload(
                server.call(
                    "compute_suitability",
                    {
                        "peaks": str(peaks["reference"]),
                        "replicate_areas": [10.0, 10.4, 9.8],
                    },
                )
            )
            assert panel["schema_version"] == "1.0"
            assert panel["n_peaks"] == 1
            return [
                _evidence_without_event(loaded),
                _evidence_without_event(summary),
                _evidence_without_event(peaks),
                _evidence_without_event(panel),
            ]

    first = run_pipeline()
    second = run_pipeline()
    assert first == second

    loaded = json.loads(first[0])
    peaks = json.loads(first[2])
    panel = json.loads(first[3])
    row = peaks["peaks"][0]
    max_step = float(
        max(time[index + 1] - time[index] for index in range(time.size - 1))
    )
    ratio = max_step / sigma
    time_tolerance = 0.02 * max_step * max_step / sigma
    height_tolerance = 0.05 * ratio * ratio
    width_tolerance = 0.25 * ratio * ratio

    apex = row["apex"]
    half = row["widths"]["half_min"]
    five = row["widths"]["at_5pct_min"]
    assert abs(apex["time_min"] - center) <= time_tolerance
    assert abs(apex["height"] - height) / height <= height_tolerance
    half_left, half_right = ref.gaussian_widths(sigma=sigma, fraction=0.5)
    five_left, five_right = ref.gaussian_widths(sigma=sigma, fraction=0.05)
    assert abs(half - (half_right - half_left)) / (half_right - half_left) <= (
        width_tolerance
    )
    assert abs(five - (five_right - five_left)) / (five_right - five_left) <= (
        width_tolerance
    )

    expected_area = ref.gaussian_area(
        float(time[0]),
        float(time[-1]),
        center=center,
        sigma=sigma,
        height=height,
    )
    observed_area = row["measurements"]["area"]["value"]
    gamma_bound = (float(time[-1] - time[0]) * max_step * max_step / 12.0) * (
        height / (sigma * sigma)
    )
    assert abs(observed_area - expected_area) <= gamma_bound

    metrics = {metric["metric_id"]: metric for metric in panel["metrics"]}
    assert {
        "plate_number",
        "symmetry_factor",
        "peak_height",
        "peak_area",
        "rsd_replicates",
    } <= set(metrics)
    for metric in metrics.values():
        assert metric["formula_id"]
        assert metric["verdict"] == "not-evaluated"
        reference = metric["estimator_fixture_tolerance"]
        assert reference["applicability"] == "not-evaluated"
        assert reference["applied_bound"] is None
    assert metrics["peak_height"]["value"] == pytest.approx(
        height, rel=height_tolerance
    )
    assert metrics["peak_area"]["value"] == pytest.approx(
        expected_area, abs=gamma_bound
    )
    assert metrics["plate_number"]["value"] == pytest.approx(
        5.54 * (center / (half_right - half_left)) ** 2,
        rel=2.0 * width_tolerance + time_tolerance / center,
    )
    assert metrics["symmetry_factor"]["value"] == pytest.approx(
        1.0, abs=2.0 * width_tolerance
    )
    replicate_areas = [10.0, 10.4, 9.8]
    replicate_mean = sum(replicate_areas) / len(replicate_areas)
    replicate_sd = math.sqrt(
        sum((value - replicate_mean) ** 2 for value in replicate_areas)
        / (len(replicate_areas) - 1)
    )
    assert metrics["rsd_replicates"]["value"] == pytest.approx(
        100.0 * replicate_sd / replicate_mean, rel=1e-12
    )
    not_evaluated = {item["metric_id"] for item in panel["not_evaluated"]}
    assert {"peak_to_valley", "signal_to_noise", "resolution", "selectivity"} <= (
        not_evaluated
    )
    assert loaded["provenance"]["measurement_uncertainty"] == "not-evaluated"


def test_non_ms_absorption_chromatogram_workflow_uses_retained_type_and_units(
    tmp_path: Path,
) -> None:
    center, sigma, height = 1.0037, 0.05, 1.2
    time = ref.irregular_grid(0.6, 1.4, 0.002)
    intensity = ref.gaussian_profile(time, center=center, sigma=sigma, height=height)
    document = _document(
        [
            _chromatogram(
                "uv_230",
                kind_accession=_ACC_ABSORPTION,
                kind_name="absorption chromatogram",
                time=time.tolist(),
                intensity=intensity.tolist(),
                intensity_unit=("UO:0000269", "absorbance unit"),
            )
        ]
    )
    path = _write(tmp_path, document, "absorbance.mzML")
    left_index, right_index = 0, int(time.size) - 1

    with _server(tmp_path) as server:
        loaded = _payload(server.call("load_chromatogram", {"path": str(path)}))
        assert loaded["channels"][0]["kind"] == "absorption"
        assert loaded["channels"][0]["chromatogram_type_terms"] == [
            {
                "accession": _ACC_ABSORPTION,
                "name": "absorption chromatogram",
                "cv_ref": "MS",
            }
        ]
        assert loaded["channels"][0]["measurement_eligibility"]["status"] == "eligible"
        axes = _channel_axes(loaded)
        assert axes["intensity"]["unit"] == "absorbance unit"
        assert axes["intensity"]["source_unit"]["accession"] == "UO:0000269"

        peaks = _payload(
            server.call(
                "integrate_peaks",
                {
                    "reference": str(loaded["reference"]),
                    "channel": 0,
                    "windows": [[left_index, right_index]],
                },
            )
        )
        panel = _payload(
            server.call(
                "compute_suitability",
                {"peaks": str(peaks["reference"])},
            )
        )

    row = peaks["peaks"][0]
    assert row["measurements"]["height"]["unit"] == "absorbance unit"
    assert row["measurements"]["area"]["unit"] == "absorbance unit·min"
    max_step = float(
        max(time[index + 1] - time[index] for index in range(time.size - 1))
    )
    ratio = max_step / sigma
    height_tolerance = 0.05 * ratio * ratio
    assert row["measurements"]["height"]["value"] == pytest.approx(
        height, rel=height_tolerance
    )
    expected_area = ref.gaussian_area(
        float(time[0]),
        float(time[-1]),
        center=center,
        sigma=sigma,
        height=height,
    )
    gamma_bound = (float(time[-1] - time[0]) * max_step * max_step / 12.0) * (
        height / (sigma * sigma)
    )
    assert abs(row["measurements"]["area"]["value"] - expected_area) <= gamma_bound
    metrics = {metric["metric_id"] for metric in panel["metrics"]}
    assert {"plate_number", "symmetry_factor", "peak_height", "peak_area"} <= metrics
    assert panel["chromatogram_kind"] == "absorption"
    assert panel["measurement_eligibility"]["status"] == "eligible"


def test_ancillary_temperature_channel_is_not_a_chromatographic_peak_workflow(
    tmp_path: Path,
) -> None:
    time = [0.0, 0.5, 1.0]
    intensity = [40.0, 42.0, 41.0]
    document = _document(
        [
            _chromatogram(
                "oven",
                kind_accession=_ACC_TEMPERATURE,
                kind_name="temperature chromatogram",
                time=time,
                intensity=intensity,
            )
        ]
    )
    path = _write(tmp_path, document, "temperature.mzML")

    with _server(tmp_path) as server:
        loaded = _payload(server.call("load_chromatogram", {"path": str(path)}))
        channel = loaded["channels"][0]
        assert channel["kind"] == "temperature"
        assert channel["measurement_eligibility"]["status"] == "not-applicable"

        summary = _payload(
            server.call(
                "summarise_chromatogram",
                {"reference": str(loaded["reference"])},
            )
        )
        assert summary["n_channels"] == 1
        assert summary["n_points_total"] == 3

        refused = server.call(
            "integrate_peaks",
            {
                "reference": str(loaded["reference"]),
                "channel": 0,
                "windows": [[0, 2]],
            },
        )
        assert refused["isError"] is True
        reason = _text(refused)
        assert "not-applicable" in reason
        assert "not a chromatographic detector response" in reason


def test_two_peak_panel_resolution_selectivity_and_handle_refusal(
    tmp_path: Path,
) -> None:
    first = ref.GaussianPeak(center=1.0, sigma=0.04, height=1.0)
    second = ref.GaussianPeak(center=1.6, sigma=0.04, height=1.0)
    (
        first_apex_time,
        _,
        second_apex_time,
        _,
        _,
        _,
        first_width,
        second_width,
        _,
    ) = ref.two_gaussian_percent_widths(first, second, fraction=0.5, low=0.5, high=2.1)
    expected_resolution = (
        1.18 * (second_apex_time - first_apex_time) / (first_width + second_width)
    )
    void_time = 0.3
    expected_selectivity = (second_apex_time - void_time) / (
        first_apex_time - void_time
    )
    time = ref.irregular_grid(0.5, 2.1, 0.002)
    intensity = ref.two_gaussian_profile(time, first, second)
    midpoint = int(time.searchsorted(1.3))
    document = _document(
        [
            _chromatogram(
                "tic",
                kind_accession=_ACC_TIC,
                kind_name="total ion chromatogram",
                time=time.tolist(),
                intensity=intensity.tolist(),
            )
        ]
    )
    path = _write(tmp_path, document, "pair.mzML")

    with _server(tmp_path) as server:
        loaded = _payload(server.call("load_chromatogram", {"path": str(path)}))
        peaks = _payload(
            server.call(
                "integrate_peaks",
                {
                    "reference": str(loaded["reference"]),
                    "channel": 0,
                    "windows": [
                        [0, midpoint - 1],
                        [midpoint, int(time.size) - 1],
                    ],
                },
            )
        )
        panel = _payload(
            server.call(
                "compute_suitability",
                {
                    "peaks": str(peaks["reference"]),
                    "void_time": void_time,
                    "pairs": [[0, 1]],
                },
            )
        )
        released = _payload(
            server.call("release_reference", {"reference": str(peaks["reference"])})
        )
        after_release = server.call(
            "compute_suitability", {"peaks": str(peaks["reference"])}
        )

    assert released["released"] is True
    assert after_release["isError"] is True
    assert "unknown" in _text(after_release) or "released" in _text(after_release)

    metrics = {metric["metric_id"]: metric for metric in panel["metrics"]}
    assert {"resolution", "selectivity", "capacity_factor"} <= set(metrics)
    max_step = float(
        max(time[index + 1] - time[index] for index in range(time.size - 1))
    )
    ratio = max_step / 0.04
    time_tolerance = 0.02 * max_step * max_step / 0.04
    width_tolerance = 0.25 * ratio * ratio
    resolution_tolerance = width_tolerance + 2.0 * time_tolerance / (
        second_apex_time - first_apex_time
    )
    assert metrics["resolution"]["value"] == pytest.approx(
        expected_resolution, rel=resolution_tolerance
    )
    assert metrics["selectivity"]["value"] == pytest.approx(
        expected_selectivity,
        rel=time_tolerance
        * (1.0 / (second_apex_time - void_time) + 1.0 / (first_apex_time - void_time)),
    )
    assert metrics["resolution"]["unit"] == "dimensionless"
    assert metrics["selectivity"]["unit"] == "dimensionless"
    for metric_id in ("resolution", "selectivity"):
        assert metrics[metric_id]["formula_id"]
        assert (
            metrics[metric_id]["estimator_fixture_tolerance"]["applicability"]
            == "not-evaluated"
        )


@pytest.mark.parametrize(
    "time",
    [
        [math.nan, 1.0, 2.0, 3.0],
        [0.0, 1.0, 2.0, math.inf],
    ],
)
def test_nonfinite_time_endpoints_emit_valid_json_and_null_ranges(
    tmp_path: Path, time: list[float]
) -> None:
    path = _write(
        tmp_path,
        _document(
            [
                _chromatogram(
                    "tic",
                    kind_accession=_ACC_TIC,
                    kind_name="total ion chromatogram",
                    time=time,
                    intensity=[1.0] * len(time),
                )
            ]
        ),
        "nonfinite-time.mzML",
    )

    def reject_constant(token: str) -> None:
        raise AssertionError(f"non-standard JSON token reached the wire: {token}")

    with _server(tmp_path) as server:
        loaded_result = server.call("load_chromatogram", {"path": str(path)})
        assert loaded_result["isError"] is False
        loaded_text = _text(loaded_result)
        json.loads(loaded_text, parse_constant=reject_constant)
        loaded = json.loads(loaded_text)
        assert loaded["channels"][0]["axes"]["range"] is None
        assert _channel_axes(loaded)["time"]["source_range"] is None

        summary_result = server.call(
            "summarise_chromatogram",
            {"reference": str(loaded["reference"])},
        )
        assert summary_result["isError"] is False
        summary_text = _text(summary_result)
        json.loads(summary_text, parse_constant=reject_constant)
        summary = json.loads(summary_text)
        assert summary["time_min"] is None
        assert summary["channels"][0]["axes"]["range"] is None
        assert _channel_axes(summary)["time"]["source_range"] is None

        peaks = server.call(
            "integrate_peaks",
            {
                "reference": str(loaded["reference"]),
                "channel": 0,
                "windows": [[0, len(time) - 1]],
            },
        )
        assert peaks["isError"] is True
        assert "non-finite" in _text(peaks)


def test_refusals_and_empty_peak_table_are_explicit_over_the_wire(
    tmp_path: Path,
) -> None:
    time = ref.regular_grid(0.0, 1.0, 0.01)
    valid_intensity = ref.gaussian_profile(time, center=0.5, sigma=0.05, height=1.0)
    nonfinite_intensity = valid_intensity.copy()
    nonfinite_intensity[10] = math.nan
    nonfinite_path = _write(
        tmp_path,
        _document(
            [
                _chromatogram(
                    "tic",
                    kind_accession=_ACC_TIC,
                    kind_name="total ion chromatogram",
                    time=time.tolist(),
                    intensity=nonfinite_intensity.tolist(),
                )
            ]
        ),
        "nonfinite.mzML",
    )
    missing_unit_path = _write(
        tmp_path,
        _document(
            [
                _chromatogram(
                    "tic",
                    kind_accession=_ACC_TIC,
                    kind_name="total ion chromatogram",
                    time=time.tolist(),
                    intensity=valid_intensity.tolist(),
                    time_unit=None,
                )
            ]
        ),
        "missing-unit.mzML",
    )
    valid_path = _write(
        tmp_path,
        _document(
            [
                _chromatogram(
                    "tic",
                    kind_accession=_ACC_TIC,
                    kind_name="total ion chromatogram",
                    time=time.tolist(),
                    intensity=valid_intensity.tolist(),
                )
            ]
        ),
        "trace.mzML",
    )
    bad_time_path = _write(
        tmp_path,
        _document(
            [
                _chromatogram(
                    "tic",
                    kind_accession=_ACC_TIC,
                    kind_name="total ion chromatogram",
                    time=[0.0, 0.5, 0.5, 1.0],
                    intensity=[0.0, 1.0, 1.0, 0.0],
                )
            ]
        ),
        "duplicate-time.mzML",
    )

    with _server(tmp_path) as server:
        missing_unit = server.call(
            "load_chromatogram", {"path": str(missing_unit_path)}
        )
        assert missing_unit["isError"] is True
        assert "time unit" in _text(missing_unit).lower()

        missing_file = server.call(
            "load_chromatogram", {"path": str(tmp_path / "missing.mzML")}
        )
        assert missing_file["isError"] is True

        loaded_nonfinite = _payload(
            server.call("load_chromatogram", {"path": str(nonfinite_path)})
        )
        nonfinite_peaks = server.call(
            "integrate_peaks",
            {
                "reference": str(loaded_nonfinite["reference"]),
                "channel": 0,
                "windows": [[0, int(time.size) - 1]],
            },
        )
        assert nonfinite_peaks["isError"] is True
        assert "non-finite" in _text(nonfinite_peaks)

        loaded_bad_time = _payload(
            server.call("load_chromatogram", {"path": str(bad_time_path)})
        )
        bad_time_peaks = server.call(
            "integrate_peaks",
            {
                "reference": str(loaded_bad_time["reference"]),
                "channel": 0,
                "windows": [[0, 3]],
            },
        )
        assert bad_time_peaks["isError"] is True
        assert "strictly increasing" in _text(bad_time_peaks)

        loaded = _payload(server.call("load_chromatogram", {"path": str(valid_path)}))
        bad_window = server.call(
            "integrate_peaks",
            {
                "reference": str(loaded["reference"]),
                "channel": 0,
                "windows": [[5, 2]],
            },
        )
        assert bad_window["isError"] is True
        assert "window" in _text(bad_window).lower()

        empty_peaks = _payload(
            server.call(
                "integrate_peaks",
                {
                    "reference": str(loaded["reference"]),
                    "channel": 0,
                    "windows": [],
                },
            )
        )
        assert empty_peaks["n_peaks"] == 0
        empty_panel = _payload(
            server.call("compute_suitability", {"peaks": str(empty_peaks["reference"])})
        )
        assert empty_panel["metrics"] == []
        missing_ids = {item["metric_id"] for item in empty_panel["not_evaluated"]}
        assert {
            "plate_number",
            "symmetry_factor",
            "peak_height",
            "peak_area",
            "capacity_factor",
            "resolution",
            "selectivity",
            "signal_to_noise",
            "peak_to_valley",
            "rsd_replicates",
        } <= missing_ids
