"""Bounded M3 sequence representation and criteria evaluation tests."""

from __future__ import annotations

import hashlib
import math
from pathlib import Path
from typing import Any

import pytest
import yaml

from chromamcp.errors import (
    CriteriaError,
    InaccessiblePathError,
    PathEscapeError,
    SequenceError,
)
from chromamcp.security import FilesystemPolicy
from chromamcp.sequence import evaluate_sequence, load_sequence, parse_sequence
from tests.test_io_mzml import (
    _ACC_TEMPERATURE,
    _ACC_TIC,
    _chromatogram,
    _document,
    _write,
)
from tests.test_server import _payload, _text, _Wire

TIME = [0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0]
MAIN_WINDOW = {"left_index": 1, "right_index": 3, "required": True}
IMPURITY_WINDOW = {"left_index": 5, "right_index": 7, "required": True}


def _triangle(
    main_height: float, impurity_height: float = 0.0
) -> tuple[list[float], list[float]]:
    intensity = [0.0] * len(TIME)
    intensity[2] = float(main_height)
    intensity[6] = float(impurity_height)
    return TIME, intensity


def _write_source(
    tmp_path: Path,
    name: str,
    *,
    main_height: float = 1.0,
    impurity_height: float = 0.0,
    chromatogram_id: str = "tic",
    kind_accession: str = _ACC_TIC,
    kind_name: str = "total ion current chromatogram",
    intensity_unit: tuple[str, str] | None = None,
    blank_values: dict[int, float] | None = None,
) -> Path:
    time, intensity = _triangle(main_height, impurity_height)
    if blank_values is not None:
        for index, value in blank_values.items():
            intensity[index] = float(value)
    text = _document(
        [
            _chromatogram(
                chromatogram_id,
                kind_accession=kind_accession,
                kind_name=kind_name,
                time=time,
                intensity=intensity,
                intensity_unit=intensity_unit,
            )
        ]
    )
    return _write(tmp_path, text, name=name)


def _criteria_doc(
    identifier: str, limits: list[dict[str, object]]
) -> dict[str, object]:
    return {
        "criteria": identifier,
        "source": "Synthetic fictional laboratory limits for sequence tests",
        "applies_to": {"technique": "LC", "detection": "UV"},
        "limits": limits,
    }


def _write_criteria(
    tmp_path: Path,
    identifier: str,
    limits: list[dict[str, object]],
    *,
    name: str = "criteria.yaml",
) -> Path:
    path = tmp_path / name
    path.write_text(yaml.safe_dump(_criteria_doc(identifier, limits), sort_keys=False))
    return path


def _injection(
    identity: str,
    order: int,
    source: str,
    *,
    replicate_group: str = "G1",
    peaks: dict[str, Any] | None = None,
    roles: list[str] | None = None,
    void_time_min: float | None = None,
    chromatogram: str = "tic",
    blank_window: list[int] | dict[str, int] | None = None,
) -> dict[str, object]:
    item: dict[str, object] = {
        "id": identity,
        "order": order,
        "source": source,
        "chromatogram": chromatogram,
        "replicate_group": replicate_group,
        "peak_windows": peaks
        if peaks is not None
        else {"main": dict(MAIN_WINDOW), "impurity": dict(IMPURITY_WINDOW)},
    }
    if roles is not None:
        item["roles"] = roles
    if void_time_min is not None:
        item["void_time_min"] = void_time_min
    if blank_window is not None:
        item["blank_window"] = blank_window
    return item


def _write_sequence(
    tmp_path: Path,
    injections: list[dict[str, object]],
    *,
    criteria_identifier: str = "SEQ-CRIT",
    replicate_statistics: list[dict[str, object]] | None = None,
    sequence_identifier: str = "SEQ-01",
    name: str = "sequence.yaml",
) -> Path:
    data: dict[str, object] = {
        "sequence": sequence_identifier,
        "method": "Synthetic method identity",
        "criteria": criteria_identifier,
        "injections": injections,
    }
    if replicate_statistics is not None:
        data["replicate_statistics"] = replicate_statistics
    path = tmp_path / name
    path.write_text(yaml.safe_dump(data, sort_keys=False))
    return path


def _find_rows(
    payload: dict[str, object], *, metric_id: str, subject: str | None = None
) -> list[dict[str, Any]]:
    rows = payload["criteria_evaluations"]
    assert isinstance(rows, list)
    selected = [
        row
        for row in rows
        if row["metric_id"] == metric_id
        and (subject is None or row["subject"] == subject)
    ]
    return selected


def _independent_rsd(values: list[float]) -> tuple[float, float, float]:
    mean = math.fsum(values) / len(values)
    variance = math.fsum((value - mean) ** 2 for value in values) / (len(values) - 1)
    sd = math.sqrt(variance)
    return mean, sd, 100.0 * sd / mean


# --- representation contract -----------------------------------------------


