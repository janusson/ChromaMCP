"""Bounded MSMCP spectrum-derived chromatogram adapter tests.

Fixtures are generated in-test and contain small synthetic arrays only.  The
tests check equivalence of stored and reconstructed channels, metadata and
provenance, explicit refusals, resource limits and the filesystem boundary.
"""

from __future__ import annotations

import base64
import gzip
import hashlib
import importlib.util
import json
import zlib
from importlib import metadata
from pathlib import Path

import numpy as np
import pytest

from chromamcp.errors import (
    DependencyUnavailableError,
    MalformedFileError,
    MetricInputError,
    PathEscapeError,
    ResourceLimitError,
    SourceChangedError,
    UnsupportedFormatError,
)
from chromamcp.io import (
    ORIGIN_RECONSTRUCTED,
    ORIGIN_STORED,
    read_chromatograms_with_source,
    read_spectrum_chromatograms,
)
from chromamcp.io.msmcp_adapter import BACKEND_NAME
from chromamcp.security import FilesystemPolicy
from tests.test_server import _channel_axes, _payload, _text, _Wire

NS = "http://psi.hupo.org/ms/mzml"
TIMES_MIN = [0.0, 0.5, 1.0, 1.5]
MZS = [100.0, 150.0, 200.0, 300.0]
SCANS = [
    [10.0, 20.0, 5.0, 1.0],
    [12.0, 28.0, 4.0, 2.0],
    [8.0, 16.0, 6.0, 3.0],
    [15.0, 30.0, 7.0, 4.0],
]
TIC = [sum(values) for values in SCANS]
BPC = [max(values) for values in SCANS]
XIC100 = [values[0] for values in SCANS]


def _encode(
    values: list[float], *, precision: int = 64, compression: str = "none"
) -> str:
    dtype = "<f8" if precision == 64 else "<f4"
    raw = np.asarray(values, dtype=dtype).tobytes()
    if compression == "zlib":
        raw = zlib.compress(raw)
    return base64.b64encode(raw).decode("ascii")


def _array(
    values: list[float],
    accession: str,
    name: str,
    *,
    precision: int | None = 64,
    compression: str = "none",
    time_unit: tuple[str, str] | None = None,
    group_ref: str | None = None,
    extra_cv: str = "",
) -> str:
    unit_attr = ""
    if time_unit is not None:
        unit_attr = (
            f' unitCvRef="UO" unitAccession="{time_unit[0]}" unitName="{time_unit[1]}"'
        )
    cv = [
        f'<cvParam cvRef="MS" accession="{accession}" name="{name}" value=""{unit_attr}/>'
    ]
    if group_ref is not None:
        cv.append(f'<referenceableParamGroupRef ref="{group_ref}"/>')
    else:
        if precision is not None:
            acc = "MS:1000523" if precision == 64 else "MS:1000521"
            label = "64-bit float" if precision == 64 else "32-bit float"
            cv.append(
                f'<cvParam cvRef="MS" accession="{acc}" name="{label}" value=""/>'
            )
        if compression == "zlib":
            cv.append(
                '<cvParam cvRef="MS" accession="MS:1000574" name="zlib compression" value=""/>'
            )
        else:
            cv.append(
                '<cvParam cvRef="MS" accession="MS:1000576" name="no compression" value=""/>'
            )
    if extra_cv:
        cv.append(extra_cv)
    payload = _encode(values, precision=precision or 64, compression=compression)
    return (
        f'<binaryDataArray encodedLength="0">{"".join(cv)}'
        f"<binary>{payload}</binary></binaryDataArray>"
    )


