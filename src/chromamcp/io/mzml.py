"""mzML chromatogram reader (W1).

Reads the chromatogram channels of an mzML file — including ion-current channels
(TIC, XIC, BPC, SIM, SRM, precursor ion current), non-MS
electromagnetic-radiation channels (absorption, emission) and ancillary
temperature/pressure/flow-rate channels — into typed
:class:`Chromatogram` objects, using only the standard library and ``numpy``.

**Why a hand-written reader.**  The sibling project MSMCP parses mzML with the
standard library rather than a third-party reader, and ChromaMCP inherits that
choice: the chromatogram subset is small and well specified (a
``<chromatogramList>`` of base64-encoded, optionally zlib-compressed float
arrays), and parsing it here keeps the runtime surface to ``numpy`` alone
(``AGENTS.md`` §5) and the licence surface to a single BSD-3 package
(``AGENTS.md`` §6).

**Conventions this module implements, and the alternatives it rejects.**  Where
the format admits more than one reading, this reader follows these and refuses
rather than guessing:

- *Time unit.*  The explicit ``unitAccession`` on ``MS:1000595`` must name
  seconds or minutes. Seconds are multiplied by ``1/60`` to obtain minutes;
  original values, unit metadata and the factor are retained. Missing or other
  units are refused, including a unit name without an accession. See
  ``docs/axis-units.md`` for the source rules.
- *Intensity unit.*  The source accession, name and CV reference are retained
  as opaque metadata; no intensity conversion or inferred detector unit is used.
  A missing unit is reported as ``unknown``.
- *Missing values.*  A missing intensity is carried as ``NaN``, never ``0`` — a
  zero-filled gap is indistinguishable from a measured zero (``AGENTS.md`` §1.6).
- *Binary precision.*  Taken from the array's ``MS:1000521`` (32-bit) or
  ``MS:1000523`` (64-bit) term.  With neither term the element size cannot be
  inferred from the file, so the reader refuses it rather than assuming one.
- *Compression.*  ``MS:1000574`` is zlib; ``MS:1000576`` **or the absence of a
  compression term** is uncompressed (absence has a single safe reading).
  MS-Numpress arrays are refused with an instruction to re-export.
- *Kind.*  A chromatogram is classified from its explicit PSI-MS chromatogram
  type terms: TIC (``MS:1000235``), XIC (``MS:1000627``), BPC (``MS:1000628``),
  ion current (``MS:1000810``), SIM (``MS:1001472``), SRM (``MS:1001473``),
  precursor ion current (``MS:4000025``), electromagnetic radiation
  (``MS:1000811``), absorption (``MS:1000812``),
  emission (``MS:1000813``), temperature (``MS:1002715``), pressure
  (``MS:1003019``) or flow rate (``MS:1003020``); anything else is
  :attr:`ChromatogramKind.OTHER`.  A declared subtype takes precedence over its
  declared CV parent; unrelated recognized type terms are refused as
  conflicting.  The recognized type terms (accession, source name and CV
  reference) are retained verbatim in ``chromatogram_type_terms``.  Size,
  detector and intensity-unit semantics are not inferred from the type term.
- *Measurement eligibility.*  Ion-current and electromagnetic-radiation kinds
  are eligible for generic chromatographic peak measurements because their
  definitions describe a detector signal versus time.  Temperature, pressure
  and flow-rate kinds are recognized ancillary system traces and are reported
  as not applicable for peak integration and suitability calculations;
  unlisted type terms remain :attr:`ChromatogramKind.OTHER` with applicability
  not evaluated.  Eligibility does not establish detector linearity,
  quantitative response, unit validity, blank validity, peak identity, void
  time or method suitability.
- *Source identity.*  The file is read **once**, into memory, and the bytes are
  parsed from that buffer.  The SHA-256 the reader reports and the chromatograms
  it returns therefore describe the same bytes by construction — they cannot
  come from two different versions of the file.  A file that changes while it is
  being read (size, mtime or inode moves between two ``fstat`` calls on the open
  handle, or the buffer length disagrees with the final size) is refused with
  :class:`~chromamcp.errors.SourceChangedError` rather than recorded against a
  hash that identifies something else.

Only mzML is accepted.  Every vendor binary format, and every other extension,
is refused with an explicit conversion instruction (``AGENTS.md`` §4).  This
module reads stored ``chromatogramList`` channels only; spectrum-derived
TIC/BPC/XIC reconstruction lives in the optional bounded MSMCP compatibility
adapter (``chromamcp.io.msmcp_adapter``).
"""

from __future__ import annotations

import base64
import binascii
import gzip
import hashlib
import io
import re
import xml.etree.ElementTree as ET
import zlib
from dataclasses import dataclass
from enum import Enum
from os import fstat
from pathlib import Path

import numpy as np
from numpy.typing import NDArray

from chromamcp import __version__
from chromamcp.errors import (
    ChannelResolutionError,
    InaccessiblePathError,
    MalformedFileError,
    SourceChangedError,
    UnsupportedFormatError,
)

