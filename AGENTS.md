# AGENTS.md — rules for `janusson/ChromaMCP`

**Scope.** Numbers must trace to a named source and stated tolerance; nothing may overstate what a
measurement supports. **Conflict authority:** this file → `SOURCES.md` → `TOLERANCES.md` →
recorded maintainer decisions → task brief. Raise conflicts; never choose silently.

## 0. Coordination and autonomous maintenance

**Existing work first.** Inspect branch, tree, history, branches, PRs and issues before edits;
preserve unrelated changes; never duplicate work; plan multi-file work. Use an isolated worktree
with synced `.venv`, confirming
`uv run python -c "import chromamcp; print(chromamcp.__file__)"` names it. Gate after merges.

**Act, don't only audit.** Fix/develop by reproducing defects, adding regression tests and the
smallest robust fix; audit only if requested or unsafe otherwise.

**Scientific claims.** Distinguish measurements, calculations, assumptions, synthetic and
experimental evidence. Tests prove neither validity nor method performance. Never outrun recorded
evidence; record prose/behaviour conflicts; synthetic data is never experimental.

**Stop rule.** Do not manufacture work. Stop at speculative, cosmetic, covered or low-value
findings; report the highest-value next task.

**Owner boundaries.** No publication, tags, deployment or public claims without owner approval.
Push, default-branch merges, PR closures or project-state changes only per assignment. Never
modify sibling repos, add circular dependencies or disclose private details.

**Unattended runs.** Leave an artifact (draft PR, pushed branch, verified commit, qualified docs
or written finding), not just status. Record assumptions; document ambiguous/irreversible
decisions, then stop.

## 1. Scientific and data integrity

1. **No uncited formula ships.** Every metric in `src/chromamcp/metrics/` has a formula id row in
   `SOURCES.md`; a missing row is a bug.
2. **Never invent a citation.** Transcribe source wording; fabricate no clauses, paragraphs or
   edition years. Mark unreadable primary text `secondary source — primary text not consulted`.
3. **Tolerances are derived claims.** Measured estimator convergence plus stated margin in
   `TOLERANCES.md`; chosen tolerances encode estimator bias as truth.
4. **Compare estimator against estimator, never the generating parameter.** Follow the independent
   route in `TOLERANCES.md`; a generating parameter is not a measurement.
5. **State every convention in the docstring:** name alternatives (noise window, baseline,
   width-at-height), the one implemented and the rejected.
6. **Numerics.** `float64` time/intensity. Missing values are array `NaN`; JSON `null` or explicit
   `not-evaluated`, never zero.
7. **Determinism is a gate.** Same file + parameters + versions → byte-identical serialised
   output; pin float formatting and test it; keep the clock outside deterministic provenance.
8. **Independent qualification.** New rules/statistics need independent expectations/oracles that
   do not call production code; distinguish synthetic from experimental evidence.

## 2. Banned vocabulary

Never use in code, docstrings, output fields, logs or docs: "validated", "confirmed", "compliant",
"audit-ready", "certified", "regulatory-grade", "guaranteed". Use *measured*, *observed*,
*inferred*, *flagged*, *not-evaluated*. The tool measures method performance, not validity,
identity or compliance; stray adjectives become SOP claims.

## 3. Scope boundaries

**In scope (M1–M3):** mzML chromatogram ingestion (TIC/XIC/BPC); optional bounded
`msmcp>=1.0.3,<2` adapter for spectrum-derived channels with stored/reconstructed origin; pure
cited metrics; criteria parsing and bounded M3 sequence evaluation; bounded longitudinal QC over
explicit reference periods with cited I/MR, WECO and OLS drift rules, separate acceptance limits
and provenance; versioned deterministic evidence contracts, small JSON consumer, synthetic
analytic fixtures with external-data qualification, provenance per result.

**Out unless the maintainer records a decision:** extra MCP tools/transports; vendor raw readers;
native chromatogramList, referenceable groups or unreleased branches; other statistics; new
databases, auto outlier removal, inferred replicate identities, instrument control; predictive
maintenance, automated corrective/re-baselining, dashboards, proprietary databases, causal claims;
sample-management/hosted infrastructure; hidden coupling; re-implementing peak detection or
integration; any LLM in the compute path.