def _spectrum(
    index: int,
    time: float,
    intensity: list[float],
    *,
    precision: int | None = 64,
    compression: str = "none",
    time_unit: tuple[str, str] | None = ("UO:0000031", "minute"),
    include_unit_attr: bool = True,
    unit_conflict: bool = False,
    group_ref: str | None = None,
    scan_group_ref: str | None = None,
    missing_time: bool = False,
    bad_zlib: bool = False,
) -> str:
    if time_unit is not None and time_unit[0] == "UO:0000010":
        value = time * 60.0
    else:
        value = time
    if missing_time:
        rt = ""
    elif scan_group_ref is not None:
        rt = f'<referenceableParamGroupRef ref="{scan_group_ref}"/>'
    else:
        if include_unit_attr and time_unit is not None:
            unit_attr = f' unitAccession="{time_unit[0]}" unitName="{time_unit[1]}"'
        elif include_unit_attr:
            unit_attr = ' unitName="minute"'
        else:
            unit_attr = ""
        if unit_conflict:
            unit_attr = ' unitAccession="UO:0000031" unitName="second"'
        rt = (
            f'<cvParam cvRef="MS" accession="MS:1000016" '
            f'name="scan start time" value="{value}"{unit_attr}/>'
        )
    mz_array = _array(
        MZS,
        "MS:1000514",
        "m/z array",
        precision=precision,
        compression=compression,
        group_ref=group_ref,
    )
    if bad_zlib:
        bad = base64.b64encode(b"not zlib").decode("ascii")
        intensity_array = (
            '<binaryDataArray encodedLength="0">'
            '<cvParam cvRef="MS" accession="MS:1000515" name="intensity array" value=""/>'
            '<cvParam cvRef="MS" accession="MS:1000523" name="64-bit float" value=""/>'
            '<cvParam cvRef="MS" accession="MS:1000574" name="zlib compression" value=""/>'
            f"<binary>{bad}</binary></binaryDataArray>"
        )
    else:
        intensity_array = _array(
            intensity,
            "MS:1000515",
            "intensity array",
            precision=precision,
            compression=compression,
        )
    return (
        f'<spectrum id="scan={index + 1}" index="{index}" '
        f'defaultArrayLength="{len(MZS)}">'
        '<cvParam cvRef="MS" accession="MS:1000511" name="ms level" value="1"/>'
        '<cvParam cvRef="MS" accession="MS:1000579" name="MS1 spectrum" value=""/>'
        '<cvParam cvRef="MS" accession="MS:1000127" name="centroid spectrum" value=""/>'
        f'<scanList count="1"><scan>{rt}</scan></scanList>'
        f'<binaryDataArrayList count="2">{mz_array}{intensity_array}'
        "</binaryDataArrayList></spectrum>"
    )


def _native_chromatogram(
    name: str,
    accession: str,
    kind_name: str,
    values: list[float],
    target_mz: float | None = None,
    *,
    group_ref: str | None = None,
) -> str:
    cv = ""
    if target_mz is not None:
        cv = (
            f'<cvParam cvRef="MS" accession="MS:1000744" '
            f'name="selected ion m/z" value="{target_mz}" unitCvRef="MS" '
            'unitAccession="MS:1000040" unitName="m/z"/>'
        )
    if group_ref is not None:
        cv += f'<referenceableParamGroupRef ref="{group_ref}"/>'
    time_array = _array(
        TIMES_MIN,
        "MS:1000595",
        "time array",
        time_unit=("UO:0000031", "minute"),
    )
    int_array = _array(values, "MS:1000515", "intensity array")
    return (
        f'<chromatogram id="{name}" index="0" defaultArrayLength="{len(TIMES_MIN)}">'
        f'<cvParam cvRef="MS" accession="{accession}" name="{kind_name}" value=""/>'
        f'{cv}<binaryDataArrayList count="2">{time_array}{int_array}'
        "</binaryDataArrayList></chromatogram>"
    )


def _document(
    spectra: list[str],
    chroms: list[str] | None = None,
    *,
    groups: str = "",
    indexed: bool = False,
) -> str:
    chroms = chroms or []
    spectrum_list = (
        f'<spectrumList count="{len(spectra)}">{"".join(spectra)}</spectrumList>'
        if spectra
        else ""
    )
    chrom_list = (
        f'<chromatogramList count="{len(chroms)}">{"".join(chroms)}</chromatogramList>'
        if chroms
        else ""
    )
    inner = (
        '<?xml version="1.0" encoding="utf-8"?>'
        f'<mzML xmlns="{NS}" version="1.1.0">'
        f'{groups}<run id="run1">{spectrum_list}{chrom_list}</run></mzML>'
    )
    if not indexed:
        return inner
    body = inner.split("?>", 1)[1]
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        f'<indexedmzML xmlns="{NS}">{body}'
        '<indexList count="1"><index name="spectrum"><offset idRef="scan=1">0</offset>'
        "</index></indexList><indexListOffset>0</indexListOffset>"
        "<fileChecksum>0</fileChecksum></indexedmzML>"
    )