__all__ = [
    "ORIGIN_RECONSTRUCTED",
    "ORIGIN_STORED",
    "Chromatogram",
    "ChromatogramKind",
    "ChromatogramTypeTerm",
    "MeasurementEligibility",
    "SourceSnapshot",
    "chromatogram_measurement_eligibility",
    "read_chromatograms",
    "read_chromatograms_with_source",
    "read_source_bytes",
    "read_tic",
    "read_xic",
    "reader_scope",
]

# --- mzML controlled-vocabulary accessions ---------------------------------
# These are the term identifiers of the PSI-MS controlled vocabulary used by
# mzML; the trailing comment on each line is the term's own name.  They are
# format constants, not scientific formulas, so they carry no row in
# SOURCES.md.
_ACC_TIC = "MS:1000235"  # total ion current chromatogram
_ACC_XIC = "MS:1000627"  # selected ion current chromatogram
_ACC_BPC = "MS:1000628"  # basepeak chromatogram
_ACC_ION_CURRENT = "MS:1000810"  # ion current chromatogram
_ACC_EMR = "MS:1000811"  # electromagnetic radiation chromatogram
_ACC_ABSORPTION = "MS:1000812"  # absorption chromatogram
_ACC_EMISSION = "MS:1000813"  # emission chromatogram
_ACC_SIM = "MS:1001472"  # selected ion monitoring chromatogram
_ACC_SRM = "MS:1001473"  # selected reaction monitoring chromatogram
_ACC_PRECURSOR_ION_CURRENT = "MS:4000025"  # precursor ion current chromatogram
_ACC_TEMPERATURE = "MS:1002715"  # temperature chromatogram
_ACC_PRESSURE = "MS:1003019"  # pressure chromatogram
_ACC_FLOW_RATE = "MS:1003020"  # flow rate chromatogram
_ACC_TIME_ARRAY = "MS:1000595"  # time array
_ACC_INTENSITY_ARRAY = "MS:1000515"  # intensity array
_ACC_MZ_ARRAY = "MS:1000514"  # m/z array
_ACC_32BIT_FLOAT = "MS:1000521"  # 32-bit float
_ACC_64BIT_FLOAT = "MS:1000523"  # 64-bit float
_ACC_ZLIB = "MS:1000574"  # zlib compression
_ACC_NO_COMPRESSION = "MS:1000576"  # no compression
_ACC_SELECTED_ION_MZ = "MS:1000744"  # selected ion m/z
_ACC_UNIT_MINUTE = "UO:0000031"  # minute
_ACC_UNIT_SECOND = "UO:0000010"  # second
_NUMPRESS = frozenset({"MS:1002312", "MS:1002313", "MS:1002314"})

#: Formats the reader recognises and refuses, with a human label for each, so
#: the refusal message can name what it saw.  The first four are vendor binary
#: formats; the remainder are other non-mzML MS formats.
_REFUSED_FORMATS: dict[str, str] = {
    ".raw": "Thermo Fisher raw",
    ".d": "Agilent / Bruker directory",
    ".lcd": "Shimadzu LabSolutions",
    ".wiff": "SCIEX",
    ".mzxml": "mzXML",
    ".mgf": "Mascot Generic Format",
    ".cdf": "ANDI/AIA netCDF",
}


#: Origin labels carried by every chromatogram channel.  A stored channel was
#: written by the acquisition system in an mzML chromatogramList; a
#: reconstructed channel was derived from spectra by a compatibility backend.
ORIGIN_STORED = "stored_by_acquisition_system"
ORIGIN_RECONSTRUCTED = "reconstructed_from_spectra"


class ChromatogramKind(Enum):
    """The chromatogram channel types this reader distinguishes."""

    TIC = "tic"
    XIC = "xic"
    BPC = "bpc"
    ION_CURRENT = "ion_current"
    SIM = "sim"
    SRM = "srm"
    PRECURSOR_ION_CURRENT = "precursor_ion_current"
    ELECTROMAGNETIC_RADIATION = "electromagnetic_radiation"
    ABSORPTION = "absorption"
    EMISSION = "emission"
    TEMPERATURE = "temperature"
    PRESSURE = "pressure"
    FLOW_RATE = "flow_rate"
    OTHER = "other"


#: Recognized PSI-MS chromatogram type terms.  Classification uses the
#: accession; the declared name is retained alongside it without validating it.
_CHROMATOGRAM_TYPES: dict[str, ChromatogramKind] = {
    _ACC_TIC: ChromatogramKind.TIC,
    _ACC_XIC: ChromatogramKind.XIC,
    _ACC_BPC: ChromatogramKind.BPC,
    _ACC_ION_CURRENT: ChromatogramKind.ION_CURRENT,
    _ACC_SIM: ChromatogramKind.SIM,
    _ACC_SRM: ChromatogramKind.SRM,
    _ACC_PRECURSOR_ION_CURRENT: ChromatogramKind.PRECURSOR_ION_CURRENT,
    _ACC_EMR: ChromatogramKind.ELECTROMAGNETIC_RADIATION,
    _ACC_ABSORPTION: ChromatogramKind.ABSORPTION,
    _ACC_EMISSION: ChromatogramKind.EMISSION,
    _ACC_TEMPERATURE: ChromatogramKind.TEMPERATURE,
    _ACC_PRESSURE: ChromatogramKind.PRESSURE,
    _ACC_FLOW_RATE: ChromatogramKind.FLOW_RATE,
}

