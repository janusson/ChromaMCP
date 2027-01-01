# Bounded M3 longitudinal QC

`trend_qc` evaluates one explicit trend-definition YAML over sequence
assessments. It is deterministic, uses only historical observations seen up to
each point, and records every flag with its rule, inputs, parameters, source
and provenance. It does not claim a physical cause, predict maintenance,
re-baseline silently, remove outliers, act on an instrument, provide a
dashboard, or add a database. There is no LLM in the compute path.

## Trend-definition YAML

The trend file is strict YAML. Duplicate keys, unknown keys, duplicate
observation ids/orders and invalid selectors are refused. Observation order is
explicit and unique; results are processed in ascending order regardless of
list order. Relative sequence and criteria paths resolve against the trend
file directory and must stay inside `CHROMAMCP_ALLOWED_ROOT`.

```yaml
trend: TREND-01
series:
  - id: main-height
    metric: peak_height
    peak: main
    unit: unknown                       # optional explicit unit expectation
    limits: {lower: 8.0, upper: 11.0}   # laboratory-supplied inclusive bounds
    drift_limit: 0.05                   # laboratory-supplied slope bound
  - id: main-plate
    metric: plate_number
    peak: main
    limits: {lower: 2000}
  - id: main-area
    metric: peak_area
    peak: main
  - id: rt
    metric: retention_time
    peak: main
  - id: resolution
    metric: resolution
    between: [main, impurity]
  - id: symmetry
    metric: symmetry_factor
    peak: main
  - id: sn
    metric: signal_to_noise
    peak: main
  - id: rsd-area
    metric: rsd_replicates
    peak: main
    replicate_group: sampleA
    measurement: peak_area
    limits: {upper: 5.0}
observations:
  - id: run-01
    order: 1
    sequence: seqs/run-01.yaml
    criteria: criteria.yaml
    conditions: {instrument: HPLC-1, column: C18-A, method: "SOP-42 method A"}
  - id: run-02
    order: 2
    sequence: seqs/run-02.yaml
    criteria: criteria.yaml
    conditions: {instrument: HPLC-1, column: C18-A, method: "SOP-42 method A"}
  # ... remaining historical and monitored observations ...
reference_period:
  observation_ids: [run-01, run-02, run-03, run-04, run-05]
```

- Observation `order` is an explicit non-negative integer in the exact IEEE-754 /
  JSON safe range `0..2^53-1`; orders are unique and chronological. Larger
  integers are refused because they cannot be represented exactly in float64
  slope arithmetic.
- Monitored metrics are `retention_time`, `peak_area`, `peak_height`,
  `plate_number`, `resolution`, `symmetry_factor`, `signal_to_noise` and
  `rsd_replicates`.
- Single-peak metrics need an explicit `peak`. `resolution` needs `between` as
  two distinct peak names in elution order. `rsd_replicates` needs `peak`,
  `replicate_group` and `measurement` (`peak_area`, `peak_height` or
  `retention_time`). If a sequence has more than one injection, the series must
  name `injection` explicitly; the layer never infers one.
- `signal_to_noise` requires an explicit `blank_window` on the injection in the
  sequence YAML (see `docs/sequence-evaluation.md`). No blank/noise region is
  inferred; without one, S/N is `not-evaluated`.
- `reference_period.observation_ids` is required and must be non-empty. All
  reference observations must have lower acquisition orders than every
  monitored observation; future observations cannot define the baseline.
- `unit` is optional. When supplied it names the expected observed unit for
  the series; reference-period values and monitored observations in a different
  unit are `not-evaluated` rather than silently compared. Without `unit`, the
  uniform reference-period unit is used, and a mixed-unit reference period is
  `not-evaluated`. Declaring `unit` lets explicit `limits` remain evaluable even
  when the statistical baseline cannot be estimated.
- `limits` are optional laboratory-supplied inclusive bounds. They are reported
  as `method_acceptance`, separate from historical statistical control. If a
  series has no explicit `limits`, matching sequence criteria are reported as a
  fallback; the layer never invents a limit. A statistical control result never
  implies a method-acceptance result, and vice versa: an in-control observation
  can still flag acceptance, and an out-of-control observation can still meet
  the supplied acceptance limits. Missing or incompatible evidence is reported
  as `not-evaluated`, never `pass` or `in-control`.
- `drift_limit` is optional; when present it must be a finite non-negative
  number. When absent, the drift rule is recorded as `not-requested`.

## Statistical rules and baseline isolation

All three rules use only observations in the explicit reference period for the
baseline, or observations seen up to the current acquisition order for
sequential statistics. No future observation enters an earlier monitored
decision.

| Rule id | Domain | Contract |
|---|---|---|
| `individuals_moving_range_3sigma` | `historical_statistical_control` | Reference-period mean `x̄`, moving ranges `MR_i = abs(x_i - x_{i-1})` computed only for consecutive integer acquisition orders, `sigma = mean(MR) / 1.128`, `center = x̄`, limits `x̄ +/- 3*sigma`. Requires at least two measured reference observations and at least one consecutive-order pair, in one unit and one instrument/column/method/sequence-method condition set. A value exactly on a limit is inside the limits; values strictly beyond are flagged. Source: NIST/SEMATECH 6.3.2.2. |
| `run_8_same_side` | `historical_statistical_control` | Flag when 8 consecutive valid observations ending at the current order are strictly above or strictly below the reference-period center line. Missing values, acquisition-order gaps, condition changes, unit mismatches, and values equal to the center line reset the run. Source: NIST/SEMATECH 6.3.2 WECO rules. |
| `least_squares_drift_slope` | `historical_statistical_control` | Retrospective, sequential expanding-window ordinary least-squares slope of observed value on explicit integer acquisition order using valid observations seen up to and including the current order, with at least 3 observations; flag when `abs(slope) > drift_limit`. It is not a prospective forecast; nonconsecutive order gaps are preserved in `x` so the slope unit is value unit per acquisition order. Source: NIST/SEMATECH 4.1.4.1. |