def _spectra(**kwargs: object) -> list[str]:
    return [
        _spectrum(index, time, SCANS[index], **kwargs)  # type: ignore[arg-type]
        for index, time in enumerate(TIMES_MIN)
    ]


def _write(tmp_path: Path, text: str, name: str = "sample.mzML") -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def _combined(tmp_path: Path, *, indexed: bool = False) -> Path:
    chroms = [
        _native_chromatogram(
            "tic", "MS:1000235", "total ion current chromatogram", TIC
        ),
        _native_chromatogram("bpc", "MS:1000628", "base peak chromatogram", BPC),
        _native_chromatogram(
            "xic100",
            "MS:1000627",
            "selected ion current chromatogram",
            XIC100,
            target_mz=100.0,
        ),
    ]
    return _write(
        tmp_path,
        _document(_spectra(), chroms, indexed=indexed),
        name="combined-indexed.mzML" if indexed else "combined.mzML",
    )


def test_reconstructed_channels_match_stored_channels_and_record_provenance(
    tmp_path: Path,
) -> None:
    path = _combined(tmp_path)
    policy = FilesystemPolicy(tmp_path)
    snapshot, stored = read_chromatograms_with_source(path)
    result = read_spectrum_chromatograms(
        path,
        policy=policy,
        targets_mz=[100.0],
        tolerance=0.01,
        tolerance_unit="Da",
        ms_level=1,
    )
    assert result.source == snapshot
    assert result.backend == BACKEND_NAME
    assert result.backend_version == metadata.version("msmcp")
    assert result.mzml_container == "mzML"
    assert [channel.kind.value for channel in stored] == ["tic", "bpc", "xic"]
    assert [channel.kind.value for channel in result.chromatograms] == [
        "tic",
        "bpc",
        "xic",
    ]
    for stored_channel, reconstructed in zip(stored, result.chromatograms, strict=True):
        np.testing.assert_array_equal(stored_channel.time, reconstructed.time)
        np.testing.assert_array_equal(stored_channel.intensity, reconstructed.intensity)
        np.testing.assert_array_equal(
            stored_channel.source_time, reconstructed.source_time
        )
        assert stored_channel.origin == ORIGIN_STORED
        assert stored_channel.backend == "chromamcp.io.mzml"
        assert stored_channel.extraction_parameters is None
        assert reconstructed.origin == ORIGIN_RECONSTRUCTED
        assert stored_channel.measurement_eligibility.status == "eligible"
        assert reconstructed.measurement_eligibility.status == "eligible"
        assert reconstructed.chromatogram_type_terms == ()
        assert reconstructed.backend == BACKEND_NAME
        assert reconstructed.backend_version == metadata.version("msmcp")
        assert reconstructed.extraction_parameters is not None
        assert reconstructed.extraction_parameters["ms_level"] == 1
        assert reconstructed.extraction_parameters["targets_mz"] == [100.0]
        assert reconstructed.extraction_parameters["tolerance"] == 0.01
        assert reconstructed.extraction_parameters["tolerance_unit"] == "Da"
        assert (
            reconstructed.extraction_parameters["source_time_unit_accession"]
            == "UO:0000031"
        )
        assert reconstructed.intensity_unit == "unknown"
    assert result.chromatograms[2].target_mz == 100.0
    assert result.chromatograms[0].target_mz is None
    assert result.extraction_parameters["tic_calculation"] == (
        "sum_all_reported_intensities_per_scan"
    )
    assert result.extraction_parameters["bpc_calculation"] == (
        "maximum_reported_intensity_per_scan"
    )
    assert result.extraction_parameters["xic_aggregation"] == (
        "sum_inclusive_mz_window"
    )