#: CV parent relationships among the recognized kinds (child -> parent).  A
#: declared subtype and its declared parent describe one channel; sibling or
#: unrelated terms are conflicting and refused.
_CHROMATOGRAM_PARENT: dict[ChromatogramKind, ChromatogramKind] = {
    ChromatogramKind.TIC: ChromatogramKind.ION_CURRENT,
    ChromatogramKind.XIC: ChromatogramKind.ION_CURRENT,
    ChromatogramKind.BPC: ChromatogramKind.ION_CURRENT,
    ChromatogramKind.SIM: ChromatogramKind.ION_CURRENT,
    ChromatogramKind.SRM: ChromatogramKind.ION_CURRENT,
    ChromatogramKind.PRECURSOR_ION_CURRENT: ChromatogramKind.ION_CURRENT,
    ChromatogramKind.ABSORPTION: ChromatogramKind.ELECTROMAGNETIC_RADIATION,
    ChromatogramKind.EMISSION: ChromatogramKind.ELECTROMAGNETIC_RADIATION,
}


MEASUREMENT_ELIGIBLE = "eligible"
MEASUREMENT_NOT_APPLICABLE = "not-applicable"
MEASUREMENT_NOT_EVALUATED = "not-evaluated"
_MEASUREMENT_SCOPE = (
    "generic chromatographic signal descriptors only; not detector linearity, "
    "quantitative response, unit validity, blank validity, peak identity, "
    "void time or method suitability"
)
_CHROMATOGRAPHIC_DETECTOR_KINDS = frozenset(
    {
        ChromatogramKind.TIC,
        ChromatogramKind.XIC,
        ChromatogramKind.BPC,
        ChromatogramKind.ION_CURRENT,
        ChromatogramKind.SIM,
        ChromatogramKind.SRM,
        ChromatogramKind.PRECURSOR_ION_CURRENT,
        ChromatogramKind.ELECTROMAGNETIC_RADIATION,
        ChromatogramKind.ABSORPTION,
        ChromatogramKind.EMISSION,
    }
)
_ANCILLARY_KINDS = frozenset(
    {
        ChromatogramKind.TEMPERATURE,
        ChromatogramKind.PRESSURE,
        ChromatogramKind.FLOW_RATE,
    }
)


@dataclass(frozen=True, slots=True)
class ChromatogramTypeTerm:
    """One recognized chromatogram type CV term as declared in the source XML."""

    accession: str
    name: str | None
    cv_ref: str | None = None


@dataclass(frozen=True, slots=True)
class MeasurementEligibility:
    """Whether generic chromatographic peak measurements may be requested.

    ``eligible`` applies only to recognized chromatographic detector response
    channels.  It does not assert that the signal is linear, quantitative, in a
    valid unit, or suitable for a laboratory method; those remain caller
    evidence and ``not-evaluated`` for applicability.

    ``not-applicable`` applies to recognized ancillary system traces (for
    example temperature, pressure or flow rate), which are ingested and
    summarised but are not chromatographic detector peaks.  ``not-evaluated``
    applies to unlisted or missing type terms whose semantics are unknown.
    """

    status: str
    reason: str | None

    @property
    def eligible(self) -> bool:
        """True only when generic chromatographic peak measurements apply."""
        return self.status == MEASUREMENT_ELIGIBLE

    @property
    def scope(self) -> str:
        """The limited meaning of an eligible status."""
        return _MEASUREMENT_SCOPE

    def as_dict(self) -> dict[str, str | None]:
        """Serialisable form used in channel metadata and provenance."""
        return {
            "status": self.status,
            "reason": self.reason,
            "scope": self.scope,
        }


def chromatogram_measurement_eligibility(
    kind: ChromatogramKind,
) -> MeasurementEligibility:
    """Return the peak-measurement eligibility for a channel kind.

    Fail-closed: only the explicitly listed chromatographic detector kinds are
    eligible; ancillary system traces are not applicable and any other or
    unclassified kind is not evaluated.
    """
    if kind in _CHROMATOGRAPHIC_DETECTOR_KINDS:
        return MeasurementEligibility(MEASUREMENT_ELIGIBLE, None)
    if kind in _ANCILLARY_KINDS:
        return MeasurementEligibility(
            MEASUREMENT_NOT_APPLICABLE,
            f"kind {kind.value!r} is a recognized ancillary system trace, not a "
            "chromatographic detector response; peak integration and suitability "
            "calculations are not applicable.",
        )
    return MeasurementEligibility(
        MEASUREMENT_NOT_EVALUATED,
        "no recognized PSI-MS chromatogram type term is declared; applicability "
        "of chromatographic peak integration and suitability calculations is "
        "not-evaluated.",
    )


