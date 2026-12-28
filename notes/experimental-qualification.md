# Experimental chromatographic qualification — 2026-12-17

Private data and full workflow live outside the repository in
`~/Agent/Projects/ChromaMCP/experimental/`; raw arrays were not copied into the
repository. The authorization record is `~/Agent/Projects/ChromaMCP/DATASETS.md`
(maintainer approval, 2026-12-17).

## Reproduce

Latest rerun on review candidate `ad2191fd2098e902abb0eaff2870a223ca55cab4`
(generated_at_utc `2026-12-27T03:06:16Z`):

```sh
uv run python ~/Agent/Projects/ChromaMCP/experimental/qualify.py
```

The script verifies every input against the Zenodo MD5 and saved SHA-256
manifest, parses the experimental traces with explicit external adapters,
computes ChromaMCP metrics and an independent same-convention reference route,
and writes:

- `experimental/results/experimental-qualification.json` — full inputs, hashes,
  parameters, reference calculations, results and findings
- `experimental/results/experimental-qualification.md` — human-readable report

The rerun verified 109 downloaded files (84,228,681 bytes), reproduced the same
findings (`F-EXP-01` pass/reference agreement, explicit completeness/unavailable
metric findings), and preserved the previous candidate runs in
`experimental/results/archive-501448a/` and
`experimental/results/archive-6fe13ef/`. The earlier run on `6fe13ef` had result
hashes `74dbfaa6…` (JSON) and `70bc9f73…` (Markdown); the run on `501448a` had
`892369de…` and `4bb9e399…`. Relative to the `6fe13ef` archived run, the
`ad2191f` rerun differs only in floating-point last-bit area values (the
candidate includes the later peak-area endpoint-arithmetic correction) and
recorded commit/environment metadata; the same agreement findings hold.

Checksums for the latest run recorded in this note:

| Artifact | SHA-256 |
|---|---|
| `DATASETS.md` | `fb130dc1841c95a65d74b9a6a0296de070be68b4af373330affa9054e043eb77` |
| `experimental/fetch_datasets.py` | `9eec1bddbb0210e1f9983eb721818330e0961b42175d878f8f7d3e8752690910` |
| `experimental/qualify.py` | `941c6d8a4cea890b30abe1b8bd133f5959992b9c050fb273acecbf0016bbcf14` |
| `experimental/metadata/manifest.json` | `87609986165121325ee44069537d58fad6a68a99fbf2cd97ad6f2e467fa0ff1d` |
| `experimental/results/experimental-qualification.json` | `211ed2452775a4c6ff9293b2cc406dd1183dd3b7b8f67593bfafc0abaeadf424` |
| `experimental/results/experimental-qualification.md` | `f40566fb5ffbffff9902029a4e46edbcbe990a708a5c1b8f40ea1910ba5fe8c7` |

## Authorized inputs and integrity

109 downloaded files (84,228,681 bytes) matched Zenodo record MD5 and the saved
manifest SHA-256.

| Record | DOI | Licence | Role |
|---|---|---|---|
| 10941441 | 10.5281/zenodo.10941441 | CC-BY-4.0 | 8 HPLC-UV CSV traces (4 samples in duplicate), peaks report, quantification workbook; Jasco LC-4000, 0.00083333 min sampling |
| 24364453 | 10.5281/zenodo.24364453 | CC-BY-4.0 | 48 Shimadzu SEC-HPLC raw `.lcd` + processed `.txt` pairs (Ch1 230 nm, 500 ms interval, 0.00833 min sampling), LabSolutions peak tables |
| 20729183 | 10.5281/zenodo.20729183 | CC-BY-SA-4.0 | 2 experimental LC-MS `indexedmzML` files (931 spectra each, no chromatogramList) |

## Conventions and reference route

ChromaMCP metric computations used: explicit window endpoint samples, linear
baseline through those endpoints (unless a sensitivity row names another
baseline), three-point parabolic apex on the baseline-subtracted trace with the
documented discrete fallback, first-crossing linear-interpolated widths,
trapezoidal area in intensity-label·min, and literal registered equations.
The independent reference route used a centered-coordinate parabolic fit,
bisection on the piecewise-linear crossing brackets, `math.fsum` trapezoids and
literal formulas; it does not call the production geometry or metric functions.

## Results

Software correctness on experimental arrays: ChromaMCP and the independent
same-convention route agreed to floating-point scale in every measured window:

- 24364453: 271 peaks; max relative differences `apex_time 2.4e-15`,
  `height 4.2e-15`, `half_width 5.3e-14`, `five_width 3.3e-14`,
  `plate_number 1.1e-13`, `symmetry_factor 5.0e-14`, `peak_area 9.7e-16`;
  224 consecutive-pair resolutions max relative difference `2.4e-14`.
- 10941441: 8 representative main peaks; max relative differences
  `apex_time 0`, `height 7.9e-16`, `half_width 3.4e-14`,
  `plate_number 6.8e-14`, `symmetry_factor 1.9e-14`, `peak_area 0`.
- Derived lossless mzML wrappers for one trace from each HPLC dataset were read
  by `read_chromatograms` with exact time/intensity arrays and identical metrics.
- No reproducible ChromaMCP numerical defect was observed on the tested
  experimental traces.

Representative measured peaks (linear baseline through local minima +/-0.30 min
for 10941441; vendor I/F boundaries for 24364453):

- 10941441 main peaks: `N` 19,450–84,985, `A` 0.936–1.408, baseline endpoint
  spans 0.234%–3.888% of peak height, descriptive robust first-difference SD
  15.7–40.9 counts.
- 24364453 High Aff peak 5: `N=12770.0`, `A=1.354`, `area=179222.0`;
  vendor relative differences tR `4.8e-6`, height `9.4e-4`, N `1.9e-2`,
  tailing `2.0e-3`, area after `/60` `9.4e-3`.
- 24364453 High Aff peak 6 (broad tailing): `N=4355.9`, `A=1.811`.
- Partial pair 24364453 B0702 V1 peak4/peak5: `Rs=1.505` (reference `1.505`,
  vendor `1.462`); `p/v=1.823` vs reference `1.823` using an explicit constant
  baseline at the valley (outer linear baseline reduced to valley time).
- Vendor plate/tailing/tR agree closely on well-behaved peaks. Vendor Area is
  about 60× ChromaMCP area on matched strong peaks (response×seconds vs
  response×minutes convention). Large vendor-vs-matched-window differences
  cluster on overlapping, weak or asymmetric peaks where vendor integration
  events/baselines are not the explicit endpoint line; this is convention
  mismatch, not a ChromaMCP estimator defect.

Duplicate 10941441 runs (`bis`; n=2, not a precision claim) show much larger
run variability than software disagreement: area %RSD 20.9–90.5, height %RSD
18.3–71.2 across the four sample pairs.

Sensitivity:

- Sampling density (fixed baseline): decimating 10941441 by 16× (dt 0.00083 →
  0.01333 min) changed N by 0.63% and area by `7.4e-5`; decimating 24364453 by
  8× (0.00833 → 0.06667 min) changed N by 2.64% and A by 1.26%.
- Integration boundaries: varying the 10941441 H. pluvialis main-peak window
  changed area by up to 62.9% and N by up to 47%; varying the 24364453 High Aff
  peak 5 window changed area by up to 18.1% and N by up to 9.7%.
- Baseline choice: on the sloping 10941441 H. pluvialis baseline, explicit zero
  baseline changed area by 6.1% and N by 2.1%; on the nearly flat 24364453 main
  peak, baseline choice changed area by up to 1.3% and N by 0.26%.

## Unsupported conditions, missing observations and unavailable metrics

- 20729183 experimental mzML is `indexedmzML` with `spectrumList count=931` and
  no `chromatogramList`; the reader refuses the wrapper with the documented
  conversion message. Even unwrapped, this record contains spectra only, not
  inline chromatogram channels.
- Raw `.lcd` (24364453), processed `.txt` (24364453) and CSV (10941441) are
  outside the M1 mzML reader subset and are refused explicitly; the workflow
  used documented external adapters and verified lossless derived mzML wrappers.
- 10941441 Peaks Report contains `EN1` and `EN1 bis` rows but the record has no
  corresponding CSV trace files; recorded as missing, not inferred.
- 24364453 `ID251008_PBS_after_1.txt` Ch1 has zero peaks; recorded explicitly.
- `capacity_factor` and `selectivity` are `not-evaluated`: no defensible void
  time `t0` is supplied by the datasets and none was inferred.
- `signal_to_noise` is `not-evaluated`: no verified blank at the expected
  retention time is supplied; no blank or noise default was invented.

## Boundary

This is software-correctness, estimator-agreement and sensitivity evidence on
selected experimental traces. It is not measurement uncertainty, laboratory
method performance, or method-acceptance evidence. Synthetic qualification
gates remain unchanged; on review candidate `ad2191f`, `make check` passed 400
tests on macOS.
