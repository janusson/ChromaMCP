# Interoperability with MSMCP, MassFlow and MassPilot

This review inspected sibling **public** interfaces only; no sibling repository
was modified and no private MassPilot implementation detail is reproduced.

- **MSMCP**: public docs `docs/interop-contract.md`, `docs/chromatograms.md`,
  `docs/acquisition-context.md`, and `src/msmcp/provenance.py` from the local
  `origin/main` ref inspected 2026-12-17.
- **MassFlow**: public README and `docs/validation/program/` manifest and record
  schemas from the local `origin/main` ref inspected 2026-12-17.
- **MassPilot**: public README status semantics and limits only.

## Current contracts compared

| Concern | ChromaMCP | MSMCP public contract | MassFlow public contract | MassPilot public semantics |
|---|---|---|---|---|
| Acquisition/sample identity | Explicit `injection.id`/`order`, `replicate_group`, trend observation id/order, and explicit instrument/column/method conditions; no hidden identity inference | Spectrum/source identity, acquisition records, scan metadata and source units | `record_uid`, source asset id, parser ordinal, native scan, lineage/acquisition groups | Case/spectrum identity is separate from chemical identity |
| Source provenance | Source path, byte count, SHA-256; sequence/criteria/trend SHA-256; reader backend and versions; `event` clock kept outside deterministic provenance | `SourceRef` with path, format, reader backend, size and `sha256:<hex>` digest; operation/parameters/software record | Asset and record-ledger SHA-256 in versioned manifest v1 | Source SHA-256 and replay checks; paths may be private and are not redacted automatically |
| Retention-time coordinates | M1 reader stores normalized minutes plus original source values/unit/factor; trend `retention_time` is in `min` | Explicit minutes plus source-unit-normalized acquisition record | `measurement.retention_time_seconds` with explicit source value/unit/conversion lineage | Reads seconds only from declared source metadata; no silent unit assumption |
| Analytical measurement records | Metric rows carry value, unit, formula id, fixture tolerance reference, subject/window/apex and formula source | QC/spectrum records are descriptive, not calibrated identification or confidence | Record-row `measurement` fields and separate `chemical_identity`; never use identity as acquisition identity | Independent evidence checks report status per feature |
| Structured QC findings | Separate `historical_statistical_control` (`in-control`/`outside-control`/`not-evaluated`) and `method_acceptance` (`pass`/`flag`/`not-evaluated`); no combined verdict | Descriptive QC summary, explicit missing/non-finite counts and limitations | Schema/run ledgers preserve excluded and failed records and nullable metrics | Five statuses: `no_discrepancy_detected`, `not_evaluated`, `insufficient_evidence`, `ambiguous_evidence`, `review_required` |
| Criteria/method identity | Criteria identifier/path/SHA-256, sequence method string, trend series limits/drift limit/conditions | Operation parameters and reader/backend identity per call | Manifest protocol/identity/split hashes, config/command/seed lineage and method fields | Reviewer decision history is kept separate from computed evidence |
| Missing/ambiguous/insufficient evidence | Explicit `not-evaluated` with reason; no substitution; invalid windows/missing sources/incompatible units recorded; missing values are `None`, never numeric zero | Nulls and `missing_observations`/warnings; explicit absence; no partial chromatogram on overflow | Required fields nullable; missing scientific values are `null`, never scientific zero; failed records retained | `not_evaluated`, `insufficient_evidence`, `ambiguous_evidence` are distinct from `no_discrepancy_detected` |
| Deterministic evidence | Provenance excludes the clock; `event` carries run-time timestamp; order follows explicit acquisition order | Structured operation provenance with source digests and versions; tool output schemas | Versioned JSON schemas and hashes; run artifacts and checksums | Replay refuses changed bytes, code version or evidence; export is separate from decisions |

## Gaps and hazards for a future bridge

1. **Digest spelling differs.** MSMCP chromatogram outputs use
   `sha256:<hex>` while ChromaMCP and the MassFlow schema use bare 64-hex
   SHA-256. A bridge must preserve the algorithm label explicitly rather than
   treating strings as interchangeable.
2. **Reference handles are process-local.** ChromaMCP handles (`ptr:chrom:...`)
   and MSMCP references (`ptr:spectrum:...`) are not portable files or
   cross-process identifiers. Exchange durable hashes and structured records,
   not handles.
3. **Retention-time units differ at the edge.** ChromaMCP normalizes to minutes
   while MassFlow record rows use `retention_time_seconds`. Convert once at an
   explicit boundary and retain the original value, unit and factor. Do not
   infer a unit from a field name or from a vendor example.
4. **Status vocabularies are domain-specific.** ChromaMCP `flag` is a
   statistical or laboratory-criteria finding, not an identification failure and
   not automatically MassPilot `review_required`. Preserve the domain and reason;
   do not collapse them into one pass/fail or identity verdict.
5. **No sample-management or instrument metadata ingestion.** Trend conditions
   are explicit labels; ChromaMCP does not parse run/sample/instrument metadata
   from arbitrary vendor files. A future bridge must supply and hash those
   upstream records rather than infer them here.
6. **Schema versioning is explicit.** All seven MCP tool responses now publish
   top-level `schema_version: "1.0"` (sequence/trend evaluators also publish it
   directly). A bridge should pin the schema version it consumes and reject
   unsupported versions; field additions remain backward-compatible within a
   major version.
7. **No sibling dependency or circular import.** ChromaMCP core depends only on
   its released runtime dependencies; the optional MSMCP adapter is an explicit
   `interop` extra. Exchange happens through files/JSON or MCP, not by importing
   MassFlow or MassPilot code.

## Narrow backward-compatible improvements made here

- All seven MCP tool responses include deterministic `schema_version: "1.0"`.
- Trend series accept an optional explicit `unit`; baseline diagnostics,
  statistical limitations and decision-domain metadata are additive fields.
- Failed per-observation sequence/criteria evaluation retains available file
  SHA-256 hashes and error classification.
- `integrate_peaks` validates every supplied window shape and returns an
  actionable tool error instead of an internal unpacking failure.
- `examples/consume_trend_qc.py` demonstrates a downstream JSON consumer that
  reads ChromaMCP's findings and emits per-domain records without recomputing
  any statistic.

## Executable consumer example

ChromaMCP remains an MCP/library package; no sibling package is required to
consume its JSON. Save the structured `trend_qc` result (or the mapping returned
by `chromamcp.trend.evaluate_trend`) to a file and run:

```sh
python examples/consume_trend_qc.py trend-result.json
# or
python examples/consume_trend_qc.py - < trend-result.json
```

The output has `source`, `decision_domains`, `findings` (one record per observed
series/observation and domain), and the original summary. A focused consumer
handoff is in `docs/masspilot-handoff.md`. Each finding carries
the existing status, rule reasons, parameters/inputs, and observation/sequence/
criteria provenance. The consumer recomputes no control limits, moving ranges,
run lengths, drift slopes, or acceptance comparisons.

From a downstream application using the installed package directly:

```python
from chromamcp.trend import evaluate_trend

payload = evaluate_trend("allowed/root/trend.yaml")
# Serialise payload (without the sibling MCP `event` block if present) and feed
# it to consume_trend_payload or another consumer of the same fields.
```