def test_indexed_mzml_spectra_extract_and_seconds_convert_explicitly(
    tmp_path: Path,
) -> None:
    path = _combined(tmp_path, indexed=True)
    result = read_spectrum_chromatograms(
        path,
        policy=FilesystemPolicy(tmp_path),
        targets_mz=[100.0],
        tolerance=0.01,
        tolerance_unit="Da",
    )
    assert result.mzml_container == "indexedmzML"
    assert result.chromatograms[0].time.tolist() == TIMES_MIN
    with pytest.raises(UnsupportedFormatError, match="indexedmzML"):
        read_chromatograms_with_source(path)

    seconds_path = _write(
        tmp_path,
        _document(
            _spectra(time_unit=("UO:0000010", "second")),
        ),
        name="seconds.mzML",
    )
    seconds = read_spectrum_chromatograms(
        seconds_path,
        policy=FilesystemPolicy(tmp_path),
        targets_mz=[100.0],
        tolerance=0.01,
        tolerance_unit="Da",
    )
    channel = seconds.chromatograms[0]
    np.testing.assert_array_equal(channel.source_time, [0.0, 30.0, 60.0, 90.0])
    np.testing.assert_array_equal(channel.time, TIMES_MIN)
    assert channel.source_time_unit_accession == "UO:0000010"
    assert channel.source_time_unit_name == "second"
    assert channel.source_time_unit_cv_ref == "UO"
    assert channel.time_conversion_factor == pytest.approx(1.0 / 60.0)


def test_zlib_32bit_arrays_decode_with_explicit_precision(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        _document(_spectra(precision=32, compression="zlib")),
        name="zlib32.mzML",
    )
    result = read_spectrum_chromatograms(
        path,
        policy=FilesystemPolicy(tmp_path),
        targets_mz=[100.0],
        tolerance=0.01,
        tolerance_unit="Da",
    )
    assert result.chromatograms[0].intensity.tolist() == pytest.approx(TIC)
    assert result.chromatograms[1].intensity.tolist() == pytest.approx(BPC)
    assert result.chromatograms[2].intensity.tolist() == pytest.approx(XIC100)


def test_gzipped_mzml_spectra_extract(tmp_path: Path) -> None:
    text = _document(_spectra())
    path = tmp_path / "sample.mzML.gz"
    path.write_bytes(gzip.compress(text.encode("utf-8")))
    result = read_spectrum_chromatograms(
        path,
        policy=FilesystemPolicy(tmp_path),
        targets_mz=[100.0],
        tolerance=0.01,
        tolerance_unit="Da",
    )
    assert result.chromatograms[0].intensity.tolist() == TIC


def test_referenceable_parameter_groups_are_refused(tmp_path: Path) -> None:
    groups_rt = (
        '<referenceableParamGroupList count="1">'
        '<referenceableParamGroup id="scanrt">'
        '<cvParam cvRef="MS" accession="MS:1000016" name="scan start time" '
        'value="0.0" unitAccession="UO:0000031" unitName="minute"/>'
        "</referenceableParamGroup></referenceableParamGroupList>"
    )
    path_rt = _write(
        tmp_path,
        _document(_spectra(scan_group_ref="scanrt"), groups=groups_rt),
        name="ref-rt.mzML",
    )
    with pytest.raises(UnsupportedFormatError, match="referenceableParamGroupRef"):
        read_spectrum_chromatograms(
            path_rt,
            policy=FilesystemPolicy(tmp_path),
            targets_mz=[100.0],
            tolerance=0.01,
            tolerance_unit="Da",
        )

    groups_bin = (
        '<referenceableParamGroupList count="1">'
        '<referenceableParamGroup id="bin64z">'
        '<cvParam cvRef="MS" accession="MS:1000523" name="64-bit float" value=""/>'
        '<cvParam cvRef="MS" accession="MS:1000574" name="zlib compression" value=""/>'
        "</referenceableParamGroup></referenceableParamGroupList>"
    )
    path_bin = _write(
        tmp_path,
        _document(_spectra(group_ref="bin64z", compression="zlib"), groups=groups_bin),
        name="ref-bin.mzML",
    )
    with pytest.raises(UnsupportedFormatError, match="referenceableParamGroupRef"):
        read_spectrum_chromatograms(
            path_bin,
            policy=FilesystemPolicy(tmp_path),
            targets_mz=[100.0],
            tolerance=0.01,
            tolerance_unit="Da",
        )


