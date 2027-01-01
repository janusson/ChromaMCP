"""W8 tests — the stdio MCP surface.

The gate is an **over-the-wire** session: the server is spawned as a subprocess
and driven with newline-delimited JSON-RPC on stdin/stdout, so the tests exercise
the wire and not the local functions; see the
[surface map](../docs/m1-implemented-contract.md#mcp-surface). Everything on
stdout must parse as a JSON-RPC frame; a tool error must arrive as ``isError``
with its text intact; and a 100k-point chromatogram must round-trip as a handle.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from chromamcp.errors import ReferenceError
from chromamcp.security import ENV_ALLOWED_ROOT
from chromamcp.server import ReferenceStore
from tests.test_io_mzml import (
    _ACC_ABSORPTION,
    _ACC_FLOW_RATE,
    _ACC_PRESSURE,
    _ACC_TEMPERATURE,
    _ACC_TIC,
    _chromatogram,
    _document,
    _write,
)

_REF = "ptr:chrom:"
_TOOLS = [
    "assess_sequence",
    "compute_suitability",
    "integrate_peaks",
    "load_chromatogram",
    "release_reference",
    "summarise_chromatogram",
    "trend_qc",
]


def _trace(n_points: int, *, step: float = 0.001) -> tuple[list[float], list[float]]:
    time = np.arange(n_points, dtype=np.float64) * step
    centre = 0.5 * (float(time[0]) + float(time[-1]))
    intensity = np.exp(-0.5 * ((time - centre) / 0.05) ** 2)
    return time.tolist(), intensity.tolist()


def _mzml(tmp_path: Path, n_points: int = 400) -> Path:
    time, intensity = _trace(n_points)
    text = _document(
        [
            _chromatogram(
                "tic",
                kind_accession=_ACC_TIC,
                kind_name="total ion chromatogram",
                time=time,
                intensity=intensity,
            )
        ]
    )
    return _write(tmp_path, text)


def _two_peak_trace(
    n_points: int = 500, *, step: float = 0.001
) -> tuple[list[float], list[float]]:
    time = np.arange(n_points, dtype=np.float64) * step
    intensity = np.exp(-0.5 * ((time - 0.15) / 0.03) ** 2) + 0.8 * np.exp(
        -0.5 * ((time - 0.35) / 0.03) ** 2
    )
    return time.tolist(), intensity.tolist()


def _mzml_two_peaks(tmp_path: Path) -> Path:
    time, intensity = _two_peak_trace()
    text = _document(
        [
            _chromatogram(
                "tic",
                kind_accession=_ACC_TIC,
                kind_name="total ion chromatogram",
                time=time,
                intensity=intensity,
            )
        ]
    )
    return _write(tmp_path, text)


def _unicode_multichannel_mzml(tmp_path: Path) -> Path:
    """A long Unicode nested path and five channels with Unicode metadata."""
    time, intensity = _trace(100)
    document = _document(
        [
            _chromatogram(
                "tic_总离子流_01",
                kind_accession=_ACC_TIC,
                kind_name="total ion current chromatogram",
                time=time,
                intensity=intensity,
            ),
            _chromatogram(
                "xic_样品-αβγ_02",
                kind_accession="MS:1000627",
                kind_name="selected ion current chromatogram — 样品α",
                time=time,
                intensity=intensity,
                target_mz=521.3155,
            ),
            _chromatogram(
                "bpc_基质_03",
                kind_accession="MS:1000628",
                kind_name="basepeak chromatogram",
                time=time,
                intensity=intensity,
            ),
            _chromatogram(
                "uv_230nm_吸收_04",
                kind_accession=_ACC_ABSORPTION,
                kind_name="absorption chromatogram — 吸光度",
                time=time,
                intensity=intensity,
                intensity_unit=("UO:0000269", "absorbance unit — 吸光度单位 δ"),
            ),
            _chromatogram(
                "em_发射_05",
                kind_accession="MS:1000813",
                kind_name="emission chromatogram",
                time=time,
                intensity=intensity,
            ),
        ]
    )
    leaf = "sample-样品-" + ("样品-" * 12) + "δ.mzML"
    parts = [
        "projects",
        "2027",
        "01-月",
        "study-稳定性-批次-αβγ",
        "仪器-01",
        "数据",
        "reports",
    ]
    base = tmp_path
    candidate = base.joinpath(*parts) / leaf
    target_length = 200
    if len(str(candidate)) < target_length:
        filler = "x" * max(1, target_length - len(str(candidate)) - 1)
        base = base / filler
    path = base.joinpath(*parts) / leaf
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(document, encoding="utf-8")
    return path


class _Wire:
    """A real stdio client: spawn the server and speak JSON-RPC to it."""

    def __init__(self, *, allowed_root: Path | None = None) -> None:
        env = dict(os.environ)
        if allowed_root is not None:
            env[ENV_ALLOWED_ROOT] = str(allowed_root)
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "chromamcp.server"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
            env=env,
        )
        self._id = 0
        self.last_raw = ""
        self._rpc(
            "initialize",
            {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "test", "version": "0"},
            },
        )
        self._send(
            {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}}
        )

    def close(self) -> None:
        if self.proc.stdin:
            self.proc.stdin.close()
        try:
            self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.proc.kill()

    def _send(self, message: dict[str, object]) -> None:
        assert self.proc.stdin is not None
        self.proc.stdin.write(json.dumps(message) + "\n")
        self.proc.stdin.flush()

    def _read(self) -> dict[str, object]:
        assert self.proc.stdout is not None
        line = self.proc.stdout.readline()
        assert line.strip(), "the server closed stdout"
        self.last_raw = line
        frame = json.loads(line)
        assert frame["jsonrpc"] == "2.0"
        return frame

    def _rpc(self, method: str, params: dict[str, object]) -> dict[str, object]:
        self._id += 1
        self._send(
            {"jsonrpc": "2.0", "id": self._id, "method": method, "params": params}
        )
        return self._read()

    def tools(self) -> list[str]:
        result = self._rpc("tools/list", {})["result"]
        assert isinstance(result, dict)
        return sorted(tool["name"] for tool in result["tools"])

    def call(self, name: str, arguments: dict[str, object]) -> dict[str, object]:
        frame = self._rpc("tools/call", {"name": name, "arguments": arguments})
        result = frame["result"]
        assert isinstance(result, dict)
        return result


@pytest.fixture
def wire(tmp_path: Path) -> Iterator[_Wire]:
    client = _Wire(allowed_root=tmp_path)
    try:
        yield client
    finally:
        client.close()


def _text(result: dict[str, object]) -> str:
    content = result["content"]
    assert isinstance(content, list)
    return str(content[0]["text"])


def _payload(result: dict[str, object]) -> Any:
    assert result["isError"] is False, _text(result)
    return json.loads(_text(result))


def _channel_axes(payload: Any, channel_index: int = 0) -> dict[str, Any]:
    """Resolve a compact channel axis reference through the shared catalog."""
    channel = payload["channels"][channel_index]
    catalog = payload["provenance"]["axes"]
    time_unit = catalog["time"][channel["axes"]["time"]]
    intensity_unit = catalog["intensity"][channel["axes"]["intensity"]]
    return {
        "time": {**time_unit, "source_range": channel["axes"]["range"]},
        "intensity": intensity_unit,
    }


# --- the wire --------------------------------------------------------------
def test_the_seven_tools_are_registered(wire: _Wire) -> None:
    assert wire.tools() == _TOOLS


def test_the_error_text_survives_the_wire(wire: _Wire, tmp_path: Path) -> None:
    result = wire.call(
        "trend_qc",
        {"reference": str(tmp_path / "missing-trend.yaml")},
    )
    assert result["isError"] is True
    assert "No such trend file" in _text(result)


def test_an_unknown_reference_is_refused_over_the_wire(wire: _Wire) -> None:
    result = wire.call("summarise_chromatogram", {"reference": f"{_REF}nope:9"})
    assert result["isError"] is True
    assert "unknown reference" in _text(result)


def test_a_path_outside_the_allowed_root_is_refused(tmp_path: Path) -> None:
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    path = _mzml(outside)
    client = _Wire(allowed_root=allowed)
    try:
        result = client.call("load_chromatogram", {"path": str(path)})
        assert result["isError"] is True
        assert "outside the allowed root" in _text(result)
        assert ENV_ALLOWED_ROOT in _text(result)
    finally:
        client.close()


def test_load_summarise_release_round_trip(wire: _Wire, tmp_path: Path) -> None:
    loaded = _payload(wire.call("load_chromatogram", {"path": str(_mzml(tmp_path))}))
    reference = str(loaded["reference"])
    assert reference.startswith(_REF)
    assert loaded["schema_version"] == "1.0"
    assert loaded["n_channels"] == 1
    assert str(loaded["channels"][0]["kind"]) == "tic"
    reader_scope = loaded["reader_scope"]
    assert "indexedmzML wrapper and index" in reader_scope["omissions"]
    assert "referenceableParamGroupRef terms" in reader_scope["omissions"]

    summary = _payload(wire.call("summarise_chromatogram", {"reference": reference}))
    assert summary["schema_version"] == "1.0"
    assert summary["n_points_total"] == 400
    assert summary["reader_scope"] == reader_scope

    released = _payload(wire.call("release_reference", {"reference": reference}))
    assert released["schema_version"] == "1.0"
    assert released["released"] is True

    after = wire.call("summarise_chromatogram", {"reference": reference})
    assert after["isError"] is True


def test_absorption_chromatogram_type_units_and_measurements_cross_the_wire(
    wire: _Wire, tmp_path: Path
) -> None:
    time = [0.0, 0.5, 1.0]
    intensity = [0.2, 1.2, 0.2]
    doc = _document(
        [
            _chromatogram(
                "uv_230",
                kind_accession=_ACC_ABSORPTION,
                kind_name="absorption chromatogram",
                time=time,
                intensity=intensity,
                intensity_unit=("UO:0000269", "absorbance unit"),
            )
        ]
    )
    path = _write(tmp_path, doc, "absorbance.mzML")

    loaded = _payload(wire.call("load_chromatogram", {"path": str(path)}))
    channel = loaded["channels"][0]
    assert channel["id"] == "uv_230"
    assert channel["kind"] == "absorption"
    assert channel["chromatogram_type_terms"] == [
        {
            "accession": _ACC_ABSORPTION,
            "name": "absorption chromatogram",
            "cv_ref": "MS",
        }
    ]
    assert channel["measurement_eligibility"]["status"] == "eligible"
    assert channel["measurement_eligibility"]["reason"] is None
    assert "not detector linearity" in loaded["measurement_scope"]
    axes = _channel_axes(loaded)
    assert axes["intensity"]["unit"] == "absorbance unit"
    assert axes["intensity"]["source_unit"]["accession"] == "UO:0000269"

    summary = _payload(
        wire.call(
            "summarise_chromatogram",
            {"reference": str(loaded["reference"])},
        )
    )
    assert (
        summary["channels"][0]["chromatogram_type_terms"]
        == (channel["chromatogram_type_terms"])
    )

    peaks = _payload(
        wire.call(
            "integrate_peaks",
            {
                "reference": str(loaded["reference"]),
                "channel": 0,
                "windows": [[0, 2]],
            },
        )
    )
    assert peaks["chromatogram_kind"] == "absorption"
    assert peaks["chromatogram_type_terms"] == channel["chromatogram_type_terms"]
    assert peaks["measurement_eligibility"] == channel["measurement_eligibility"]
    row = peaks["peaks"][0]
    assert row["intensity_unit"] == "absorbance unit"
    assert row["apex"]["height"] == pytest.approx(1.0)
    assert row["measurements"]["height"]["value"] == pytest.approx(1.0)
    assert row["measurements"]["height"]["unit"] == "absorbance unit"
    assert row["measurements"]["area"]["value"] == pytest.approx(0.5)
    assert row["measurements"]["area"]["unit"] == "absorbance unit·min"


@pytest.mark.parametrize(
    ("accession", "name", "kind"),
    [
        (_ACC_TEMPERATURE, "temperature chromatogram", "temperature"),
        (_ACC_PRESSURE, "pressure chromatogram", "pressure"),
        (_ACC_FLOW_RATE, "flow rate chromatogram", "flow_rate"),
    ],
)
def test_ancillary_channels_are_summarised_but_peak_integration_is_refused(
    wire: _Wire,
    tmp_path: Path,
    accession: str,
    name: str,
    kind: str,
) -> None:
    doc = _document(
        [
            _chromatogram(
                "sensor",
                kind_accession=accession,
                kind_name=name,
                time=[0.0, 0.5, 1.0],
                intensity=[1.0, 2.0, 1.0],
            )
        ]
    )
    path = _write(tmp_path, doc, f"{kind}.mzML")

    loaded = _payload(wire.call("load_chromatogram", {"path": str(path)}))
    channel = loaded["channels"][0]
    assert channel["kind"] == kind
    assert channel["chromatogram_type_terms"] == [
        {"accession": accession, "name": name, "cv_ref": "MS"}
    ]
    assert channel["measurement_eligibility"]["status"] == "not-applicable"
    assert "ancillary system trace" in channel["measurement_eligibility"]["reason"]
    assert (
        "not a chromatographic detector response"
        in (channel["measurement_eligibility"]["reason"])
    )

    summary = _payload(
        wire.call("summarise_chromatogram", {"reference": str(loaded["reference"])})
    )
    assert summary["n_channels"] == 1
    assert summary["channels"][0]["measurement_eligibility"]["status"] == (
        "not-applicable"
    )

    refused = wire.call(
        "integrate_peaks",
        {
            "reference": str(loaded["reference"]),
            "channel": 0,
            "windows": [[0, 2]],
        },
    )
    assert refused["isError"] is True
    message = _text(refused)
    assert "not-applicable" in message
    assert "not a chromatographic detector response" in message


def test_unlisted_channel_loads_but_peak_integration_is_not_evaluated(
    wire: _Wire, tmp_path: Path
) -> None:
    doc = _document(
        [
            _chromatogram(
                "custom",
                kind_accession="MS:9999999",
                kind_name="unlisted chromatogram term",
                time=[0.0, 0.5, 1.0],
                intensity=[1.0, 2.0, 1.0],
            )
        ]
    )
    path = _write(tmp_path, doc, "unlisted.mzML")

    loaded = _payload(wire.call("load_chromatogram", {"path": str(path)}))
    channel = loaded["channels"][0]
    assert channel["kind"] == "other"
    assert channel["chromatogram_type_terms"] == []
    assert channel["measurement_eligibility"]["status"] == "not-evaluated"
    assert (
        "no recognized PSI-MS chromatogram type term"
        in (channel["measurement_eligibility"]["reason"])
    )

    refused = wire.call(
        "integrate_peaks",
        {
            "reference": str(loaded["reference"]),
            "channel": 0,
            "windows": [[0, 2]],
        },
    )
    assert refused["isError"] is True
    assert "no recognized PSI-MS chromatogram type term" in _text(refused)


def test_a_100k_point_chromatogram_round_trips_as_a_handle(
    wire: _Wire, tmp_path: Path
) -> None:
    result = wire.call("load_chromatogram", {"path": str(_mzml(tmp_path, 100_000))})
    assert result["isError"] is False
    text = _text(result)
    assert _REF in text
    assert len(text) < 4000, (
        f"the trace crossed the context boundary ({len(text)} chars)"
    )


def test_long_unicode_multichannel_wire_payload_stays_within_the_response_budget(
    wire: _Wire, tmp_path: Path
) -> None:
    path = _unicode_multichannel_mzml(tmp_path)
    assert len(str(path)) >= 200
    loaded_result = wire.call("load_chromatogram", {"path": str(path)})
    assert loaded_result["isError"] is False
    assert set(loaded_result) == {"content", "isError"}
    assert isinstance(loaded_result["content"], list)
    assert len(loaded_result["content"]) == 1
    assert set(loaded_result["content"][0]) == {"type", "text"}
    assert loaded_result["content"][0]["type"] == "text"
    loaded_text = _text(loaded_result)
    loaded = json.loads(loaded_text)
    assert loaded_text == json.dumps(
        loaded, ensure_ascii=False, separators=(",", ":")
    ), "the content block is not the exact compact serialization"
    assert "structuredContent" not in wire.last_raw
    assert len(loaded_text) < 4000, (
        f"the load payload crossed the context boundary ({len(loaded_text)} chars)"
    )
    assert len(wire.last_raw) < 4000, (
        f"the load wire frame crossed the context boundary ({len(wire.last_raw)} chars)"
    )
    raw_frame = json.loads(wire.last_raw)
    assert raw_frame["result"] == loaded_result
    assert wire.last_raw == (
        json.dumps(raw_frame, ensure_ascii=False, separators=(",", ":")) + "\n"
    )
    assert loaded["schema_version"] == "1.0"
    assert loaded["n_channels"] == 5
    assert loaded["provenance"]["input_file"] == {
        "path": str(path),
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
    }
    assert "not detector linearity" in loaded["measurement_scope"]
    assert [channel["id"] for channel in loaded["channels"]] == [
        "tic_总离子流_01",
        "xic_样品-αβγ_02",
        "bpc_基质_03",
        "uv_230nm_吸收_04",
        "em_发射_05",
    ]
    assert all(
        channel["origin"] == "stored_by_acquisition_system"
        for channel in loaded["channels"]
    )
    assert loaded["channels"][1]["chromatogram_type_terms"] == [
        {
            "accession": "MS:1000627",
            "name": "selected ion current chromatogram — 样品α",
            "cv_ref": "MS",
        }
    ]
    axes = _channel_axes(loaded, 3)
    assert axes["intensity"]["unit"] == "absorbance unit — 吸光度单位 δ"
    assert axes["intensity"]["source_unit"]["accession"] == "UO:0000269"
    assert len(loaded["provenance"]["axes"]["time"]) == 1
    assert len(loaded["provenance"]["axes"]["intensity"]) == 2

    summary_result = wire.call(
        "summarise_chromatogram", {"reference": loaded["reference"]}
    )
    assert set(summary_result) == {"content", "isError"}
    assert "structuredContent" not in wire.last_raw
    summary_text = _text(summary_result)
    summary = json.loads(summary_text)
    assert summary_text == json.dumps(
        summary, ensure_ascii=False, separators=(",", ":")
    )
    summary_frame = json.loads(wire.last_raw)
    assert summary_frame["result"] == summary_result
    assert wire.last_raw == (
        json.dumps(summary_frame, ensure_ascii=False, separators=(",", ":")) + "\n"
    )
    assert len(summary_text) < 4000, (
        f"the summary payload crossed the context boundary ({len(summary_text)} chars)"
    )
    assert len(wire.last_raw) < 4000, (
        f"the summary wire frame crossed the context boundary ({len(wire.last_raw)} chars)"
    )
    assert summary["channels"] == loaded["channels"]
    assert summary["provenance"]["axes"] == loaded["provenance"]["axes"]
    assert summary["measurement_scope"] == loaded["measurement_scope"]


def test_every_response_carries_evidence_and_a_separate_event_block(
    wire: _Wire, tmp_path: Path
) -> None:
    loaded = _payload(wire.call("load_chromatogram", {"path": str(_mzml(tmp_path))}))
    provenance = loaded["provenance"]
    assert isinstance(provenance, dict)
    assert provenance["measurement_uncertainty"] == "not-evaluated"
    assert provenance["input_file"]["sha256"]
    assert provenance["operation"]["tool"] == "load_chromatogram"

    # The clock is metadata about the call, not evidence about the file, so it
    # lives in `event` and the evidence block stays reproducible.
    assert "timestamp_utc" not in provenance
    event = loaded["event"]
    assert event["timestamp_note"] == "run time, not acquisition time"
    assert str(event["timestamp_utc"]).endswith("Z")


# --- the panel over the wire ------------------------------------------------
def test_metric_values_carry_their_formula_and_tolerance(
    wire: _Wire, tmp_path: Path
) -> None:
    loaded = _payload(wire.call("load_chromatogram", {"path": str(_mzml(tmp_path))}))
    peaks = _payload(
        wire.call(
            "integrate_peaks",
            {
                "reference": str(loaded["reference"]),
                "channel": 0,
                "windows": [[0, 399]],
            },
        )
    )
    assert peaks["schema_version"] == "1.0"
    assert peaks["n_peaks"] == 1
    assert str(peaks["reference"]).startswith(_REF)

    panel = _payload(
        wire.call("compute_suitability", {"peaks": str(peaks["reference"])})
    )
    assert panel["schema_version"] == "1.0"
    metrics = panel["metrics"]
    assert isinstance(metrics, list) and metrics
    for metric in metrics:
        assert metric["formula_id"]
        assert "tolerance" not in metric
        reference = metric["estimator_fixture_tolerance"]
        assert reference["reference_bound"] is not None
        assert reference["basis"] == "relative"
        assert reference["applicability"] == "not-evaluated"
        assert reference["applied_bound"] is None
        assert metric["verdict"] == "not-evaluated"
    missing = {item["metric_id"] for item in panel["not_evaluated"]}
    assert "peak_to_valley" in missing


# --- the store --------------------------------------------------------------
def test_the_store_is_bounded() -> None:
    store = ReferenceStore(max_entries=2)
    store.put("chromatograms", object())
    store.put("chromatograms", object())
    with pytest.raises(ReferenceError):
        store.put("chromatograms", object())


def test_a_released_handle_is_gone() -> None:
    store = ReferenceStore()
    reference = store.put("peaks", {"rows": []})
    store.release(reference)
    with pytest.raises(ReferenceError):
        store.get(reference)


def test_releasing_an_unknown_handle_is_refused() -> None:
    with pytest.raises(ReferenceError):
        ReferenceStore().release(f"{_REF}nope:1")


def test_get_validates_the_handle_kind() -> None:
    store = ReferenceStore()
    reference = store.put("peaks", {"rows": []})
    with pytest.raises(ReferenceError):
        store.get(reference, expect="chromatograms")
    assert store.get(reference, expect="peaks") == {"rows": []}


# --- the wrong-kind handle, and honest omissions ----------------------------
def test_a_wrong_kind_handle_is_refused_with_a_reason(
    wire: _Wire, tmp_path: Path
) -> None:
    """A peaks handle where a chromatogram is wanted must say so.

    A bare ``KeyError`` at the call site would have its text withheld by the SDK,
    so the store refuses the mismatch itself and the reason survives the wire.
    """
    loaded = _payload(wire.call("load_chromatogram", {"path": str(_mzml(tmp_path))}))
    peaks = _payload(
        wire.call(
            "integrate_peaks",
            {
                "reference": str(loaded["reference"]),
                "channel": 0,
                "windows": [[0, 399]],
            },
        )
    )
    result = wire.call("summarise_chromatogram", {"reference": str(peaks["reference"])})
    assert result["isError"] is True
    assert "wrong kind" in _text(result)


def test_selectivity_is_reported_not_evaluated(wire: _Wire, tmp_path: Path) -> None:
    loaded = _payload(
        wire.call("load_chromatogram", {"path": str(_mzml_two_peaks(tmp_path))})
    )
    peaks = _payload(
        wire.call(
            "integrate_peaks",
            {
                "reference": str(loaded["reference"]),
                "channel": 0,
                "windows": [[0, 249], [250, 499]],
            },
        )
    )
    assert peaks["n_peaks"] == 2
    reference = str(peaks["reference"])

    with_pairs = _payload(
        wire.call("compute_suitability", {"peaks": reference, "pairs": [[0, 1]]})
    )
    pairs_missing = {
        item["metric_id"]: item["reason"] for item in with_pairs["not_evaluated"]
    }
    assert "void_time" in pairs_missing["selectivity"]
    assert "resolution" not in pairs_missing

    without_pairs = _payload(wire.call("compute_suitability", {"peaks": reference}))
    names = {item["metric_id"] for item in without_pairs["not_evaluated"]}
    assert {"resolution", "selectivity"} <= names


# --- measurement lineage (F3) -----------------------------------------------
def _canonical(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def _two_peak_handles(wire: _Wire, tmp_path: Path) -> tuple[Any, Any]:
    loaded = _payload(
        wire.call("load_chromatogram", {"path": str(_mzml_two_peaks(tmp_path))})
    )
    peaks = _payload(
        wire.call(
            "integrate_peaks",
            {
                "reference": str(loaded["reference"]),
                "channel": 0,
                "windows": [[0, 249], [250, 499]],
            },
        )
    )
    return loaded, peaks


def test_a_peak_row_carries_its_window_apex_and_a_measurable_area(
    wire: _Wire, tmp_path: Path
) -> None:
    """Every number in the row is reconstructable from the row itself."""
    _loaded, peaks = _two_peak_handles(wire, tmp_path)
    row = peaks["peaks"][0]

    assert row["id"] == "peak:c0:w0-249"
    assert row["channel"] == 0
    assert row["window"] == {
        "left_index": 0,
        "right_index": 249,
        "t_left_min": 0.0,
        "t_right_min": row["window"]["t_right_min"],
    }
    assert 0.0 < row["window"]["t_right_min"] < 0.25
    assert row["baseline_rule"] == "linear"
    assert 0 <= row["apex"]["index"] <= 249
    assert row["apex"]["height"] == pytest.approx(
        row["apex"]["intensity"] - row["apex"]["baseline"]
    )
    assert row["widths"]["half_min"] > 0.0

    area = row["measurements"]["area"]
    assert area["measurement_id"] == "peak_area@peak:c0:w0-249"
    assert area["metric_id"] == "peak_area"
    assert area["formula_id"] == "peak_area"
    assert area["unit"] == "unknown·min"
    assert area["estimator_fixture_tolerance"]["applied_bound"] is None
    assert area["peaks"] == ["peak:c0:w0-249"]


def test_every_metric_row_names_its_subject(wire: _Wire, tmp_path: Path) -> None:
    """Two peaks produce rows whose subjects are explicit, not positional."""
    _loaded, peaks = _two_peak_handles(wire, tmp_path)
    panel = _payload(
        wire.call(
            "compute_suitability",
            {
                "peaks": str(peaks["reference"]),
                "pairs": [[0, 1]],
                "void_time": 0.05,
                "replicate_areas": [1.0, 2.0],
            },
        )
    )
    subjects = {str(row["subject"]) for row in panel["metrics"]}
    assert "peak:c0:w0-249" in subjects
    assert "peak:c0:w250-499" in subjects
    assert "peak:c0:w0-249|peak:c0:w250-499" in subjects
    assert "replicates:n=2" in subjects

    for row in panel["metrics"]:
        assert str(row["measurement_id"]).startswith(f"{row['metric_id']}@")
        assert str(row["subject"]) in str(row["measurement_id"])
        if row["metric_id"] == "rsd_replicates":
            assert row["peaks"] == []
        else:
            assert row["peaks"]

    pair_rows = [row for row in panel["metrics"] if "|" in str(row["subject"])]
    assert pair_rows
    for row in pair_rows:
        assert row["peaks"] == ["peak:c0:w0-249", "peak:c0:w250-499"]


def test_the_panel_accounts_for_every_metric_it_did_not_compute(
    wire: _Wire, tmp_path: Path
) -> None:
    """An absent value is stated as an omission with its reason, never dropped."""
    _loaded, peaks = _two_peak_handles(wire, tmp_path)
    panel = _payload(
        wire.call("compute_suitability", {"peaks": str(peaks["reference"])})
    )
    missing = {item["metric_id"]: item["reason"] for item in panel["not_evaluated"]}
    assert {
        "peak_to_valley",
        "signal_to_noise",
        "capacity_factor",
        "resolution",
        "selectivity",
        "rsd_replicates",
    } <= set(missing)
    # The S/N omission states the window the caller has to supply, in the
    # pharmacopoeial order: 20x primary, 5x the permitted fallback.
    assert "20" in missing["signal_to_noise"]
    assert "5" in missing["signal_to_noise"]


# --- canonical evidence (F6) -------------------------------------------------
def test_the_evidence_block_is_byte_identical_for_the_same_request(
    wire: _Wire, tmp_path: Path
) -> None:
    loaded = _payload(
        wire.call("load_chromatogram", {"path": str(_mzml_two_peaks(tmp_path))})
    )
    reference = str(loaded["reference"])
    first = _payload(wire.call("summarise_chromatogram", {"reference": reference}))
    second = _payload(wire.call("summarise_chromatogram", {"reference": reference}))

    assert _canonical(first["provenance"]) == _canonical(second["provenance"])
    without_clock_first = {k: v for k, v in first.items() if k != "event"}
    without_clock_second = {k: v for k, v in second.items() if k != "event"}
    assert _canonical(without_clock_first) == _canonical(without_clock_second)


def test_a_handle_is_a_digest_of_the_request_not_an_allocation(
    tmp_path: Path,
) -> None:
    """Two fresh processes loading one file agree, handle and evidence alike."""
    path = _mzml_two_peaks(tmp_path)
    first_client = _Wire(allowed_root=tmp_path)
    second_client = _Wire(allowed_root=tmp_path)
    try:
        first = _payload(first_client.call("load_chromatogram", {"path": str(path)}))
        second = _payload(second_client.call("load_chromatogram", {"path": str(path)}))
    finally:
        first_client.close()
        second_client.close()

    assert first["reference"] == second["reference"]
    assert _canonical(first["provenance"]) == _canonical(second["provenance"])


def test_the_operation_record_carries_the_arguments(
    wire: _Wire, tmp_path: Path
) -> None:
    _loaded, peaks = _two_peak_handles(wire, tmp_path)
    panel = _payload(
        wire.call(
            "compute_suitability",
            {"peaks": str(peaks["reference"]), "pairs": [[0, 1]], "void_time": 0.05},
        )
    )
    operation = panel["provenance"]["operation"]
    assert operation["tool"] == "compute_suitability"
    arguments = operation["arguments"]
    assert arguments["pairs"] == [[0, 1]]
    assert arguments["void_time"] == pytest.approx(0.05)
    assert arguments["baseline_rule"] == "linear"


def test_a_missing_sample_is_refused_rather_than_emitted(
    wire: _Wire, tmp_path: Path
) -> None:
    """A NaN in a trace is a missing measurement, and no geometry is defined on it.

    JSON has no number for a missing value, so the reader's convention
    (``AGENTS.md`` §1.6) reaches the wire as a refusal with its reason, never as a
    NaN token or a silently filled zero.
    """
    time, intensity = _two_peak_trace()
    intensity[100] = float("nan")
    text = _document(
        [
            _chromatogram(
                "tic",
                kind_accession=_ACC_TIC,
                kind_name="total ion chromatogram",
                time=time,
                intensity=intensity,
            )
        ]
    )
    loaded = _payload(
        wire.call("load_chromatogram", {"path": str(_write(tmp_path, text))})
    )
    result = wire.call(
        "integrate_peaks",
        {
            "reference": str(loaded["reference"]),
            "channel": 0,
            "windows": [[0, 249]],
        },
    )
    assert result["isError"] is True
    assert "non-finite" in _text(result)


@pytest.mark.parametrize(
    "time_unit", [("UO:0000031", "minute"), ("UO:0000010", "second")]
)
@pytest.mark.parametrize("intensity_unit", [("UO:0000269", "absorbance unit"), None])
def test_axis_units_follow_the_source_through_the_panel(
    wire: _Wire,
    tmp_path: Path,
    time_unit: tuple[str, str],
    intensity_unit: tuple[str, str] | None,
) -> None:
    time, intensity = _trace(400)
    factor = 60.0 if time_unit[1] == "second" else 1.0
    source_time = [value * factor for value in time]
    path = _write(
        tmp_path,
        _document(
            [
                _chromatogram(
                    "tic",
                    kind_accession=_ACC_TIC,
                    kind_name="total ion chromatogram",
                    time=source_time,
                    intensity=intensity,
                    time_unit=time_unit,
                    intensity_unit=intensity_unit,
                )
            ]
        ),
    )
    loaded = _payload(wire.call("load_chromatogram", {"path": str(path)}))
    channel = loaded["channels"][0]
    assert channel["axes"]["time"] == 0
    assert channel["axes"]["intensity"] == 0
    assert channel["axes"]["range"] == [source_time[0], source_time[-1]]
    catalog = loaded["provenance"]["axes"]
    assert len(catalog["time"]) == 1
    assert len(catalog["intensity"]) == 1
    axes = _channel_axes(loaded)
    assert axes["time"]["unit"] == "min"
    assert axes["time"]["source_unit"]["accession"] == time_unit[0]
    assert axes["time"]["source_range"] == [source_time[0], source_time[-1]]
    assert axes["time"]["conversion_factor_to_min"] == pytest.approx(1 / factor)
    expected_unit = "unknown" if intensity_unit is None else intensity_unit[1]
    assert axes["intensity"]["unit"] == expected_unit
    summary = _payload(
        wire.call("summarise_chromatogram", {"reference": loaded["reference"]})
    )
    assert _channel_axes(summary) == axes
    assert summary["provenance"]["axes"] == catalog
    peaks = _payload(
        wire.call(
            "integrate_peaks",
            {
                "reference": loaded["reference"],
                "channel": 0,
                "windows": [[0, 399]],
            },
        )
    )
    assert peaks["provenance"]["axes"] == [axes]
    row = peaks["peaks"][0]
    assert row["source_window"]["time"] == [source_time[0], source_time[-1]]
    assert row["axes"] == axes
    assert row["measurements"]["height"]["unit"] == expected_unit
    assert row["measurements"]["area"]["unit"] == expected_unit + "·min"
    panel = _payload(wire.call("compute_suitability", {"peaks": peaks["reference"]}))
    height = next(m for m in panel["metrics"] if m["metric_id"] == "peak_height")
    assert height["unit"] == expected_unit


def test_compute_suitability_includes_the_measured_peak_area(
    wire: _Wire, tmp_path: Path
) -> None:
    _loaded, peaks = _two_peak_handles(wire, tmp_path)
    panel = _payload(
        wire.call("compute_suitability", {"peaks": str(peaks["reference"])})
    )
    areas = [row for row in panel["metrics"] if row["metric_id"] == "peak_area"]
    assert len(areas) == 2
    for row in areas:
        assert row["formula_id"] == "peak_area"
        assert row["unit"] == "unknown·min"
        assert row["subject"] in str(row["measurement_id"])
        assert row["peaks"] == [row["subject"]]
        assert row["estimator_fixture_tolerance"]["applicability"] == "not-evaluated"


def test_an_empty_peak_table_accounts_for_every_per_peak_metric(
    wire: _Wire, tmp_path: Path
) -> None:
    loaded = _payload(wire.call("load_chromatogram", {"path": str(_mzml(tmp_path))}))
    empty = _payload(
        wire.call(
            "integrate_peaks",
            {
                "reference": str(loaded["reference"]),
                "channel": 0,
                "windows": [],
            },
        )
    )
    assert empty["n_peaks"] == 0
    panel = _payload(
        wire.call("compute_suitability", {"peaks": str(empty["reference"])})
    )
    assert panel["metrics"] == []
    missing = {item["metric_id"]: item["reason"] for item in panel["not_evaluated"]}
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
    } <= set(missing)
    assert "no peaks were measured" in missing["plate_number"]
    assert "no peaks were measured" in missing["resolution"]
