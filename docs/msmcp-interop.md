# MSMCP spectrum-derived compatibility adapter

Scope decision recorded 2026-12-17: ChromaMCP may use released
`msmcp>=1.0.3,<2` through the optional `interop` extra. No unreleased upstream
branch is a dependency. A release probe used PyPI `msmcp==1.0.3`; the local
regression gate installs the released latest compatible package pinned by
`uv.lock` (`1.0.4` at the time of writing, whose runtime modules are unchanged
from 1.0.3). An isolated wheel check on 2026-12-27 resolved released
`msmcp==1.1.0` from the declared `>=1.0.3,<2` range and completed the adapter
workflow described below.

## Capability comparison

| Capability | ChromaMCP native reader | Released MSMCP 1.0.x | Released MassFlow v1.0.0 |
|---|---|---|---|
| Stored native `chromatogramList` channels | Yes (inline 32/64 float, zlib, explicit UO second/minute; recognized PSI-MS type terms including TIC/XIC/BPC and non-MS absorption/emission; ancillary temperature/pressure/flow-rate traces ingest/summarise only with `not-applicable` peak eligibility, unlisted types `not-evaluated`) | No (`iter_spectra` ignores chromatogramList) | No chromatogram extraction API |
| Indexed mzML | Refused | SpectrumList inside indexedmzML is parsed | Matchms/pyteomics path; not exposed as chromatogram channels |
| Referenceable parameter groups | Refused | Acquisition metadata groups only; core spectrum and binary CV terms ignore refs | Underlying pyteomics can resolve; MassFlow has no chromatogram API |
| Compression / float encodings | zlib only, explicit 32/64 precision | 32/64 float, bounded zlib, optional MS-Numpress linear/PIC/SLOF and zlib combinations with `pynumpress==0.1.5`; missing precision defaults to 64 (adapter refuses) | Backend-dependent; no applicable chromatogram path |
| Spectrum-derived TIC/BPC/XIC | No | Yes (`msmcp.chromatograms.extract_chromatograms`), bounded `max_spectra`, ppm/Da XIC tolerance, explicit missing observations | No; `load_spectra` calls matchms with default `ms_level=2`, excluding MS1 |

MassFlow v1.0.0 is a tagged repository release; the PyPI `massflow` project is a
different MSI imaging package. MassFlow is not a dependency because it does not
provide chromatogram extraction and its released mzML loader is an MS2
annotation path. The current unreleased MassFlow branch was not used.

## Smallest shared interface

`chromamcp.io.msmcp_adapter.read_spectrum_chromatograms` returns a
`SpectrumExtractionResult`:

- `source`: ChromaMCP `SourceSnapshot` with path, SHA-256 and byte count;
- `chromatograms`: normal ChromaMCP `Chromatogram` values with read-only arrays,
  `origin="reconstructed_from_spectra"`, backend name/version and extraction
  parameters; TIC, BPC and one XIC per requested target with `target_mz`;
- `backend`, `backend_version`, `extraction_parameters`, `acquisition`,
  `completeness`, `missing_observations`, `warnings` and `mzml_container`.

Stored channels from `chromamcp.io.mzml` carry
`origin="stored_by_acquisition_system"`, backend `chromamcp.io.mzml` and its
version. Both modes normalize time to minutes, retain explicit source time and
unit metadata, preserve intensity labels as opaque or `unknown`, and carry the
same source digest in the response provenance. Reconstructed intensity values
are recorded as `unknown` because MSMCP does not expose an intensity-unit term;
no counts or detector units are inferred. Reconstructed TIC/BPC/XIC channels
are `eligible` for generic peak measurements under the same limited scope as
stored ion-current channels; their `chromatogram_type_terms` stay empty because
the type assignment comes from spectra extraction rather than source XML.

## Adapter refusals and limits

- Referenceable parameter groups (`referenceableParamGroupRef`) are refused by
  the adapter because the released MSMCP core/binary parser does not resolve
  them; silently accepting them can yield null retention times or decode a
  compressed payload as uncompressed bytes.