def test_sequence_parser_orders_acquisition_and_records_optional_measurements() -> None:
    text = yaml.safe_dump(
        {
            "sequence": "SEQ-01",
            "method": "method-A",
            "criteria": "CRIT-01",
            "injections": [
                _injection(
                    "second",
                    2,
                    "b.mzML",
                    peaks={
                        "main": {"left_index": 1, "right_index": 3, "required": False},
                    },
                    roles=["role-a"],
                    void_time_min=0.5,
                ),
                _injection("first", 1, "a.mzML"),
            ],
            "replicate_statistics": [
                {
                    "replicate_group": "G1",
                    "peak": "main",
                    "measurements": ["peak_area", "peak_height", "retention_time"],
                }
            ],
        },
        sort_keys=False,
    )
    parsed = parse_sequence(text)
    assert parsed.identifier == "SEQ-01"
    assert parsed.method == "method-A"
    assert parsed.criteria_identifier == "CRIT-01"
    assert [item.identity for item in parsed.injections] == ["first", "second"]
    assert [item.order for item in parsed.injections] == [1, 2]
    optional = parsed.injections[1].peak("main")
    assert optional is not None and optional.required is False
    assert parsed.injections[1].roles == ("role-a",)
    assert parsed.injections[1].void_time_min == 0.5
    assert parsed.replicate_statistics[0].measurements == (
        "peak_area",
        "peak_height",
        "retention_time",
    )


def test_sequence_parser_refuses_invalid_shapes(tmp_path: Path) -> None:
    base = {
        "sequence": "SEQ-01",
        "method": "method-A",
        "criteria": "CRIT-01",
        "injections": [_injection("first", 1, "a.mzML")],
    }
    with pytest.raises(SequenceError, match="duplicate sequence mapping key"):
        parse_sequence("sequence: A\nsequence: B\n")
    for mutation, match in [
        ({**base, "extra": 1}, "unknown key"),
        ({**base, "injections": []}, "non-empty list"),
        (
            {
                **base,
                "injections": [
                    _injection("first", 1, "a"),
                    _injection("first", 2, "b"),
                ],
            },
            "duplicate injection id",
        ),
        (
            {**base, "injections": [_injection("a", 1, "x"), _injection("b", 1, "y")]},
            "duplicate acquisition order",
        ),
        (
            {**base, "injections": [_injection("a", 1, "x", peaks={"main": [3, 2]})]},
            "0 <= left_index < right_index",
        ),
        (
            {**base, "injections": [_injection("a", 1, "x", void_time_min=0.0)]},
            "positive finite",
        ),
        (
            {
                **base,
                "replicate_statistics": [
                    {
                        "replicate_group": "nope",
                        "peak": "main",
                        "measurements": ["peak_area"],
                    }
                ],
            },
            "not declared",
        ),
        (
            {
                **base,
                "replicate_statistics": [
                    {
                        "replicate_group": "G1",
                        "peak": "main",
                        "measurements": ["peak_width"],
                    }
                ],
            },
            "unknown replicate measurement",
        ),
    ]:
        with pytest.raises(SequenceError, match=match):
            parse_sequence(yaml.safe_dump(mutation, sort_keys=False))
    with pytest.raises(InaccessiblePathError):
        load_sequence(tmp_path / "absent.yaml")


# --- complete sequence evaluation -----------------------------------------


