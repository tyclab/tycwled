# GLORB.1.3 effect routines and lamp measurements

## 1. Firmware image and disassembly

The six routines below come from the ESP32-S3 WLED 0.14.4-GLORB.1.3 debug application
`firmware_gma_83_debug.bin`, SHA-256 `888454572bc34beb86e1595e86aef3ff9f477e2f6501201011e91279f29c597a`.
The code references are WLED v0.14.4 `wled00/FX.cpp` and `FX.h`, and the [WLED 16 port](../../usermod/glorb_fx/glorb_fx.cpp).

The ESP-IDF v4.4.3 image has a 24-byte header, chip ID 9 and six segments.

| Segment | Load address | Size       | Region                           |
| ------- | ------------ | ---------- | -------------------------------- |
| 0       | `0x3c160020` | `0x6f1a8`  | DROM, strings and constants      |
| 1       | `0x3fc98d90` | `0x0e48`   | DRAM                             |
| 2       | `0x42000020` | `0x15a914` | IROM, effect code                |
| 3       | `0x3fc99bd8` | `0x6224`   | DRAM                             |
| 4       | `0x40374000` | `0x14d90`  | IRAM, includes `setPixelColorXY` |
| 5       | `0x50000000` | `0x10`     | RTC                              |

[parse_image.py](parse_image.py) splits the image at its segment headers.
[disasm.sh](disasm.sh) maps the IROM bytes at `0x42000020`.
The six instruction listings were decoded with radare2 6.1.8 using its 32-bit Xtensa decoder.
For example, `./disasm.sh 0x4204321c 170` reads the Hiphotic entry from the extracted IROM segment.

The mode table starts at `0x4203ea80`. Its string/function pairs have a 16-byte stride.
These IDs belong to the factory image.

| ID  | Factory metadata                                        | String address | Instruction listing              |
| --- | ------------------------------------------------------- | -------------- | -------------------------------- |
| 189 | `Colorwaves@Speed,Intensity,,,,Sound Reactive;!;!;2vg`  | `0x3c1674ba`   | [0x42042e48](dis_colorwaves.txt) |
| 190 | `Running@Speed,Wave width,,,,Sound Reactive;!;!;g`      | `0x3c167489`   | [0x420433b4](dis_running.txt)    |
| 191 | `Frizzles@X scale,Y scale,Blur,Intensity;!;!;2g`        | `0x3c16745a`   | [0x42043560](dis_frizzles.txt)   |
| 192 | `Black Hole@X scale,Y scale,Intensity,Fade rate;!;!;2g` | `0x3c1673f0`   | [0x420430c0](dis_blackhole.txt)  |
| 193 | `Hiphotic@Speed,Hue variation,X scale,Y scale;!;!;2g`   | `0x3c167426`   | [0x4204321c](dis_hiphotic.txt)   |
| 195 | `Tartan@X scale,Y scale,Sharpness,Speed;!;!;2g`         | `0x3c16738c`   | [0x42043b28](dis_tartan.txt)     |

The other six entries are Static (187, `0x4203df64`), Colorloop (188, `0x4203df90`),
Swirl (194, `0x420436e0`), Pulse Wave (196, `0x42042bf0`), Gradient Flow (197, `0x4203e130`)
and Fold (198, `0x4203e350`). The trailing `g` occurs in the metadata for these 12 modes.
The comparison with about 99 stock entries included `Tartan - Legacy`, whose flags contain `2`.
The modes dispatch through their function pointers. The effects read the configured segment geometry and ledmap.

The following helper names come from instructions and call sites in the debug image.

| Address                                   | Helper or operation                                                                                       |
| ----------------------------------------- | --------------------------------------------------------------------------------------------------------- |
| `0x4203df64`                              | Static fallback                                                                                           |
| `0x4214f340`, `0x4214f384`                | Virtual width and height                                                                                  |
| `0x4203ded8`, `0x4203de90`                | FastLED `sin8` and `sin16`, with tables at `0x3c167ab8` and `0x3c167ac0`                                  |
| `0x4204307c`                              | `beatsin8(bpm, low, high, phase_offset)`. At `0x420430a3` the fourth argument is added to the beat angle. |
| `0x42042bb8`, `0x42042e08` / `0x42152f58` | `beatsin88` and `beatsin16`                                                                               |
| `0x42018ed4`, `0x4214eb50`                | Segment palette wrapper and FastLED lookup, with the current 48-byte palette at `0x3fc9fe80`              |
| `0x4202617c`, `0x42017834`                | Colour blend and segment pixel blend                                                                      |
| `0x42017864`, `0x42011c2c`                | XY pixel addition call paths                                                                              |
| `0x4201741c`, `0x40375538`, `0x403757e8`  | XY read, XY write and one-dimensional write                                                               |
| `0x420194f4`, `0x420195a0`, `0x4201902c`  | Fade, blur and fill                                                                                       |
| `0x420842f4`                              | Millisecond clock used by Black Hole                                                                      |