@dataclass(frozen=True, slots=True, eq=False)
class Chromatogram:
    """A single chromatogram channel read from an mzML file.

    Immutable, and the ``time`` / ``intensity`` buffers are read-only, so a
    parsed chromatogram can be handed to several consumers without any of them
    being able to alter what the others see.

    ``time`` is normalized to minutes. ``source_time`` retains the decoded
    source values, and multiplication by ``time_conversion_factor`` produces
    ``time``. Source unit fields preserve the XML metadata without changing it.
    Intensity is unchanged and its unit is opaque source metadata, or unknown;
    this object makes no claim that a supplied intensity unit is correct.
    All arrays are the same length and index-aligned.
    """

    id: str
    kind: ChromatogramKind
    time: NDArray[np.float64]
    intensity: NDArray[np.float64]
    source_time: NDArray[np.float64]
    source_time_unit_accession: str
    source_time_unit_name: str | None
    source_time_unit_cv_ref: str | None
    time_conversion_factor: float
    intensity_unit_accession: str | None
    intensity_unit_name: str | None
    intensity_unit_cv_ref: str | None
    target_mz: float | None = None
    #: ``stored_by_acquisition_system`` or ``reconstructed_from_spectra``.
    origin: str = ORIGIN_STORED
    #: Actual reader/extraction backend identity and installed version.
    backend: str = "chromamcp.io.mzml"
    backend_version: str = __version__
    #: Parameters of spectrum-derived extraction, or ``None`` for stored data.
    extraction_parameters: dict[str, object] | None = None
    #: Recognized chromatogram type terms declared in the source XML, in order.
    chromatogram_type_terms: tuple[ChromatogramTypeTerm, ...] = ()

    @property
    def intensity_unit(self) -> str:
        """Source unit label, then accession, or unknown; no unit is inferred."""
        return self.intensity_unit_name or self.intensity_unit_accession or "unknown"

    @property
    def n_points(self) -> int:
        """Number of (time, intensity) points in the chromatogram."""
        return int(self.time.size)

    @property
    def measurement_eligibility(self) -> MeasurementEligibility:
        """Whether generic chromatographic peak measurements apply to this kind."""
        return chromatogram_measurement_eligibility(self.kind)


# ---------------------------------------------------------------------------
# Public reader API
# ---------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class SourceSnapshot:
    """The identity of the bytes a read actually consumed.

    ``sha256`` is computed over the buffer that was parsed, and ``n_bytes`` is
    that buffer's length, so neither can describe a different version of the
    file than the one the chromatograms came from.
    """

    path: str
    sha256: str
    n_bytes: int


def reader_scope() -> dict[str, object]:
    """Describe the recognized chromatogram subset and content it omits."""
    return {
        "recognized": [
            "mzML run chromatogramList chromatogram entries",
            "direct inline PSI-MS chromatogram type terms (TIC, XIC, BPC, SIM, SRM, "
            "ion current, precursor ion current, absorption, emission, "
            "electromagnetic radiation, temperature, pressure, flow rate) and "
            "selected ion m/z",
            "time and intensity arrays using 32-bit or 64-bit floats, uncompressed or zlib",
            "explicit second or minute time units, normalized to minutes",
            "measurement eligibility: detector channels eligible; ancillary "
            "temperature/pressure/flow-rate traces not-applicable; unlisted "
            "type terms not-evaluated",
        ],
        "omissions": [
            "spectrumList and spectra",
            "indexedmzML wrapper and index",
            "referenceableParamGroupRef terms",
            "MS-Numpress arrays",
            "detector, wavelength, polarity, isolation, and transition semantics",
            "full mzML schema and controlled-vocabulary checks",
        ],
    }


def read_source_bytes(path: str | Path) -> tuple[SourceSnapshot, bytes]:
    """Read *path* once, returning its identity and the bytes that were read.

    The hash is taken over the buffer in memory, never re-read from the path, so
    a file replaced between opening and hashing cannot produce a hash for bytes
    that were never parsed.  A change **during** the read is detected by
    comparing ``fstat`` on the open handle before and after, and refused.
    """
    resolved = _resolve_readable(path)
    try:
        with resolved.open("rb") as handle:
            before = fstat(handle.fileno())
            data = handle.read()
            after = fstat(handle.fileno())
    except OSError as exc:
        raise InaccessiblePathError(f"Could not read '{resolved}': {exc}") from exc

    identity_before = (before.st_size, before.st_mtime_ns, before.st_ino)
    identity_after = (after.st_size, after.st_mtime_ns, after.st_ino)
    if identity_before != identity_after or len(data) != after.st_size:
        raise SourceChangedError(
            f"'{resolved}' changed while it was being read, so the bytes parsed "
            f"are not the bytes its identity describes. No result is issued for "
            f"a moving input; re-run the request once the file is stable."
        )

    return (
        SourceSnapshot(
            path=str(resolved),
            sha256=hashlib.sha256(data).hexdigest(),
            n_bytes=len(data),
        ),
        data,
    )


