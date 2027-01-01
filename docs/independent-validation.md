# Independent synthetic checks of chromatographic calculations

This note records an independent check suite for the chromatographic geometry and
suitability panel implemented in ChromaMCP. It is a synthetic, implementation-level
check: it measures numerical agreement with independently derived reference
values and checks refusal and interface behaviour. It is not a laboratory
method evaluation, not a measurement-uncertainty statement, and not evidence of
fitness for any regulated use. Applicability of every fixture tolerance to a
caller's trace remains `not-evaluated`.

## Basis

| Item | Value |
|---|---|
| Baseline commit | `f5e0f5ecac1bab8cea1e6e772d28a364752dc779` (`origin/main`, short `f5e0f5e`) |
| Branch | `review/comprehensive-scientific-2026-12-24`, merged to `main` in PR #9 at `4205be873d49bd521765609c45b71db9e8cdf1d7`; the merged tree is byte-identical to reviewed head `167ce6ad38f637955bdddcf92f4a155c0826e51f` |
| Candidate commit | `git rev-parse HEAD` for the commit containing this note; measurement and geometry code was last changed at `ad2191fd2098e902abb0eaff2870a223ca55cab4` (`ad2191f`). Later commits reconciled the merged status, ignored local worktrees, extended mzML chromatogram-type classification to additional PSI-MS terms, retained source CV references, added fail-closed peak-measurement eligibility/refusal and downstream provenance, streamed `spectrumList` parsing, and trimmed duplicated eligibility metadata without changing the metric equations. External experimental qualification is recorded at `ad2191f` in `notes/experimental-qualification.md` and `notes/experimental-longitudinal-qualification.md`; it was not rerun for these increments. |
| Synthetic suite | `tests/independent/` — `reference.py`, `test_synthetic_reference.py`, `test_robustness.py`, `test_mcp_interface.py` |
| Baseline gate | Prior qualification history; baseline SHA `f5e0f5e` |
| Candidate gate | `make check` at `dda2f9a`: Ruff format 82 files already formatted; Ruff passed; mypy 58 source files passed; basedpyright 0 errors/warnings/notes; pytest `400 passed in 19.95s`; independent suite `58 passed in 3.49s` |
| Post-merge PSI-MS increment gate | `make check` on `feat/psi-ms-chromatogram-types` at the commit containing this note: Ruff format 82 files already formatted; Ruff passed; mypy 58 source files passed; basedpyright 0 errors/warnings/notes; pytest `446 passed in 23.35s` |
| Post-merge streaming and response-bound fix gate | `make check` at `36c8dd3` (rebased onto `main` at `14b49a8`): Ruff format 82 files already formatted; Ruff passed; mypy 58 source files passed; basedpyright 0 errors/warnings/notes; pytest `447 passed in 31.41s` |
| Package build/install | `uv build --out-dir ...` built sdist and wheel from `dda2f9a`; wheel installed in a fresh isolated Python 3.13.18 environment and imported as version `0.0.1` from `site-packages`; wheel carries `chromamcp` including `py.typed`, `LICENSE`, and no tests |
| Dependency audit | `uv audit`: no known vulnerabilities or adverse project statuses in 55 packages; GitHub Dependabot reports the merged `opentelemetry-api` medium alert as fixed |

Reproduce the independent suite alone:

```sh
uv run pytest tests/independent -q
```

Reproduce the whole repository gate:

```sh
make check
```

## Independent reference routes

`tests/independent/reference.py` builds expected values without calling production
geometry or panel functions:

- Gaussian samples, half-height and 5 % width offsets, and finite-window area come
  from the closed-form Gaussian expressions using `math.erf`.
- EMG samples and area come from the exponentially modified Gaussian density and
  its closed-form normal-CDF expression; peak location and maximum come from a
  golden-section search, and crossings from scalar bisection.
- Two-Gaussian sums use analytic derivative roots located by scalar bisection,
  then bisection for each percent-height crossing.
- Constant and sloping baselines use exact line integrals.
- Trapezoid area bounds use an explicit `math.fsum` reduction and the
  Euler–Maclaurin bound for a composite trapezoid, `span · h² / 12 · max|f''|`,
  where `h` is the maximum sampling interval.
- Traces are synthetic: isolated Gaussian, separated Gaussian pair, partially
  overlapping pair, tailing EMG, constant and sloping baselines, controlled
  seeded noise, irregular grids, low/high amplitude scaling, flat/empty traces,
  truncated flanks, and invalid time coordinates. The full trace and parameters
  are generated in-test; no data file is committed.

## Derived tolerances

Let `h` be the maximum sampling interval and `r = h / σ` (Gaussian `σ = 0.05 min`).
Sampling intervals are `0.002` and `0.001 min` regular, plus a deterministic
irregular grid with steps in `[0.75, 1.25] × 0.002 min`.