The segment records are 68 bytes. In `strip` at `0x3fca72a8`, offsets 16, 60 and 128 hold
the matrix flag, the segment array pointer and the current segment ID. Within a segment,
offsets 6/7/8 are speed/intensity/palette, 16/20/24 are the three colour words,
and 29/30 are `custom1`/`custom2`. Byte 31 holds five bits of `custom3` followed by
`check1`, `check2` and `check3`. The 12 bytes at 44/48/52/54 hold `step`, `call`, `aux0` and `aux1`.

## 2. Hiphotic

The factory routine advances its main phase by `(speed >> 6) + 1` per call. The X and Y
increments are `(custom1 >> 5) + 8` and `(custom2 >> 5) + 8`. The nested sines use initial
phases `a/3 + 64` and `a/4`. The division-by-three constant is at `0x4203e914`.
The palette index adds a slow two-beat clock term to the local sine value shifted by
`3 - (intensity >> 6)`. The result is blended with the previous pixel at weight 64.

Factory preset 2 uses `sx 72, ix 14, c1 128, c2 128`. Its local index contribution is 0–31
and the beat term ranges from 0 to 224. Preset 14 uses `sx 52, ix 128, c1 64, c2 190`,
with a local contribution of 0–127 and a beat term of 0–128. These presets also use
different palettes. The original routine uses four controls. The port adds a `Pace` slider
on `custom3`. At 16 its phase factor is 1. [Hiphotic disassembly](dis_hiphotic.txt)

## 3. Black Hole

The factory routine fades by `custom2 >> 4`, draws `(custom1 >> 6) + 2` stars, then blurs by 32.
For star `i` and `t = millis() >> 7` the X phase is `i * (t - 128)` and the Y phase is
`(i & 1 ? 192 : 64) + i * t`, each truncated to eight bits. X uses `(speed >> 5) + 1` beats
per minute across `width/2 … 5*width/2-1` and wraps modulo width. Y uses
`(intensity >> 4) + 1` beats per minute across rows 1 through `height-2`.
The lookup index is `i*63`. At `0x420431d9` the routine passes `mcol = 0` independently of `check1`.
The single star loop runs from `0x4204314b` to `0x4204320d`. [Black Hole disassembly](dis_blackhole.txt)

## 4. Frizzles

Frizzles fades by 8 and draws `(custom2 >> 5) + 1` points, counting `i` down to 1.
The frequencies are `i + (speed >> 5)` on X and `(intensity >> 6) + 8 - i` on Y.
The X coordinate wraps modulo the width. The Y bounds are 1 and `height-2`.
A 12-beat sine selects a linearly blended palette colour at brightness 255.
The blur amount is `(custom1 >> 4) + 4`. [Frizzles disassembly](dis_frizzles.txt)

## 5. Colorwaves

The base duration is `(speed >> 4) + 10`. With sound off, the hue increment is
`beatsin88(113,60,300) * (intensity >> 3) * 10 / 255` using integer division.
With sound on, the routine sets the hue increment to zero and adds the integer part of
`volumeSmth` divided by `12 - (intensity >> 5)` to the duration. Both paths use duration
to advance `step` and `aux0`. The multiplier for `step` is `beatsin88(147,23,60)` and
the multiplier for `aux0` is `beatsin88(400,5,9)`.

Hue advances once per row. The triangle fold at `0x42042f57` spans the full palette.
Brightness advances per pixel, using `beatsin88(203,25*256,40*256)` for the angle increment,
`beatsin88(341,96,224)` for depth and a squared sine for brightness. The pixel blend weight
is 128. [Colorwaves disassembly](dis_colorwaves.txt)

## 6. Running

Running stores the wave phase in `step` and the hue phase in `aux0`. The wave advances by
`(speed >> 6) + 1` with sound off and by `(speed >> 7) + 1` with sound on.
The hue advance starts at `(speed >> 1) + 10`. Sound adds `(uint32_t(volumeSmth) >> 5) & 0x7ff`
to both advances. The 16-bit triangle fold of the hue phase supplies one palette index for
the entire frame. The descending half complements the doubled phase before taking the high byte.

For pixel `i` the sine argument is the low byte of `ap + (i + 1) * x_scale`, where
`x_scale = (intensity >> 2) + 12`. The first addition is at `0x4204348f` and the sine call
is at `0x42043497`. At factory intensity 80, one increment is 32 units, one eighth of a cycle.
The sine blends the palette colour with black. The stored wave phase is `ap`.
[Running disassembly](dis_running.txt)

## 7. Tartan

Tartan fills the segment with black on its first call. Its 3- and 2-beat sines use amplitude
`custom2 + 232`, which gives 360 at `custom2 = 128`. The signed Y offset maps once per frame
from `[-amplitude, amplitude]` into `[0,255]` at `0x42043bde` and the index is stored at `0x42043be1`.
Both passes use this palette index. Position affects brightness through the X and Y sines scaled
by `speed` and `intensity`. The sharpening exponent uses `custom1 >> 6`. The X pass writes
the pixel and the Y pass adds to it. [Tartan disassembly](dis_tartan.txt)

## 8. Sound input