def test_ambiguous_metadata_is_refused(tmp_path: Path) -> None:
    policy = FilesystemPolicy(tmp_path)
    cases: list[tuple[str, str, type[Exception], str]] = [
        (
            "missing-precision.mzML",
            _document(_spectra(precision=None)),
            MalformedFileError,
            "does not state its float precision",
        ),
        (
            "name-only.mzML",
            _document(_spectra(time_unit=None, include_unit_attr=True)),
            UnsupportedFormatError,
            "unitAccession",
        ),
        (
            "missing-unit.mzML",
            _document(_spectra(include_unit_attr=False)),
            UnsupportedFormatError,
            "unitAccession",
        ),
        (
            "conflicting-unit.mzML",
            _document(_spectra(unit_conflict=True)),
            MalformedFileError,
            "conflict",
        ),
        (
            "missing-time.mzML",
            _document(_spectra(missing_time=True)),
            MalformedFileError,
            "no finite non-negative retention time",
        ),
    ]
    for filename, text, error_type, message in cases:
        path = _write(tmp_path, text, name=filename)
        with pytest.raises(error_type, match=message):
            read_spectrum_chromatograms(
                path,
                policy=policy,
                targets_mz=[100.0],
                tolerance=0.01,
                tolerance_unit="Da",
            )


def test_malformed_inputs_and_unsupported_formats_are_refused(tmp_path: Path) -> None:
    policy = FilesystemPolicy(tmp_path)
    zlib_path = _write(
        tmp_path,
        _document(_spectra(compression="zlib", bad_zlib=True)),
        name="bad-zlib.mzML",
    )
    with pytest.raises(MalformedFileError):
        read_spectrum_chromatograms(
            zlib_path,
            policy=policy,
            targets_mz=[100.0],
            tolerance=0.01,
            tolerance_unit="Da",
        )
    xml_path = _write(tmp_path, "<mzML><run>", name="bad-xml.mzML")
    with pytest.raises(MalformedFileError, match="well-formed XML"):
        read_spectrum_chromatograms(xml_path, policy=policy)
    vendor = tmp_path / "sample.lcd"
    vendor.write_bytes(b"raw")
    with pytest.raises(UnsupportedFormatError, match="MSConvert"):
        read_spectrum_chromatograms(vendor, policy=policy)
    native_only = _write(
        tmp_path,
        _document([], [_native_chromatogram("tic", "MS:1000235", "TIC", TIC)]),
        name="native-only.mzML",
    )
    with pytest.raises(UnsupportedFormatError, match="no spectrumList"):
        read_spectrum_chromatograms(native_only, policy=policy)


def test_resource_limits_and_filesystem_boundary(tmp_path: Path) -> None:
    path = _write(tmp_path, _document(_spectra()), name="sample.mzML")
    policy = FilesystemPolicy(tmp_path)
    with pytest.raises(ResourceLimitError):
        read_spectrum_chromatograms(path, policy=policy, max_file_size_bytes=10)
    with pytest.raises(ResourceLimitError, match="max_spectra=1"):
        read_spectrum_chromatograms(path, policy=policy, max_spectra=1)
    with pytest.raises(MetricInputError):
        read_spectrum_chromatograms(
            path, policy=policy, targets_mz=[100.0, 101.0], ms_level=11
        )
    outside = tmp_path.parent / "outside.mzML"
    outside.write_text(_document(_spectra()), encoding="utf-8")
    link = tmp_path / "link.mzML"
    link.symlink_to(outside)
    with pytest.raises(PathEscapeError):
        read_spectrum_chromatograms(link, policy=FilesystemPolicy(tmp_path))