| Quantity | Derived tolerance used in the suite |
|---|---|
| Apex time (Gaussian) | `0.02 · h² / σ`; parabolic interpolation error is second order |
| Apex time (EMG) | `0.1 · h` |
| Height (Gaussian/EMG) | relative `0.05 · r²`; EMG `0.02 · r²` |
| Height with noise | `8 · σ_noise` on the selected apex sample |
| Half-height / 5 % width (Gaussian) | relative `0.25 · r²`; linear crossing error is second order |
| Width (EMG) | relative `max(0.01 · r, 0.05 · r²)`; the steep leading side is first order |
| Symmetry factor | twice the corresponding width relative tolerance |
| Peak area | absolute Euler–Maclaurin bound; with noise, relative `0.01` |
| Plate number | relative `2 · width_tol + time_tol / tR` |
| Resolution | relative `width_tol + 2 · time_tol / ΔtR` |
| Selectivity | relative `time_tol · (1/(tR2−t0) + 1/(tR1−t0))` |
| Peak-to-valley | relative `height_tol + 0.5 · r²` |
| S/N | scalar-range expression agreement `rel ≤ 1e-15`; measured apex height adds the height tolerance |
| Pure arithmetic metrics | `rel ≤ 1e-15` (`%RSD` ≤ `1e-12` against exact rational/60-digit decimal arithmetic) |

These are synthetic qualification bounds for the named grids and models. They
are not the historical `TOLERANCES.md` fixture domain bounds and are not applied
to production results.

## Validation matrix

Observed maxima below are from the candidate tree over the three grid/rate cases
unless a row names one case. Status `PASS` means the independent test assertion
passed on the candidate tree; it does not mean the metric is suitable for a
particular laboratory method.

| Capability | Reference method | Expected result | Observed result | Tolerance | Status |
|---|---|---|---|---|---|
| Retention time / apex | Gaussian centre and EMG golden-section maximum | Apex matches the continuous location | Gaussian max abs `1.09e-7 min`; EMG max abs `7.06e-6 min` | `0.02 h²/σ`; EMG `0.1 h` | PASS |
| Peak height | Closed-form Gaussian height, EMG maximum, exact line baseline | Height above baseline matches | Gaussian rel `2.11e-8`; EMG rel `8.86e-7`; sloping baseline rel `2.11e-8`; noisy abs `2.75e-3` | `0.05 r²`; noise `8 σ_noise = 1.92e-2` | PASS |
| Peak area (full and caller windows) | Closed-form Gaussian/EMG integrals and line integral | Area matches analytical finite-window integral | Full Gaussian abs `2.78e-17`; partial window abs `1.01e-5`; EMG abs `9.13e-9`; sloping abs `2.78e-16`; noisy rel `1.28e-3` | Euler–Maclaurin bound; noisy `1e-2` relative | PASS |
| Widths at half height and 5 % | Closed-form Gaussian offsets and EMG bisection crossings | Widths match continuous crossings | Half max rel `5.02e-5`; 5 % max rel `1.52e-4` Gaussian; EMG half rel `3.61e-5`, 5 % rel `6.27e-5` | `0.25 r²`; EMG `max(0.01r, 0.05r²)` | PASS |
| Symmetry / tailing factor | Continuous 5 % widths and front distance | Gaussian `A = 1`; EMG matches its continuous asymmetry | Gaussian max abs `6.23e-5`; EMG max rel `1.37e-4` | Twice width tolerance | PASS |
| Column efficiency `N` | Continuous width in `5.54 (tR/w½)²` | Matches definition from independent widths | max rel `1.00e-4` | `2 width_tol + time_tol/tR` | PASS |
| Resolution `Rs` | Independent two-Gaussian derivative roots and width bisection | Matches `1.18 ΔtR/(w½1+w½2)` | max rel `5.71e-5` | `width_tol + 2 time_tol/ΔtR` | PASS |
| Selectivity `α` | Continuous two-Gaussian apexes, explicit void time | Matches adjusted retention-time ratio | max rel `4.46e-8` | Time-tolerance propagation | PASS |
| Peak-to-valley `p/v` | Continuous two-Gaussian maxima and valley | Matches smaller height over valley height | max rel `1.31e-4` | `height_tol + 0.5 r²` | PASS |
| Capacity factor `k′` | Exact arithmetic on supplied times | `(tR−t0)/t0` | `rel ≤ 1e-15` | `1e-15` | PASS |
| Signal-to-noise `S/N` | Independent scalar max-minus-min on blank and explicit signal height | `2H/ptp`; doubling blank amplitude halves S/N | Matches scalar expression at `rel ≤ 1e-15`; halving exact at `rel ≤ 1e-15`; measured-height bound passed | `1e-15`; height tolerance on measured height | PASS |
| Replicate `%RSD` | Exact rational variance and 60-digit decimal square root | Sample standard deviation, `n−1`, percent of mean | Matches at `rel ≤ 1e-12` | `1e-12` historical floor | PASS |
| Baseline correction | Constant and sloping exact lines; trace anchors | Baseline removed from height, widths, area; anchors recovered | Anchor coefficients within `1e-12`; height/width/area variations within their bounds | Same metric tolerances plus `1e-12` anchor check | PASS |
| Controlled noise and amplitude scaling | Seeded Gaussian noise (`σ_noise = 0.2 %` of height) and `1e-9`/`1e6` scaling | Bounded perturbation; proportional scaling at fixed grid | Noise width rel `2.96e-3`, area rel `1.28e-3`; scaled traces agree to `1e-12` for time/width and within height/area bounds | Noise `0.02 + width_tol` width, `0.01` area; scaling bounds | PASS |
| Robustness / refusals | Synthetic invalid and degenerate inputs at geometry, metrics and MCP layers | Undefined cases fail explicitly with domain error text | Empty/flat trace, plateau ≥ 3, separated maxima, non-finite baseline/intensity, non-increasing/duplicate/non-finite time, bad indices/shapes, truncated flanks, invalid fraction, non-vector blank, missing unit, missing file and released handle all returned explicit refusals | Explicit `PeakGeometryError` / `MetricInputError` / MCP `isError` | PASS |
| MCP stdio interface | Real subprocess JSON-RPC against temporary mzML traces | Seven tools and input schemas; handles; units; formula/tolerance metadata; deterministic evidence | All seven tools and required properties listed; single-Gaussian and two-peak workflows matched independent values; units propagated; `provenance` byte-identical across two server processes after removing `event` | Same derived metric tolerances; exact JSON equality of evidence | PASS |
| Bounded sequence and longitudinal trend tools | Tool-registration and schema check in this suite; a separate ad hoc clean-install stdio workflow compared selected outputs with independently evaluated expressions (S/N, capacity factor, replicate `%RSD`; I/MR baseline/limits; 8-point run rule; retrospective OLS slope/acceptance) on synthetic fixtures | Tools exist with expected required inputs; selected sequence/trend outputs match independent expressions | Listed with schemas; selected values matched at relative `≤ 1e-12` (drift slopes `≤ 1e-10`) on the checked synthetic cases | n/a for schema; scalar-expression agreement for ad hoc values | PASS (interface and ad hoc checks) |
| `assess_sequence` / `trend_qc` full reference suite | Not implemented in `tests/independent/` | — | Only selected ad hoc clean-install checks are recorded above; pre-existing M2/M3 module tests remain separate | — | NOT-EVALUATED (this suite) |