- Missing or conflicting binary precision is refused rather than defaulted.
- Scan start times require an explicit supported `unitAccession`; name-only,
  missing, conflicting and mixed selected time units are refused. Selected
  scans without finite time are refused rather than filled with null/zero time.
- Malformed XML/zlib, unsupported vendor formats, missing `spectrumList`, files
  outside `CHROMAMCP_ALLOWED_ROOT`, symlink escapes, files over the configured
  size limit and `max_spectra` overflow are refused with typed ChromaMCP
  errors. MSMCP's optional Numpress decoder missing is an explicit
  `DependencyUnavailableError` with installation guidance.
- An installed `msmcp` version outside the released `>=1.0.3,<2` range is
  refused with `DependencyUnavailableError`. This includes pre-release,
  development and local versions such as `1.0.2rc1`, `1.0.3rc1`, `1.0.3.dev0`
  and `1.0.3+a1`, whose suffix digits must not be read as part of the release
  number. Post-releases such as `1.0.3.post1` are accepted as released
  versions.
- The adapter does not pass through native `chromatogramList`; stored channels
  continue through ChromaMCP's native reader.

`load_chromatogram` exposes the adapter through explicit
`reconstruct_from_spectra` parameters. Supplying reconstruction parameters
without that flag is refused. A source with both channels has equivalent stored
and reconstructed arrays under matched extraction parameters; the origin label
keeps them distinct. Provenance handles include the extraction arguments in the
top-level reconstruction block, the source limits in `completeness`, and the
backend name/version, so a reconstructed handle is reproducible for the same
input and parameters.

## Probe evidence (2026-12-17)

- Synthetic fixtures with direct expected arrays: plain spectra, 32-bit zlib,
  and indexedmzML spectra decoded to identical m/z/intensity arrays and
  spectrum-derived TIC/BPC/XIC values; stored native channels with the same
  values matched reconstructed channels exactly; seconds-to-minutes conversion
  retained the original source values and factor `1/60`.
- Referenceable parameter group probes: a scan-time group produced a null
  retention time in the released MSMCP spectrum field (while only its acquisition
  metadata resolved the group), and a zlib group failed with a malformed decode
  because the binary CV terms were ignored. The adapter refuses both explicitly.
- Missing precision was accepted by released MSMCP with a 64-bit default; the
  adapter refuses it. Name-only scan-time units were accepted by MSMCP; the
  adapter refuses them. Conflicting and missing units and malformed zlib/XML
  were refused.
- An approved experimental indexedmzML profile LC-MS acquisition (931 MS1
  scans, seconds time unit) reconstructed 931-point TIC/BPC/XIC traces; an
  independent pyteomics decode produced identical TIC/BPC/XIC arrays, while the
  adapter retained the explicit seconds-to-minutes conversion and source hash.
- Source digests matched independent SHA-256 calculations; MSMCP `max_spectra`
  overflow and file-size policy refusals mapped to ChromaMCP typed errors;
  symlink escape remained refused by ChromaMCP's root policy.

## Isolated wheel check (2026-12-27)

An isolated Python 3.13 environment installed the built `chromamcp==0.0.1`
wheel with released `msmcp==1.1.0`. Stored-mode reads kept
`origin="stored_by_acquisition_system"`; explicit reconstruction returned
TIC/BPC/XIC with backend `msmcp.mzml+msmcp.chromatograms` version `1.1.0` and
propagated source provenance. Synthetic spectrum heights and peak areas matched
direct expectations (TIC `120` height / `30` area, BPC `60` / `15`, XIC `80` /
`20`) and independent trapezoid-minus-baseline integrals. The adapter refused
reconstruction parameters without the explicit flag, `referenceableParamGroupRef`,
missing precision, and an `ms_level=2` request with no spectra; repeat runs
were deterministic and handle release lifecycle passed. This was an ad hoc
release check outside `make check`; the repository regression gate remains
pinned to `1.0.4` in `uv.lock`.