def test_complete_sequence_evaluates_limits_and_replicate_statistics(
    tmp_path: Path,
) -> None:
    for index, height in enumerate([1.0, 2.0, 4.0], start=1):
        _write_source(
            tmp_path,
            f"inj{index}.mzML",
            main_height=height,
            impurity_height=2.0 * height,
        )
    _write_criteria(
        tmp_path,
        "SEQ-CRIT",
        [
            {
                "metric": "resolution",
                "between": ["main", "impurity"],
                "operator": ">=",
                "value": 2.36,
                "on": ["suitability"],
            },
            {"metric": "symmetry_factor", "operator": ">=", "value": 1.0},
            {"metric": "plate_number", "operator": ">", "value": 22.16},
            {"metric": "capacity_factor", "operator": ">=", "value": 3.0},
            {
                "metric": "selectivity",
                "between": ["main", "impurity"],
                "operator": ">=",
                "value": 3.6,
            },
            {
                "metric": "rsd_replicates",
                "operator": "<=",
                "value": _independent_rsd([1.0, 2.0, 4.0])[2],
                "n": 3,
            },
        ],
    )
    # Input order is deliberately not acquisition order.
    sequence_path = _write_sequence(
        tmp_path,
        [
            _injection(
                "inj3",
                3,
                "inj3.mzML",
                roles=["suitability"],
                void_time_min=0.5,
            ),
            _injection(
                "inj1",
                1,
                "inj1.mzML",
                roles=["suitability"],
                void_time_min=0.5,
            ),
            _injection(
                "inj2",
                2,
                "inj2.mzML",
                roles=["suitability"],
                void_time_min=0.5,
            ),
        ],
        replicate_statistics=[
            {
                "replicate_group": "G1",
                "peak": "main",
                "measurements": ["peak_area", "peak_height", "retention_time"],
            }
        ],
    )
    result = evaluate_sequence(
        sequence_path, tmp_path / "criteria.yaml", policy=FilesystemPolicy(tmp_path)
    )
    assert result["sequence"]["method"] == "Synthetic method identity"
    injections = result["injections"]
    assert [item["id"] for item in injections] == ["inj1", "inj2", "inj3"]
    assert [item["order"] for item in injections] == [1, 2, 3]
    for index, height in zip(range(1, 4), [1.0, 2.0, 4.0], strict=True):
        row = injections[index - 1]
        assert row["status"] == "complete"
        main = row["peaks"]["main"]
        assert main["status"] == "measured"
        assert main["measurements"]["retention_time"]["value"] == 2.0
        assert main["measurements"]["peak_height"]["value"] == height
        assert main["measurements"]["peak_area"]["value"] == height
        assert main["measurements"]["plate_number"]["value"] == pytest.approx(
            22.16, rel=1e-12
        )
        assert main["measurements"]["symmetry_factor"]["value"] == pytest.approx(
            1.0, rel=1e-12
        )
        assert main["measurements"]["capacity_factor"]["value"] == 3.0
        assert (
            row["source"]["sha256"]
            == hashlib.sha256((tmp_path / f"inj{index}.mzML").read_bytes()).hexdigest()
        )
        resolution_row = _find_rows(
            result,
            metric_id="resolution",
            subject=f"inj{index}:main|impurity",
        )[0]
        assert resolution_row["observed_value"] == 2.36
        assert resolution_row["verdict"] == "pass"
        assert resolution_row["measurement"]["formula_id"] == "resolution_half_height"
        assert (
            resolution_row["provenance"]["injection"]["injection_id"] == f"inj{index}"
        )
        assert (
            resolution_row["provenance"]["source"]["sha256"]
            == hashlib.sha256((tmp_path / f"inj{index}.mzML").read_bytes()).hexdigest()
        )
        assert resolution_row["criteria"]["identifier"] == "SEQ-CRIT"
        assert resolution_row["criteria"]["criterion_index"] == 0

    symmetry_rows = _find_rows(result, metric_id="symmetry_factor")
    assert symmetry_rows
    assert {row["verdict"] for row in symmetry_rows} == {"pass"}

    plate_rows = _find_rows(result, metric_id="plate_number")
    main_plate = [row for row in plate_rows if str(row["subject"]).endswith(":main")]
    impurity_plate = [
        row for row in plate_rows if str(row["subject"]).endswith(":impurity")
    ]
    assert {row["verdict"] for row in main_plate} == {"flag"}
    assert {row["verdict"] for row in impurity_plate} == {"pass"}
    assert all(row["observed_value"] == 22.16 for row in main_plate)
    assert all(row["limit_value"] == 22.16 for row in main_plate)

    stats = result["replicate_statistics"]
    assert len(stats) == 3
    mean_area, sd_area, rsd_area = _independent_rsd([1.0, 2.0, 4.0])
    for stat in stats:
        assert stat["status"] == "measured"
        assert stat["n_values"] == 3
        if stat["measurement"] in {"peak_area", "peak_height"}:
            assert stat["mean"] == pytest.approx(mean_area, rel=1e-12)
            assert stat["sample_sd"] == pytest.approx(sd_area, rel=1e-12)
            assert stat["rsd_percent"] == pytest.approx(rsd_area, rel=1e-12)
        else:
            assert stat["measurement"] == "retention_time"
            assert stat["mean"] == 2.0
            assert stat["sample_sd"] == 0.0
            assert stat["rsd_percent"] == 0.0
    rsd_rows = _find_rows(result, metric_id="rsd_replicates")
    assert len(rsd_rows) == 3
    assert {row["verdict"] for row in rsd_rows} == {"pass"}
    assert rsd_rows[0]["observed_value"] == pytest.approx(rsd_area, rel=1e-12)
    assert rsd_rows[0]["unit"] == "%"
    assert rsd_rows[0]["formula_id"] == "rsd_replicates"
    assert result["summary"]["pass"] > 0
    assert result["summary"]["flag"] == 3
    assert result["summary"]["not_evaluated"] == 0
    assert (
        result["provenance"]["sequence"]["sha256"]
        == hashlib.sha256(sequence_path.read_bytes()).hexdigest()
    )
    assert (
        result["provenance"]["criteria"]["sha256"]
        == hashlib.sha256((tmp_path / "criteria.yaml").read_bytes()).hexdigest()
    )
    assert "flag" in result["provenance"]["verdict_vocabulary"]


