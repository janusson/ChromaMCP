# MassPilot interoperability handoff

This is a public-contract handoff from ChromaMCP to a downstream analytical evidence
workbench such as MassPilot. It uses only public/field-level contracts; no sibling
repository is modified and no private implementation detail is assumed.

## Versioned payload

ChromaMCP tool responses publish top-level `schema_version: "1.0"`. A consumer must
check this value and reject an unsupported version rather than guessing field
meaning. Fields may be added compatibly; existing keys and their semantics remain
stable within a schema version.

The most relevant payload for a downstream evidence workbench is `trend_qc`:

- `trend`: identifier, resolved path, SHA-256 of the declaration.
- `reference_period`: explicit observation ids and acquisition orders used for the
  baseline.
- `observations`: ordered observation records with sequence/criteria paths, SHA-256
  digests, method identity, conditions and per-observation status.
- `series`: per-metric chronological evidence with:
  - `declared_unit` (or `null`) and each observation's explicit `value`/`unit`;
  - `baseline` with method source/formula/parameters, diagnostics and limits;
  - per-observation `rules` with explicit `status`, `reason`, `inputs`, `parameters`
    and source/formula references;
  - independent `acceptance` (`pass` / `flag` / `not-evaluated`) with rule id,
    limits/criteria, inputs and source;
  - `flags` preserving every flagged rule or acceptance outcome with provenance;
  - `condition_change` when acquisition conditions change relative to the baseline;
  - `provenance` carrying observation id/order, conditions, sequence/criteria paths
    and SHA-256 digests, measurement selector/window details and formula reference.
- `provenance`: deterministic block with trend SHA-256, all observation source
  identities, statistical method register, `statistical_limitations`,
  `decision_domains`, library versions and measurement-uncertainty status. The
  sibling `event` block carries the run clock and is explicitly marked as run time,
  not acquisition time.

`assess_sequence` uses the same versioned contract for per-injection criteria
evidence: injection order, source SHA-256, peak windows, criterion rows and
`pass`/`flag`/`not-evaluated` verdicts.

## Status mapping rules for MassPilot

1. Preserve the domain. `historical_statistical_control` and `method_acceptance` are
   independent outcomes; do not collapse them into one pass/fail or identity status.
2. A ChromaMCP `flag` is a review trigger with a stated rule and reason. Do not
   automatically relabel it as a definitive analytical failure, and do not equate it
   with a MassPilot compound-identification status without documenting the mapping.
3. `not-evaluated` with a reason is missing/insufficient evidence in that domain;
   never treat it as `pass` or `in-control`. Missing or incompatible values stay
   `null`/`not-evaluated`.
4. Preserve source SHA-256, criteria/sequence hashes and parameters so a reviewer can
   reopen the underlying records. Process-local handles (`ptr:...`) are not durable
   identifiers.
5. Synthetic qualification payloads must remain labelled synthetic; experimental
   runs use authorized external data identified in project records.

## Executable consumer

`examples/consume_trend_qc.py` is a dependency-free reference consumer. It checks
`schema_version`, reads an existing `trend_qc` payload (MCP JSON result or the mapping
from `chromamcp.trend.evaluate_trend`), and emits per-domain findings without
recomputing limits, runs, slopes or acceptance comparisons:

```sh
python examples/consume_trend_qc.py trend-result.json
python examples/consume_trend_qc.py - < trend-result.json
```

Example Python use inside a downstream process after obtaining the payload over MCP
or via the installed package:

```python
from chromamcp.trend import evaluate_trend

payload = evaluate_trend("allowed/root/trend.yaml")
# Pass payload to a consumer equivalent to consume_trend_payload(payload).
```

For the interface comparison and remaining gaps (digest spelling, units at the
edge, process-local handles, absent sample-management metadata), see
`docs/interoperability.md`.
