# AGENTS.md — working rules for this repository

**Scope.** These rules bind any agent or contributor writing code in `janusson/ChromaMCP`. They
exist because this project's value is its *evidence*, not its features: every number it emits has to
be traceable to a named source and a stated tolerance, and nothing it emits may overstate what a
measurement can support.

**Authority when rules conflict:** this file → `SOURCES.md` → `TOLERANCES.md` → recorded maintainer
decisions in the coordination record → an individual task brief. A conflict is a finding to raise,
not a choice to make silently.

---

## 0. Coordination and autonomous maintenance

This file binds every coding agent working in this repository. The engineering practices follow
the sibling MSMCP precedent, with ChromaMCP's scientific-integrity rules preserved.

### Existing work comes first

Before substantial edits:

- inspect the current branch, working tree, recent history, relevant branches, PRs and issues;
- do not overwrite, duplicate or independently reimplement active work;
- preserve unrelated user or agent changes;
- write a short plan for multi-file or risky work;
- use an isolated worktree for substantial parallel work, and sync its own `.venv` before running
  any tool. Confirm `uv run python -c "import chromamcp; print(chromamcp.__file__)"` names that
  worktree's own `src/chromamcp/__init__.py`, not another checkout.

Run the gate on the combined tree after any merge.

### Act, don't only audit

When asked to improve, fix or develop the repository, do worthwhile verified implementation work
rather than stopping at a review or backlog. Reproduce defects where practical, add regression tests,
implement the smallest robust fix, and verify it. A review or audit is appropriate only when
explicitly requested, or when implementation would be unsafe without one.

### Scientific claim discipline

Distinguish measured values, calculations, assumptions, rankings, synthetic qualification evidence,
experimental evidence and unsupported inference. Passing unit or integration tests does not
establish scientific validation or analytical-method performance. Do not strengthen a scientific
claim beyond the evidence recorded in the repository. When prose conflicts with executable
behaviour, investigate and record the discrepancy rather than silently choosing whichever is
convenient. Synthetic data is never described as experimental evidence.

### Stop rule

Do not manufacture work. Stop autonomous improvement when the remaining findings are speculative,
cosmetic, already covered elsewhere, or low expected value. Report the single highest-value remaining
task instead.

### Owner boundaries and task authorization

- Never publish packages, create release tags, deploy, or make external publication claims without
  explicit owner approval.
- Merge to the default branch, push, close superseded PRs, or modify repository/project-management
  state only when the current owner assignment authorizes it. An assignment may authorize a bounded
  sequence of merges, PR closures, dataset use or interoperability edits; it does not authorize
  anything outside that scope.
- Never modify sibling repositories from this assignment, introduce circular dependencies, or
  disclose private implementation details.
- Preserve scientific, security, licensing and publication safeguards even when operational
  restrictions are relaxed for an assignment.

### Unattended and scheduled runs

Every run leaves a concrete artifact: a draft PR, a pushed branch, a verified commit, updated
qualified documentation, or a written finding in the project's existing notes. A status update alone
is not enough. Take the most reasonable reading of the task, record assumptions in the PR/notes, and
continue. When a decision is irreversible or ambiguous, prepare the work, write up the decision, and
stop.

---

## 1. Scientific and data integrity

1. **No uncited formula ships.** Every metric in `src/chromamcp/metrics/` carries a formula id whose
   row exists in `SOURCES.md`. `SOURCES.md` already states the standard: a number without its
   formula's source is a **bug** in this repository, not an incomplete feature. Reason: the product
   claim is "this is the published formula", and that claim dies the first time a formula is
   transcribed from memory.
2. **Never invent a citation.** Transcribe the equation in the source's own wording. Never fabricate
   a clause number, a paragraph reference or an edition year. If the primary text is paywalled or
   unreadable, mark the row `secondary source — primary text not consulted`. Reason: a
   plausible-looking citation is worse than a missing one, because it survives review.
3. **A tolerance is a claim, and it is derived — not chosen.** Tolerances come from the measured
   convergence error of the estimator plus a stated margin, recorded in `TOLERANCES.md`. Reason: a
   tolerance picked by taste encodes the estimator's systematic bias as truth, so a wrong
   implementation passes its own test.
