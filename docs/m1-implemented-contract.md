# M1 — the implemented contract

This is a map of what the M1 milestone implements, what it refuses, and what it does not yet
measure. It is deliberately short: the authoritative statements live in the registers below, and
nothing here restates them.

| Question | Authority |
|---|---|
| What the project must never claim, and the v0.1 scope table | [AGENTS.md](../AGENTS.md) §1–§3 |
| The equation behind each metric, and its source | [SOURCES.md](../SOURCES.md) |
| The measured basis for each fixture bound | [TOLERANCES.md](../TOLERANCES.md) |
| The mzML subset, and the unit rules | [Axis and unit contract](axis-units.md) |
| The criteria-file shape | [Criteria-file parse contract](criteria-contract.md) |
| Client configuration | [Client configurations](clients/) |

## What M1 is

A stdio MCP server that reads mzML chromatogram channels, measures peak geometry, and reports a
system-suitability panel in which every number carries the formula id it was computed from, the
source that formula was transcribed from, and the baseline it was measured against. The compute
path contains no LLM: `server/` is the only package that imports the MCP SDK.

## Scope

| In M1 | Not in M1 |
|---|---|
| mzML chromatogram ingestion (TIC, XIC, BPC, SIM, SRM and non-MS absorption/emission plus recognized ancillary PSI-MS types; ancillary traces ingest/summarise only, with separate peak-measurement eligibility) | Vendor raw formats — refused with a conversion instruction |
| Optional bounded adapter to released MSMCP for spectrum-derived TIC/BPC/XIC with explicit stored/reconstructed origin | Native chromatogramList in the adapter; referenceable parameter-group resolution; unreleased upstream branches |
| Pure metric functions with cited formula ids | Peak detection or integration as a feature |
| Synthetic fixtures with analytic ground truth | Sequence evaluation, drift and trend logic (M3) |
| Criteria-file parse and validate only | Criteria evaluation (M3) |
| One provenance record per result | Network transport, web UI, instrument control |

## Ingestion: supported, refused, never done

Supported: inline `binaryDataArray` content with recognized PSI-MS chromatogram type terms —
TIC (`MS:1000235`), XIC (`MS:1000627`), BPC (`MS:1000628`), SIM (`MS:1001472`), SRM
(`MS:1001473`), ion current (`MS:1000810`), precursor ion current (`MS:4000025`), absorption
(`MS:1000812`), emission (`MS:1000813`), electromagnetic radiation (`MS:1000811`), temperature
(`MS:1002715`), pressure (`MS:1003019`) and flow rate (`MS:1003020`) — with declared type terms
retained verbatim including source `cvRef` (accession, name and CV reference); 32- and 64-bit
precision; zlib compression; an explicit time `unitAccession` (second or minute); declared
`count` attributes checked against the child elements. A declared subtype takes precedence over
its declared CV parent in either declaration order; unrelated recognized type terms are refused
as conflicting and unlisted type terms are reported as `other` without guessing. Obsolete
(`MS:1001474`) and tabular (`MS:4000104`) vocabulary terms are not treated as recognized
time-and-intensity chromatogram types.

Refused, each with a reason: the `indexedmzML` wrapper; `referenceableParamGroupRef` terms;
MS-Numpress arrays; an array with no precision term; a time unit given by name without an
accession, or none at all; any vendor binary format; and peak integration on an ineligible
channel.

### Measurement eligibility

Recognizing a chromatogram type does not establish that every chromatographic measurement or
suitability calculation applies to that channel. Each channel carries an explicit
`measurement_eligibility` status:

| Channel kinds | Status | Behaviour |
|---|---|---|
| TIC, XIC, BPC, ion current, SIM, SRM, precursor ion current, electromagnetic radiation, absorption, emission | `eligible` | Generic peak geometry and registered signal descriptors may be requested; detector linearity, quantitative response, unit validity, blank/void-time validity, peak identity and method suitability remain caller evidence and `not-evaluated` applicability |
| Temperature, pressure, flow rate | `not-applicable` | Recognized ancillary system traces are ingested and summarised only; `integrate_peaks` refuses them and sequence/trend peak measurements are `not-evaluated` with the reason |
| `other` (missing or unlisted type term) | `not-evaluated` | Ingested and summarised, but chromatographic applicability cannot be established; peak integration is refused and sequence/trend peak measurements are `not-evaluated` |

Eligibility is computed from the classified channel kind and is exposed additively in channel
metadata and downstream evidence. Each channel carries `measurement_eligibility` with `status` and
`reason`; the shared limited scope is published once per MCP response as top-level
`measurement_scope`. Pure metric functions remain channel-agnostic array/arithmetic
functions; the server and sequence layers enforce this eligibility gate before invoking them.

Never done by the native reader: intensity conversion, a unit inferred from the chromatogram kind,
full schema or controlled-vocabulary checking, or reading spectra. The optional bounded MSMCP
adapter reconstructs TIC/BPC/XIC from spectra only when explicitly requested; it refuses referenceable
parameter groups, missing precision, missing or name-only units and mixed units. `load_chromatogram`
and `summarise_chromatogram` repeat the relevant backend reader scope; tools operating on a stored
handle retain that scope in the handle's provenance and axis metadata.

## Geometry

An apex is the three-point parabolic interpolation of the baseline-subtracted trace when the
maximum is an interior sample, the triple is concave, and the fitted vertex falls strictly between
its neighbours; otherwise the discrete sample maximum is reported with `interpolated=False`. A
discrete apex is never presented as an interpolated one.

A width at a fraction of height is the first crossing of that level, linearly interpolated between
the last point at or above the level and the next measured sample below it, walking outward from
the apex vertex (the interpolated apex when the apex is interpolated, otherwise the apex sample)
through every measured sample in time order, measured above an explicit baseline that is never
defaulted to zero. A
requested level above the discrete apex sample is refused rather than bracketed against a
neighbouring feature. A trace containing a non-finite sample is refused rather than measured around
the gap. `TANGENT_SKIM` is refused, not approximated.

## The panel

Ten metric ids, each with a formula id registered in `SOURCES.md`:

| Metric id | Unit |
|---|---|
| `plate_number`, `resolution`, `symmetry_factor`, `capacity_factor`, `selectivity`, `signal_to_noise`, `peak_to_valley` | dimensionless |
| `peak_height` | the caller's intensity label, else `unknown` |
| `peak_area` | the caller's intensity label plus `·min` |
| `rsd_replicates` | `%` |

`integrate_peaks` emits `peak_height` and `peak_area` for each measured window.
`compute_suitability` repeats every per-peak metric (including `peak_area`), adds per-pair metrics
when pairs are supplied, and lists metrics it could not compute under `not_evaluated`. An empty
peak table is reported explicitly with every per-peak metric marked not evaluated.

Time is minutes throughout. The reader retains the decoded source time, the three source unit
attributes and the conversion factor. Intensity labels are opaque strings: retaining one does not
establish that it is dimensionally correct. `peak_area` requires a minutes grid; that is a stated
precondition, not a value the function is able to check. Peak integration and suitability results
are available only for channels whose `measurement_eligibility.status` is `eligible`; ancillary
temperature, pressure and flow-rate traces and unknown `other` channels are not measured.

## What the tolerances mean

`TOLERANCES.md` records, per metric, the measured disagreement between this implementation and an
independent estimator route on the fixture domain `synthetic-w4-w12-v1`. Each production result
carries that record as `estimator_fixture_tolerance` with `applicability: not-evaluated` and
`applied_bound: null`: no trace is asserted to belong to the studied domain. These bounds are not
measurement uncertainty and not laboratory acceptance limits.