def test_unrounded_boundary_comparison_is_explicit(tmp_path: Path) -> None:
    _write_source(tmp_path, "one.mzML", main_height=1.0)
    _write_criteria(
        tmp_path,
        "SEQ-CRIT",
        [
            {"metric": "symmetry_factor", "operator": ">=", "value": 1.0},
            {"metric": "symmetry_factor", "operator": "<=", "value": 1.0},
        ],
    )
    sequence_path = _write_sequence(
        tmp_path, [_injection("inj1", 1, "one.mzML", peaks={"main": dict(MAIN_WINDOW)})]
    )
    result = evaluate_sequence(
        sequence_path, tmp_path / "criteria.yaml", policy=FilesystemPolicy(tmp_path)
    )
    rows = _find_rows(result, metric_id="symmetry_factor")
    assert len(rows) == 2
    raw_observed = rows[0]["observed_value"]
    assert isinstance(raw_observed, (int, float))
    observed = float(raw_observed)
    assert observed > 1.0  # the unrounded floating value is not rounded to 1.0
    assert rows[0]["operator"] == ">=" and rows[0]["verdict"] == "pass"
    assert rows[1]["operator"] == "<=" and rows[1]["verdict"] == "flag"
    assert rows[1]["observed_value"] == observed


def test_missing_optional_and_ambiguous_measurements_are_explicit(
    tmp_path: Path,
) -> None:
    _write_source(tmp_path, "good.mzML", main_height=1.0)
    criteria_path = _write_criteria(
        tmp_path,
        "SEQ-CRIT",
        [
            {"metric": "plate_number", "operator": ">=", "value": 1.0},
            {
                "metric": "resolution",
                "between": ["main", "absent"],
                "operator": ">=",
                "value": 1.0,
            },
            {"metric": "capacity_factor", "operator": ">=", "value": 1.0},
            {"metric": "signal_to_noise", "operator": ">=", "value": 1.0},
        ],
    )
    sequence_path = _write_sequence(
        tmp_path,
        [
            _injection(
                "good",
                1,
                "good.mzML",
                peaks={"main": dict(MAIN_WINDOW)},
            ),
            _injection(
                "required-broken",
                2,
                "good.mzML",
                peaks={
                    "main": dict(MAIN_WINDOW),
                    "broken": {"left_index": 3, "right_index": 5, "required": True},
                },
            ),
            _injection(
                "optional-broken",
                3,
                "good.mzML",
                peaks={
                    "main": dict(MAIN_WINDOW),
                    "optional": {"left_index": 3, "right_index": 5, "required": False},
                },
            ),
            _injection(
                "missing-source", 4, "absent.mzML", peaks={"main": dict(MAIN_WINDOW)}
            ),
        ],
    )
    result = evaluate_sequence(
        sequence_path, criteria_path, policy=FilesystemPolicy(tmp_path)
    )
    by_id = {row["id"]: row for row in result["injections"]}
    assert by_id["good"]["status"] == "complete"
    assert by_id["required-broken"]["status"] == "incomplete"
    assert by_id["required-broken"]["required_missing"] == ["broken"]
    assert by_id["required-broken"]["peaks"]["broken"]["status"] == "not-evaluated"
    assert by_id["optional-broken"]["status"] == "complete"
    assert by_id["optional-broken"]["optional_missing"] == ["optional"]
    assert by_id["missing-source"]["status"] == "missing"
    assert by_id["missing-source"]["required_missing"] == ["main"]
    assert result["summary"]["injections_missing"] == 1

    plate_rows = _find_rows(result, metric_id="plate_number")
    verdicts = {row["subject"]: row["verdict"] for row in plate_rows}
    assert verdicts["good:main"] == "pass"
    assert verdicts["required-broken:main"] == "pass"
    assert verdicts["required-broken:broken"] == "not-evaluated"
    assert verdicts["optional-broken:main"] == "pass"
    assert verdicts["optional-broken:optional"] == "not-evaluated"
    assert verdicts["missing-source:main"] == "not-evaluated"
    assert all(
        row["observed_value"] is None
        for row in plate_rows
        if row["verdict"] == "not-evaluated"
    )

    resolution_rows = _find_rows(result, metric_id="resolution")
    assert resolution_rows
    assert all(row["verdict"] == "not-evaluated" for row in resolution_rows)
    assert all(
        "ambiguous/unresolved peak assignment" in str(row["reason"])
        for row in resolution_rows
    )

    capacity_rows = _find_rows(result, metric_id="capacity_factor")
    assert capacity_rows and all(
        row["verdict"] == "not-evaluated" for row in capacity_rows
    )
    good_capacity = _find_rows(
        result, metric_id="capacity_factor", subject="good:main"
    )[0]
    assert "void_time_min" in str(good_capacity["reason"])
    sn_rows = _find_rows(result, metric_id="signal_to_noise")
    assert sn_rows and all(row["verdict"] == "not-evaluated" for row in sn_rows)
    assert any("blank_window is not supplied" in str(row["reason"]) for row in sn_rows)