def read_chromatograms_with_source(
    path: str | Path,
) -> tuple[SourceSnapshot, tuple[Chromatogram, ...]]:
    """Read the file once and return its identity **and** its channels.

    This is the entry point for anything that records evidence: the snapshot and
    the chromatograms come from one buffer, so a stored hash always identifies
    the file the numbers were measured from.
    """
    snapshot, data = read_source_bytes(path)
    gzipped = snapshot.path.lower().endswith(".gz")
    return snapshot, _parse_chromatograms(data, label=snapshot.path, gzipped=gzipped)


def read_chromatograms(path: str | Path) -> tuple[Chromatogram, ...]:
    """Read every chromatogram channel in the mzML file at *path*.

    Returns them in file order.  A valid mzML file with no ``<chromatogramList>``
    yields an empty tuple; a file whose root element is not ``mzML``, or whose
    chromatograms are incomplete, raises
    :class:`~chromamcp.errors.MalformedFileError`.
    """
    _snapshot, chromatograms = read_chromatograms_with_source(path)
    return chromatograms


def _parse_chromatograms(
    data: bytes, *, label: str, gzipped: bool
) -> tuple[Chromatogram, ...]:
    """Parse the chromatogram channels out of an already-read buffer."""
    root = _parse_root_bytes(data, label=label, gzipped=gzipped)
    run = _child(root, "run")
    if run is None:
        raise MalformedFileError(f"'{label}' has no <run> element; not valid mzML.")
    chromatogram_list = _child(run, "chromatogramList")
    if chromatogram_list is None:
        return ()
    chromatograms = _iter_children(chromatogram_list, "chromatogram")
    _check_declared_count(chromatogram_list, "chromatogramList", len(chromatograms))
    return tuple(_parse_chromatogram(chromatogram) for chromatogram in chromatograms)


def read_tic(path: str | Path) -> Chromatogram:
    """Return the single TIC channel (``MS:1000235``) in the file at *path*.

    Raises :class:`~chromamcp.errors.ChannelResolutionError` if the file has no
    TIC, or more than one — the reader never picks one of several silently.
    """
    tics = [c for c in read_chromatograms(path) if c.kind is ChromatogramKind.TIC]
    if not tics:
        raise ChannelResolutionError(
            f"'{path}' has no TIC channel (MS:1000235). "
            f"Call read_chromatograms() to list the channels present."
        )
    if len(tics) > 1:
        raise ChannelResolutionError(
            f"'{path}' has {len(tics)} TIC channels; the channel is ambiguous."
        )
    return tics[0]


def read_xic(path: str | Path, *, chromatogram_id: str | None = None) -> Chromatogram:
    """Return an XIC channel (``MS:1000627``) from the file at *path*.

    If *chromatogram_id* is given, the unique XIC with that id is returned;
    otherwise the file must contain exactly one XIC.  Raises
    :class:`~chromamcp.errors.ChannelResolutionError` when the channel cannot be
    resolved unambiguously, including when a requested id is duplicated.
    """
    xics = [c for c in read_chromatograms(path) if c.kind is ChromatogramKind.XIC]
    if chromatogram_id is not None:
        matches = [c for c in xics if c.id == chromatogram_id]
        if not matches:
            raise ChannelResolutionError(
                f"No XIC channel with id '{chromatogram_id}' in '{path}'."
            )
        if len(matches) > 1:
            raise ChannelResolutionError(
                f"'{path}' has {len(matches)} XIC channels with id "
                f"'{chromatogram_id}'; the channel is ambiguous."
            )
        return matches[0]
    if not xics:
        raise ChannelResolutionError(
            f"'{path}' has no XIC channel (MS:1000627). "
            f"Call read_chromatograms() to list the channels present."
        )
    if len(xics) > 1:
        raise ChannelResolutionError(
            f"'{path}' has {len(xics)} XIC channels; pass chromatogram_id to "
            f"select one."
        )
    return xics[0]


# ---------------------------------------------------------------------------
# Path resolution and format refusal
# ---------------------------------------------------------------------------
def _resolve_readable(path: str | Path) -> Path:
    """Return *path* as an existing regular file, or refuse it explicitly.

    The format check runs first so that a vendor file — including a Bruker
    ``.d`` directory, which is not a regular file — gets the actionable
    conversion message rather than a generic "not a file" error.
    """
    resolved = Path(path)
    _check_supported_format(resolved)
    if not resolved.exists():
        raise InaccessiblePathError(f"No such file: '{resolved}'.")
    if not resolved.is_file():
        raise InaccessiblePathError(f"Not a regular file: '{resolved}'.")
    return resolved