4. **Compare estimator against estimator, never against the generating parameter.** The independent
   expectation route is defined in `TOLERANCES.md`. Reason: a Gaussian whose generating σ implies
   `N = 10 000` does not yield a *measured* `N` of 10 000, and asserting that it does is precisely
   the defect this project exists to expose.
5. **State every convention in the docstring.** Where two conventions exist in the field — noise
   window, baseline model, width-at-height — the docstring names both, says which one this function
   implements, and which one it rejects. Reason: a silent convention choice is invisible to a
   reviewer and is the most common way two labs compute different numbers from the same peak.
6. **Numerics.** `float64` for intensity and time. Missing numeric values are `NaN` inside numeric
   arrays, never `0`; in JSON evidence they are `null` or an explicit `not-evaluated` reason, never
   a reassuring zero. Reason: a zero-filled gap is indistinguishable from a measured zero.
7. **Determinism is a gate, not a preference.** Same input file + same parameters + same versions →
   **byte-identical** serialised output. Pin float formatting in the serializer and test it. The run
   clock lives outside the deterministic provenance block. Reason: the evidence record *is* the
   deliverable, and one that changes between runs is not evidence.
8. **Independent qualification.** New rules or statistic implementations require tests with
   independently calculated expectations or an independent numerical oracle that does not call the
   production implementation. Report which evidence is synthetic and which is experimental.

## 2. Vocabulary this project must not use

The output is evidence a qualified person can review. It asserts nothing more.

- **Banned in code, docstrings, output field names, logs, and any document added here:**
  "validated", "confirmed", "compliant", "audit-ready", "certified", "regulatory-grade",
  "guaranteed".
- **Use instead:** *measured*, *observed*, *inferred*, *flagged*, *not-evaluated*.
- Reason: the tool measures method performance. It cannot assert method validity, confirm an
  identity, or assert compliance — and a stray adjective in a field name becomes a claim in
  someone's SOP.

## 3. Scope boundaries

| In implemented scope (M1–M3) | Out — do not start without a recorded decision |
|---|---|
| mzML chromatogram ingestion (TIC, XIC, BPC) | Additional MCP tools or transports beyond the seven implemented stdio tools |
| Optional bounded adapter to released `msmcp>=1.0.3,<2` for spectrum-derived TIC/BPC/XIC with explicit stored/reconstructed origin | Vendor raw readers, native chromatogramList in the adapter, referenceable parameter-group resolution, or reference to unreleased upstream branches |
| Pure metric functions, each cited and tolerance-stated | Statistical methods outside the approved cited trend rules |
| Criteria-file parsing and bounded M3 sequence evaluation against explicit laboratory criteria | New database infrastructure, automatic outlier removal, inferred replicate identities or instrument control |
| Bounded M3 longitudinal QC over explicit reference periods with cited I/MR, WECO run and OLS drift rules, separate acceptance limits and provenance | Predictive maintenance, automated corrective actions, automatic re-baselining across condition changes, dashboard framework, proprietary database or causal claims |
| Versioned evidence contracts, deterministic serialisation and a small JSON interoperability consumer | Sample-management infrastructure, hosted services, or hidden cross-package coupling |
| Synthetic fixtures with analytic ground truth and documented external-data qualification | Vendor raw-file parsers; committing external datasets |
| A provenance record per result | Instrument control or actuation of any kind |
| | Re-implementing peak detection/integration as a competing feature |
| | Any LLM in the compute path |

Changing that table is a decision for the maintainer, recorded in the coordination record — not an
implementation choice made in a branch.

## 4. Formats

`mzML` only for the native reader. Any other input, including every vendor binary format, is
**refused with an explicit conversion instruction** — never silently degraded. Reason: a refusal is
honest and actionable; a best-effort read of an unparsed format produces numbers that look real.
The optional released-MSMCP adapter and documented external qualification adapters map spectra or
external experimental arrays explicitly, preserving origin, units and source hashes.

## 5. Dependencies

The scaffold ships no unrecorded runtime dependency; tests assert the bounded runtime set. Add one
only with a recorded reason at the point of addition. The runtime set is `numpy`, `pyyaml` and
`mcp`; the optional `interop` extra is `msmcp>=1.0.3,<2`. No peak-detection framework, plotting
library, CLI framework, or database engine. Reason: an unused dependency is not free, and §6 makes
every addition a licensing question as well as a technical one.