def test_numpress_without_optional_decoder_is_refused(tmp_path: Path) -> None:
    # Static payloads are a synthetic Numpress linear m/z array and a PIC
    # intensity array (encoded once with pynumpress==0.1.5).
    mz_payload = "QI9AAAAAAACghgEA8EkCAIQFPA=="
    int_payload = "emQXVxA="
    spectrum = (
        '<spectrum id="scan=1" index="0" defaultArrayLength="4">'
        '<cvParam cvRef="MS" accession="MS:1000511" name="ms level" value="1"/>'
        '<cvParam cvRef="MS" accession="MS:1000127" name="centroid spectrum" value=""/>'
        '<scanList count="1"><scan>'
        '<cvParam cvRef="MS" accession="MS:1000016" name="scan start time" '
        'value="0.0" unitAccession="UO:0000031" unitName="minute"/></scan></scanList>'
        '<binaryDataArrayList count="2">'
        '<binaryDataArray encodedLength="0">'
        '<cvParam cvRef="MS" accession="MS:1000514" name="m/z array" value=""/>'
        '<cvParam cvRef="MS" accession="MS:1000523" name="64-bit float" value=""/>'
        '<cvParam cvRef="MS" accession="MS:1002312" name="MS-Numpress linear prediction compression" value=""/>'
        f"<binary>{mz_payload}</binary></binaryDataArray>"
        '<binaryDataArray encodedLength="0">'
        '<cvParam cvRef="MS" accession="MS:1000515" name="intensity array" value=""/>'
        '<cvParam cvRef="MS" accession="MS:1000523" name="64-bit float" value=""/>'
        '<cvParam cvRef="MS" accession="MS:1002313" name="MS-Numpress positive integer compression" value=""/>'
        f"<binary>{int_payload}</binary></binaryDataArray>"
        "</binaryDataArrayList></spectrum>"
    )
    path = _write(tmp_path, _document([spectrum]), name="numpress.mzML")
    if importlib.util.find_spec("pynumpress") is None:
        with pytest.raises(DependencyUnavailableError, match="pynumpress"):
            read_spectrum_chromatograms(
                path,
                policy=FilesystemPolicy(tmp_path),
                targets_mz=[100.0],
                tolerance=0.01,
                tolerance_unit="Da",
            )
    else:
        result = read_spectrum_chromatograms(
            path,
            policy=FilesystemPolicy(tmp_path),
            targets_mz=[100.0],
            tolerance=0.01,
            tolerance_unit="Da",
        )
        assert result.chromatograms[0].intensity.tolist() == [36.0]


def test_server_load_chromatogram_reconstruction_and_native_origin(
    tmp_path: Path,
) -> None:
    recon_path = _combined(tmp_path, indexed=True)
    native_path = _write(
        tmp_path,
        _document(
            [],
            [
                _native_chromatogram(
                    "tic", "MS:1000235", "total ion current chromatogram", TIC
                )
            ],
        ),
        name="native.mzML",
    )
    client = _Wire(allowed_root=tmp_path)
    try:
        native = _payload(client.call("load_chromatogram", {"path": str(native_path)}))
        assert native["backend"] == {
            "name": "chromamcp.io.mzml",
            "version": metadata.version("chromamcp"),
        }
        assert native["reconstruction"] is None
        assert native["channels"][0]["origin"] == ORIGIN_STORED

        reconstructed = _payload(
            client.call(
                "load_chromatogram",
                {
                    "path": str(recon_path),
                    "reconstruct_from_spectra": True,
                    "targets_mz": [100.0],
                    "tolerance": 0.01,
                    "tolerance_unit": "Da",
                },
            )
        )
        assert reconstructed["backend"]["name"] == BACKEND_NAME
        assert reconstructed["backend"]["version"] == metadata.version("msmcp")
        assert reconstructed["reconstruction"]["origin"] == ORIGIN_RECONSTRUCTED
        assert reconstructed["reconstruction"]["extraction_parameters"][
            "targets_mz"
        ] == [100.0]
        assert (
            reconstructed["reconstruction"]["extraction_parameters"]["tolerance_unit"]
            == "Da"
        )
        assert reconstructed["provenance"]["reader"] == BACKEND_NAME
        assert "native chromatogramList channels" in " ".join(
            reconstructed["reader_scope"]["omissions"]
        )
        assert "referenceableParamGroupRef" in " ".join(
            reconstructed["reader_scope"]["omissions"]
        )
        assert (
            reconstructed["provenance"]["input_file"]["sha256"]
            == hashlib.sha256(recon_path.read_bytes()).hexdigest()
        )
        channels = reconstructed["channels"]
        assert [item["kind"] for item in channels] == ["tic", "bpc", "xic"]
        for index, channel in enumerate(channels):
            assert channel["origin"] == ORIGIN_RECONSTRUCTED
            axes = _channel_axes(reconstructed, index)
            assert axes["time"]["unit"] == "min"
            assert axes["time"]["source_unit"]["accession"] == ("UO:0000031")
            assert axes["intensity"]["unit"] == "unknown"
        summary = _payload(
            client.call(
                "summarise_chromatogram",
                {"reference": str(reconstructed["reference"])},
            )
        )
        assert summary["backend"] == reconstructed["backend"]
        assert summary["reader_scope"] == reconstructed["reader_scope"]
        assert summary["channels"][0]["origin"] == ORIGIN_RECONSTRUCTED
        peaks = _payload(
            client.call(
                "integrate_peaks",
                {
                    "reference": str(reconstructed["reference"]),
                    "channel": 0,
                    "windows": [[0, 3]],
                },
            )
        )
        assert peaks["n_peaks"] == 1
        assert peaks["provenance"]["reader"] == BACKEND_NAME
    finally:
        client.close()


