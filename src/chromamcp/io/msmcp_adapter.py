"""Bounded compatibility adapter to released MSMCP spectrum/chromatogram APIs.

ChromaMCP's native reader owns stored mzML ``chromatogramList`` channels.  Many
converted LC-MS acquisitions contain only ``spectrumList`` entries; this module
lets ChromaMCP use the released MSMCP package for that case without duplicating
mzML binary decoding or scan-level chromatogram extraction.

The adapter is deliberately bounded:

- Spectrum arrays are decoded by ``msmcp.mzml.iter_spectra`` and TIC/BPC/XIC
  traces are built by ``msmcp.chromatograms.extract_chromatograms``.
- Every produced channel carries ``origin="reconstructed_from_spectra"``,
  backend identity/version, extraction parameters and the source digest.
- Referenceable parameter groups, missing binary precision, missing or
  name-only scan-time units, mixed selected time units, malformed inputs and
  resource-limit violations are refused rather than guessed.  This adapter
  does not read vendor raw formats or native chromatogram channels.
"""

from __future__ import annotations

import gzip
import hashlib
import importlib.metadata
import io
import math
import re
import xml.etree.ElementTree as ET
import zlib
from collections.abc import Iterator, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal

import numpy as np
from numpy.typing import NDArray

from chromamcp.errors import (
    DependencyUnavailableError,
    MalformedFileError,
    MetricInputError,
    ResourceLimitError,
    SourceChangedError,
    UnsupportedFormatError,
)
from chromamcp.io.mzml import (
    ORIGIN_RECONSTRUCTED,
    Chromatogram,
    ChromatogramKind,
    SourceSnapshot,
    read_source_bytes,
)
from chromamcp.security import FilesystemPolicy, policy_from_env, resolve_path

__all__ = [
    "BACKEND_NAME",
    "MAX_FILE_SIZE_BYTES",
    "MAX_SPECTRA",
    "SpectrumExtractionResult",
    "read_spectrum_chromatograms",
    "reconstructed_reader_scope",
]

MAX_FILE_SIZE_BYTES = 500 * 1024 * 1024
MAX_SPECTRA = 10_000
BACKEND_NAME = "msmcp.mzml+msmcp.chromatograms"
_MIN_MSMCP_VERSION = (1, 0, 3)
_MAX_MSMCP_MAJOR = 1

_ACC_SCAN_START_TIME = "MS:1000016"
_ACC_32BIT_FLOAT = "MS:1000521"
_ACC_64BIT_FLOAT = "MS:1000523"
_ALLOWED_TIME_UNITS: dict[str, tuple[str, float]] = {
    "UO:0000010": ("second", 1.0 / 60.0),
    "UO:0000031": ("minute", 1.0),
    "MS:1000038": ("minute", 1.0),
    "MS:1000039": ("second", 1.0 / 60.0),
}
_TIME_UNIT_NAMES = {
    "second": "second",
    "seconds": "second",
    "minute": "minute",
    "minutes": "minute",
}


def reconstructed_reader_scope() -> dict[str, object]:
    """Describe the bounded spectrum-derived adapter subset and omissions."""
    return {
        "recognized": [
            "mzML spectrumList spectra, plain or inside an indexedmzML wrapper",
            "inline 32/64-bit m/z and intensity arrays, uncompressed or zlib",
            "optional MS-Numpress linear/PIC/SLOF and zlib combinations when "
            "released msmcp[numpress] (pynumpress==0.1.5) is installed",
            "explicit second or minute scan-time unitAccession, normalized to minutes",
            "spectrum-derived TIC, BPC and targeted XIC via released MSMCP",
        ],
        "omissions": [
            "native chromatogramList channels (use the stored-channel reader)",
            "referenceableParamGroupRef terms (refused, not resolved)",
            "binary arrays with missing or conflicting precision (refused)",
            "missing, name-only or mixed scan-time units (refused)",
            "vendor raw formats and file types outside mzML/mzML.gz",
            "full mzML schema and controlled-vocabulary checks",
            "intensity-unit inference; reconstructed intensity units are unknown",
        ],
    }


@dataclass(frozen=True, slots=True)
class SpectrumExtractionResult:
    """Channels reconstructed from spectra with their backend/provenance facts."""

    source: SourceSnapshot
    chromatograms: tuple[Chromatogram, ...]
    backend: str
    backend_version: str
    extraction_parameters: dict[str, object]
    acquisition: dict[str, object]
    completeness: dict[str, object]
    missing_observations: tuple[dict[str, object], ...]
    warnings: tuple[str, ...]
    mzml_container: str


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