The baseline is never re-estimated after a condition change or missing
observation. If the reference period mixes units, mixes
instrument/column/method conditions, mixes sequence method identities, or
contains a missing/not-evaluated observation, the baseline is `not-evaluated`
with a reason and the control rules remain `not-evaluated`. Reference-period
order gaps are excluded from moving ranges and reported in
`baseline.skipped_order_gaps` and `baseline.diagnostics`; a reference period
with no consecutive-order pair cannot estimate moving-range sigma. A baseline
with one moving range or zero moving-range spread is reported in
`baseline.diagnostics.notes`; zero spread collapses the limits to the center
line and is not hidden. Reference-period outliers are not removed or screened
automatically (`diagnostics.outlier_screening = "not-evaluated"`).

### Statistical assumptions and limitations

The evidence block carries `provenance.statistical_limitations`:

- **Process stability** is declared by the caller's explicit reference-period
  selection; the layer does not test that the reference period was stable.
- **Serial correlation** is `not-evaluated`; the I/MR and OLS formulas assume
  uncorrelated observations and apply no autocorrelation correction.
- **Baseline size** has an arithmetic minimum of two measured observations and
  one consecutive-order moving range; no universal minimum length is asserted,
  and small or zero-spread baselines carry diagnostics.
- **False-alarm accumulation** is not corrected across multiple rules, metrics
  or series; 3-sigma and WECO flags are statistical review triggers.
- **Drift is retrospective** (expanding window through the current order), not
  prospective prediction, and never uses future observations.
- **Causality**: flags report observed statistical patterns only and claim no
  physical cause.
- There is no dedicated carryover metric. Blank contamination can only appear
  through an explicit named peak window or through `signal_to_noise` with an
  explicit `blank_window`; it is not automatically detected or subtracted.

## Missing values, condition changes and incompatible units

- Missing injections, missing peak assignments, unavailable measurements and
  non-finite values are reported as `not-evaluated` with the underlying reason.
  A missing observation is not interpolated, dropped or substituted; it also
  breaks a run and is excluded from later drift-slope inputs. Channel
  `measurement_eligibility` is enforced in the referenced sequence assessment,
  so an ineligible ancillary or unknown channel propagates as `not-evaluated`
  into the series baseline, control rules and acceptance outcomes; its channel
  kind, type terms and eligibility remain in the point provenance.
- Every observation carries explicit `conditions` (`instrument`, `column`,
  `method`). A change relative to the reference baseline is recorded as a
  `condition_change` block naming changed fields and reference/observed values;
  control, run and drift rules are `not-evaluated` rather than re-baselined.
- A measurement in a different unit from the reference baseline is reported as
  `measured` with its own unit, while control, run, drift and acceptance
  outcomes are `not-evaluated` with an incompatible-unit reason.

## Evidence and MCP tool

`trend_qc(reference: str)` accepts one argument: the path to the trend YAML
inside `CHROMAMCP_ALLOWED_ROOT`. The seven-tool MCP surface is unchanged. The
response contains:

- `schema_version` (`"1.0"`), `trend` identity, resolved path and SHA-256;
- `reference_period` observation ids and acquisition orders;
- chronological `observations` with per-observation sequence/criteria status,
  hashes, conditions and summary;
- per-`series` `baseline` (method, source, formula, parameters, reference
  observations, values, moving ranges, mean, sigma and control limits),
  ordered `observations`, and a `summary`;
- per-observation `rules` for the three statistical rules, separate
  `acceptance` (`pass` / `flag` / `not-evaluated`), `condition_change` when
  applicable, and `flags` preserving every flagged rule or acceptance outcome
  with rule id, domain, reason, inputs, parameters, source/formula where
  applicable and provenance (observation id/order/conditions, sequence and
  criteria paths and SHA-256, sequence method and criteria identity,
  measurement selector/window details);
- `provenance` with trend SHA-256, sequence/criteria hashes (also populated
  when a sequence/criteria parse fails), statistical method register,
  `statistical_limitations`, `decision_domains` and library versions (no clock
  inside it), plus sibling `event` with run-time timestamp noting it is not
  acquisition time.

A flagged observation reports observed change only. It is evidence for a
reviewer and does not claim that a physical cause occurred.

## Minimal workflow

1. Write a sequence YAML for each injection set and assess it with
   `assess_sequence` (or rely on `trend_qc` to evaluate each referenced
   sequence and criteria file).
2. For S/N, include an explicit `blank_window` in each injection's sequence
   entry.
3. Write the trend YAML with explicit observation order, conditions, monitored
   series and an explicit `reference_period`.
4. Call `trend_qc` over stdio:

```json
{
  "tool": "trend_qc",
  "arguments": {"reference": "/allowed/root/trend.yaml"}
}
```

5. Read `series[*].observations[*].rules`, `.acceptance`, `.flags` and
   `.provenance`. Stable series stay `in-control`; abrupt shifts flag the
   individual rule and then the WECO run rule once the run reaches 8; gradual
   drift flags when the chronological slope exceeds the supplied `drift_limit`.
   A downstream consumer example that reads this payload without recomputing
   statistics is `examples/consume_trend_qc.py`; interface alignment notes are in
   `docs/interoperability.md`.