def test_ineligible_channel_measurements_are_not_evaluated_with_channel_metadata(
    tmp_path: Path,
) -> None:
    _write_source(
        tmp_path,
        "oven.mzML",
        main_height=1.0,
        chromatogram_id="oven",
        kind_accession=_ACC_TEMPERATURE,
        kind_name="temperature chromatogram",
    )
    criteria_path = _write_criteria(
        tmp_path,
        "SEQ-CRIT",
        [
            {"metric": "plate_number", "operator": ">=", "value": 0.0},
            {"metric": "rsd_replicates", "operator": "<=", "value": 5.0, "n": 2},
        ],
    )
    sequence_path = _write_sequence(
        tmp_path,
        [
            _injection(
                "oven-1",
                1,
                "oven.mzML",
                chromatogram="oven",
                peaks={"main": {"left_index": 1, "right_index": 3}},
            ),
            _injection(
                "oven-2",
                2,
                "oven.mzML",
                chromatogram="oven",
                peaks={"main": {"left_index": 1, "right_index": 3}},
            ),
        ],
        replicate_statistics=[
            {"replicate_group": "G1", "peak": "main", "measurements": ["peak_area"]}
        ],
    )
    result = evaluate_sequence(
        sequence_path, criteria_path, policy=FilesystemPolicy(tmp_path)
    )

    for row in result["injections"]:
        assert row["status"] == "incomplete"
        assert "not-applicable" in str(row["reason"])
        assert "not a chromatographic detector response" in str(row["reason"])
        assert row["chromatogram"]["kind"] == "temperature"
        assert row["chromatogram"]["chromatogram_type_terms"] == [
            {
                "accession": _ACC_TEMPERATURE,
                "name": "temperature chromatogram",
                "cv_ref": "MS",
            }
        ]
        assert row["chromatogram"]["measurement_eligibility"]["status"] == (
            "not-applicable"
        )
        assert row["peaks"]["main"]["status"] == "not-evaluated"
        assert row["peaks"]["main"]["chromatogram"] == row["chromatogram"]
        assert row["peaks"]["main"]["measurements"] == {}

    plate_rows = _find_rows(result, metric_id="plate_number")
    assert len(plate_rows) == 2
    assert all(row["verdict"] == "not-evaluated" for row in plate_rows)
    assert all(row["observed_value"] is None for row in plate_rows)
    assert all("not-applicable" in str(row["reason"]) for row in plate_rows)
    assert all(
        row["provenance"]["chromatogram"]["kind"] == "temperature" for row in plate_rows
    )

    rsd_rows = _find_rows(result, metric_id="rsd_replicates")
    assert len(rsd_rows) == 1
    assert rsd_rows[0]["verdict"] == "not-evaluated"
    assert rsd_rows[0]["observed_value"] is None
    statistic = result["replicate_statistics"][0]
    assert statistic["status"] == "not-evaluated"
    assert statistic["n_values"] == 0
    assert statistic["provenance"]["injections"][0]["chromatogram"]["kind"] == (
        "temperature"
    )
    assert result["summary"]["injections_complete"] == 0
    assert result["summary"]["injections_incomplete"] == 2


def test_explicit_blank_window_enables_signal_to_noise_and_invalid_windows_refuse(
    tmp_path: Path,
) -> None:
    _write_source(
        tmp_path,
        "blank.mzML",
        main_height=10.0,
        blank_values={7: 0.25, 8: -0.25},
    )
    criteria_path = _write_criteria(
        tmp_path,
        "SEQ-CRIT",
        [{"metric": "signal_to_noise", "operator": ">=", "value": 39.9}],
    )
    sequence_path = _write_sequence(
        tmp_path,
        [
            _injection(
                "explicit-blank",
                1,
                "blank.mzML",
                peaks={"main": dict(MAIN_WINDOW)},
                blank_window={"left_index": 7, "right_index": 8},
            ),
            _injection(
                "out-of-range-blank",
                2,
                "blank.mzML",
                peaks={"main": dict(MAIN_WINDOW)},
                blank_window=[7, 9],
            ),
        ],
    )
    result = evaluate_sequence(
        sequence_path, criteria_path, policy=FilesystemPolicy(tmp_path)
    )
    rows = _find_rows(result, metric_id="signal_to_noise")
    by_subject = {row["subject"]: row for row in rows}
    measured = by_subject["explicit-blank:main"]
    assert measured["verdict"] == "pass"
    assert measured["observed_value"] == pytest.approx(40.0, rel=1e-12)
    assert measured["observed_unit"] == "dimensionless"
    assert measured["formula_id"] == "signal_to_noise"
    out_of_range = by_subject["out-of-range-blank:main"]
    assert out_of_range["verdict"] == "not-evaluated"
    assert "out of range" in str(out_of_range["reason"])
    assert out_of_range["observed_value"] is None
    # Explicit blank metadata survives in the injection evidence row.
    injections = {row["id"]: row for row in result["injections"]}
    assert injections["explicit-blank"]["blank_window"] == [7, 8]
    assert injections["out-of-range-blank"]["blank_window"] == [7, 9]

    bad_sequence = _write_sequence(
        tmp_path,
        [
            _injection(
                "bad",
                1,
                "blank.mzML",
                peaks={"main": dict(MAIN_WINDOW)},
                blank_window=[5, 5],
            )
        ],
        name="bad-blank.yaml",
    )
    with pytest.raises(SequenceError, match="blank_window"):
        load_sequence(bad_sequence)