Every result also carries a provenance block. The block excluding the sibling `event` run-time
timestamp is deterministic: two runs over the same input produce byte-identical evidence; the full
response differs only in `event.timestamp_utc`.

## Optional MSMCP spectrum-derived adapter

The native stored-channel reader remains the default.  With the optional
`interop` extra (`msmcp>=1.0.3,<2`, released PyPI package), an explicit
`reconstruct_from_spectra` request delegates spectrum decoding to
`msmcp.mzml` and TIC/BPC/targeted XIC extraction to `msmcp.chromatograms`.
Every channel records its origin (`stored_by_acquisition_system` or
`reconstructed_from_spectra`); the response records the shared actual backend
name/version and, for reconstructed handles, the top-level reconstruction
block with its extraction parameters. Source SHA-256 and axis units ride in
provenance.  Indexed mzML spectra, explicit
second/minute `unitAccession` values, zlib arrays and 32/64-bit precision are
supported through that backend.  The adapter explicitly refuses
`referenceableParamGroupRef`, missing precision, missing/name-only/conflicting
time units, malformed inputs, unsupported formats and resource-limit
violations.  It does not read native chromatogram channels or infer missing
time/intensity units.  See `docs/msmcp-interop.md` for the capability matrix and
the smallest shared interface.

## MCP surface

Seven tools are implemented: `load_chromatogram`, `summarise_chromatogram`, `integrate_peaks`,
`compute_suitability`, `release_reference`, `assess_sequence` for the bounded M3
sequence evaluation documented in `docs/sequence-evaluation.md`, and `trend_qc` for the
bounded M3 longitudinal QC documented in `docs/longitudinal-qc.md`. Every tool response
publishes top-level `schema_version: "1.0"`.

Every tool response is one compact UTF-8 JSON text content block. The server returns a
`CallToolResult` directly, so the SDK does not pretty-print the payload into `content` or repeat
the same data in `structuredContent`. `load_chromatogram` and `summarise_chromatogram` share
repeated metadata across channels: `provenance.axes` holds `time` and `intensity` unit catalogs,
and each channel's `axes` carries catalog indices `time` and `intensity` plus that channel's own
source `range`. The response `backend`, top-level `reconstruction` (including extraction
parameters) and `measurement_scope` apply to every channel; each channel keeps its own `origin`.
The resolved source path is published once in `provenance.input_file.path`;
`provenance.operation` records the tool identity, while reconstruction parameters are published
once in the top-level `reconstruction` block (`extraction_parameters` and
`completeness.max_spectra`). Reconstructed responses publish source time-unit and intensity-unit
metadata once in `provenance.axes`, omit extraction fields already present there, in
`completeness` or at the top-level `backend`, and omit acquisition counters only when they equal
or are derivable from the remaining acquisition counts.

`load_chromatogram` accepts explicit optional reconstruction parameters
(`reconstruct_from_spectra`, `targets_mz`, `tolerance`, `tolerance_unit`,
`ms_level`, `retention_time_range_min`, `max_spectra`) and returns the same seven
tool surface; stored mode ignores no reconstruction parameters silently and
refuses them if the explicit flag is absent. Channel metadata additively includes
`chromatogram_type_terms` (with `cv_ref`) and `measurement_eligibility` status and reason;
`integrate_peaks` and `compute_suitability` preserve the channel kind, retained type terms and
eligibility in their responses and handle provenance within schema `1.0`.

`integrate_peaks` measures caller-supplied index windows through the geometry above. It detects no
peaks and chooses no windows; supplying the window is the caller's step. It refuses a channel whose
`measurement_eligibility` is not `eligible` with the recorded reason.

## Filesystem boundary

Every file-reading tool is confined to `CHROMAMCP_ALLOWED_ROOT`, defaulting to the working
directory. The path is symlink-resolved before the check, so a link that escapes is refused like a
literal outside path. A source is read once and its `fstat` identity compared before and after, so
the reported hash and the returned bytes describe the same input.

## Relationship to MSMCP

