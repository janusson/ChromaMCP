# ChromaMCP

> **Status: bounded M1–M3 implementation candidate on `main` (PR #9 merged at `4205be8`); no package release or tag has been published.** The repository contains a working local stdio MCP server for mzML chromatogram ingestion, cited chromatographic metrics, bounded sequence evaluation and bounded longitudinal QC. It is not a released product, and it makes no claim of fitness for a regulated decision or established analytical-method performance.

An MCP server intended to give AI clients chromatographic domain tools for analytical chromatography, including LC-MS, GC-MS and non-MS detector channels stored in mzML — so that a question about a method, a system, or a procedure resolves against a named source and explicit evidence rather than a plausible-sounding paragraph.

## What is implemented

| Capability | Contract |
| --- | --- |
| mzML chromatogram ingestion | Inline PSI-MS chromatogram channels — TIC/XIC/BPC/SIM/SRM, non-MS absorption/emission and ancillary types — with explicit units, retained type terms and source `cvRef`, 32/64-bit float arrays, zlib, one-read source SHA-256; ancillary temperature/pressure/flow-rate traces ingest and summarise only; indexedmzML, vendor formats and unimplemented features are refused with a reason |
| Peak geometry and suitability panel | Explicit linear baseline, three-point parabolic apex with documented fallback, first-crossing widths, cited formulas in `SOURCES.md` and derived fixture bounds in `TOLERANCES.md`; generic peak measurements apply only to channels with `measurement_eligibility.status == "eligible"`, and recognition does not establish detector linearity, quantitation, unit validity, blank/void-time validity or method suitability |
| Criteria contract | Strict YAML parsing for laboratory-supplied limits; no default acceptance limits |
| Bounded sequence evaluation | Explicit injections, peak windows, replicate statistics and pass/flag/not-evaluated verdicts with provenance (`docs/sequence-evaluation.md`) |
| Bounded longitudinal QC | Explicit reference period, individuals/moving-range historical limits, 8-point WECO run rule, retrospective OLS drift slope, separate method acceptance, explicit missing/condition/unit handling (`docs/longitudinal-qc.md`) |
| Optional MSMCP adapter | Spectrum-derived TIC/BPC/XIC through released `msmcp>=1.0.3,<2` with explicit reconstruction origin (`docs/msmcp-interop.md`) |
| Interoperability | Versioned evidence payloads, deterministic provenance, downstream JSON consumer example and public interface comparison (`docs/interoperability.md`, `docs/masspilot-handoff.md`) |

Seven MCP tools are exposed over **stdio only**: `load_chromatogram`, `summarise_chromatogram`, `integrate_peaks`, `compute_suitability`, `assess_sequence`, `trend_qc` and `release_reference`.

## What it is not

- Not an instrument control layer or an automated corrective-action engine.
- Not a system with established fitness for a regulated decision.
- Not a substitute for a qualified person's judgement, the laboratory's own SOPs, or the current controlled text of the standards it references.
- Not a peak picker or a competing integrator: `integrate_peaks` measures caller-supplied windows and detects nothing.
- Not a database, dashboard, hosted service, release package or LLM calculation path.

## Status and evidence boundary

- **Synthetic qualification** is the gate: deterministic synthetic chromatograms, analytic expectations, independent numerical oracles, and an over-the-wire MCP workflow suite.
- **Experimental measurement evidence** is recorded in `notes/experimental-qualification.md` for authorized external datasets kept outside the repository; it documents dataset identifiers, licences, checksums, conventions and limitations. Synthetic data is never presented as experimental evidence.
- **Longitudinal experimental evidence** is recorded in `notes/experimental-longitudinal-qualification.md` for an openly licensed repeated-QC-pool series kept outside the repository; synthetic data is never presented as experimental evidence and raw/derived external data is not committed.
- **No release has been published.** Version `0.0.1` is the package version in this repository, not a release tag.

## Development and verification

```sh
uv sync --extra dev --locked
make check
```

`make check` runs the same gate as CI: `ruff format --check`, `ruff check`, `mypy`, `basedpyright` and `pytest`. Isolated installed-wheel checks and their observed scope are described in `docs/independent-validation.md` and `docs/m1-implemented-contract.md`.

Engineering and maintenance rules live in `AGENTS.md`. Scientific claim limits are governed by `SOURCES.md` and `TOLERANCES.md`.

## Licence

MIT — see [LICENSE](LICENSE).