## 6. Licence boundary

This repository is MIT. **Chromascope is GPL-3.0.** Read it for ideas; never copy code from it, or
from any other copyleft source, into this tree. If a design is borrowed the borrow is a *concept*,
and the implementation is written here. Reason: one copied function changes the licence of the whole
distribution. External datasets are used only under their recorded licence and are never committed.

## 7. Verification and gate

- The gate is `make check` (`ruff format --check`, `ruff check`, `mypy`, `basedpyright`, `pytest`) —
  the same commands CI runs, so a green local run means what it means on a developer's machine.
- **Report the exact command and its observed output** when claiming the gate passed. Do not report
  confidence, and do not summarise a result you did not see.
- Every new rule of behaviour needs a test that fails without it. The property tests required by
  `TOLERANCES.md` are part of the gate, not optional extras.
- Bound any heavy job: thread caps plus bounded parallelism; never `-n auto`.
- For substantial work, run the gate from a clean checkout and verify the built wheel in an isolated
  environment. Verify documentation examples against the installed package when they claim to run.
- If `git push` fails with `could not read Username`, supply the credential helper explicitly for
  that command: `git -c credential.helper= -c credential.helper='!gh auth git-credential' push origin <branch>`.

## 8. Data and experimental evidence

- **Repository fixtures are synthetic only.** No vendor file, no client or former-employer data, and
  no published dataset inside the fixture suite. Never commit data files.
- Public datasets are used only as recorded in the maintainer's private coordination record
  (`DATASETS.md`), with licence, attribution, acquisition chronology/suitability and checksums
  recorded there. That record is not distributed with this repository. The data stays outside the
  tree; fetch scripts and derived adapters live with the project notes.
- When a dataset is read through an external adapter or a lossless derived wrapper, record the
  source hashes, conversion, units, limitations and the distinction from native mzML
  `chromatogramList` ingestion. Never represent synthetic data as experimental evidence.
- Rerun existing experimental qualification when the underlying measurement code or candidate
  warrants it; report unrun checks explicitly.

## 9. Publication and handoff

- Nothing is published without the maintainer's approval of the exact text where approval is
  required by the assignment. That covers the README, repository description, release notes and
  posts. An accurate status update inside an owner-authorized consolidation/merge is part of that
  assignment; unsupported claims remain prohibited.
- Packages, tags, releases and deployments require explicit owner authorization. Merging or closing
  PRs requires the scope of an owner assignment; nothing in a green gate authorizes a release.
- Keep branches and handoffs clean: `git status --porcelain` empty at handoff, exact candidate SHA
  reported, and verification commands quoted from observed output.

## 10. Interoperability

- Evidence payloads carry `schema_version`; changes to existing fields are additive unless an owner
  decision records a breaking change.
- Units are explicit; missing or incompatible values are `not-evaluated` with a reason, never a
  numeric zero. Durable provenance uses content digests and versioned identities, not process-local
  handles alone.
- Cross-project interfaces are documented against public contracts. Do not import sibling packages
  into the compute path or modify sibling repositories; optional adapters are explicit and bounded.
- Do not map ChromaMCP `flag`/`pass` outcomes onto another project's status vocabulary without
  preserving the domain and reason; statistical control and method acceptance remain separate.

## 11. Completion reporting

When you finish, state concisely:

- what you actually changed;
- the commits, branch/PR and exact candidate SHA involved;
- the tests and checks you actually ran, with exact outcomes;
- checks you did not run and why;
- unresolved risks, scientific limitations or decisions genuinely requiring owner involvement;
- existing work deliberately not duplicated.

Delegated sub-agents are not a verification lane; they share the parent's blind spots. Independent
review remains a separate user-initiated review step.

## 12. When uncertain

- Two rules conflict: raise it, name both, and do not resolve it silently.
- A convention has no citable source: stop and say so. The correct output is a recorded gap, not a
  plausible default.
- An instruction would require inventing a citation, a tolerance or a default: refuse and report.
  Refusing is the correct behaviour here — it is what this repository is for.