## Clean-install release workflow checks (2026-12-27)

These checks ran outside the repository gate against the wheel built from
`dda2f9a` and installed in fresh isolated environments; the check scripts are
ad hoc release tooling and are not committed.

- Real stdio JSON-RPC exposed all seven tools with descriptions, input schemas
  and `initialize`/`tools/list` responses. `load_chromatogram` returned the
  expected SHA-256, byte count, axes, units and stored origin;
  `summarise_chromatogram` and seconds-to-minutes conversion preserved the
  stated conventions. `integrate_peaks` matched a synthetic Gaussian analytic
  area to absolute error `0.00e+00` and height to `1.42e-14`, with expected
  units, formula ids and window metadata. `compute_suitability` matched
  independently computed `plate_number`, `symmetry_factor`, `capacity_factor`,
  `resolution`, `selectivity` and `rsd_replicates` at relative `≤ 1e-12`, and
  reported unavailable metrics and an empty panel as explicit
  `not-evaluated`. `assess_sequence` preserved exact sequence/criteria SHA
  provenance, matched independent S/N, capacity factor and replicate `%RSD`
  values, and returned 16 criteria evaluations (`9` pass, `4` flag,
  `3` not-evaluated), including a not-evaluated `n=3` RSD criterion with only
  two replicates. `trend_qc` matched independently computed baseline mean,
  moving ranges, sigma, upper/lower control limits and I/MR statuses at
  relative `≤ 1e-12`, the 8-point run rule at observation 13, retrospective
  OLS slopes at relative `≤ 1e-10` and acceptance outcomes.
- Refusals returned explicit errors for root escape, a vendor `.raw` input
  with msconvert guidance, malformed mzML, invalid windows/channel, wrong-kind
  handle, unknown reference and missing optional MSMCP installation guidance.
  Handle release lifecycle passed; two separate server processes returned
  byte-identical evidence after removing the sibling `event` field.
- Protocol spot checks observed that an unknown RPC method returns JSON-RPC
  `-32601`, an unknown tool, missing required argument and malformed JSON do
  not terminate the server, a symlink escape names `CHROMAMCP_ALLOWED_ROOT`,
  an unset variable defaults the allowed root to the server working directory,
  and the process exits without traceback.
- The documented client JSON blocks (six fenced blocks across the five client
  docs, including the VS Code portable form) were parsed, launched with their documented
  `command`/`args`/`env` using the installed interpreter, and completed
  `initialize`, `tools/list` and a synthetic `load_chromatogram`. No GUI client
  and no `claude mcp add` CLI command was run, and Cursor's wrapper schema
  remains unchecked against Cursor's documentation.
