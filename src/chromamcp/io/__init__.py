"""Ingestion: read chromatographic data into typed objects.

W1 covers **mzML chromatogram ingestion**, including TIC, XIC, BPC, SIM and SRM
ion-current channels and non-MS absorption, emission and ancillary PSI-MS
chromatogram types.  Chromatographic detector channels are eligible for generic
peak measurements; ancillary temperature, pressure and flow-rate traces are
ingested and summarised but not applicable to peak integration or suitability
calculations, and unlisted type terms remain not-evaluated for applicability.
The native chromatogramList reader is standard-library plus
``numpy``; every vendor binary format is refused with an explicit conversion
instruction rather than read approximately (``AGENTS.md`` §4).  An optional
bounded adapter to released MSMCP reconstructs TIC/BPC/XIC from spectra when
explicitly requested and marks those channels as reconstructed.
"""

from __future__ import annotations

from chromamcp.io.msmcp_adapter import (
    SpectrumExtractionResult,
    read_spectrum_chromatograms,
    reconstructed_reader_scope,
)
from chromamcp.io.mzml import (
    ORIGIN_RECONSTRUCTED,
    ORIGIN_STORED,
    Chromatogram,
    ChromatogramKind,
    ChromatogramTypeTerm,
    MeasurementEligibility,
    SourceSnapshot,
    chromatogram_measurement_eligibility,
    read_chromatograms,
    read_chromatograms_with_source,
    read_source_bytes,
    read_tic,
    read_xic,
)

__all__ = [
    "ORIGIN_RECONSTRUCTED",
    "ORIGIN_STORED",
    "Chromatogram",
    "ChromatogramKind",
    "ChromatogramTypeTerm",
    "MeasurementEligibility",
    "SourceSnapshot",
    "SpectrumExtractionResult",
    "chromatogram_measurement_eligibility",
    "read_chromatograms",
    "read_chromatograms_with_source",
    "read_source_bytes",
    "read_spectrum_chromatograms",
    "read_tic",
    "read_xic",
    "reconstructed_reader_scope",
]
