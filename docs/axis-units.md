# Axis units and the A3 repair

Primary format sources were read on 2026-10-26. These rules describe this
reader's supported subset; they do not assert that an entire source document
meets the mzML schema or controlled vocabulary rules.

- [HUPO-PSI mzML 1.1.0 schema, CVParamType](https://raw.githubusercontent.com/HUPO-PSI/mzML/33340a8cdb7ef441e290272d5895d17cc258c5e7/schema/schema_1.1/mzML1.1.0.xsd)
  declares `unitAccession`, `unitName`, and `unitCvRef` as optional attributes.
  They respectively identify a unit term, supply its name, and refer to its
  vocabulary in the file. The schema does not prescribe minutes when these
  attributes are absent. Consulted bytes: SHA-256
  `141877fd774653617ad1c067533bc74d51e63fb9f19f78558faff50a3e14a206`.
- [HUPO-PSI PSI-MS controlled vocabulary, version 4.2.12](https://raw.githubusercontent.com/HUPO-PSI/psi-ms-CV/1fa9ad2daa95f9c2ee3bc2c373435c30173d6df3/psi-ms.obo)
  associates `MS:1000595` (time array) with `UO:0000010` (second) and
  `UO:0000031` (minute). Its minute definition is: “A time unit which is equal
  to 60 seconds.” The same vocabulary associates `MS:1000515` (intensity
  array) with multiple units, including `UO:0000269` (absorbance unit),
  `MS:1000131` (number of detector counts), and `MS:1000814` (counts per second).
  It provides no basis for interpreting every intensity array as counts.
  Consulted bytes: SHA-256
  `b3edca8427e684766ace537ee51851fce51ae5993774b97615527271ada99486`.
  Vocabulary attribution: HUPO Proteomics Standards Initiative, CC BY 4.0;
  [licence](https://creativecommons.org/licenses/by/4.0/).

The reader requires an explicit supported time `unitAccession`. A unit name
alone is insufficient, including the name `minute`. No rule was found in these
sources that supports a default time unit when the accession is absent; that
case is refused. A second array is multiplied by `1/60`; a minute array uses
factor `1`. These are unit definitions, with no estimator tolerance added.
The resulting `time` array is in minutes. The original decoded `source_time`
array, the three source time-unit attributes, and `time_conversion_factor`
remain available for provenance. Both time arrays are read-only float64.

## Reader scope and structural counts

The reader handles inline PSI-MS chromatogram type terms and the time and
intensity arrays described above. It checks each `chromatogramList` and
`binaryDataArrayList` declared `count` against the number of corresponding
child elements. The pinned mzML 1.1.0 schema defines both attributes as required
non-negative integers. A missing, invalid, or mismatched count is refused.

## Chromatogram type terms

The reader classifies a channel from the explicit PSI-MS `chromatogram type`
(`MS:1000626`) terms on the `<chromatogram>` element. The definitions below are
transcribed from the PSI-MS controlled vocabulary version 4.2.12 identified
above (bytes SHA-256 `b3edca8427e684766ace537ee51851fce51ae5993774b97615527271ada99486`).

| Accession | CV term | CV definition | Reader `kind` | Peak-measurement eligibility |
|---|---|---|---|---|
| `MS:1000235` | total ion current chromatogram | Representation of the total ion current detected in each of a series of mass spectra versus time. | `tic` | `eligible` |
| `MS:1000627` | selected ion current chromatogram | Representation of an array of the measurements of a specific single ion current versus time. | `xic` | `eligible` |
| `MS:1000628` | basepeak chromatogram | Representation of an array of the most intense peaks versus time. | `bpc` | `eligible` |
| `MS:1000810` | ion current chromatogram | Representation of the current of ions versus time. | `ion_current` | `eligible` |
| `MS:1001472` | selected ion monitoring chromatogram | Representation of an array of the measurements of a selectively monitored ion versus time. | `sim` | `eligible` |
| `MS:1001473` | selected reaction monitoring chromatogram | Representation of an array of the measurements of a selectively monitored reaction versus time. | `srm` | `eligible` |
| `MS:4000025` | precursor ion current chromatogram | Representation of the ion current assigned to detected precursors in the series of all MS1 spectra versus time. | `precursor_ion_current` | `eligible` |
| `MS:1000811` | electromagnetic radiation chromatogram | Representation of electromagnetic properties versus time. | `electromagnetic_radiation` | `eligible` |
| `MS:1000812` | absorption chromatogram | Representation of light absorbed by the sample versus time. | `absorption` | `eligible` |
| `MS:1000813` | emission chromatogram | Representation of light emitted by the sample versus time. | `emission` | `eligible` |
| `MS:1002715` | temperature chromatogram | Representation of temperature versus time. | `temperature` | `not-applicable` |
| `MS:1003019` | pressure chromatogram | Representation of chromatographic pressure versus time. | `pressure` | `not-applicable` |
| `MS:1003020` | flow rate chromatogram | Representation of the chromatographic flow rate versus time. | `flow_rate` | `not-applicable` |

The vocabulary places `MS:1000235`, `MS:1000627`, `MS:1000628`, `MS:1001472`,
`MS:1001473` and `MS:4000025` under `MS:1000810`, and `MS:1000812` and
`MS:1000813` under `MS:1000811`; the remaining recognized terms are direct
`MS:1000626` children. `MS:4000104` (total ion currents) is a tabular
representation rather than a time-and-intensity chromatogram and is not
classified as one; `MS:1001474` (consecutive reaction monitoring chromatogram)
is obsolete and is not classified either.
A declared subtype therefore takes precedence over its declared parent, while
declared sibling or unrelated type terms are refused as conflicting rather
than resolved by preference. Classification uses the declared accession; the
declared `name` is retained verbatim without validating it. A channel with no
recognized type term is reported as `other` without name-based inference; an
unlisted type term is not retained because the reader does not ship the full CV
hierarchy. The recognized terms are preserved in order as
`chromatogram_type_terms` (accession, source name and source `cvRef`) on each
channel. Recognizing a type term does not infer detector, wavelength, polarity,
isolation or transition semantics, and does not convert or infer an intensity
unit.

### Measurement eligibility by channel kind

Recognizing a type term is not a claim that every chromatographic measurement
or suitability calculation is scientifically applicable to the channel. The
reader therefore attaches a separate `measurement_eligibility` status to every
channel:

- **`eligible`** (ion current and electromagnetic radiation kinds): generic
  peak geometry and the registered signal descriptors may be requested. This
  covers only the signal measurements themselves; it does not establish
  detector linearity, quantitative response, intensity-unit validity, blank or
  noise validity, peak identity, void time or laboratory method suitability.
- **`not-applicable`** (temperature, pressure and flow rate): recognized
  ancillary system traces are ingested and summarised, but are not
  chromatographic detector responses. `integrate_peaks` refuses them and
  sequence/trend workflows report their peak measurements as `not-evaluated`
  with the reason.
- **`not-evaluated`** (`other`, including missing or unlisted type terms):
  applicability cannot be established without a recognized chromatographic
  type term. The channel is ingested and summarised, but peak integration is
  refused and sequence/trend measurements are `not-evaluated`.

The limited eligibility scope string is published once per MCP
`load_chromatogram`, `summarise_chromatogram`, `integrate_peaks` and
`compute_suitability` response as top-level `measurement_scope`; per-channel
`measurement_eligibility` carries `status` and `reason`. Sequence and trend
evidence retain the same status, reason and scope object. Callers still supply
explicit peak windows, baselines, blank regions, void time, units and
laboratory criteria; eligibility does not invent any of them.

The reader does not resolve `referenceableParamGroupRef`; chromatogram content
using those references is refused with a request to re-export parameters inline.
An array that declares both 32-bit and 64-bit precision terms, or both zlib
compression and no-compression terms, is refused rather than choosing one;
missing precision is refused even when the payload is empty. Conflicting
recognized chromatogram-type terms, and a missing, non-numeric, non-finite or
duplicated selected ion m/z term, are refused rather than resolved to a
preferred value. Additional non-time/intensity binary arrays are decoded for
structural checks and are not exposed; their semantics are not interpreted.
The official [HUPO-PSI indexed mzML schema](https://github.com/HUPO-PSI/mzML/blob/master/schema/schema_1.1/mzML1.1.1_idx.xsd)
defines `indexedmzML` as a container for mzML plus index content. This reader
refuses that wrapper and asks for plain mzML. A `spectrumList`, when present, is
parsed incrementally for well-formedness and its completed spectrum children are
discarded rather than retained; spectra are not returned. MS-Numpress arrays,
detector, wavelength, polarity, isolation, and transition semantics are not
interpreted, and full schema or controlled-vocabulary checks are not applied.
The `reader_scope` field returned by `load_chromatogram` and
`summarise_chromatogram` repeats these main inclusions and omissions with each
response.

Intensity values are not converted. All three source intensity-unit attributes
are retained as opaque metadata, including unfamiliar accessions or names.
The display label uses the source name, otherwise the accession, otherwise
`unknown`. Retaining a label does not establish its dimensional correctness or
its membership in a vocabulary. No unit is inferred from chromatogram kind.
`peak_height` accepts an explicit `intensity_unit` label and otherwise reports
`unknown`. `peak_area` requires its time grid in minutes, and combines the same
label with `·min`; with no label it reports `unknown·min`. A caller supplying
seconds directly to that pure metric must convert its grid first.

Synthetic regression cases exercise no time unit, an unsupported time unit,
seconds, minutes, absorbance, arbitrary opaque intensity metadata, missing
intensity metadata, and height/area unit labels. The absence of units is not
replaced with a numerical zero or a detector convention.

## Spectrum-derived reconstructed channels

The optional bounded MSMCP adapter records normalized channel `time` in minutes
and retains the selected scans' explicit source values and time unit metadata
when the selected scans share one explicit `unitAccession` (`UO:0000010` second
or `UO:0000031` minute; legacy PSI-MS minute/second accessions are retained
verbatim). A name-only or missing unit accession, conflicting accession/name,
or mixed selected time units is refused; no unit is inferred. The reconstructed
channel's intensity unit is recorded as `unknown` because the upstream spectrum
reader does not retain an intensity-unit declaration; it is never inferred from
the chromatogram kind. The channel records `origin=reconstructed_from_spectra`,
the actual MSMCP backend version and the extraction parameters so a stored
channel and a reconstructed channel are never interchangeable without that
label. Reconstructed TIC/BPC/XIC channels have no source-declared
`chromatogram_type_terms` (the assignment comes from spectrum extraction, not
mzML XML) and are `eligible` for generic peak measurements under the same
limited scope as stored ion-current channels.