- `examples/consume_trend_qc.py` consumed the synthetic trend result and
  produced 26 findings (`2 × 13` observations) with `schema_version: "1.0"`.
- In a separate isolated environment with the wheel and released
  `msmcp==1.1.0`, stored-mode reads kept `stored_by_acquisition_system` and
  explicit reconstruction labeled TIC/BPC/XIC as `reconstructed_from_spectra`
  with backend `msmcp.mzml+msmcp.chromatograms` `1.1.0` and propagated source
  provenance. Synthetic heights (`120/60/80`) and areas (`30/15/20`) for
  TIC/BPC/XIC matched direct expectations and independent
  trapezoid-minus-baseline integrals. Refusals, deterministic repeat and handle
  release lifecycle passed.

## Post-merge PSI-MS increment checks (2026-12-28)

These checks ran against candidate commit
`c6c17b81a42380d989a05129fa103d1beff33d37` on `feat/psi-ms-chromatogram-types`;
scripts were ad hoc release tooling and are not committed.

- **Targeted differential against `ad2191f`** (whose `src` and `tests` trees are
  identical to merged `main` at `4205be8`): separate stdio servers ran the same
  synthetic eligible-TIC workflow (`load_chromatogram`,
  `summarise_chromatogram`, `integrate_peaks`, `compute_suitability`,
  `assess_sequence`, `trend_qc`, `release_reference`). After removing additive
  metadata keys (`reader_scope`, `chromatogram_type_terms`,
  `measurement_eligibility`, `chromatogram_kind`, `chromatogram`, `scope`) and
  the `event.timestamp_utc` run-time field, every pre-existing response field
  was identical, including all measured values. Absorption moved from `other`
  to `absorption` (`eligible`) with unchanged measurements; pressure moved from
  `other` to `pressure` (`not-applicable`) and unlisted stayed `other`
  (`not-evaluated`); both remained loadable and summarisable, and peak
  integration on pressure and unlisted channels — which had been allowed at
  `ad2191f` — is now refused with the recorded reason. Candidate additive
  metadata was present in load, integration, suitability, sequence and trend
  evidence.
- **Clean-clone gate**: `make check` in a fresh clone of `c6c17b8` gave Ruff
  format 82 files already formatted, Ruff check passed, mypy 58 source files,
  basedpyright 0 errors/warnings/notes, and `446 passed in 22.60s`.
- **Fresh wheel and isolated stdio**: `uv build --out-dir` from the clean clone
  produced `chromamcp-0.0.1-py3-none-any.whl`; installing it into a fresh
  Python 3.13.18 environment imported `0.0.1` from `site-packages`. Over real
  stdio JSON-RPC all seven tools were listed; an eligible TIC workflow returned
  retained `cv_ref` term metadata, eligibility, units, measured peaks, the
  suitability panel and sequence/trend provenance; refusals covered a released
  handle, a recognized pressure channel, an unlisted type, a vendor `.raw`
  input, a path outside `CHROMAMCP_ALLOWED_ROOT` and an out-of-range channel.
  A second isolated environment with released `msmcp==1.1.0` reconstructed
  TIC/BPC/XIC channels over stdio with `reconstructed_from_spectra` origin,
  empty `chromatogram_type_terms`, `eligible` status and `unknown` intensity.
- **Not repeated**: the external experimental qualification recorded at
  `ad2191f` was not rerun; the differential above and the unchanged metric
  modules are the basis for treating those results as still applicable.

## Streaming and response-bound fix checks (2027-01-01)

- **Response bound**: after PR #10 added per-channel `measurement_eligibility`,
  `make check` on `main` at `14b49a8` failed locally with
  `tests/test_server.py::test_a_100k_point_chromatogram_round_trips_as_a_handle`
  (`the trace crossed the context boundary (4000 chars)`); the hosted CI runner's
  shorter temporary path stayed under the bound. On a 205-character temporary
  path the 100k-point response measured 4118 characters. Removing the
  `reader_scope` line that restated per-channel eligibility and shortening the
  per-channel scope wording (keeping every caveat) reduced it to 3926 characters
  on the same path.
- **Streaming parse**: `test_spectrum_list_is_pruned_while_chromatograms_are_read`
  covers completed `spectrumList` children being discarded while chromatogram
  channels and source-buffer identity are preserved.

## Maintenance-ready closeout receipt for `0a7ecf3` (2027-01-01)

