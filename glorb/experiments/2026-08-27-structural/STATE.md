# Structural capture record, 2026-08-27–31

The archived run labels identify `.160` as factory 0.14.4-GLORB.1.3 and `.158`
as the then-installed WLED 16.0.1 port with palettes 0–11. The record reports
both lamps switched off after the 2026-08-31 run; these are dated observations,
not the present inventory or state.

## Capture interpretation

The old `hipsim.grids()` reapplied a physical ledmap to logical liveview cells.
It read 21 holes as pixels and omitted raster row 5: the affected `feats`,
`blob` and `hipsim.stats` outputs used 59 scrambled cells. This affects the
pre-fix `structural.log` rows for presets 14, 2, 12 and 13 and the
`hipsearch*.log` scores. The `tartan`, `frizz`, `bh` and `colour_sweep` scripts
and `wledlab.metrics` did not call that function.

The first power summaries used consecutive 22 s windows, or 12 s in the
candidate runner, at different phases of 30–50 s cycles. They are firmware
ABL estimates, not electrical measurements. `structural-remeasure.log` records
alternating reads across 100 s. Its current means are not saved in the
frame-only `captures/struct-pN.json.gz` files. Those files lack the metadata
block present in `captures/verify-pN.json.gz`.

## Recorded observations (2026-08-27)

The record attributes acceptance of presets 1, 3, 4, 5 and 2, and rejection
of 14 ("does not match"), to the owner. It separately reports a 12/12 `make
verify` result without a retained verify log. Sequential-window estimates
were p1 0.79 and p3 1.30; `colour_sweep.log` has p3 0.74 from another run.

`structural-rescore.log` uses the saved captures with the corrected grid
(`cells 80/80`); values below are liveview statistics:

| preset                 | swell tstd / sstd (ref / port)           | act (ref / port) | notes                                                             |
| ---------------------- | ---------------------------------------- | ---------------- | ----------------------------------------------------------------- |
| 1 Colorwaves – Analog. | 0.152/0.163 · 0.195/0.148                | 0.278/0.266      | port mean 0.394 vs 0.507; vhist port skewed dark (bands 0: 29→13) |
| 3 Colorwaves – Sunset  | 0.122/0.120 · 0.139/0.140                | 0.225/0.229      | —                                                                 |
| 4 Running – Atlantica  | 0.092/0.089 · 0.244/0.241                | 0.383/0.381      | —                                                                 |
| 5 Running – Analogous  | 0.095/0.093 · 0.297/0.307                | 0.537/0.556      | —                                                                 |
| 7 Frizzles – Analogous | 0.024/0.031 · 0.195/0.169                | 0.239/0.195      | port fast 0.550 vs 0.345; mean 0.110 vs 0.087                     |
| 9 Frizzles – Fire      | 0.066/0.077 · 0.170/0.156                | 0.237/0.265      | —                                                                 |
| 10 Black Hole – Tert.  | 0.026/0.039 · 0.188/0.237                | 0.212/0.310      | **hue census unmatched** (peak bin 0 vs 3), huespread 65.8/31.4   |
| 11 Black Hole – Sunset | 0.020/0.013 · 0.145/0.132                | 0.210/0.222      | 2026-08-31 `peak_r` 0.53                                          |
| 14, 2, 12, 13          | old rows in `structural.log` are pre-fix | —                | re-captured 2026-08-31 (`captures/struct-pN.json.gz`)             |

The invalid pre-fix p14 row reports factory 18 % black / 21 % full and port
0 % black. Its scrambled population cannot establish the corrected-grid result.

## Structural run (2026-08-31)

`structural-remeasure.log` records a 12-preset sweep. The first structural
comparison reports failures 7, 10, 12 and 14, using vhist 0.25, hue EMD 0.45,
sstd 1.6×, activity 1.4× and current 15 % thresholds. Its recorded values are:

- p1 passes its criteria after the palette readback described below.
- p7 current ratio 1.15, `lit_r` 1.46, with the candidate's `bri 200`.
- p10 hue distance 1.12 and activity ratio 1.46.
- p12 hue distance 0.46; the second run reports 0.37 with no recorded change.
- p14 vhist distance 0.37, sstd ratio 0.43. Factory samples: 20 % below V 0.2,
  21 % above 0.9, peak 0.97; port samples: 0 % below 0.2, 8 % above 0.9,
  peak 0.68. Spatial std: 0.220 / 0.094.

The record reports both lamps off before and after the run.

## Second comparison run (2026-08-31)

The second run reports failures 7, 10, 11 and 14. Its thresholds were selected
using two same-day runs and the structural sweep, not an independent population:

| criterion  | tol  | largest value in selected group (runs 1/2) | comparison group                 |
| ---------- | ---- | ------------------------------------------ | -------------------------------- |
| vhist L1/2 | 0.25 | 0.15 (p2, both runs)                       | 0.36–0.37 (p14)                  |
| hue EMD    | 0.70 | 0.46 (p12 r1; 0.56 vs struct captures)     | 1.10–1.12 (p10)                  |
| sstd_r     | 1.6× | 0.90–1.09 (selected group)                 | 0.43 (p14)                       |
| act_r      | 1.4× | 1.28 (p1 r2)                               | 1.45–1.46 (p10)                  |
| peak_r     | 1.5× | 0.70 (p12)                                 | 0.53 (p11)                       |
| lit_r      | 1.6× | 0.83 (p9)                                  | 1.46–1.48 (p7, over via current) |
| current    | 15 % | 1.03 (p1/p5)                               | 1.15–1.17 (p7)                   |

Recorded hue distances for p2 are 0.28/0.33 between the verify runs and 0.56
against the structural capture; p12 is 0.46/0.37. The activity comparison uses
1.28 versus 1.45. These samples do not establish population-wide noise bounds.

The second run's failures are p7 current 1.17, peak 0.75 and lit 1.48; p10 hue
1.10 and activity 1.45; p11 peak 0.53; p14 vhist 0.36 and sstd 0.43. They
record the historical candidates, not current port verdicts.

The `hipsearch*.log` candidates include `c3` 54/40/70, which clamp to the same
5-bit value and scored 2.23/2.37/2.42 on the scrambled grid. The candidate
floor was 130 with `bri 230`; those scores do not establish an impossibility
of reproducing a brightness distribution.

## Palette readback (2026-08-31)

The record reports `/palette0.json` holding palette4's content while the other
11 files matched their intended bytes. It records restoring palette0 and
reading it back, followed by p1 current ratio 1.02 and an identical hue census.
The earlier p1 capture was overwritten; its census survives in
`structural-rescore.log`.

## Scoring record

The historical scores normalize band shares and activity per lamp. The record
reports zero-order-hold inflation of band 4 by about 50–65 %, liveview rates
17.2/22.6 Hz, and p10/p11 split-half scores within 6 %. It has no corresponding
slow-preset split-half result. Brightness in these scores is `max(RGB)`.

The retired fitted-palette inputs included Fire span 112–224, Tartan ×1.4
without a `g 255` measurement, preset 2 floor 150 versus fitted 130, and
Frizzles preset 7 `bri 200` without a retained selection log. Their sine-dwell
shares came from a model self-check, not an acquisition log. The current
`glorb/mkpalettes.py` copies factory stops instead.