def test_replicate_outliers_missing_counts_and_units_are_not_hidden(
    tmp_path: Path,
) -> None:
    _write_source(tmp_path, "h1.mzML", main_height=1.0)
    _write_source(tmp_path, "h2.mzML", main_height=2.0)
    _write_source(tmp_path, "h100.mzML", main_height=100.0)
    _write_source(
        tmp_path,
        "counts.mzML",
        main_height=1.0,
        intensity_unit=("CUSTOM:1", "counts"),
    )
    _write_source(
        tmp_path,
        "absorbance.mzML",
        main_height=2.0,
        intensity_unit=("UO:0000269", "absorbance unit"),
    )
    criteria_path = _write_criteria(
        tmp_path,
        "SEQ-CRIT",
        [
            {
                "metric": "rsd_replicates",
                "operator": "<=",
                "value": 100.0,
                "n": 3,
                "on": ["outlier"],
            },
            {
                "metric": "rsd_replicates",
                "operator": "<=",
                "value": 200.0,
                "n": 3,
                "on": ["insufficient"],
            },
            {
                "metric": "rsd_replicates",
                "operator": "<=",
                "value": 200.0,
                "n": 2,
                "on": ["units"],
            },
            {
                "metric": "rsd_replicates",
                "operator": "<=",
                "value": 200.0,
                "n": 3,
                "on": ["missing"],
            },
        ],
    )
    sequence_path = _write_sequence(
        tmp_path,
        [
            _injection(
                "out1",
                1,
                "h1.mzML",
                replicate_group="OUT",
                roles=["outlier"],
                peaks={"main": dict(MAIN_WINDOW)},
            ),
            _injection(
                "out2",
                2,
                "h2.mzML",
                replicate_group="OUT",
                roles=["outlier"],
                peaks={"main": dict(MAIN_WINDOW)},
            ),
            _injection(
                "out3",
                3,
                "h100.mzML",
                replicate_group="OUT",
                roles=["outlier"],
                peaks={"main": dict(MAIN_WINDOW)},
            ),
            _injection(
                "ins1",
                4,
                "h1.mzML",
                replicate_group="INS",
                roles=["insufficient"],
                peaks={"main": dict(MAIN_WINDOW)},
            ),
            _injection(
                "ins2",
                5,
                "h2.mzML",
                replicate_group="INS",
                roles=["insufficient"],
                peaks={"main": dict(MAIN_WINDOW)},
            ),
            _injection(
                "miss1",
                6,
                "h1.mzML",
                replicate_group="MISS",
                roles=["missing"],
                peaks={"main": dict(MAIN_WINDOW)},
            ),
            _injection(
                "miss2",
                7,
                "absent.mzML",
                replicate_group="MISS",
                roles=["missing"],
                peaks={"main": dict(MAIN_WINDOW)},
            ),
            _injection(
                "miss3",
                8,
                "h2.mzML",
                replicate_group="MISS",
                roles=["missing"],
                peaks={"main": dict(MAIN_WINDOW)},
            ),
            _injection(
                "unit1",
                9,
                "counts.mzML",
                replicate_group="UNIT",
                roles=["units"],
                peaks={"main": dict(MAIN_WINDOW)},
            ),
            _injection(
                "unit2",
                10,
                "absorbance.mzML",
                replicate_group="UNIT",
                roles=["units"],
                peaks={"main": dict(MAIN_WINDOW)},
            ),
        ],
        replicate_statistics=[
            {"replicate_group": "OUT", "peak": "main", "measurements": ["peak_area"]},
            {"replicate_group": "INS", "peak": "main", "measurements": ["peak_area"]},
            {"replicate_group": "MISS", "peak": "main", "measurements": ["peak_area"]},
            {
                "replicate_group": "UNIT",
                "peak": "main",
                "measurements": ["peak_area", "retention_time"],
            },
        ],
    )
    result = evaluate_sequence(
        sequence_path, criteria_path, policy=FilesystemPolicy(tmp_path)
    )
    stats = {
        (row["replicate_group"], row["measurement"]): row
        for row in result["replicate_statistics"]
    }
    outlier = stats[("OUT", "peak_area")]
    mean, sd, rsd = _independent_rsd([1.0, 2.0, 100.0])
    assert outlier["status"] == "measured"
    assert outlier["n_values"] == 3
    assert outlier["rsd_percent"] == pytest.approx(rsd, rel=1e-12)
    assert outlier["mean"] == pytest.approx(mean, rel=1e-12)
    assert outlier["sample_sd"] == pytest.approx(sd, rel=1e-12)
    assert [item["value"] for item in outlier["values"]] == [1.0, 2.0, 100.0]

    insufficient = stats[("INS", "peak_area")]
    assert insufficient["status"] == "measured"
    assert insufficient["n_values"] == 2  # statistic is observable, criterion is not
    missing = stats[("MISS", "peak_area")]
    assert missing["status"] == "not-evaluated"
    assert "missing measurement" in str(missing["reason"])
    assert missing["n_values"] == 2
    assert [item["value"] for item in missing["values"]] == [1.0, None, 2.0]

    unit_area = stats[("UNIT", "peak_area")]
    assert unit_area["status"] == "not-evaluated"
    assert "incompatible units" in str(unit_area["reason"])
    assert set(unit_area["values"][0]["unit"] for _ in [0]) == {"counts·min"}
    assert set(unit_area["values"][1]["unit"] for _ in [0]) == {"absorbance unit·min"}
    unit_rt = stats[("UNIT", "retention_time")]
    assert unit_rt["status"] == "measured"
    assert unit_rt["rsd_percent"] == 0.0

    eval_rows = _find_rows(result, metric_id="rsd_replicates")
    by_subject = {row["subject"]: row for row in eval_rows}
    assert by_subject["OUT:main:peak_area"]["verdict"] == "flag"  # RSD > 100%
    ins_row = by_subject["INS:main:peak_area"]
    assert ins_row["verdict"] == "not-evaluated"
    assert "insufficient replicates" in str(ins_row["reason"])
    miss_row = by_subject["MISS:main:peak_area"]
    assert miss_row["verdict"] == "not-evaluated"
    assert "missing measurement" in str(miss_row["reason"])
    assert by_subject["UNIT:main:peak_area"]["verdict"] == "not-evaluated"
    assert "incompatible units" in str(by_subject["UNIT:main:peak_area"]["reason"])
    assert by_subject["UNIT:main:retention_time"]["verdict"] == "pass"


