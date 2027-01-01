# Bounded M3 sequence evaluation

This is the sequence-assessment layer of M3. It evaluates a defined set of
injections against laboratory-supplied criteria and preserves the per-injection
evidence used by the separate bounded longitudinal QC layer documented in
`docs/longitudinal-qc.md`. There is no new database, instrument control,
automatic outlier removal or LLM calculation.

## Sequence-definition YAML

The sequence file is strict YAML. Duplicate keys, unknown keys, duplicate
injection ids/orders, invalid windows and undeclared replicate groups are
refused. The file contains no acceptance limits; those come from the separate
criteria YAML file, whose `criteria` identifier must match the sequence's
`criteria` field.

```yaml
sequence: SEQ-01
method: "SOP-42 method A"
criteria: SUIT-01
injections:
  - id: inj-1
    order: 1
    source: run1.mzML          # relative to the sequence file, or absolute
    chromatogram: tic
    replicate_group: sampleA
    roles: [system_suitability_injection]   # explicit labels; never inferred
    void_time_min: 0.5          # optional explicit t0 for k' and selectivity
    blank_window: [300, 320]    # optional explicit blank region for S/N; never inferred
    peak_windows:
      main:
        left_index: 10
        right_index: 200
        required: true
      impurity: [200, 300]      # shorthand list means required: true
  - id: inj-2
    order: 2
    source: run2.mzML
    chromatogram: tic
    replicate_group: sampleA
    peak_windows:
      main: {left_index: 10, right_index: 200}
      impurity: [200, 220]
replicate_statistics:
  - replicate_group: sampleA
    peak: main
    measurements: [peak_area, peak_height, retention_time]
```

- Injection identity and `order` are explicit and unique, with `order` an
  integer in `0..2^53-1`; results are ordered by acquisition order.
- `source` and `chromatogram` identify the file and channel read through the
  existing ChromaMCP mzML ingestion layer. Relative sources resolve against the
  sequence file directory and must stay inside `CHROMAMCP_ALLOWED_ROOT`.
- The resolved channel's kind, retained chromatogram type terms and
  `measurement_eligibility` are recorded in the injection and peak provenance.
  Only channels with `measurement_eligibility.status == "eligible"` are measured.
  A recognized ancillary temperature, pressure or flow-rate trace
  (`not-applicable`) or an unrecognized `other` channel (`not-evaluated`) leaves
  all named peak measurements, dependent criteria and replicate statistics
  `not-evaluated` with the channel reason; no numeric result is substituted.
- `replicate_group` is required for every injection and is never inferred.
- `void_time_min` is optional and explicit; it is never inferred.
- `blank_window` is an optional explicit `[left_index, right_index]` pair (or a
  mapping with `left_index`/`right_index`) naming an **inclusive** blank/noise
  region used for `signal_to_noise`. The window must satisfy
  `0 <= left_index < right_index < n_points`; out-of-range windows make S/N
  `not-evaluated`. When no blank window is supplied, S/N is `not-evaluated`
  with the reason recorded; no blank region is inferred.
- Peak windows are explicit index windows; `required` defaults to `true` and
  optional measurements are marked `required: false`.
- Replicate statistics are requested explicitly per group, named peak and
  measurement (`peak_area`, `peak_height`, `retention_time`). A missing group
  member or missing observation is not dropped or substituted; the statistic is
  `not-evaluated` with the reason recorded.

## Measurement and evaluation semantics

- Each peak window is measured with the existing M1 conventions: linear baseline
  through the explicit window endpoint samples, parabolic apex with documented
  discrete fallback, first-crossing linear-interpolated widths, and trapezoidal
  area over the explicit window. Per-peak metrics are `plate_number`,
  `symmetry_factor`, `peak_area`, `peak_height`, `signal_to_noise` when an
  explicit `blank_window` is supplied, and `capacity_factor` when an explicit
  `void_time_min` is supplied.
- Pair criteria use `between: [peak1, peak2]`; `resolution` uses the harmonised
  half-height coefficient and `selectivity` requires explicit `void_time_min`.
  A reversed observed elution order is `not-evaluated` rather than silently
  swapped. Peak names not defined for an injection are reported as ambiguous or
  unresolved peak assignments.
- Peak criteria (`plate_number`, `symmetry_factor`, `peak_area`, `peak_height`,
  `capacity_factor`) apply to every named peak of injections selected by the
  criterion's explicit `on` role labels. Pair criteria apply per selected
  injection. Replicate `rsd_replicates` criteria apply to requested replicate
  statistics whose groups match `on` when supplied; criterion `n` is the
  minimum replicate count.
- `on` labels match only injection `roles` declared in the sequence. A label
  that matches no injection yields `not-evaluated` with the reason; roles are
  never inferred.
- Observed values are compared to `criterion.value` unrounded using the
  criterion operator. Presentation elsewhere never decides a verdict.
- Verdicts reuse the evidence vocabulary:
  - `pass`: observed value meets the laboratory-supplied limit.
  - `flag`: observed value is outside the laboratory-supplied limit.
  - `not-evaluated`: value could not be evaluated; a reason is recorded. This
    covers missing injections/sources/chromatograms, unavailable or failed peak
    measurements, missing peak assignments, insufficient replicate counts,
    missing observations in a replicate group, incompatible units, missing
    `void_time_min`, and metrics without an explicit sequence observation
    (`signal_to_noise`, `peak_to_valley`).
- No limit is invented, no outlier is discarded and no missing observation is
  substituted. Criteria `source` and file SHA-256 remain in the evidence.

## Evidence and MCP tool

`assess_sequence(reference, criteria_path)` replaces the refusal stub. Both
arguments are paths inside `CHROMAMCP_ALLOWED_ROOT`; `reference` is the sequence
YAML path. The response contains:

- `schema_version` (`"1.0"`), `sequence`, `criteria`, ordered `injections`,
  `replicate_statistics` and `criteria_evaluations`;
- per-result subject, criterion index/operator/limit, observed unrounded value,
  unit, formula id, measurement tolerance metadata, verdict, reason and a
  provenance block naming the injection, source path/SHA-256, chromatogram id,
  peak windows and criteria file identity/hash;
- a deterministic sequence-level `provenance` block with sequence/criteria
  hashes, all injection source identities, library versions, measurement
  convention and verdict definitions (no clock inside it);
- a sibling `event` run-time timestamp;
- a `summary` with injection statuses, replicate-statistic statuses and
  `pass`/`flag`/`not_evaluated` counts.

The existing seven-tool MCP surface is unchanged; `trend_qc` evaluates the
separate bounded longitudinal trend definition documented in
`docs/longitudinal-qc.md`.