_RELEASED_VERSION = re.compile(r"^(\d+(?:\.\d+)*)(?:\.post\d+)?$")


def _parse_version(raw: str) -> tuple[int, int, int] | None:
    """Parse an installed release version, refusing pre-release/dev/local forms.

    The adapter's contract is released ``msmcp>=1.0.3,<2``.  Pre-releases,
    development releases and local versions must not be mistaken for a later
    release by concatenating digits from a suffix (e.g. ``1.0.2rc1``).
    """
    match = _RELEASED_VERSION.match(raw.strip())
    if match is None:
        return None
    parts = [int(item) for item in match.group(1).split(".")]
    while len(parts) < 3:
        parts.append(0)
    if len(parts) > 3:
        parts = parts[:3]
    return parts[0], parts[1], parts[2]


def _load_backend() -> tuple[Any, Any, Any, Any, Any, dict[str, Any]]:
    """Import the released MSMCP API lazily, returning actionable guidance."""
    try:
        import msmcp.chromatograms as msmcp_chromatograms
        import msmcp.errors as msmcp_errors
        import msmcp.mzml as msmcp_mzml
        import msmcp.provenance as msmcp_provenance
        import msmcp.security as msmcp_security
    except ImportError as exc:
        raise DependencyUnavailableError(
            "ChromaMCP's spectrum-derived chromatogram adapter requires the "
            "released msmcp package. Install the optional extra with "
            "`uv sync --extra interop` or `pip install 'chromamcp[interop]'`."
        ) from exc
    try:
        version = importlib.metadata.version("msmcp")
    except importlib.metadata.PackageNotFoundError as exc:
        raise DependencyUnavailableError(
            "The msmcp package is installed without distribution metadata; "
            "reinstall the released package from PyPI."
        ) from exc
    parsed = _parse_version(version)
    if parsed is None or parsed < _MIN_MSMCP_VERSION or parsed[0] > _MAX_MSMCP_MAJOR:
        raise DependencyUnavailableError(
            f"ChromaMCP's bounded MSMCP adapter requires released msmcp>=1.0.3,<2; "
            f"found {version!r}."
        )
    classes = {
        "MalformedFileError": msmcp_errors.MalformedFileError,
        "MissingNumpressDependencyError": msmcp_errors.MissingNumpressDependencyError,
        "MsmcpError": msmcp_errors.MsmcpError,
        "UnsupportedFormatError": msmcp_errors.UnsupportedFormatError,
        "FileSizeExceededError": msmcp_security.FileSizeExceededError,
        "SpectrumCountExceededError": msmcp_security.SpectrumCountExceededError,
    }
    return (
        msmcp_mzml,
        msmcp_chromatograms,
        msmcp_security,
        msmcp_provenance,
        version,
        classes,
    )


def _xml_payload(data: bytes, *, label: str, gzipped: bool) -> bytes:
    if not gzipped:
        return data
    try:
        return gzip.decompress(data)
    except (gzip.BadGzipFile, EOFError, zlib.error) as exc:
        raise MalformedFileError(
            f"'{label}' is named .gz but is not a valid gzip stream."
        ) from exc