def test_replicate_statistic_overflow_is_not_evaluated_not_raised(
    tmp_path: Path,
) -> None:
    large_time = [0.0, 9.4e307, 1.797e308]
    for name in ("a.mzML", "b.mzML"):
        text = _document(
            [
                _chromatogram(
                    "tic",
                    kind_accession=_ACC_TIC,
                    kind_name="total ion current chromatogram",
                    time=large_time,
                    intensity=[0.0, 1.0, 0.0],
                )
            ]
        )
        _write(tmp_path, text, name=name)
    criteria_path = _write_criteria(
        tmp_path,
        "SEQ-CRIT",
        [{"metric": "rsd_replicates", "operator": "<=", "value": 5.0, "n": 2}],
    )
    sequence_path = _write_sequence(
        tmp_path,
        [
            _injection(
                "i1",
                1,
                "a.mzML",
                peaks={"main": {"left_index": 0, "right_index": 2}},
            ),
            _injection(
                "i2",
                2,
                "b.mzML",
                peaks={"main": {"left_index": 0, "right_index": 2}},
            ),
        ],
        replicate_statistics=[
            {
                "replicate_group": "G1",
                "peak": "main",
                "measurements": ["retention_time"],
            }
        ],
    )
    result = evaluate_sequence(
        sequence_path, criteria_path, policy=FilesystemPolicy(tmp_path)
    )
    stat = result["replicate_statistics"][0]
    assert stat["status"] == "not-evaluated"
    assert "arithmetic" in str(stat["reason"])
    assert stat["mean"] is None
    assert stat["sample_sd"] is None
    assert stat["rsd_percent"] is None
    rows = _find_rows(result, metric_id="rsd_replicates")
    assert rows and rows[0]["verdict"] == "not-evaluated"
    assert rows[0]["reason"] == stat["reason"]


def test_missing_injection_source_and_role_filtering(tmp_path: Path) -> None:
    _write_source(tmp_path, "good.mzML", main_height=1.0)
    criteria_path = _write_criteria(
        tmp_path,
        "SEQ-CRIT",
        [
            {
                "metric": "plate_number",
                "operator": ">=",
                "value": 1.0,
                "on": ["role-a"],
            },
            {
                "metric": "plate_number",
                "operator": ">=",
                "value": 1.0,
                "on": ["no-role"],
            },
        ],
    )
    sequence_path = _write_sequence(
        tmp_path,
        [
            _injection(
                "a", 1, "good.mzML", roles=["role-a"], peaks={"main": dict(MAIN_WINDOW)}
            ),
            _injection(
                "b", 2, "good.mzML", roles=["role-b"], peaks={"main": dict(MAIN_WINDOW)}
            ),
        ],
    )
    result = evaluate_sequence(
        sequence_path, criteria_path, policy=FilesystemPolicy(tmp_path)
    )
    rows = _find_rows(result, metric_id="plate_number")
    assert any(row["subject"] == "a:main" and row["verdict"] == "pass" for row in rows)
    assert not any(row["subject"] == "b:main" for row in rows)
    unmatched = [row for row in rows if row["subject"] == "sequence"]
    assert len(unmatched) == 1
    assert unmatched[0]["verdict"] == "not-evaluated"
    assert "no injection declares" in str(unmatched[0]["reason"])