- **Candidate**: `main` at
  `0a7ecf39d5d9bced4442e01e01d8e7937697187f` (PR #14 merge), clean working
  tree. Hosted CI run `53199010371` passed for this exact SHA (format, lint,
  mypy, basedpyright, tests). The local `make check` receipt recorded above at
  `36c8dd3` (`447 passed in 31.41s`) has a byte-identical `src/` and `tests/`
  tree to the candidate; `36c8dd3..0a7ecf3` changes only `README.md` and
  `docs/`. The response bound, streaming `spectrumList` pruning, fail-closed
  measurement eligibility/refusal and downstream provenance metadata are
  integrated in the candidate.
- **Built artifacts from `git archive HEAD`**: `uv build --out-dir` built
  `chromamcp-0.0.1-py3-none-any.whl` (SHA-256
  `f87fc65de14e5efd7d21e936cb2e8b7bf6f24fc4821be204eb3f36f1c7c7eafb`) and
  `chromamcp-0.0.1.tar.gz` (SHA-256
  `b42582b4e1b30a513858bfd315f2581f67723f0b5039812c7f790f7d529045d4`). The
  wheel carries `chromamcp/py.typed`, `LICENSE`, 32 entries and no tests.
- **Isolated install**: fresh Python 3.13.18 venv installed the wheel and
  imported `chromamcp 0.0.1` from `site-packages` with resolved `mcp==2.4.1`,
  `numpy==2.6.0` and `pyyaml==6.0.5`.
- **Stdio workflow**: over real newline-delimited stdio JSON-RPC all seven tools
  and their required input-schema properties were present. A synthetic TIC
  workflow returned measured height `10.0` and area `10.0` with formula ids and
  channel eligibility/provenance, suitability metrics with
  `verdict: not-evaluated` and `applied_bound: null`, replicate `%RSD`
  `3.0348183410303564` matching the independent expression at relative
  `<= 1e-12`, sequence criteria `pass` with criteria SHA-256 provenance, and a
  trend series with reference mean `10.05`, sigma `0.08865248226950324`
  (`0.1 / 1.128`), observation-4 OLS slope `0.040000000000000216` matching
  `0.04` within `1e-10`, `in-control` status and recorded statistical
  limitations. Two separate server processes returned byte-identical canonical
  evidence for load, summary, integration and suitability after removing the
  sibling `event` field.
- **Response bound and streaming**: on a 205-character synthetic path the
  100k-point `load_chromatogram` response text measured 2821 characters
  (`< 4000`). Parsing an installed-wheel fixture with a two-child
  `spectrumList` left zero spectrum children on the parsed root and preserved
  the chromatogram intensity `[4.0, 5.0]`.
- **Eligibility and refusals**: pressure loaded/summarised as `not-applicable`
  and peak integration was refused with the ancillary-trace reason; unlisted
  channel loaded/summarised as `not-evaluated` and integration was refused; a
  vendor `.raw` file was refused with conversion guidance; a path outside
  `CHROMAMCP_ALLOWED_ROOT`, an out-of-range channel, a missing trend file and a
  released handle all returned explicit errors.
- **Method and limits**: the workflow fixtures were synthetic and the check
  script (SHA-256
  `b1d9ca36adce7d934869444d233311e584f687881bba3480248cbd604d195b93`) is ad
  hoc tooling outside `make check`; receipt JSON SHA-256 was
  `0ab89a4068bea73f87e54955fc32f9cea308cc8b521687601ddb8e89e3ce4def`. The
  isolated wheel install resolved newer dependency versions than `uv.lock`
  (`mcp 2.3.0`, `numpy 2.5.4`, `pyyaml 6.0.3`). The full gate was not rerun
  locally against `0a7ecf3`, the external experimental qualification was not
  rerun, no MSMCP adapter environment was recreated, no GUI client was
  exercised, and no regulated or method-performance qualification is claimed.

## Response-budget fix receipt for `5e5b766` (2027-01-01)

- **Baseline**: `main` at `14b49a8` had successful hosted CI run
  `53193116595`; the checkout's `main` had fast-forwarded to PR #14 merge
  `0a7ecf39d5d9bced4442e01e01d8e7937697187f`, which contains `14b49a8`.
  Baseline reproduction used a 200-character nested Unicode synthetic path
  (`projects/2027/01-月/study-稳定性-批次-αβγ/仪器-01/数据/reports/…`), five
  100-point channels with Unicode ids, type-term names and intensity unit, over
  the real stdio JSON-RPC client: `load_chromatogram` content text measured
  11,299 characters and the raw wire frame 19,807 characters;
  `summarise_chromatogram` measured 11,209 characters text and 19,615
  characters raw frame. The earlier PR #14 change only bounded the single-channel
  100k-point response.
- **Candidate**: `5e5b766ed25c15e5d3c78676652b058825ba10bb` on the existing
  `docs/closeout-0a7ecf3-receipt` worktree branch (no new branch, merge, tag,
  push or hosted dispatch). Responses are now one compact UTF-8 JSON text
  block in a `CallToolResult`; the SDK no longer pretty-prints `content` or
  duplicates it in `structuredContent`. Repeated axis units are published once
  in `provenance.axes` (`time` and `intensity` catalogs) with per-channel
  `axes` indices and source `range`; `backend`, top-level `reconstruction` and
  `measurement_scope` apply to every channel; channel `origin`, type terms and
  eligibility status/reason remain per channel. `reader_scope` wording was
  shortened with every caveat and required omission term preserved; scientific
  metrics, eligibility rules, refusals and resource limits are unchanged.
- **Measured after fix (same fixture)**: `load_chromatogram` content text 3,374
  characters and raw wire frame 3,854 characters; `summarise_chromatogram`
  content text 3,423 characters and raw frame 3,907 characters. A variant with
  five distinct source time ranges measured 3,399/3,879 (load) and
  3,461/3,945 (summary). Content text and raw frames are exact compact JSON
  serializations of one text block with no `structuredContent`.
- **Regression tests**: `tests/test_server.py::test_long_unicode_multichannel_wire_payload_stays_within_the_response_budget`
  drives the real stdio server, asserts exact compact serialization of content
  and frame for both load and summary, asserts the absence of
  `structuredContent`, verifies source SHA/path, Unicode type terms, shared axis
  resolution, and both text and raw-frame bounds `< 4000`. The existing
  100k-point single-channel bound test remains unchanged.
- **Gate**: `make check` at `5e5b766` (macOS, Python 3.13.12, pytest 9.1.1):
  Ruff format 85 files already formatted; Ruff check all checks passed; mypy
  58 source files success; basedpyright 0 errors/warnings/notes; pytest
  `448 passed in 36.99s`.
- **Limitations and not run**: reconstructed spectrum-derived responses remain
  larger than 4,000 characters (measured 4,498 text / 5,008 raw on the synthetic
  MSMCP fixture) because the reconstruction acquisition/completeness/warnings
  block dominates; that was not the reproduced stored multi-channel defect and
  no adapter provenance was removed to force that mode under the bound. The
  isolated wheel build/install and external experimental qualification were not
  rerun; no hosted CI was dispatched.

## Reconstructed response-budget fix receipt for `f2271a8` (2027-01-01)

- **Baseline**: reconstructed synthetic `.mzML` fixture with three channels
  (TIC, BPC, targeted XIC), Unicode metadata and a 254-character nested Unicode
  source path, driven over the real stdio JSON-RPC client. At `f8a03a0`,
  `load_chromatogram` content text measured 4,647 characters and the raw wire
  frame 5,157 characters; `summarise_chromatogram` measured 4,537 characters
  text and 5,035 characters raw frame. (The earlier receipt's 4,498/5,008 was
  the same fixture on a shorter temporary path.) The prior `5e5b766` change
  compacted stored responses but left this reconstructed response over the
  4,000-character budget.
- **Candidate**: `f2271a87fa6a160ee89eb68ad21308bf704b2f51` on the existing
  `docs/closeout-0a7ecf3-receipt` worktree branch, with no new branch, merge,
  tag, push or hosted dispatch. Reconstructed responses keep source SHA-256,
  source path, backend name/version, extraction parameters, acquisition
  histograms, completeness limits, missing observations, adapter warnings,
  `mzml_container`, source time-unit and intensity-unit metadata,
  channel origins, eligibility and refusal semantics. Only repeated metadata
  is compacted: the duplicate `backend` in the reconstruction block is dropped
  in favour of the top-level `backend`; extraction fields already published in
  `provenance.axes` (`source_time_unit_accession`, `source_time_unit_name`,
  `time_conversion_factor_to_min`, `intensity_units`), `completeness`
  (`max_spectra`, `resource_limit_counts`) or `mzml_container` are recorded
  once; `retention_time_units` is omitted because coverage keys already carry
  `_min`; selected acquisition counters are omitted only when equal to their
  full counts; `selected_ms_level` and `spectrum_counts_by_ms_level` are
  omitted only when equal to or derivable from the recorded extraction
  `ms_level` and `scanned_spectra`; `reader_scope` and `measurement_scope`
  wording is condensed with every caveat and required omission term retained;
  `provenance.operation` records the tool identity while reconstruction
  parameters remain once in the top-level `reconstruction` block. Scientific
  metrics, eligibility rules, refusals and resource limits are unchanged.
- **Measured after fix (same fixture)**: on the 254-character path,
  `load_chromatogram` content text measured 3,418 characters and raw wire frame
  3,836 characters; `summarise_chromatogram` measured 3,464 characters text and
  3,886 characters raw frame. On a 201-character path the same fixture measured
  3,365/3,783 (load) and 3,411/3,833 (summary). Content text and raw frames
  remain exact compact JSON serializations of one text block with no
  `structuredContent`.
- **Regression tests**:
  `tests/test_interop_msmcp.py::test_reconstructed_multichannel_wire_payload_stays_within_the_response_budget`
  drives the real stdio server on the long Unicode path, asserts exact compact
  content and raw-frame serialization, absence of `structuredContent`, both
  text and raw-frame bounds `< 4000`, source SHA/path, three reconstructed
  channels, axis-unit resolution, reconstruction provenance and summary
  equality. `tests/test_interop_msmcp.py::test_compact_reconstruction_keeps_non_derivable_acquisition_fields`
  asserts that non-derivable ms-level histograms and differing selected levels
  remain recorded. The existing stored multi-channel and 100k-point bound tests
  remain unchanged.
- **Gate**: `make check` at `f2271a8` (macOS, Python 3.13.12, pytest 9.1.1):
  Ruff format 85 files already formatted; Ruff check all checks passed; mypy
  58 source files success; basedpyright 0 errors/warnings/notes; pytest
  `450 passed in 24.21s`.
- **Limitations and not run**: these are synthetic fixtures; the bound was
  checked on the named 201- and 254-character paths, and a longer resolved
  source path still adds its own length to the payload. The isolated wheel
  build/install, external experimental qualification and GUI clients were not
  rerun; no hosted CI was dispatched. Deterministic evidence continues to
  exclude the `event` timestamp.

## Isolated wheel check for `f2271a8` (2027-01-01)

- **Build**: `uv build --out-dir` from the clean checkout at `14fe7ec` (the
  receipt tree whose code is `f2271a8`) produced
  `chromamcp-0.0.1-py3-none-any.whl` (SHA-256
  `efad8556f6cfdf9f5c382db77cf1359e683487b4f47968e864cefe9b4dba8bb3`) and
  `chromamcp-0.0.1.tar.gz` (SHA-256
  `4292831385e66a35b9123acad511882e9035d23a41bd62050994e81e2b70cf29`). The
  wheel carries 32 entries including `chromamcp/py.typed` and `LICENSE`, with
  no tests.
- **Isolated installs**: fresh Python 3.13.18 environments imported
  `chromamcp 0.0.1` from `site-packages`. The base environment resolved
  `mcp==2.4.1`, `numpy==2.6.0`, `pyyaml==6.0.5`; over real stdio JSON-RPC it
  started the installed server and listed all seven tools. A second isolated
  environment with released `msmcp==1.1.0` ran selected repository tests
  against the installed wheel (`pytest 9.2.0` added only to that check
  environment; the wheel is unchanged): 6 passed in 11.41s, covering stored
  load/summary/release, the long Unicode stored payload bound, operation
  arguments, the reconstructed multichannel wire bound, reconstruction versus
  native origin, and the downstream trend consumer example. The installed
  base wheel ran `examples/usp-621-system-suitability/run_sst.py` with exit 0.
- **Limitations**: fixtures are synthetic; these ad hoc checks are outside
  `make check`; no GUI client was exercised and no experimental qualification
  was rerun.

## Demonstrated defects and candidate remediation

Each row records a defect reproduced on the named baseline before its minimal
fix; the regression test is named in the final column.

| Defect at baseline `c682e71` | Candidate behaviour | Regression test |
|---|---|---|
| Flat-topped plateau of 3+ samples was fitted with a parabola above the observed plateau (`[0,1,1,1,0]` gave apex `1.5`, height `1.125`, width `2.875`); a constant window returned an apex at its first sample | `find_apex` refuses a constant window and a plateau longer than two samples; a two-sample tie remains an interpolable between-sample apex | `test_empty_and_flat_traces_have_no_defined_apex`, `test_flat_topped_plateau_longer_than_two_samples_is_refused`, `test_a_two_sample_tie_remains_an_interpolable_between_sample_apex` |
| `Baseline` accepted `NaN`/infinite intercept or slope, and `Baseline.through` could create a non-finite line from non-finite or overflowing anchors; `find_apex` then returned an apex instead of refusing | `Baseline` and `Baseline.through` refuse non-finite coefficients and arithmetic | `test_non_finite_baselines_and_anchor_arithmetic_are_refused` |
| `resolve_baseline` accepted negative indices by wraparound, raised a raw `IndexError` for out-of-range indices, accepted missing `valley_index`, and could build a `NaN` baseline from non-finite traces | `resolve_baseline` checks 1-D equal shape, non-empty finite trace, strictly increasing time, integer in-range anchors and valley index; `TANGENT_SKIM` stays refused | `test_resolve_baseline_refuses_bad_trace_shape_and_indices`, `test_separated_equal_maxima_and_tangent_skim_are_refused` |
| `signal_to_noise` accepted a 2-D blank array (returning a numeric value from flattened samples) while other vector metrics require 1-D | Non-1-D blank is refused as `MetricInputError` | `test_signal_to_noise_refuses_non_vector_blank` |
| `width_at_height` could select crossings on neighbouring peaks when the requested level exceeded an interpolated apex's discrete sample (e.g. fraction `0.99` on a noisy multi-peak window) | A requested level above the discrete apex sample is refused; linear crossings are not selected against another feature | `test_width_refuses_level_above_apex_sample_instead_of_other_peaks` |
| Finite inputs could overflow during baseline evaluation/subtraction, parabolic apex interpolation, width level/crossing arithmetic or time-step calculation, yielding non-finite results, warnings or a misleading zero width | Geometry and baseline operations refuse non-finite intermediate results with `PeakGeometryError`; `peak_area` translates baseline evaluation failure to `MetricInputError` | `test_geometry_refuses_overflowing_apex_and_width_arithmetic`, `test_geometry_and_baseline_refuse_overflowing_time_steps`, `test_non_finite_baselines_and_anchor_arithmetic_are_refused` |
| A caller-supplied apex with an out-of-range index could leak `IndexError` or wrap a negative index; non-finite apex fields were not refused | `width_at_height` checks supplied apex index and finite fields before use | `test_width_at_height_validates_a_supplied_apex` |
| Non-finite time endpoints could appear as non-standard `NaN`/`Infinity` tokens in MCP axis metadata and summary ranges | Non-finite endpoint ranges and summary spans are emitted as JSON `null`; peak integration remains an explicit refusal | `test_nonfinite_time_endpoints_emit_valid_json_and_null_ranges` |

The PR #9 candidate also remediated these defects observed at baseline `f5e0f5e`:

| Defect at baseline `f5e0f5e` | Candidate behaviour | Regression test |
|---|---|---|
| Width traversal from an interpolated apex began at the indexed sample and could skip an intervening measured sample when the parabolic vertex lay beyond it, biasing half-height and 5 % widths | Traversal starts at the apex time and visits every measured sample in time order | `tests/independent/test_robustness.py::test_interpolated_apex_crossings_use_bracketing_samples` |
| Conflicting TIC/XIC/BPC type terms, missing precision on empty arrays, malformed/non-finite/duplicate selected-ion m/z terms and duplicate requested XIC ids could be accepted or resolved silently | Each case is refused with an explicit reader error; empty channel with explicit precision is still read | `tests/test_io_mzml.py`: `test_conflicting_chromatogram_type_terms_are_refused`, `test_empty_array_without_precision_is_refused`, `test_empty_channel_with_explicit_precision_is_read`, `test_malformed_selected_ion_mz_is_refused`, `test_multiple_selected_ion_mz_terms_are_refused`, `test_read_xic_by_id_refuses_duplicate_ids` |
| The MSMCP adapter version parser concatenated digits from suffixes such as `rc1`, `dev0` or local identifiers, allowing out-of-contract versions through the released-version gate | Only numeric release/post-release forms are accepted inside `>=1.0.3,<2` | `tests/test_interop_msmcp.py::test_adapter_refuses_unreleased_msmcp_versions` |
| Trend reference-period ids and orders could be non-chronological/non-parallel; missing reference observations could be masked by mixed cause; failed or unavailable sequences could claim a sequence-method condition change | Reference ids normalized chronologically with parallel order/array evidence; missing reference evidence reported first; condition change is not claimed without an evaluated sequence change | `tests/test_trend.py`: `test_reference_period_ids_and_orders_are_chronological_and_parallel`, `test_failed_sequence_in_reference_period_is_reported_as_missing`, `test_failed_monitored_sequence_does_not_claim_a_sequence_method_change` |
| Unhashable YAML list or mapping values for criteria technique/operator raised an uncaught `TypeError` | Values are guarded as strings and refused as `CriteriaError` with the documented message | `tests/test_criteria.py::test_unhashable_technique_and_operator_are_refused` |
| Large finite retention times could overflow replicate variance arithmetic and propagate an uncaught error or non-finite value into sequence evidence | Finite inputs and intermediate/output finiteness are guarded; the statistic is reported `not-evaluated` with a reason | `tests/test_sequence.py::test_replicate_statistic_overflow_is_not_evaluated_not_raised` |

## Not established by this suite

- No real laboratory method, vendor trace, published dataset or detector noise
  model was used. The fixtures are synthetic only.
- No regulatory or laboratory acceptance limit is derived, and the production
  `verdict` remains `not-evaluated` with `applied_bound: null`.
- `signal_to_noise` and `peak_to_valley` are verified as pure functions; the
  MCP `compute_suitability` panel continues to list them as `not-evaluated`
  because a peak table does not carry a blank region or valley intensity.
- The optional MSMCP spectrum-derived adapter, sequence evaluation and trend QC
  full scientific reference coverage is outside `tests/independent/`; that
  suite checks their tool registration, while the ad hoc clean-install checks
  above cover selected synthetic cases only.
- The clean-install workflow checks are ad hoc release evidence outside the
  committed gate; no GUI client was exercised and Cursor's wrapper schema was
  not checked against Cursor's documentation.
- Tolerances depend on the stated grids, peak models and noise scale. Extending
  the bounds to other sampling rates, asymmetric peak models, detector drift or
  overlapping peaks requires new independent evidence.
- Malformed JSON-RPC and a 1,000-window request were probed through the real
  stdio server: malformed JSON received no response but the process remained
  usable; 1,000 windows completed in approximately 0.17 s on the local synthetic
  fixture. This is a bounded spot check, not a general performance result.
