# Experimental longitudinal QC qualification — 2026-12-17

Private data, derived adapters and full results live outside the repository in `~/Agent/Projects/ChromaMCP/experimental/`; no raw or derived arrays were copied into the repository. The authorization record is `~/Agent/Projects/ChromaMCP/DATASETS.md`.

## Candidate and reproduce

Qualified against review candidate `ad2191fd2098e902abb0eaff2870a223ca55cab4` (ChromaMCP `0.0.1`, schema `1.0`). The prior result on `6fe13efb43cd2c8b9666cf1b3af7afdd983cb828` is preserved under `experimental/results/archive-6fe13ef/`; the `ad2191f` rerun changed only the recorded candidate/environment metadata and last-bit floating-point area values, with identical statuses, flags and baseline limits.

```sh
uv run python ~/Agent/Projects/ChromaMCP/experimental/longitudinal_qualify.py
```

## Dataset and chronology

- Dataset: Zenodo `14001110`, DOI `10.5281/zenodo.14001110`, licence CC-BY-4.0, creators Markus Aigensberger et al. ("Raw data and supporting files for Modular comparison of untargeted metabolomics processing steps").
- Selected series: seven QC-pool injections `QC_001.mzML` ... `QC_007.mzML` paired with sequence source names `003_QC_001.raw` ... `069_QC_007.raw`.
- Chronology evidence: mzML `run startTimeStamp` values are strictly increasing (2022-02-25T15:46:46Z through 2022-02-27T01:31:54Z), and source sequence ordinals are strictly increasing (3, 14, 25, 36, 47, 58, 69). Chronology is derived from the dataset-provided mzML metadata/filenames, not hidden assumptions.
- Integrity: all 7 files (599,093,526 bytes) matched Zenodo MD5; source SHA-256 values are in `experimental/metadata/manifest-14001110.json`. Record metadata is saved as `experimental/metadata/zenodo-14001110.json`.

## Scientific suitability and adapter boundary

Suitable for exercising the longitudinal software workflow on repeated experimental QC-pool injections across one acquisition sequence. Not suitable for analytical-method performance, reference-range establishment, compound identification or native stored-chromatogram qualification.

The source files are `indexedmzML` spectra-only and each contains one `referenceableParamGroupRef` (`CommonInstrumentParams`). ChromaMCP's native reader refuses the indexed wrapper and the bounded released-MSMCP adapter refuses referenceable parameter groups. The external experimental harness transparently expanded that single in-file definition into inline CV terms (all spectra and binary arrays unchanged), reconstructed TIC through released `msmcp==1.0.4` via ChromaMCP's adapter, wrote lossless plain mzML TIC wrappers outside the repository, and verified the native reader reproduced both float64 arrays exactly. These are derived TIC wrappers, not native stored chromatograms.

The explicit peak window was `[17.5, 20.5]` min (indices nearest those times in each wrapper), chosen on the first QC injection for software qualification only. No laboratory acceptance limits, drift limit or void time were supplied by the dataset; none were invented. Acceptance remains `not-evaluated` and drift is `not-requested`.

## Results

Trend reference period: `qc001..qc003`; monitored: `qc004..qc007`. All five series had estimated baselines and zero flagged observations under historical I/MR and WECO rules; all monitored observations remained in-control. Independent recomputation of baseline mean, moving ranges, sigma, 3-sigma limits, individual statuses/sides and WECO run statuses/orders agreed for every series to relative tolerance `1e-12`.

| Series | Baseline mean | I/MR limits | Flagged observations | Acceptance |
| --- | ---: | --- | ---: | --- |
| area | 1.46911e+08 | [1.15592e+08, 1.78229e+08] | 0 | not-evaluated (no limits supplied) |
| height | 9.65447e+08 | [8.94406e+08, 1.03649e+09] | 0 | not-evaluated (no limits supplied) |
| plate | 101751 | [66845.2, 136656] | 0 | not-evaluated (no limits supplied) |
| rt | 18.9034 | [18.883, 18.9238] | 0 | not-evaluated (no limits supplied) |
| symmetry | 1.4333 | [1.09819, 1.7684] | 0 | not-evaluated (no limits supplied) |

## Checksums and artifacts

| Artifact | SHA-256 |
| --- | --- |
| `DATASETS.md` | `fb130dc1841c95a65d74b9a6a0296de070be68b4af373330affa9054e043eb77` |
| `experimental/longitudinal_qualify.py` | `65c6cda327b5c2148a2b3595dfd3fe753876d298255cde6e80d7725649d5cd2d` |
| `experimental/metadata/zenodo-14001110.json` | `c7d10d9bd1a1e96f35a702599e891bf8501e69bb398aaf7a1e8f90e2ba33a653` |
| `experimental/metadata/manifest-14001110.json` | `38a59c4f82bb268b8a2decdabb309555d5b5fe1b894cf69adf41cadef5e84d31` |
| `experimental/results/experimental-longitudinal-qualification.json` | `e0a043ee86ec14b733f759a0459d00e923ca0b94bce50c438d911f539b9529f1` |
| `experimental/results/experimental-longitudinal-qualification.md` | `8d2acd5f9169c9677d7df503a4999fded7aaf191a65575f165f09926593c5ae8` |

Full machine-readable result: `experimental/results/experimental-longitudinal-qualification.json`.

## Boundary

This is software-workflow qualification on experimental reconstructed TIC traces. It does not establish analytical-method performance, reference ranges, chemical identity or native stored-chromatogram parsing. Raw and derived data remain outside the repository.
