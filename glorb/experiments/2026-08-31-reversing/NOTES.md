# GLORB capture records

These tables retain liveview, host and emulator observations with their input boundaries.
The original instruction excerpts use `firmware_gma_83_debug.bin`, SHA-256
`888454572bc34beb86e1595e86aef3ff9f477e2f6501201011e91279f29c597a`.
Effect implementations are in [`glorb_fx.cpp`](../../usermod/glorb_fx/glorb_fx.cpp);
the `dis_*.txt` files beside this record contain the original instruction excerpts.

Sections 1 to 10 of this record, which `glorb_fx.cpp` names as its source (image segments and mode table,
helper addresses, segment record layout, the six routines, sound input, the GLORB usermod, the LED map),
are in `git show a19e41d:glorb/experiments/2026-08-31-reversing/NOTES.md`.

## 11. Factory palettes and current estimates

The palette table in the factory `firmware_gma_83.bin` image
(public in SNRGY's GLORB-WebInstaller, `bin/GLORB_0_14_4-1_3/`)
(SHA-256 `ba2decaae3c39ecb4ae4634c4d361d9f65faff67df4d2d2c87fefa68be4dcc79`)
contains different stops from WLED 16.0.1 for five of the six palettes used by these presets.
For example, the five red stops for Analogous are 3, 23, 67, 142, 255 in the factory image
and 38, 86, 139, 196, 255 in WLED 16.0.1. The port packages the
[factory stops](../../factory-0.14.4-GLORB.1.3/palx.json) in custom palette files 0–5, IDs 200–195.

| Palette    | ID  | Factory stops vs WLED 16.0.1 | Historical liveview statistics, target/reference ratios            |
| ---------- | --- | ---------------------------- | ------------------------------------------------------------------ |
| Atlantica  | 51  | Identical stop bytes         | p4 V-histogram distance 0.02, hue distance 0.06, mean V ratio 1.02 |
| Analogous  | 18  | Different                    | Mean V ratios p1 1.23, p5 1.08, p13 1.02                           |
| Tertiary   | 34  | Different                    | p2 mean V ratio 1.31, saturation difference 0.117                  |
| Sunset     | 13  | Different                    | p3 mean V ratio 1.45, hue distance 1.93                            |
| Fire       | 35  | Different                    | p14 mean V ratio 1.40, V-histogram distance 0.37                   |
| Fairy Reaf | 59  | Different                    | p12 hue distance 0.77                                              |

Each lamp reported its software automatic brightness limiter (ABL) current estimate through
`leds.pwr`. The calculations below use each lamp's liveview channel sum with
`mA = channel_sum * led_mA / 765 + LED_count`. The two calculated columns differ in the
table applied to each channel before summation.

| Preset and lamp | Reported ABL estimate (mA) | Calculation without a table (mA) | Calculation with table 2.8 (mA) |
| --------------- | -------------------------- | -------------------------------- | ------------------------------- |
| p4 factory      | 1012                       | 915                              | 349                             |
| p4 port         | 478                        | 925                              | 359                             |
| p2 factory      | 1274                       | 1177                             | 553                             |
| p2 port         | 750                        | 1231                             | 629                             |

On the historical port, the target/reference ABL ratios for p4, p2 and p9 were
0.473, 0.588 and 0.699 before setting `light.gc` to 1.0, and 1.047, 1.104 and 0.979 afterward.
Electrical current was not sampled. The present GLORB image uses source gamma.
The [fleet colour contract](../../../fleet/colour-contract.md) gives the configured table and its placement.

## 12. Colour and pixel helpers

The original `nscale8x3` at `0x4214ea48` computes `(v * (scale + 1)) >> 8`.
The row and column blur helpers at `0x420178e4` and `0x42017a20` use `keep = 255 - amount`,
`seep = amount >> 1` and a saturating byte add at `0x4214ea14`. For fade, the non-video path
at `0x4214fff4` uses `(v * (256 - fadeBy)) >> 8`. The original `color_blend` returns
the endpoints at weights 0 and 255 and otherwise weights the channels by `255-blend` and `blend`.
WLED 16.0.1 differs: `fast_color_scale` (`wled00/colors.h:96`) computes `(v * scale) >> 8`, `color_blend`
(`wled00/colors.cpp:20`) weights the channels by `256-blend` and `blend+1`, and its trig helpers are `sin8_t` and
`sin16_t` (`wled00/fcn_declare.h:561-563`), not FastLED's `sin8_C` and `sin16_C`. `glorb_fx.cpp` carries the
original helpers.
The historical Hiphotic comparison recorded a simulated mean-V increase of 6.1% and a liveview
mean-V increase of 5.9%. In a Colorwaves hue census, factory bins 24 and 25 held shares 0.366
and 0.178, with 0.26 at the red end. The port had shares 0.733 and 0.267 in bins 24 and 25.

Black Hole, Frizzles and Tartan call `color_add` (`0x42026220`) with `fast = 0`. When a channel
sum exceeds 255, this path divides each channel sum times 255 by the largest sum, truncating.
The per-channel saturating branch serves a different flag value. On the recorded set of 2,048
original calls, the port helper returned the recorded value 2,048 times and WLED 16's default
ratio-preserving formula returned it 340 times ([summary](verify-20261114-six-effects-virtual.log)).
The oracle's inputs are in private storage.

## 13. Black Hole liveview and hardware sweeps

During a 100-second p11 window the factory's brightest cell occupied rows 0 through 5
with frequencies 0.000, 0.241, 0.236, 0.234, 0.289, 0.000. Columns 9–11 had frequencies
0.099, 0.093 and 0.098. The offline calculation paired with that record gave row frequencies
0.000, 0.288, 0.202, 0.218, 0.292, 0.000 and column frequencies 0.091, 0.102, 0.114.
These are occupancy frequencies over the window. They discard the time order of the positions.

In the recorded p11 comparison, both segments used `sx 210, ix 50, c1 40, c2 20, c3 16`,
brightness 255, `o1 false`, 20 × 6, grouping 1 and spacing 0. Frequent brightest-cell
values were `#ce4f00` and `#cd0000` on the factory lamp and `#cd5000` and `#cf0000` on
the port. The peak ratio was 1.01. An alternative that treated the phase as a timebase
yielded a p10 lit-cell ratio of 0.39. Other recorded windows gave Frizzles–Fire lit and
mean-V ratios of 1.11 with blur 15, and Black Hole–Sunset ratios of at least 1.20 with blur 32.
Running, Tartan, Colorwaves and Hiphotic had lit ratios of 1.00 and mean-V ratios near 1.00
in that comparison. A separate p11 count gave 20.25 reference and 16.6 target with an
unspecified sampling stride.

The following means use every fifth reference and target liveview frame with
`max(R,G,B)/255 > 0.05`. Each private capture is identified by the first 12 hex digits
of its SHA-256. The columns count logical cells per frame.

| Capture pair             | p11 ref / target | p10 ref / target | Capture SHA-256 prefixes, p11 / p10 |
| ------------------------ | ---------------- | ---------------- | ----------------------------------- |
| 31 Aug, factory palettes | 19.76 / 21.45    | 37.39 / 38.24    | `50f35d1679c5` / `fdc65203a184`     |
| 31 Aug, final run        | 20.09 / 25.94    | 37.18 / 44.96    | `ea777eefbea8` / `90ba613e7fa4`     |
| 1 Sep                    | 20.08 / 16.56    | 37.21 / 14.26    | `a57594b5f057` / `5596a6067c2c`     |

Sampling every third reference frame in the 1 September pair instead gives p11 20.16 lit
cells and p10 36.93. Their mean values of `max(R,G,B)/255` are 0.247 and 0.252, calculated
within the lit cells of each frame before averaging across frames.

The dated [hardware sweep table](../acceptance.md) reports results for liveview metrics and
the firmware's ABL estimates. For the sweep assigned to `5b2e901`, the Black Hole lit ratios
were 1.00/0.99 and the mean-V ratios 0.99/0.99. Preset 11 had a 2.593 s target stream gap
and passed on a separate window. The final sweep is recorded as 12/12 on `7eb5f31`.
The 12 private `captures/gate-final/verify-pN.json` files retain its frame data.
The image identity and individual ABL polls are absent from those files.

## 14 November 2026 palette comparisons

The offline S3 model runs the original debug app and a WLED 16 fleet build with
substituted hardware APIs and injected processed volume. The Running comparison
observes the software driver buffer. With the earlier lookup code, callbacks 0–4
agreed and callbacks 5–7 differed at 40 blue-channel bytes each. The two 48-byte palettes,
phase and supplied volume agreed. At frame 5, index 2 and brightness 255, the original
returned `0x001d73` and the port `0x001d72`. The corrected lookup yielded zero differences
across eight paired 360-byte buffers. The two planned 4,401-frame runs ended after 525 original
and 737 candidate frames. Separate 45-second boots without guest overrides waited in PHY
initialization for a SAR2 conversion. [Recorded S3 comparison](verify-20261114-palette-virtual.log)

The original `ColorFromPalette` (`0x4214eb50`) truncates the `256-f` and `f+1` products
separately. Brightness 1–254 uses a factor of `brightness+2`, with separate cases for 0 and 255.
Direct `LINEARBLEND_NOWRAP` scales the index by 240/256, while the Segment nonwrap lookup
at `0x42018ed4` uses 241/256. On the four recorded palettes the compiled helper matched
21,504 original palette calls across 256 indices, brightness 0/1/2/127/253/254/255 and
three blend modes. The Segment wrapper matched 6,240 calls on nonzero RGB palettes at length
120, across byte and wider indices, mapping and wrap flags, paletteBlend 0/3 and brightness 1/254/255. Private
results are in `TycVirtualLab-private/glorb-palette-oracle-20261114/{comparison,wrapper-comparison}.json`.

With the palette source at `a300280`, the host replay retained the 48 short effect frames
and 4,201 SR-off Running frames. The separate SR-on replay compared all 4,201 original and
host frames, logical and mapped RGB plus segment state, with 4,201 processed-volume reads.
[Recorded SR-on replay](verify-20261114-palette-sron-host.json): its `input_file_sha256` field identifies the input file.

## 14 November 2026 renderer comparisons

The original effect instructions and WLED helpers ran in Ghidra's P-code emulator with an
in-memory RGB bus. The other side ran the port's C++ against a host implementation of the
WLED APIs. Both sides received the expanded palette, preset, clock and processed volume.
Each long case covered 4,201 frames through 100.000 scripted seconds. Each frame comparison
covered logical RGB, mapped RGB and 12 bytes of segment state.

| Port source and case                                  | Recorded result                                                                                                                                                                                   | Summary here; private records under `TycVirtualLab-private/`                                                                                          |
| ----------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------- |
| Running, `c20dc6a3…` source SHA-256, p4 SR off/on     | 4,201 frames matched per case. The baseline's first green byte was 14 against original 24 (off) and 23 (on).                                                                                      | [Summary](verify-20261114-running-virtual-long.json); `glorb-running-phase-20261114-v3/`, four `*-comparison.json` files and six `capture.json` files |
| `c54b327`, five effects, each with `check1` clear/set | 4,201 frames matched in each of ten cases. A one-bit change in the mapped bus was rejected at frame 2,100 in each case. Only Colorwaves with `check1` set read the supplied volume (4,201 reads). | [Summary](verify-20261114-six-effects-virtual.log); `glorb-six-effects-20261114/verify-table.json`, `runs/original/` and `runs/host/`                 |

The five-effect set used Colorwaves p1, Hiphotic p2, Frizzles p7, Black Hole p11 and Tartan p12.
The older host baseline differed at Frizzles frame 1, pixel 70 blue (225/224), Black Hole frame 2,
pixel 90 red (195/193) and Tartan frame 0, pixel 21 blue (255/254). With palette 0 and source
colour gamma disabled, the separate Black Hole comparison at `ecce15f` differed at frame 0,
pixel 69 blue (1/0) with `check1` clear. The `c54b327` cases passed the 64-frame comparison
for both values of `check1`. [Running input and build records](verify-20261114-running-virtual.log)