def _preflight_spectra_mzml(payload: bytes, *, label: str) -> str:
    """Check metadata the released MSMCP spectrum reader would otherwise guess.

    This is a narrow XML metadata guard, not a binary decoder.  It refuses
    referenceable parameter groups (MSMCP resolves them only in acquisition
    metadata, not in core spectrum/binary fields), missing/conflicting binary
    precision and missing/conflicting scan-time units, and records whether an
    indexedmzML wrapper is present.
    """
    seen_root: str | None = None
    found_spectrum_list = False
    stack: list[str] = []
    current_spectrum_id: str | None = None
    try:
        for event, elem in ET.iterparse(io.BytesIO(payload), events=("start", "end")):
            tag = _local(elem.tag)
            if event == "start":
                if seen_root is None:
                    seen_root = tag
                    if tag not in {"mzML", "indexedmzML"}:
                        raise MalformedFileError(
                            f"'{label}' is not an mzML document (root element is "
                            f"'{tag}', expected 'mzML' or 'indexedmzML')."
                        )
                if tag == "referenceableParamGroupRef":
                    ref = elem.get("ref", "")
                    raise UnsupportedFormatError(
                        f"'{label}' uses referenceableParamGroupRef ({ref!r}). "
                        "The bounded MSMCP spectrum adapter does not resolve "
                        "referenceable parameter groups for spectrum or binary "
                        "array terms; re-export the file with parameters inline."
                    )
                if tag == "spectrumList":
                    found_spectrum_list = True
                if tag == "spectrum":
                    current_spectrum_id = (
                        elem.get("id") or f"index={elem.get('index', '?')}"
                    )
                stack.append(tag)
                continue

            # end event
            if tag == "binaryDataArray" and "spectrum" in stack:
                accessions = {
                    child.get("accession", "")
                    for child in elem
                    if _local(child.tag) == "cvParam" and child.get("accession")
                }
                has_32 = _ACC_32BIT_FLOAT in accessions
                has_64 = _ACC_64BIT_FLOAT in accessions
                if has_32 and has_64:
                    raise MalformedFileError(
                        f"'{label}' spectrum {current_spectrum_id}: a "
                        "binaryDataArray states conflicting 32-bit and 64-bit "
                        "precision; the encoding is ambiguous."
                    )
                if not has_32 and not has_64:
                    raise MalformedFileError(
                        f"'{label}' spectrum {current_spectrum_id}: a "
                        "binaryDataArray does not state its float precision "
                        "(MS:1000521 or MS:1000523); the element size is not "
                        "inferred from a default."
                    )
            elif tag == "scan":
                scan_times = [
                    child
                    for child in elem
                    if _local(child.tag) == "cvParam"
                    and child.get("accession") == _ACC_SCAN_START_TIME
                ]
                if len(scan_times) > 1:
                    raise MalformedFileError(
                        f"'{label}' spectrum {current_spectrum_id}: scan has "
                        "multiple scan start time terms; the time is ambiguous."
                    )
                if scan_times:
                    cv = scan_times[0]
                    raw_value = cv.get("value")
                    try:
                        value = float(raw_value) if raw_value is not None else math.nan
                    except ValueError as exc:
                        raise MalformedFileError(
                            f"'{label}' spectrum {current_spectrum_id}: scan "
                            f"start time must be numeric, got {raw_value!r}."
                        ) from exc
                    if not math.isfinite(value):
                        raise MalformedFileError(
                            f"'{label}' spectrum {current_spectrum_id}: scan "
                            "start time must be finite."
                        )
                    accession = cv.get("unitAccession")
                    name = cv.get("unitName")
                    if not accession or accession not in _ALLOWED_TIME_UNITS:
                        raise UnsupportedFormatError(
                            f"'{label}' spectrum {current_spectrum_id}: scan "
                            f"start time unitAccession {accession!r} is missing or "
                            "unsupported; supply an explicit second "
                            "(UO:0000010) or minute (UO:0000031) unitAccession. "
                            "A unit name alone is not inferred."
                        )
                    expected_name, _factor = _ALLOWED_TIME_UNITS[accession]
                    if name:
                        mapped = _TIME_UNIT_NAMES.get(name.strip().lower())
                        if mapped is None:
                            raise UnsupportedFormatError(
                                f"'{label}' spectrum {current_spectrum_id}: "
                                f"unsupported scan start time unit name {name!r}."
                            )
                        if mapped != expected_name:
                            raise MalformedFileError(
                                f"'{label}' spectrum {current_spectrum_id}: scan "
                                "start time unitAccession and unitName conflict."
                            )
            if tag in {"binaryDataArray", "scan", "spectrum", "chromatogram"}:
                elem.clear()
            stack.pop()
    except ET.ParseError as exc:
        raise MalformedFileError(
            f"'{label}' is not well-formed XML and cannot be read as mzML."
        ) from exc
    if seen_root is None:
        raise MalformedFileError(f"'{label}' contains no XML root element.")
    if not found_spectrum_list:
        raise UnsupportedFormatError(
            f"'{label}' has no spectrumList element. Spectrum-derived "
            "reconstruction needs spectra; use the stored chromatogram reader "
            "for native chromatogramList channels."
        )
    return seen_root


def _stat_identity(path: Path) -> tuple[int, int, int, int, int]:
    stat = path.stat()
    return (
        stat.st_dev,
        stat.st_ino,
        stat.st_size,
        stat.st_mtime_ns,
        stat.st_ctime_ns,
    )


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _optional_float_array(values: Sequence[float | None]) -> NDArray[np.float64]:
    array = np.asarray(
        [math.nan if value is None else float(value) for value in values],
        dtype=np.float64,
    )
    array.setflags(write=False)
    return array