def test_reconstructed_multichannel_wire_payload_stays_within_the_response_budget(
    tmp_path: Path,
) -> None:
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
    candidate = tmp_path.joinpath(*parts) / leaf
    target_length = 200
    base = tmp_path
    if len(str(candidate)) < target_length:
        base = tmp_path / ("x" * max(1, target_length - len(str(candidate)) - 1))
    path = base.joinpath(*parts) / leaf
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_document(_spectra()), encoding="utf-8")
    assert len(str(path)) >= target_length
    args: dict[str, object] = {
        "path": str(path),
        "reconstruct_from_spectra": True,
        "targets_mz": [100.0],
        "tolerance": 0.01,
        "tolerance_unit": "Da",
    }
    client = _Wire(allowed_root=tmp_path)
    try:
        result = client.call("load_chromatogram", args)
        assert result["isError"] is False
        assert set(result) == {"content", "isError"}
        loaded_text = _text(result)
        loaded = json.loads(loaded_text)
        assert loaded_text == json.dumps(
            loaded, ensure_ascii=False, separators=(",", ":")
        )
        assert "structuredContent" not in client.last_raw
        assert len(loaded_text) < 4000, (
            f"the reconstructed payload crossed the bound ({len(loaded_text)} chars)"
        )
        assert len(client.last_raw) < 4000, (
            f"the reconstructed frame crossed the bound ({len(client.last_raw)} chars)"
        )
        frame = json.loads(client.last_raw)
        assert frame["result"] == result
        assert client.last_raw == (
            json.dumps(frame, ensure_ascii=False, separators=(",", ":")) + "\n"
        )
        reconstruction = loaded["reconstruction"]
        assert reconstruction["origin"] == ORIGIN_RECONSTRUCTED
        extraction = reconstruction["extraction_parameters"]
        assert extraction["targets_mz"] == [100.0]
        assert extraction["tolerance_unit"] == "Da"
        assert extraction["ms_level"] == 1
        assert "intensity_units" not in extraction
        assert extraction["tic_calculation"].startswith("sum_all_reported_intensities")
        assert "backend" not in reconstruction
        assert "source_time_unit_accession" not in extraction
        acquisition = reconstruction["acquisition"]
        assert acquisition["scanned_spectra"] == len(SCANS)
        assert "retention_time_units" not in acquisition
        assert "selected_representation_counts" not in acquisition
        assert "selected_ms_level" not in acquisition
        assert "spectrum_counts_by_ms_level" not in acquisition
        assert reconstruction["completeness"]["max_spectra"] == 10000
        assert reconstruction["missing_observations"] == []
        assert reconstruction["warnings"]
        assert reconstruction["mzml_container"] == "mzML"
        assert loaded["provenance"]["input_file"] == {
            "path": str(path),
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        }
        assert loaded["provenance"]["reader"] == BACKEND_NAME
        assert [channel["origin"] for channel in loaded["channels"]] == [
            ORIGIN_RECONSTRUCTED
        ] * 3
        for index in range(3):
            axes = _channel_axes(loaded, index)
            assert axes["time"]["unit"] == "min"
            assert axes["intensity"]["unit"] == "unknown"

        summary_result = client.call(
            "summarise_chromatogram", {"reference": loaded["reference"]}
        )
        assert set(summary_result) == {"content", "isError"}
        summary_text = _text(summary_result)
        summary = json.loads(summary_text)
        assert summary_text == json.dumps(
            summary, ensure_ascii=False, separators=(",", ":")
        )
        assert "structuredContent" not in client.last_raw
        assert len(summary_text) < 4000
        assert len(client.last_raw) < 4000
        assert summary["reader_scope"] == loaded["reader_scope"]
        assert summary["reconstruction"] == reconstruction
    finally:
        client.close()