Colorwaves and Running read `volumeSmth` when `check1` is set. Both request usermod ID 32
from `getUMData` at `0x42150ba4`. The fallback at `0x42049f18` uses the segment's sound
simulation option. The usermod manager is at `0x3fca7220` and the simulated data pointer
is cached at `0x3fca11b0`. Both renderers read the float at `u_data[0]` through the array
pointer at offset 8, at `0x42043016–0x42043023` and `0x4204341e–0x42043424` respectively.
The other four factory routines have no call to either audio helper in their instruction listings.

## 9. GLORB usermod

The image contains AudioReactive, HomeKit and GLORB usermods. The GLORB name and `enabled`
key are at `0x3c1672f0` and `0x3c1672e8`. Its vtable at `0x3c1671d8` overrides slots
3, 6 and 7. Slot 3 (`0x42046f34`) accesses JSON state and a remote-control key table at
`0x3c164890`. Slots 6 and 7 (`0x42046fd8` and `0x42046230`) write and read `GLORB.enabled`.
The documented overlay-drawing slot points to the base no-op. HomeKit overrides slots
1, 6, 7 and 11, including HomeSpan initialization at `0x42045a80`.
The image search found no occurrences of `MPU`, `LSM`, `IMU`, `accel`, `gyro` or `gesture`.
The documented vtable entries identify configuration and remote-control handlers.

## 10. LED map

The [factory ledmap](../../factory-0.14.4-GLORB.1.3/ledmap.json) maps 80 of the 120 logical
cells to distinct physical indices in 1–82. Physical indices 0, 21 and 62 do not appear in
the map. The image contains three immediate loads of 21 and six of 62 in the examined code.
The gma_83 scan counted immediate values 80, 82, 83 and 120 at 19, 3, 4 and 67 sites respectively.
The gma_81, sph_81 and sph_83 model strings were absent. These counts do not identify a physical bus length.

In WLED 0.14.4 a mapped read of an out-of-range index returns black and a write is dropped.
WLED 16 renders into a segment buffer before mapping the frame for output. For the port's
two-dimensional reads, writes and additions, `glorb_cellMapped()` checks the engine's mapping
at each access. This matters when the row blur writes a cell that the column blur will read
during the same frame. In the archived liveview sample the 40 logical holes read `#000000` on both lamps.

## 11. Factory palettes and current estimates

The palette table in the private `firmware_gma_83.bin` image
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
The historical Hiphotic comparison recorded a simulated mean-V increase of 6.1% and a liveview
mean-V increase of 5.9%. In a Colorwaves hue census, factory bins 24 and 25 held shares 0.366
and 0.178, with 0.26 at the red end. The port had shares 0.733 and 0.267 in bins 24 and 25.

Black Hole, Frizzles and Tartan call `color_add` (`0x42026220`) with `fast = 0`. When a channel
sum exceeds 255, this path divides each channel sum times 255 by the largest sum, truncating.
The per-channel saturating branch serves a different flag value. On the recorded set of 2,048
original calls, the port helper returned the recorded value 2,048 times and WLED 16's default
ratio-preserving formula returned it 340 times. The private inputs and results are in
`TycVirtualLab-private/glorb-six-effects-20261114/oracle-color-add/`.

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
The private record is `TycVirtualLab-private/glorb-palette-sron-replay-20261114/public-result-draft.json`.
The `input_sha256` field in that record identifies the input file.

## 14 November 2026 renderer comparisons

The original effect instructions and WLED helpers ran in Ghidra's P-code emulator with an
in-memory RGB bus. The other side ran the port's C++ against a host implementation of the
WLED APIs. Both sides received the expanded palette, preset, clock and processed volume.
Each long case covered 4,201 frames through 100.000 scripted seconds. Each frame comparison
covered logical RGB, mapped RGB and 12 bytes of segment state.

| Port source and case                                  | Recorded result                                                                                                                                                                                   | Private records under `TycVirtualLab-private/`                                                  |
| ----------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------- |
| Running, `c20dc6a3…` source SHA-256, p4 SR off/on     | 4,201 frames matched per case. The baseline's first green byte was 14 against original 24 (off) and 23 (on).                                                                                      | `glorb-running-phase-20261114-v3/`, four `*-comparison.json` files and six `capture.json` files |
| `c54b327`, five effects, each with `check1` clear/set | 4,201 frames matched in each of ten cases. A one-bit change in the mapped bus was rejected at frame 2,100 in each case. Only Colorwaves with `check1` set read the supplied volume (4,201 reads). | `glorb-six-effects-20261114/verify-table.json`, `runs/original/` and `runs/host/`               |

The five-effect set used Colorwaves p1, Hiphotic p2, Frizzles p7, Black Hole p11 and Tartan p12.
The older host baseline differed at Frizzles frame 1, pixel 70 blue (225/224), Black Hole frame 2,
pixel 90 red (195/193) and Tartan frame 0, pixel 21 blue (255/254). With palette 0 and source
colour gamma disabled, the separate Black Hole comparison at `ecce15f` differed at frame 0,
pixel 69 blue (1/0) with `check1` clear. The `c54b327` cases passed the 64-frame comparison
for both values of `check1`. [Running input and build records](verify-20261114-running-virtual.log)