def test_criteria_identity_mismatch_and_root_boundary(tmp_path: Path) -> None:
    _write_source(tmp_path, "good.mzML", main_height=1.0)
    criteria_path = _write_criteria(
        tmp_path,
        "OTHER-CRIT",
        [{"metric": "plate_number", "operator": ">=", "value": 1.0}],
    )
    sequence_path = _write_sequence(
        tmp_path, [_injection("a", 1, "good.mzML", peaks={"main": dict(MAIN_WINDOW)})]
    )
    with pytest.raises(CriteriaError, match=r"does not match|declares"):
        evaluate_sequence(
            sequence_path, criteria_path, policy=FilesystemPolicy(tmp_path)
        )
    outside_dir = tmp_path.parent / "outside-seq"
    outside_dir.mkdir(exist_ok=True)
    outside_seq = outside_dir / "sequence.yaml"
    outside_seq.write_text(sequence_path.read_text())
    with pytest.raises(PathEscapeError):
        evaluate_sequence(
            outside_seq,
            criteria_path,
            policy=FilesystemPolicy(tmp_path),
        )


# --- installed stdio MCP workflow -----------------------------------------


def test_assess_sequence_installed_mcp_workflow(tmp_path: Path) -> None:
    for index, height in enumerate([1.0, 2.0], start=1):
        _write_source(tmp_path, f"inj{index}.mzML", main_height=height)
    _write_criteria(
        tmp_path,
        "MCP-CRIT",
        [
            {"metric": "plate_number", "operator": ">=", "value": 22.16},
            {"metric": "plate_number", "operator": ">", "value": 22.16},
            {
                "metric": "rsd_replicates",
                "operator": "<=",
                "value": _independent_rsd([1.0, 2.0])[2],
                "n": 2,
            },
        ],
    )
    sequence_path = _write_sequence(
        tmp_path,
        [
            _injection(
                "inj1",
                1,
                "inj1.mzML",
                replicate_group="G1",
                peaks={"main": dict(MAIN_WINDOW)},
            ),
            _injection(
                "inj2",
                2,
                "inj2.mzML",
                replicate_group="G1",
                peaks={"main": dict(MAIN_WINDOW)},
            ),
        ],
        criteria_identifier="MCP-CRIT",
        replicate_statistics=[
            {"replicate_group": "G1", "peak": "main", "measurements": ["peak_area"]}
        ],
    )
    client = _Wire(allowed_root=tmp_path)
    try:
        result = client.call(
            "assess_sequence",
            {
                "reference": str(sequence_path),
                "criteria_path": str(tmp_path / "criteria.yaml"),
            },
        )
        payload = _payload(result)
    finally:
        client.close()
    assert payload["schema_version"] == "1.0"
    assert payload["sequence"]["identifier"] == "SEQ-01"
    assert payload["criteria"]["identifier"] == "MCP-CRIT"
    assert [row["id"] for row in payload["injections"]] == ["inj1", "inj2"]
    assert payload["replicate_statistics"][0]["measurement"] == "peak_area"
    verdicts = {
        (row["metric_id"], row["operator"], row["subject"]): row["verdict"]
        for row in payload["criteria_evaluations"]
    }
    assert verdicts[("plate_number", ">=", "inj1:main")] == "pass"
    assert verdicts[("plate_number", ">", "inj1:main")] == "flag"
    assert verdicts[("rsd_replicates", "<=", "G1:main:peak_area")] == "pass"
    assert payload["summary"]["flag"] == 2
    assert payload["provenance"]["operation"]["tool"] == "assess_sequence"
    assert (
        payload["provenance"]["criteria"]["sha256"]
        == hashlib.sha256((tmp_path / "criteria.yaml").read_bytes()).hexdigest()
    )
    assert payload["provenance"]["measurement_uncertainty"] == "not-evaluated"
    assert payload["event"]["timestamp_note"] == "run time, not acquisition time"

    client = _Wire(allowed_root=tmp_path)
    try:
        refused = client.call(
            "trend_qc", {"reference": str(tmp_path / "missing-trend.yaml")}
        )
        assert refused["isError"] is True
        assert "No such trend file" in _text(refused)
    finally:
        client.close()