def test_compact_reconstruction_keeps_non_derivable_acquisition_fields() -> None:
    from chromamcp.server.server import _compact_reconstruction

    def compact(*, ms_level: int, acquisition: dict[str, object]) -> dict[str, object]:
        return _compact_reconstruction(
            origin=ORIGIN_RECONSTRUCTED,
            extraction_parameters={"ms_level": ms_level},
            acquisition=acquisition,
            completeness={},
            missing_observations=[],
            warnings=[],
            mzml_container="mzML",
        )

    uniform = compact(
        ms_level=1,
        acquisition={
            "scanned_spectra": 4,
            "selected_ms_level": 1,
            "spectrum_counts_by_ms_level": {"1": 4},
        },
    )
    assert uniform["acquisition"] == {"scanned_spectra": 4}

    extra_level = compact(
        ms_level=1,
        acquisition={
            "scanned_spectra": 4,
            "selected_ms_level": 1,
            "spectrum_counts_by_ms_level": {"1": 3, "2": 1},
        },
    )
    assert extra_level["acquisition"] == {
        "scanned_spectra": 4,
        "spectrum_counts_by_ms_level": {"1": 3, "2": 1},
    }

    different_level = compact(
        ms_level=2,
        acquisition={
            "scanned_spectra": 4,
            "selected_ms_level": 1,
            "spectrum_counts_by_ms_level": {"1": 4},
        },
    )
    assert different_level["acquisition"] == {
        "scanned_spectra": 4,
        "selected_ms_level": 1,
        "spectrum_counts_by_ms_level": {"1": 4},
    }


def test_server_reconstruction_refuses_ambiguous_metadata_and_unflagged_params(
    tmp_path: Path,
) -> None:
    bad_path = _write(
        tmp_path,
        _document(_spectra(precision=None)),
        name="missing-precision.mzML",
    )
    valid_path = _write(tmp_path, _document(_spectra()), name="valid.mzML")
    client = _Wire(allowed_root=tmp_path)
    try:
        refused = client.call(
            "load_chromatogram",
            {
                "path": str(bad_path),
                "reconstruct_from_spectra": True,
                "targets_mz": [100.0],
                "tolerance": 0.01,
                "tolerance_unit": "Da",
            },
        )
        assert refused["isError"] is True
        assert "precision" in _text(refused)
        unflagged = client.call(
            "load_chromatogram",
            {
                "path": str(valid_path),
                "targets_mz": [100.0],
                "tolerance": 0.01,
                "tolerance_unit": "Da",
            },
        )
        assert unflagged["isError"] is True
        assert "reconstruct_from_spectra" in _text(unflagged)
    finally:
        client.close()


def test_server_reconstructed_handle_is_reproducible(tmp_path: Path) -> None:
    path = _document(_spectra(), indexed=True)
    recon_path = _write(tmp_path, path, name="sample-indexed.mzML")
    args = {
        "path": str(recon_path),
        "reconstruct_from_spectra": True,
        "targets_mz": [100.0],
        "tolerance": 0.01,
        "tolerance_unit": "Da",
    }
    first = _Wire(allowed_root=tmp_path)
    second = _Wire(allowed_root=tmp_path)
    try:
        first_payload = _payload(first.call("load_chromatogram", args))
        second_payload = _payload(second.call("load_chromatogram", args))
        assert first_payload["reference"] == second_payload["reference"]
        assert json.dumps(first_payload["provenance"], sort_keys=True) == json.dumps(
            second_payload["provenance"], sort_keys=True
        )
    finally:
        first.close()
        second.close()


def test_source_change_during_reconstruction_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from chromamcp.io import msmcp_adapter

    path = _write(tmp_path, _document(_spectra()), name="moving.mzML")
    monkeypatch.setattr(msmcp_adapter, "_sha256_file", lambda _path: "0" * 64)
    with pytest.raises(SourceChangedError):
        read_spectrum_chromatograms(path, policy=FilesystemPolicy(tmp_path))


@pytest.mark.parametrize(
    "version",
    ["1.0.2rc1", "1.0.3rc1", "1.0.3.dev0", "1.0.3+a1"],
)
def test_adapter_refuses_unreleased_msmcp_versions(
    monkeypatch: pytest.MonkeyPatch, version: str
) -> None:
    from chromamcp.io import msmcp_adapter

    original = metadata.version

    def fake_version(name: str) -> str:
        return version if name == "msmcp" else original(name)

    monkeypatch.setattr(metadata, "version", fake_version)
    with pytest.raises(
        DependencyUnavailableError, match=r"requires released msmcp>=1\.0\.3,<2"
    ):
        msmcp_adapter._load_backend()