def _check_supported_format(path: Path) -> None:
    name = path.name.lower()
    if name.endswith(".mzml") or name.endswith(".mzml.gz"):
        return

    suffix = path.suffix.lower()
    if suffix in _REFUSED_FORMATS:
        raise UnsupportedFormatError(
            f"{_REFUSED_FORMATS[suffix]} files ('{path.name}') cannot be read "
            f"directly. Convert to mzML first, e.g. with ProteoWizard MSConvert "
            f"(`msconvert {path.name} --mzML`), then point the reader at the "
            f".mzML file."
        )

    raise UnsupportedFormatError(
        f"Unrecognised extension '{suffix}'. This reader accepts only .mzML "
        f"(and gzipped .mzML.gz). Convert other formats to mzML with "
        f"ProteoWizard MSConvert."
    )


# ---------------------------------------------------------------------------
# XML helpers
# ---------------------------------------------------------------------------
def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _child(elem: ET.Element, name: str) -> ET.Element | None:
    for child in elem:
        if _local(child.tag) == name:
            return child
    return None


def _iter_children(elem: ET.Element, name: str) -> list[ET.Element]:
    return [child for child in elem if _local(child.tag) == name]


def _accessions(elem: ET.Element) -> set[str]:
    return {
        child.get("accession", "")
        for child in elem
        if _local(child.tag) == "cvParam" and child.get("accession")
    }


def _declared_array_length(elem: ET.Element, chromatogram_id: str) -> int | None:
    raw = elem.get("defaultArrayLength")
    if raw is None:
        return None
    lexical = raw.strip()
    if not lexical or re.fullmatch(r"[+-]?[0-9]+", lexical) is None:
        raise MalformedFileError(
            f"Chromatogram '{chromatogram_id}' defaultArrayLength must be a "
            f"non-negative integer; observed {raw!r}."
        )
    declared = int(lexical)
    if declared < 0:
        raise MalformedFileError(
            f"Chromatogram '{chromatogram_id}' defaultArrayLength must be a "
            f"non-negative integer; observed {raw!r}."
        )
    return declared


def _check_declared_count(elem: ET.Element, name: str, observed: int) -> None:
    raw = elem.get("count")
    lexical = raw.strip() if raw is not None else ""
    if not lexical or re.fullmatch(r"[+-]?[0-9]+", lexical) is None:
        raise MalformedFileError(
            f"<{name}> count must be a non-negative integer; observed {raw!r}."
        )
    declared = int(lexical)
    if declared < 0:
        raise MalformedFileError(
            f"<{name}> count must be a non-negative integer; observed {raw!r}."
        )
    if declared != observed:
        raise MalformedFileError(
            f"<{name}> count declares {declared} entries but contains {observed}."
        )


def _empty_array() -> NDArray[np.float64]:
    """A zero-length, read-only float64 array — a channel with no points."""
    array = np.empty(0, dtype=np.float64)
    array.setflags(write=False)
    return array


# ---------------------------------------------------------------------------
# Chromatogram parsing
# ---------------------------------------------------------------------------
def _declared_type_terms(elem: ET.Element) -> tuple[ChromatogramTypeTerm, ...]:
    """Collect recognized chromatogram type terms declared on the channel."""
    terms: list[ChromatogramTypeTerm] = []
    for child in elem:
        if _local(child.tag) != "cvParam":
            continue
        accession = child.get("accession")
        if accession is not None and accession in _CHROMATOGRAM_TYPES:
            terms.append(
                ChromatogramTypeTerm(
                    accession=accession,
                    name=child.get("name"),
                    cv_ref=child.get("cvRef"),
                )
            )
    return tuple(terms)


def _classify(
    terms: tuple[ChromatogramTypeTerm, ...], chromatogram_id: str
) -> ChromatogramKind:
    kinds = {_CHROMATOGRAM_TYPES[term.accession] for term in terms}
    if not kinds:
        return ChromatogramKind.OTHER
    most_specific = set(kinds)
    for kind in kinds:
        parent = _CHROMATOGRAM_PARENT.get(kind)
        while parent is not None:
            most_specific.discard(parent)
            parent = _CHROMATOGRAM_PARENT.get(parent)
    if len(most_specific) > 1:
        labels = ", ".join(
            f"{term.accession} ({_CHROMATOGRAM_TYPES[term.accession].value})"
            for term in terms
        )
        raise MalformedFileError(
            f"Chromatogram '{chromatogram_id}' has conflicting type terms: {labels}."
        )
    return next(iter(most_specific))


def _selected_ion_mz(elem: ET.Element, chromatogram_id: str) -> float | None:
    matches = [
        child
        for child in elem
        if _local(child.tag) == "cvParam"
        and child.get("accession") == _ACC_SELECTED_ION_MZ
    ]
    if not matches:
        return None
    if len(matches) > 1:
        raise MalformedFileError(
            f"Chromatogram '{chromatogram_id}' has more than one selected ion m/z "
            f"term; the target m/z is ambiguous and is not inferred."
        )
    raw = matches[0].get("value")
    if raw is None or not raw.strip():
        raise MalformedFileError(
            f"Chromatogram '{chromatogram_id}' has a selected ion m/z term without "
            f"a numeric value."
        )
    try:
        target_mz = float(raw)
    except ValueError as exc:
        raise MalformedFileError(
            f"Chromatogram '{chromatogram_id}' selected ion m/z value {raw!r} is "
            f"not numeric."
        ) from exc
    if not np.isfinite(target_mz):
        raise MalformedFileError(
            f"Chromatogram '{chromatogram_id}' selected ion m/z value {raw!r} is "
            f"not finite."
        )
    return target_mz