MSMCP's released mzML reader is a spectrum reader; ChromaMCP's native reader owns inline mzML
`chromatogramList` channels. MSMCP does not implement system-suitability equations, so there is
no scientific implementation to duplicate. ChromaMCP keeps its own standard-library plus `numpy`
stored-channel reader at runtime and uses released MSMCP only through the optional bounded
compatibility adapter for spectrum-derived TIC/BPC/XIC.  MassFlow's released v1.0.0 tag has no
chromatogram extraction and loads mzML spectra through matchms at MS level 2 by default, so it is
not a dependency here.

## Verification evidence

`make check` runs `ruff format --check`, `ruff check`, `mypy`, `basedpyright` and `pytest`; CI runs
the same commands from `uv.lock`. The fixture suite is synthetic and analytic: each peak has a
closed-form generating geometry, and each metric is compared against an independent estimator route
rather than against the generating parameter. `docs/independent-validation.md` records a separate
synthetic check suite with its own reference formulas, derived tolerances, refusal checks and
over-the-wire MCP checks; its applicability remains synthetic and `not-evaluated` for any caller
trace.

The post-merge PSI-MS chromatogram-type increment changes ingestion classification, adds fail-closed
peak-measurement eligibility/refusal and additive channel metadata/provenance; the metric equations
and geometry remain those qualified at `ad2191f`, so external experimental qualification was not
rerun for it and remains attributable to `ad2191f`. A targeted synthetic differential check against
`ad2191f` (whose `src` and `tests` trees are identical to merged `main` at `4205be8`) observed
identical pre-existing fields after removing additive metadata and run-time timestamps across
`load_chromatogram`, `summarise_chromatogram`, `integrate_peaks`, `compute_suitability`,
`assess_sequence`, `trend_qc` and `release_reference` for an eligible TIC workflow, and unchanged
measurement values for absorption after its classification changed from `other` to `absorption`.
Ancillary temperature/pressure/flow-rate and unlisted `other` channels remain ingestible and
summarisable, while peak integration is now refused with the recorded `not-applicable` or
`not-evaluated` reason. On 2026-12-28, the full gate on `feat/psi-ms-chromatogram-types` passed
`make check` with `446 passed in 23.35s` (Ruff format 82 files, Ruff check, mypy 58 source files and
basedpyright all passed), including direct reader checks for every recognized type,
subtype/parent handling, conflicting-type refusal, eligibility enforcement at server, sequence and
trend boundaries, and an independent over-the-wire absorption-chromatogram workflow using retained
type terms and explicit absorbance units. The same gate passed in a clean clone of
`c6c17b81a42380d989a05129fa103d1beff33d37` (`446 passed in 22.60s`).

## Packaging and isolated installation check

From a synced checkout, build the distribution and install the wheel into an
empty isolated environment:

```sh
uv build
tmp=$(mktemp -d)
uv venv "$tmp/venv" --python 3.13
uv pip install --python "$tmp/venv/bin/python" dist/chromamcp-0.0.1-py3-none-any.whl
"$tmp/venv/bin/python" -c "import chromamcp; print(chromamcp.__version__, chromamcp.__file__)"
```