def _require_selected_spectrum_time(
    spectrum: Any, *, label: str, ms_level: int
) -> None:
    native_id = spectrum.native_id or f"index={spectrum.index}"
    retention_time = spectrum.retention_time
    if (
        retention_time is None
        or not math.isfinite(float(retention_time))
        or float(retention_time) < 0.0
    ):
        raise MalformedFileError(
            f"'{label}' spectrum {native_id}: selected ms_level={ms_level} "
            "scan has no finite non-negative retention time; no time value is "
            "inferred."
        )
    accession = spectrum.retention_time_source_unit_accession
    if not accession or accession not in _ALLOWED_TIME_UNITS:
        raise UnsupportedFormatError(
            f"'{label}' spectrum {native_id}: selected scan start time has "
            f"unitAccession {accession!r}; an explicit second or minute "
            "unitAccession is required and a name alone is not inferred."
        )
    expected_name, _factor = _ALLOWED_TIME_UNITS[accession]
    name = spectrum.retention_time_source_unit_name
    if name:
        mapped = _TIME_UNIT_NAMES.get(str(name).strip().lower())
        if mapped is None or mapped != expected_name:
            raise MalformedFileError(
                f"'{label}' spectrum {native_id}: scan start time unit "
                "accession and name conflict."
            )
    source_value = spectrum.retention_time_source_value
    if source_value is None or not math.isfinite(float(source_value)):
        raise MalformedFileError(
            f"'{label}' spectrum {native_id}: scan start time source value is "
            "missing or non-finite."
        )


def _raise_mapped_backend_error(exc: Exception, *, classes: dict[str, Any]) -> None:
    if isinstance(exc, classes["MissingNumpressDependencyError"]):
        raise DependencyUnavailableError(
            f"{exc} Install the released MSMCP numpress extra "
            "(`pip install 'msmcp[numpress]'`) or re-export without MS-Numpress."
        ) from exc
    if isinstance(
        exc,
        (
            classes["FileSizeExceededError"],
            classes["SpectrumCountExceededError"],
        ),
    ):
        raise ResourceLimitError(str(exc)) from exc
    if isinstance(exc, classes["UnsupportedFormatError"]):
        raise UnsupportedFormatError(str(exc)) from exc
    if isinstance(exc, classes["MalformedFileError"]):
        raise MalformedFileError(str(exc)) from exc
    if isinstance(exc, ValueError):
        raise MetricInputError(str(exc)) from exc
    if isinstance(exc, classes["MsmcpError"]):
        raise MalformedFileError(f"MSMCP backend refused the input: {exc}") from exc