def _array_type(accessions: set[str]) -> str | None:
    kinds = [
        kind
        for accession, kind in (
            (_ACC_TIME_ARRAY, "time"),
            (_ACC_INTENSITY_ARRAY, "intensity"),
            (_ACC_MZ_ARRAY, "mz"),
        )
        if accession in accessions
    ]
    if len(kinds) > 1:
        raise MalformedFileError(
            "A chromatogram <binaryDataArray> has conflicting array type terms."
        )
    return kinds[0] if kinds else None


def _axis_unit(
    elem: ET.Element, array_accession: str
) -> tuple[str | None, str | None, str | None]:
    """Retain the source unit fields on the named array CV term."""
    for child in elem:
        if _local(child.tag) == "cvParam" and child.get("accession") == array_accession:
            return (
                child.get("unitAccession"),
                child.get("unitName"),
                child.get("unitCvRef"),
            )
    return None, None, None


def _time_conversion_factor(accession: str | None) -> float:
    """Return the explicit source-to-minute factor; never infer a missing unit."""
    if accession == _ACC_UNIT_MINUTE:
        return 1.0
    if accession == _ACC_UNIT_SECOND:
        return 1.0 / 60.0
    raise UnsupportedFormatError(
        f"Chromatogram time array unit {accession!r} is missing or unsupported. "
        f"Supply an explicit second ('{_ACC_UNIT_SECOND}') or minute "
        f"('{_ACC_UNIT_MINUTE}') unitAccession; no time unit is inferred."
    )