The wheel carries the typed `chromamcp` package (`py.typed`), `LICENSE`, and only
the declared runtime dependency metadata; tests are not included in the wheel.
On 2026-12-27, a clean wheel from the candidate tree was installed into a fresh
Python 3.13.18 environment and imported as `0.0.1` from `site-packages`. Over
real stdio JSON-RPC, that installation completed `initialize` and `tools/list`
for all seven tools and exercised the representative `load_chromatogram` →
`integrate_peaks` → `compute_suitability` → `assess_sequence` → `trend_qc`
workflow on synthetic fixtures, including explicit refusals, handle release and
deterministic evidence; the documented client JSON blocks in all five client
docs were launched as configured with the installed interpreter. A separate
isolated environment with released `msmcp==1.1.0` exercised stored and
reconstructed channels and the adapter refusals. The ad hoc workflow scripts
are outside `make check`; no GUI client was exercised. Details are recorded in
`docs/independent-validation.md`. On 2026-12-28 the same isolated workflow was
repeated for the wheel built from clean clone `c6c17b8`: `initialize` and
`tools/list` exposed all seven tools; TIC load, summary, peak integration,
suitability, sequence assessment, trend QC and handle release succeeded;
refusals covered a released handle, a recognized pressure channel
(`not-applicable`), an unlisted type (`not-evaluated`), a vendor `.raw` input
(`MSConvert` guidance), a path outside `CHROMAMCP_ALLOWED_ROOT` and an
out-of-range channel; a separate isolated environment with released
`msmcp==1.1.0` reconstructed TIC/BPC/XIC channels over stdio with retained
origin, eligibility and `unknown` intensity unit.

## What is not established

- Numerical estimator behaviour is tested on synthetic fixtures. Experimental
  software-workflow qualification on external datasets is recorded separately in
  `notes/experimental-qualification.md` and
  `notes/experimental-longitudinal-qualification.md`; neither establishes
  analytical-method performance for a laboratory method or a caller's trace.
- The transcription in `SOURCES.md` was checked against two free documents. The USP text was read
  through a reader proxy because the publisher's site refuses non-browser clients, and the register
  says so. A person should check the transcribed rows against a directly obtained copy before any
  claim about method performance leaves this repository.
- Applicability of any recorded bound to an arbitrary trace is `not-evaluated`.
- Bounded sequence evaluation is implemented in `docs/sequence-evaluation.md`;
  bounded longitudinal QC is implemented in `docs/longitudinal-qc.md`.

## Unavailable decision context

`M1-BRIEF.md`, `M2-BRIEF.md` and `PLAN.md` are private milestone records, not
files distributed here. The links above and the source/test contracts below
describe the implementation; they do not reconstruct the missing records or
establish approval of an internal decision.

- **Scope discrepancy remains open:** [AGENTS.md §3](../AGENTS.md#3-scope-boundaries)
  assigns the MCP SDK/server to M2, while this map describes the implemented
  stdio surface under M1. The missing records cannot establish the decision
  needed to reconcile those statements. This documentation does not change the
  scope table or claim that the discrepancy has been resolved.
- **Criteria ambiguity:** the [criteria contract](criteria-contract.md#refusals-and-a2-decisions)
  records the reported private-example ambiguity and the implemented A2 rule.
- **Time-shift finding:** the [ground-truth tests](../tests/test_ground_truth.py)
  retain the report that a private brief listed plate number as shift-invariant.
  The [registered equation](../SOURCES.md#metric-register) depends on absolute
  retention time. The brief's exact requirement cannot be checked here; the
  finding remains open.

## Inspectable source and test contracts

| Contract | Distributed description and checks |
|---|---|
| Criteria YAML, parse only | [Shape, example and refusals](criteria-contract.md), [parser](../src/chromamcp/criteria/file.py), [tests](../tests/test_criteria.py) |
| Record fields, versions, verdict vocabulary and injected run timestamp | [Dataclasses and serializer](../src/chromamcp/provenance/record.py), [record tests](../tests/test_provenance.py), [field checks](../tests/test_hardening.py) |
| Estimator expectations and fixture properties | [Procedure and limitations](../TOLERANCES.md), [independent route](../tests/synthetic/measure.py), [property tests](../tests/test_ground_truth.py) |
| Stdio tools and domain-error translation | [Server](../src/chromamcp/server/server.py), [wire tests](../tests/test_server.py) |
| Handle prefix, content-derived keys, kind checks, capacity and release | [Reference store](../src/chromamcp/server/store.py), [wire tests](../tests/test_server.py) |

These are software contracts. The scientific-source and applicability limitations
in **What is not established** above remain in force.