def read_spectrum_chromatograms(
    path: str | Path,
    *,
    policy: FilesystemPolicy | None = None,
    targets_mz: Sequence[float] = (),
    tolerance: float = 5.0,
    tolerance_unit: Literal["ppm", "Da"] = "ppm",
    ms_level: int = 1,
    retention_time_range_min: tuple[float, float] | None = None,
    max_spectra: int = MAX_SPECTRA,
    max_file_size_bytes: int = MAX_FILE_SIZE_BYTES,
) -> SpectrumExtractionResult:
    """Reconstruct TIC/BPC/XIC channels from spectra via released MSMCP.

    The returned channels are marked ``reconstructed_from_spectra``.  Native
    chromatogramList channels remain the responsibility of
    :func:`chromamcp.io.mzml.read_chromatograms_with_source`.
    """
    if max_file_size_bytes <= 0:
        raise MetricInputError("max_file_size_bytes must be a positive integer.")
    if max_spectra <= 0:
        raise MetricInputError("max_spectra must be a positive integer.")

    (
        msmcp_mzml,
        msmcp_chromatograms,
        msmcp_security,
        msmcp_provenance,
        backend_version,
        classes,
    ) = _load_backend()

    effective_policy = policy if policy is not None else policy_from_env()
    resolved = resolve_path(path, policy=effective_policy)

    try:
        if resolved.exists() and resolved.stat().st_size > max_file_size_bytes:
            raise ResourceLimitError(
                f"'{resolved}' is {resolved.stat().st_size} bytes, exceeding "
                f"the configured maximum of {max_file_size_bytes} bytes."
            )
    except OSError:
        pass

    before_identity: tuple[int, int, int, int, int] | None
    try:
        before_identity = _stat_identity(resolved)
    except OSError:
        before_identity = None
    snapshot, data = read_source_bytes(resolved)
    if len(data) > max_file_size_bytes:
        raise ResourceLimitError(
            f"'{snapshot.path}' is {len(data)} bytes, exceeding the configured "
            f"maximum of {max_file_size_bytes} bytes."
        )
    after_read_identity = _stat_identity(resolved)
    if before_identity is not None and before_identity != after_read_identity:
        raise SourceChangedError(
            f"'{snapshot.path}' changed while it was being read; no "
            "chromatograms are reconstructed from a moving input."
        )

    gzipped = snapshot.path.lower().endswith(".gz")
    payload = _xml_payload(data, label=snapshot.path, gzipped=gzipped)
    try:
        container = _preflight_spectra_mzml(payload, label=snapshot.path)
    except (MalformedFileError, UnsupportedFormatError):
        raise

    msmcp_policy = msmcp_security.SecurityPolicy(
        allowed_root=effective_policy.allowed_root,
        max_file_size_bytes=max_file_size_bytes,
    )
    source_ref = msmcp_provenance.SourceRef(
        path=snapshot.path,
        format="mzML",
        backend="msmcp.mzml",
        size_bytes=snapshot.n_bytes,
        digest=f"sha256:{snapshot.sha256}",
    )
    target_list = [float(target) for target in targets_mz]
    rt_range = (
        None
        if retention_time_range_min is None
        else (
            float(retention_time_range_min[0]),
            float(retention_time_range_min[1]),
        )
    )

    recorded: dict[int, dict[str, object]] = {}

    def _spectra() -> Iterator[Any]:
        try:
            for ordinal, spectrum in enumerate(
                msmcp_mzml.iter_spectra(resolved, policy=msmcp_policy)
            ):
                if spectrum.ms_level == ms_level:
                    _require_selected_spectrum_time(
                        spectrum, label=snapshot.path, ms_level=ms_level
                    )
                recorded[ordinal] = {
                    "native_id": spectrum.native_id,
                    "ms_level": spectrum.ms_level,
                    "retention_time": spectrum.retention_time,
                    "source_value": spectrum.retention_time_source_value,
                    "unit_accession": spectrum.retention_time_source_unit_accession,
                    "unit_name": spectrum.retention_time_source_unit_name,
                }
                yield spectrum
        except Exception as exc:  # pragma: no cover - mapped below
            _raise_mapped_backend_error(exc, classes=classes)
            raise

    try:
        declared_count = msmcp_mzml.declared_spectrum_count(resolved)
        result = msmcp_chromatograms.extract_chromatograms(
            _spectra(),
            targets_mz=target_list,
            tolerance=tolerance,
            tolerance_unit=tolerance_unit,
            ms_level=ms_level,
            retention_time_range=rt_range,
            max_spectra=max_spectra,
            source=source_ref,
        )
        if int(result.acquisition["scanned_spectra"]) != int(declared_count):
            raise MalformedFileError(
                "Declared spectrum count disagrees with the scanned acquisition; "
                "no partial chromatogram result was returned."
            )
        after_identity = _stat_identity(resolved)
        if (
            after_identity != after_read_identity
            or _sha256_file(resolved) != snapshot.sha256
        ):
            raise SourceChangedError(
                f"'{snapshot.path}' changed during reconstruction; no "
                "chromatogram result is issued for a moving input."
            )
    except (DependencyUnavailableError, ResourceLimitError, SourceChangedError):
        raise
    except Exception as exc:
        if isinstance(
            exc,
            (
                MalformedFileError,
                MetricInputError,
                UnsupportedFormatError,
                DependencyUnavailableError,
                ResourceLimitError,
                SourceChangedError,
            ),
        ):
            raise
        _raise_mapped_backend_error(exc, classes=classes)
        raise

    ordinals = list(result.chromatograms.scan_ordinals)
    if not ordinals:
        raise MalformedFileError(
            f"'{snapshot.path}' contains no spectra at requested ms_level="
            f"{ms_level} within the requested retention-time range; no "
            "chromatogram can be reconstructed."
        )
    selected_meta: list[dict[str, object]] = []
    for ordinal in ordinals:
        if ordinal not in recorded:
            raise MalformedFileError(
                "Backend scan ordinals do not match the streamed spectra; no "
                "partial chromatogram result was returned."
            )
        selected_meta.append(recorded[ordinal])
    accessions = {str(item["unit_accession"]) for item in selected_meta}
    if len(accessions) != 1:
        raise UnsupportedFormatError(
            "Selected spectra declare mixed scan-time unit accessions "
            f"{sorted(accessions)}; one source time unit cannot be recorded "
            "without guessing. Re-export with one time unit."
        )
    accession = next(iter(accessions))
    if accession not in _ALLOWED_TIME_UNITS:
        raise UnsupportedFormatError(
            f"Selected spectra declare unsupported scan-time unit {accession!r}."
        )
    expected_name, factor = _ALLOWED_TIME_UNITS[accession]
    names = {
        _TIME_UNIT_NAMES.get(str(item["unit_name"]).strip().lower())
        for item in selected_meta
        if item["unit_name"]
    }
    if len(names) > 1 or (names and names != {expected_name}):
        raise MalformedFileError(
            "Selected spectra declare conflicting scan-time unit names; no "
            "time unit is inferred."
        )
    recorded_name = next(
        (str(item["unit_name"]) for item in selected_meta if item["unit_name"]),
        None,
    )
    cv_ref = "UO" if accession.startswith("UO:") else "MS"

    times = result.chromatograms.retention_times_min
    if len(times) != len(ordinals) or any(
        value is None or not math.isfinite(float(value)) or float(value) < 0.0
        for value in times
    ):
        raise MalformedFileError(
            f"'{snapshot.path}' selected scan times are missing or invalid; no "
            "chromatogram is reconstructed around a missing time axis."
        )
    source_values: list[float] = []
    for item in selected_meta:
        raw_source = item["source_value"]
        if (
            isinstance(raw_source, bool)
            or not isinstance(raw_source, (int, float))
            or not math.isfinite(float(raw_source))
        ):
            raise MalformedFileError(
                "Selected spectrum scan-time source values are missing or "
                "non-finite; no source time axis is inferred."
            )
        source_values.append(float(raw_source))
    time_array = np.asarray([float(value) for value in times], dtype=np.float64)
    time_array.setflags(write=False)
    source_array = np.asarray(source_values, dtype=np.float64)
    source_array.setflags(write=False)
    if not np.allclose(source_array * factor, time_array, rtol=1e-12, atol=1e-15):
        raise MalformedFileError(
            "Normalized retention times disagree with the decoded source time "
            "values and their explicit unit factor; no inconsistent axis is "
            "returned."
        )

    parameters = dict(result.extraction_parameters)
    parameters["intensity_units"] = "unknown (input-defined; no unit inferred)"
    parameters["source_time_unit_accession"] = accession
    parameters["source_time_unit_name"] = recorded_name
    parameters["time_conversion_factor_to_min"] = factor
    parameters["mzml_container"] = container

    def _make_channel(
        channel_id: str,
        kind: ChromatogramKind,
        intensities: Sequence[float | None],
        *,
        target_mz: float | None = None,
    ) -> Chromatogram:
        return Chromatogram(
            id=channel_id,
            kind=kind,
            time=time_array,
            intensity=_optional_float_array(intensities),
            source_time=source_array,
            source_time_unit_accession=accession,
            source_time_unit_name=recorded_name,
            source_time_unit_cv_ref=cv_ref,
            time_conversion_factor=factor,
            intensity_unit_accession=None,
            intensity_unit_name=None,
            intensity_unit_cv_ref=None,
            target_mz=target_mz,
            origin=ORIGIN_RECONSTRUCTED,
            backend=BACKEND_NAME,
            backend_version=backend_version,
            extraction_parameters=parameters,
        )

    channels: list[Chromatogram] = [
        _make_channel(
            "tic", ChromatogramKind.TIC, result.chromatograms.tic_intensities
        ),
        _make_channel(
            "bpc", ChromatogramKind.BPC, result.chromatograms.bpc_intensities
        ),
    ]
    used_ids = {"tic", "bpc"}
    for index, trace in enumerate(result.chromatograms.xic):
        base_id = f"xic_{trace.target_mz:g}"
        channel_id = (
            base_id if base_id not in used_ids else f"xic_{index}_{trace.target_mz:g}"
        )
        used_ids.add(channel_id)
        channels.append(
            _make_channel(
                channel_id,
                ChromatogramKind.XIC,
                trace.intensities,
                target_mz=float(trace.target_mz),
            )
        )

    return SpectrumExtractionResult(
        source=snapshot,
        chromatograms=tuple(channels),
        backend=BACKEND_NAME,
        backend_version=backend_version,
        extraction_parameters=parameters,
        acquisition=dict(result.acquisition),
        completeness=dict(result.completeness),
        missing_observations=tuple(
            asdict(item) for item in result.missing_observations
        ),
        warnings=tuple(result.warnings),
        mzml_container=container,
    )