def _decode_binary_data_array(
    elem: ET.Element,
) -> tuple[str | None, NDArray[np.float64]]:
    """Decode one ``<binaryDataArray>`` to an ordered float64 array.

    Returns ``(array_type, values)`` where *array_type* is ``"time"``,
    ``"intensity"``, ``"mz"`` or ``None``.  Refuses MS-Numpress, unmet precision
    rather than guessing (see the module docstring). Unit handling occurs in
    the chromatogram parser, retaining the original values before conversion.
    """
    accessions = _accessions(elem)
    if accessions & _NUMPRESS:
        raise UnsupportedFormatError(
            "This chromatogram uses MS-Numpress compression, which this reader "
            "does not decode. Re-export the file without Numpress (the MSConvert "
            "default) and retry."
        )
    array_type = _array_type(accessions)
    if _ACC_64BIT_FLOAT in accessions and _ACC_32BIT_FLOAT in accessions:
        raise MalformedFileError(
            "A chromatogram <binaryDataArray> states both 32-bit and 64-bit "
            "precision; the element size is ambiguous and is not guessed."
        )
    if _ACC_ZLIB in accessions and _ACC_NO_COMPRESSION in accessions:
        raise MalformedFileError(
            "A chromatogram <binaryDataArray> states both zlib compression and "
            "no compression; the payload encoding is ambiguous and is not guessed."
        )
    if _ACC_64BIT_FLOAT in accessions:
        itemsize = 8
    elif _ACC_32BIT_FLOAT in accessions:
        itemsize = 4
    else:
        raise MalformedFileError(
            "A chromatogram <binaryDataArray> does not state its precision "
            "(MS:1000521 32-bit or MS:1000523 64-bit); the element size cannot "
            "be inferred, so the file is refused rather than guessed."
        )

    binary = _child(elem, "binary")
    raw_text = binary.text if binary is not None else None
    if raw_text is None or not raw_text.strip():
        return array_type, _empty_array()
    dtype = np.dtype(f"<f{itemsize}")

    clean = "".join(raw_text.split())
    try:
        raw = base64.b64decode(clean, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise MalformedFileError(
            "A chromatogram <binaryDataArray> payload is not valid base64."
        ) from exc

    if _ACC_ZLIB in accessions:
        try:
            raw = zlib.decompress(raw)
        except zlib.error as exc:
            raise MalformedFileError(
                "A chromatogram <binaryDataArray> payload failed zlib decompression."
            ) from exc

    if len(raw) % dtype.itemsize:
        raise MalformedFileError(
            "A chromatogram <binaryDataArray> payload length is not a multiple "
            "of its element size."
        )
    values = np.frombuffer(raw, dtype=dtype).astype(np.float64, copy=False)
    values.setflags(write=False)
    return array_type, values


def _parse_chromatogram(elem: ET.Element) -> Chromatogram:
    chromatogram_id = elem.get("id", "")
    declared = _declared_array_length(elem, chromatogram_id)

    if any(_local(child.tag) == "referenceableParamGroupRef" for child in elem.iter()):
        raise UnsupportedFormatError(
            f"Chromatogram '{chromatogram_id}' uses referenceableParamGroupRef, "
            "which this reader does not resolve. Re-export with the required "
            "parameters inline."
        )

    time: NDArray[np.float64] | None = None
    intensity: NDArray[np.float64] | None = None
    time_unit: tuple[str | None, str | None, str | None] = (None, None, None)
    intensity_unit: tuple[str | None, str | None, str | None] = (None, None, None)
    binary_data_array_list = _child(elem, "binaryDataArrayList")
    if binary_data_array_list is not None:
        arrays = _iter_children(binary_data_array_list, "binaryDataArray")
        _check_declared_count(
            binary_data_array_list, "binaryDataArrayList", len(arrays)
        )
        for binary_data_array in arrays:
            array_type, values = _decode_binary_data_array(binary_data_array)
            if array_type == "time":
                if time is not None:
                    raise MalformedFileError(
                        f"Chromatogram '{chromatogram_id}' has more than one time array."
                    )
                time = values
                time_unit = _axis_unit(binary_data_array, _ACC_TIME_ARRAY)
            elif array_type == "intensity":
                if intensity is not None:
                    raise MalformedFileError(
                        f"Chromatogram '{chromatogram_id}' has more than one intensity array."
                    )
                intensity = values
                intensity_unit = _axis_unit(binary_data_array, _ACC_INTENSITY_ARRAY)

    if time is None:
        raise MalformedFileError(
            f"Chromatogram '{chromatogram_id}' has no time array (MS:1000595)."
        )
    if intensity is None:
        raise MalformedFileError(
            f"Chromatogram '{chromatogram_id}' has no intensity array (MS:1000515)."
        )
    if time.size != intensity.size:
        raise MalformedFileError(
            f"Chromatogram '{chromatogram_id}' has {time.size} time points but "
            f"{intensity.size} intensities."
        )
    if declared is not None and declared != time.size:
        raise MalformedFileError(
            f"Chromatogram '{chromatogram_id}' declares defaultArrayLength="
            f"{declared} but carries {time.size} time points."
        )

    factor = _time_conversion_factor(time_unit[0])
    # The source array remains untouched; even the converted buffer is read-only.
    normalized_time = time if factor == 1.0 else time * factor
    normalized_time.setflags(write=False)
    assert time_unit[0] is not None  # required by the conversion lookup above
    type_terms = _declared_type_terms(elem)
    return Chromatogram(
        id=chromatogram_id,
        kind=_classify(type_terms, chromatogram_id),
        time=normalized_time,
        intensity=intensity,
        source_time=time,
        source_time_unit_accession=time_unit[0],
        source_time_unit_name=time_unit[1],
        source_time_unit_cv_ref=time_unit[2],
        time_conversion_factor=factor,
        intensity_unit_accession=intensity_unit[0],
        intensity_unit_name=intensity_unit[1],
        intensity_unit_cv_ref=intensity_unit[2],
        target_mz=_selected_ion_mz(elem, chromatogram_id),
        chromatogram_type_terms=type_terms,
    )


# ---------------------------------------------------------------------------
# Document parsing
# ---------------------------------------------------------------------------
def _parse_root_bytes(data: bytes, *, label: str, gzipped: bool) -> ET.Element:
    """Parse the document root from a buffer that has already been read.

    The parse is streaming, and each completed child of a ``spectrumList`` is
    removed and cleared immediately.  This reader never returns spectra, so a
    large spectrum list is consumed for well-formedness without being retained;
    chromatogram elements remain available to ``_parse_chromatograms``.
    """
    stream: io.BytesIO | gzip.GzipFile = (
        gzip.GzipFile(fileobj=io.BytesIO(data), mode="rb")
        if gzipped
        else io.BytesIO(data)
    )
    root: ET.Element | None = None
    stack: list[tuple[str, ET.Element]] = []
    try:
        with stream:
            for event, elem in ET.iterparse(stream, events=("start", "end")):
                if event == "start":
                    if root is None:
                        root = elem
                    stack.append((_local(elem.tag), elem))
                    continue
                stack.pop()
                if stack and stack[-1][0] == "spectrumList":
                    stack[-1][1].remove(elem)
                    elem.clear()
    except (gzip.BadGzipFile, EOFError, zlib.error) as exc:
        raise MalformedFileError(
            f"'{label}' is named .gz but is not a valid gzip stream."
        ) from exc
    except ET.ParseError as exc:
        raise MalformedFileError(
            f"'{label}' is not well-formed XML and cannot be read as mzML."
        ) from exc

    if root is None:
        raise MalformedFileError(
            f"'{label}' is not well-formed XML and cannot be read as mzML."
        )
    if _local(root.tag) == "indexedmzML":
        raise UnsupportedFormatError(
            f"'{label}' uses the indexedmzML wrapper and index, which this reader "
            "does not parse. Re-export as plain mzML and retry."
        )
    if _local(root.tag) != "mzML":
        raise MalformedFileError(
            f"'{label}' is not an mzML document (root element is "
            f"'{_local(root.tag)}', expected 'mzML')."
        )
    return root
