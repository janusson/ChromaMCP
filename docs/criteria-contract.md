# Criteria-file parse contract

This is a project schema decision, not a laboratory limit or an evaluation rule.
It describes the parser in [criteria/file.py](../src/chromamcp/criteria/file.py)
and its [tests](../tests/test_criteria.py). No private milestone brief is needed
to construct a file. `parse_criteria(text)` reads YAML text; `load_criteria(path)`
reads UTF-8 text from a file and then uses the same parser. Both return a
`CriteriaFile`; neither evaluates a criterion or a sequence.

## Example

These numbers and labels are fictional syntax examples, not recommended limits.
Replace them with the laboratory's own written criteria and source.

```yaml
criteria: EXAMPLE-ONLY
source: "Fictional SOP-42, syntax example only"
applies_to:
  technique: LC
  detection: UV
limits:
  - metric: resolution
    between: ["main", "impurity"]
    operator: ">="
    value: 2.0
    "on": [system_suitability_injection]
  - metric: rsd_replicates
    operator: "<="
    value: 1.0
    n: 5
```

## Top-level fields

The document must be a mapping with exactly these required keys. Unknown keys
are refused here, inside `applies_to`, and in each limit.

| Key | Shape and meaning |
|---|---|
| `criteria` | Non-empty string identifier; returned as `CriteriaFile.identifier`. |
| `source` | Non-empty string naming the laboratory's written criteria. Its content is retained, not checked against an external document. |
| `applies_to` | Mapping with required `technique` (`LC` or `GC`, case-sensitive) and `detection` (non-empty string). No detection vocabulary is imposed. |
| `limits` | Non-empty list of mappings with the fields below; returned as a tuple of `Criterion` objects. |

## Limit fields

| Key | Shape and meaning |
|---|---|
| `metric` | Required, exact panel metric id from the list below. |
| `operator` | Required string: `>=`, `>`, `<=` or `<`. Quote it in YAML. |
| `value` | Required YAML integer or float with a finite float64 representation; returned as a Python float. Booleans, numeric strings, non-finite values and integer overflow are refused. No metric-specific acceptance range is imposed. |
| `between` | Required for `resolution`, `selectivity` and `peak_to_valley`: a list of exactly two distinct non-empty peak-name strings in caller order. Other metrics accept omission or `null`, and refuse any other value. |
| `n` | Required only for `rsd_replicates`: integer at least two, excluding booleans. Every other metric refuses the key, even `n: null`. |
| `"on"` | Optional list of non-empty string labels; an empty list, omission or `null` becomes an empty tuple. Labels are retained without assigning injections or selecting data. Quote the key: YAML 1.1 reads unquoted `on` as a boolean, which this parser refuses. |

The metric ids are `plate_number`, `resolution`, `symmetry_factor`,
`capacity_factor`, `selectivity`, `signal_to_noise`, `peak_to_valley`,
`peak_height`, `peak_area` and `rsd_replicates`. Their formula ids and sources
are in the [metric register](../SOURCES.md#metric-register); the parser does not
compute any of them. String fields must contain non-whitespace text; they are
retained exactly, without trimming or case normalization. Pair names are compared
exactly. No unit conversion, adjacency, retention order, replicate membership or
matching of `n` to data is inferred.

## Refusals and A2 decisions

The A2 record (2026-10-26) reported an ambiguity in a private M1 example: `n`
appeared on `resolution`, while an inline comment reserved it for replicate
metrics. That brief is not distributed; its original text cannot be checked here.
The implemented decision, inspectable in the parser and tests linked above, is:

- `n` is required for `rsd_replicates` and must be an integer at least two.
  Every other metric refuses the key, including `n: null`. No replicate set or
  aggregation is inferred. A future sequence layer needs explicit replicate identity.
- Pairwise metrics require `between` as two distinct non-empty peak names in
  caller order. Names are preserved exactly; the parser does not decide adjacency
  or retention order. Repetition of the same exact name is refused. Non-pairwise
  metrics keep the existing refusal of a non-null `between`.
- Mapping keys must occur once at every level. YAML merges may supply unique
  keys, but a merge followed by replacement of a key is refused, just like two
  explicit occurrences. The local SafeLoader subclass retains safe construction.
- Every numeric limit must have a finite float64 representation. Booleans,
  non-finite values and integer overflow are refused with `CriteriaError`.
- The laboratory's written `source` remains required. Parsing does not apply
  the criterion, set a limit, or compute a criteria verdict.

These choices resolve the parse ambiguity for this repair. The criteria
package remains parse-only; bounded sequence evaluation is documented in
`docs/sequence-evaluation.md`.