## 4. Formats

Native input is `mzML` only. All other inputs, including vendor binaries, are **refused with an
explicit conversion instruction** — never degraded. Optional adapters map spectra/external arrays
explicitly, preserving origin, units and hashes.

## 5. Dependencies

No unrecorded runtime dependency; record why when adding one. Runtime: `numpy`, `pyyaml`, `mcp`;
optional `interop`: `msmcp>=1.0.3,<2`. No peak-detection framework, plotting library, CLI
framework or database engine.

## 6. Licence boundary

MIT; **Chromascope is GPL-3.0**. Never copy copyleft code; concepts may be reimplemented.
External datasets need a recorded licence and are never committed.

## 7. Verification and gate

- Gate: `make check` (`ruff format --check`, `ruff check`, `mypy`, `basedpyright`, `pytest`), same
  as CI; report exact command and observed output when claiming a pass.
- Every new behaviour rule needs a test that fails without it; `TOLERANCES.md` property tests are
  part of the gate.
- Bound heavy jobs with thread caps and bounded parallelism; never `-n auto`.
- For substantial work, gate a clean checkout, verify the built wheel in isolation and check doc
  examples against the installed package.
- If `git push` reports `could not read Username`, use
  `git -c credential.helper= -c credential.helper='!gh auth git-credential' push origin <branch>`.

## 8. Data and experimental evidence

- Fixtures are synthetic only: no vendor file, client data or published dataset; never commit data.
- Public datasets require private `DATASETS.md` with licence, attribution, chronology/suitability
  and checksums; keep data outside the tree, scripts in notes.
- Adapters/wrappers record source hashes, conversion, units, limitations, and the distinction from
  native mzML `chromatogramList` ingestion; never present synthetic data as experimental.
- Rerun experimental qualification when measurement code/candidate warrants; report unrun checks.

## 9. Publication and handoff

Publish nothing without maintainer approval of exact text where required (README, repository
description, release notes, posts); accurate authorized merge status updates are allowed. Packages,
tags, releases, deployments, merges/PR closures need explicit authorization; a green gate never
authorizes a release. Leave `git status --porcelain` empty; report the candidate SHA and quote
observed verification.

## 10. Interoperability

Payloads carry `schema_version`; change fields additively unless an owner records a breaking
change. Units are explicit; missing/incompatible values are `not-evaluated` with a reason, never
zero. Durable provenance uses content digests/versioned identities, not process handles. Document
cross-project interfaces against public contracts; never import sibling packages into compute or
modify sibling repositories. Never map `flag`/`pass` onto another status vocabulary without domain
and reason; statistical control and method acceptance stay separate.

## 11. Completion reporting

State: what changed; branch/PR, commits and candidate SHA; checks run with exact outcomes; checks
not run and why; unresolved risks, scientific limitations or owner decisions; work not duplicated.
Subagents share the parent's blind spots and are not a verification lane; independent review
remains user-initiated.

## 12. When uncertain

Two rules conflict: raise both; never resolve silently. No citable source: stop and record the gap,
not a plausible default. An instruction requiring an invented citation, tolerance or default:
refuse and report. Refusal is correct behaviour here.

## Local-first qualification and CI

- Run the documented local tests and checks before integration; hosted CI mirrors them and does not replace local verification.
- Qualification evidence must be tied to the exact candidate commit and the relevant dependency/build versions. Report local verification as local; a missing, skipped or incomplete run is not a pass.
- This is a public repository: eligible free automatic GitHub Actions CI on standard hosted runners is retained for push and pull requests. Do not add paid or larger runners.
- The GitHub Actions additional spending budget is $0. Do not enable paid features or dispatch hosted workflows without explicit owner authorization.
- The automatic `ci.yml` workflow remains enabled with `concurrency` and `cancel-in-progress: true`.
- Workflows keep `concurrency` configured. Build, test and check workflows cancel superseded runs (`cancel-in-progress: true`); release, publish and production-deploy workflows keep `cancel-in-progress: false` and their existing serialization and approval safeguards.
- Never weaken tests, tolerances, scientific-validation requirements, branch protections, rulesets or release safeguards to reduce CI usage.
