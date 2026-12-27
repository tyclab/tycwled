# Colour contract

[`colour-contract.json`](colour-contract.json) says what a written colour value means on each lamp family and where
the family's curve acts. A lamp's curve belongs here: a README or a comment links to this page and states none of
its own. It records what the lamps run and chooses nothing: which curve they run is the owner's open decision (last
section).

Read it before you state or change anything about colour values, gamma, palettes, GIFs, or what a lamp does with a
byte. The file is JSON because every test, overlay and bundle table here is read with Python's standard library, and
`wledlab.py` may use nothing else. Every table below is generated from it
(`python3 fleet/check_colour_contract.py --page` writes them, `make lint` pads them), and
`tests/test_colour_contract.py` fails when a table and the file differ. This page adds no fact about a lamp.

## Words

Each word has one meaning. A sentence about a colour says which value it means.

<!-- words: generated -->

| word               | its one meaning                                                                                                                                                                                                                                                                                                                                                                                                                  |
| ------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| written value      | the 0 to 255 number of one colour channel in a file, a preset, a palette, a cfg or an API call                                                                                                                                                                                                                                                                                                                                   |
| duty               | a computed 8-bit channel value before master brightness and current limiting; this contract does not measure optical output                                                                                                                                                                                                                                                                                                      |
| drawn value        | what curtain/squid/draw.js or usermods/tycstation_fx/tycstation_core.h computes for a look, before any table. As the code stands, every family gives a drawn value the duty that table 2.8 makes of it                                                                                                                                                                                                                           |
| table G            | WLED's forward table for the exponent G (curves): table 2.8, table 2.2                                                                                                                                                                                                                                                                                                                                                           |
| inverse of table G | a table from a duty towards a written value. WLED's own (`int(((d - 0.5) / 255) ** (1 / G) * 255 + 0.5)` for a duty d above 0, WLED v16.0.1 wled00/colors.cpp:657) is approximate: table G of its result is often one less than the duty (table 2.8: 5 gives 60, which table 2.8 makes 4; 128 gives 199, which it makes 127). wledlab.py's ginv() is another: the lowest written value whose table 2.8 value is nearest the duty |
| sRGB decode        | the IEC 61966-2-1 curve from a screen value to light (curves)                                                                                                                                                                                                                                                                                                                                                                    |
| output table       | the table a lamp puts on every pixel of its finished frame. It is on when light.gc.col is not 1 and the image does not put the table on the source; its exponent is light.gc.val. In a family's rows it is the curve of effect-pixel, builtin-palette and gif where they act at the output                                                                                                                                       |
| setting            | light.gc.bri, light.gc.col and light.gc.val as /json/cfg reads them. col is a switch (1 is off, any other number on), val the exponent, bri the same switch for the master brightness. WLED writes col and bri back as 1 or as val (cfg.cpp:1073-1075): a cfg file that sets another number never reads back as written                                                                                                          |
| bus bytes          | the bytes on the data line, after the master brightness and the current limiter                                                                                                                                                                                                                                                                                                                                                  |
| pale               | the lowest channel is at least half the highest. Say in which values: the lightshow tests duty, mkgifs.py tests drawn values, and the two differ: under the power 2.8 without rounding a drawn ratio of 0.5 is 0.144 in duty, and the table rounds (drawn 128 and 64 are duty 37 and 5, ratio 0.135)                                                                                                                             |
| sender             | what sends a realtime stream to a lamp                                                                                                                                                                                                                                                                                                                                                                                           |

<!-- words: end -->

These words have meant two things in these repositories. Write what is meant:

<!-- not-alone: generated -->

| not alone             | instead                                                                                                                   |
| --------------------- | ------------------------------------------------------------------------------------------------------------------------- |
| "the lamp's gamma"    | say the setting (light.gc.col, light.gc.val) or the output table: a GLORB's setting reads 2.8 and its output has no table |
| "gamma off"           | say which: light.gc.col 1 (no output table, the inverse table still built from light.gc.val), or both at 1                |
| "encoded for gamma G" | say what the file holds: drawn values, table G of them, or the inverse of table G of them                                 |
| "decode"              | say which curve and which way: the sRGB decode, or the inverse of table G                                                 |
| "as drawn"            | say what acts next: the file holds drawn values and the output table acts, or no curve acts                               |
| "as sent"             | say that no curve acts, and whether the master brightness does                                                            |
| "linear"              | say what is meant: light proportional to the value, no table applied, or straight interpolation                           |
| "wire"                | say duty for the value before the master brightness and the current limiter, bus bytes for the value after them           |
| "source"              | say at the source for where a curve acts, sender for what sends a stream                                                  |

<!-- not-alone: end -->

## Curves

<!-- curves: generated -->

| curve         | formula                                                                                             | what it is                                                                                                                                                              |
| ------------- | --------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `none`        | `v`                                                                                                 | the duty is the written value                                                                                                                                           |
| `table-G`     | `int((v / 255) ** G * 255 + 0.5)`                                                                   | WLED's table for an exponent G, which is light.gc.val (WLED v16.0.1 wled00/colors.cpp:652-662, calcGammaTable; cfg.cpp:521-533)                                         |
| `srgb-decode` | `int((c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4) * 255 + 0.5)` with `c = v / 255` | IEC 61966-2-1, from a screen value to light. No lamp family applies it. It is listed because a screen does: a colour taken from a screen or a website is a screen value |

<!-- curves: end -->

A formula is arithmetic in Python's notation over the written value `v` (`curves_read`). What each curve makes of the
same written values, as duty; the written values are 0 and 255, three between, and for each table the lowest and the
highest value at which rounding the table and cutting it off differ (`vectors_chosen`):

<!-- vectors: generated -->

| written value | 0   | 15  | 24  | 28  | 64  | 128 | 252 | 254 | 255 |
| ------------- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `none`        | 0   | 15  | 24  | 28  | 64  | 128 | 252 | 254 | 255 |
| `table-2.8`   | 0   | 0   | 0   | 1   | 5   | 37  | 247 | 252 | 255 |
| `table-2.2`   | 0   | 1   | 1   | 2   | 12  | 56  | 248 | 253 | 255 |
| `srgb-decode` | 0   | 1   | 2   | 3   | 13  | 55  | 248 | 253 | 255 |

<!-- vectors: end -->

0 and 255 are the same after every curve. No written value between them is.

## Families

What each family's lamps hold in `/json/cfg`, what their image reports in `/json/info`, and the exponent of the table
on their output (– where the output has none).

<!-- families: generated -->

| family               | lamps                                     | `light.gc` bri / col / val | `if.live` no-gc / maxbri | set by no cfg file here                                                           | `/json/info`                                                                             | output table |
| -------------------- | ----------------------------------------- | -------------------------- | ------------------------ | --------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------- | ------------ |
| `curtain-couch-moon` | TycCurtain, TycCouch, TycMoon, TycKitchen | 1 / 2.8 / 2.8              | true / true              | –                                                                                 | `product` "FOSS", no `gamma`                                                             | 2.8          |
| `exoy`               | TycDodecaLinks, TycDodecaRechts           | 1 / 2.8 / 2.8              | true / true              | `if.live.no-gc`                                                                   | `product` "exoy_domraem", no `gamma`, `exoy_output` "original-direct" or absent by image | 2.8          |
| `glorb`              | TycGlorbLinks, TycGlorbRechts             | 1 / 2.8 / 2.8              | true / true              | `if.live.maxbri`                                                                  | `product` "FOSS", `gamma` "source-0.14.4"                                                | –            |
| `cube`               | TycCube                                   | 1 / 1 / 2.8                | true / false             | `light.gc.bri`, `light.gc.col`, `light.gc.val`, `if.live.no-gc`, `if.live.maxbri` | `product` "cube_gl015", no `gamma`                                                       | –            |

<!-- families: end -->

A key under "set by no cfg file here" is what a GET of the lamp read on the date the file names (`unpinned_read`): no
rollout from this repository writes it. `tests/test_colour_contract.py` compares every other key with the cfg files
each lamp gets. The spares' overlays (`fleet/overlays/spare*.json`) belong to no family: they reach no lamp and set
none of these keys.

## Where the curve acts

<!-- acts: generated -->

| where          | what it means                                                                                                                                                                                                                                                                                                                                                                                                           |
| -------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| at the output  | on every pixel of the finished frame, in show() (WLED v16.0.1 wled00/FX_fcn.cpp:1713 and 1723-1724)                                                                                                                                                                                                                                                                                                                     |
| at the source  | on the value when it enters the frame: a segment colour at each draw, a per-LED colour when it is written, a palette file at load, the usermod at each pixel it writes. Effects then blend values that already carry the curve                                                                                                                                                                                          |
| no curve       | no curve: the duty is the written value                                                                                                                                                                                                                                                                                                                                                                                 |
| after the duty | Ordinary WLED output applies master brightness and current limiting; vendor-direct paths use the family notes (WLED v16.0.1 wled00/bus_manager.cpp:276; the GLORB build `(v * (bri + 1)) >> 8`, glorb/patches/glorb-output-stage.patch). The rows hold at segment opacity 255: below it WLED 16.0.1 puts the inverse table on the opacity where light.gc.col is not 1 (wled00/FX_fcn.cpp:1456; not in the GLORB build). |

<!-- acts: end -->

Per family and kind of content. The duty of a cell for the written values above is its curve's row in the table of
Curves; the file's rows name the curve and carry no copy of it.

<!-- classes: generated -->

| content           | what it is                                                                                                                                                                            | `curtain-couch-moon`    | `exoy`                  | `glorb`                 | `cube`                  |
| ----------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------- | ----------------------- | ----------------------- | ----------------------- |
| `effect-pixel`    | a pixel a stock WLED effect computes itself                                                                                                                                           | table 2.8 at the output | table 2.8 at the output | no curve                | no curve                |
| `builtin-palette` | a colour of one of WLED's built-in palettes; WLED 16.0.1 stores them for an output table of 2.2 (wled00/palettes.cpp:7-10)                                                            | table 2.8 at the output | table 2.8 at the output | no curve                | no curve                |
| `custom-palette`  | a stop of a custom palette file (paletteN.json)                                                                                                                                       | table 2.8 at the output | table 2.8 at the output | table 2.8 at the source | no curve                |
| `segment-colour`  | a segment colour slot (col in a preset or an API call, a colour picked in WLED or in Home Assistant), a palette built from the slots (2 to 5), and a per-LED colour of an API i write | table 2.8 at the output | table 2.8 at the output | table 2.8 at the source | no curve                |
| `gif`             | a pixel of a GIF that the Image effect plays                                                                                                                                          | table 2.8 at the output | table 2.8 at the output | no curve                | no curve                |
| `vendor-effect`   | a pixel of one of the family's own effects, ported from its original firmware                                                                                                         | –                       | no curve                | no curve                | no curve                |
| `realtime`        | a pixel of a realtime stream (DDP, E1.31, Art-Net)                                                                                                                                    | no curve                | no curve                | no curve                | no curve                |
| `squid-usermod`   | a drawn value of tycstation_fx: a pixel of Squid Arms, Squid Skin or Squid Plankton, or a stop of the TycStation palette                                                              | table 2.8 at the output | table 2.8 at the output | table 2.8 at the source | table 2.8 at the source |

<!-- classes: end -->

What follows the duty, and where a row does not hold:

<!-- notes: generated -->

| family               | content          | note                                                                                                                                                                                                                                                                                                   |
| -------------------- | ---------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `curtain-couch-moon` | `effect-pixel`   | 16 lines of WLED 16.0.1's FX.cpp put WLED's inverse table on a value first; the output table then gives a duty near that value, not always the value itself (glossary, inverse of table G)                                                                                                             |
| `curtain-couch-moon` | `realtime`       | the master brightness is 255 while the stream plays (if.live.maxbri true; WLED v16.0.1 wled00/udp.cpp:437)                                                                                                                                                                                             |
| `curtain-couch-moon` | `realtime`       | with if.live.no-gc false the output table acts on the stream too                                                                                                                                                                                                                                       |
| `exoy`               | `effect-pixel`   | 16 lines of WLED 16.0.1's FX.cpp put WLED's inverse table on a value first; the output table then gives a duty near that value, not always the value itself (glossary, inverse of table G)                                                                                                             |
| `exoy`               | `realtime`       | the master brightness is 255 while the stream plays (if.live.maxbri true)                                                                                                                                                                                                                              |
| `exoy`               | `realtime`       | with if.live.no-gc false the output table acts on the stream too                                                                                                                                                                                                                                       |
| `exoy`               | `vendor-effect`  | image with `exoy_output` "original-direct" (`um.Exoy.orig_limit` true): the Exoy effects' pixels are the original firmware's bus bytes: WLED puts neither its table nor its brightness on them, and its current limiter still caps them. The cfg files here set orig_limit true and ask for this image |
| `exoy`               | `vendor-effect`  | image with `exoy_output` absent (`um.Exoy.orig_limit` false): the Exoy effects' pixels skip WLED's table one by one; WLED's brightness and current limiter act on them. orig_limit true on such an image processes the output twice, so wledlab.py flash sets it false before one goes on              |
| `exoy`               | `vendor-effect`  | read on 2026-12-03 (GET /json/cfg and /json/info of both lamps at 22:59 UTC): `exoy_output` "original-direct", `um.Exoy.orig_limit` true; both lamps report vid 2612020; their /tyclamps.json markers name exoy-2612020-64756bc                                                                        |
| `glorb`              | `custom-palette` | a file with a non-null "builtin" key keeps its stops (no curve); the six port palettes carry one. A file without the key, or with "builtin": null, takes the table. The table is light.gc.val's whatever light.gc.col says                                                                             |
| `glorb`              | `vendor-effect`  | the twelve factory effects (glorb_fx) take segment colours and palettes as the rows above leave them                                                                                                                                                                                                   |
| `glorb`              | `realtime`       | the master brightness is 255 while the stream plays (if.live.maxbri true)                                                                                                                                                                                                                              |
| `glorb`              | `realtime`       | with if.live.no-gc false the table acts on the stream at the source                                                                                                                                                                                                                                    |
| `cube`               | `effect-pixel`   | light.gc.val 2.8 still builds the inverse table, and 14 lines of WLED 16.0.1's FX.cpp put it on a value without asking whether the output table is on: here no output table follows, and the value leaves as the inverse table made it. Which of those effects the image holds is not checked          |
| `cube`               | `vendor-effect`  | the vendor effects' pixels are the vendor output stage's bytes: WLED puts neither its table nor its master brightness on them                                                                                                                                                                          |
| `cube`               | `realtime`       | the master brightness scales the stream (if.live.maxbri false)                                                                                                                                                                                                                                         |

<!-- notes: end -->

## Drawn values

The looks drawn in this repository are neither written values nor duty until a file or the usermod holds them:

<!-- drawn: generated -->

| made by           | what it stores or writes                                                                                                                                                                                                                                                          |
| ----------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| the GIF generator | curtain/squid/mkgifs.py stores the drawn value in a file for a family whose GIF pixels pass an output table of 2.8, and table 2.8 of it in a file for the GLORBs, whose GIF pixels pass none. A drawn pixel with every channel below 24 is stored black: table 2.8 is 0 up to 27. |
| the usermod       | tycstation_fx writes the drawn value where the lamp's output table is on and its own table 2.8 of it where it is off (tycstation_fx.cpp outputGamma). It follows on or off, not the exponent: on a lamp whose output table has another exponent, that table acts.                 |

<!-- drawn: end -->

## Where 2.8 comes from

A record, not a design:

<!-- origin: generated -->

| about                | where 2.8 comes from                                                                                                                                                                                                                                                                                                                                                                                                                                         |
| -------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| fact                 | 2.8 is the default exponent of WLED up to 0.15; WLED 16.0.1's default is 2.2. The rows below say per family where its 2.8 comes from as far as a record shows. For TycMoon and for the cube no record shows it.                                                                                                                                                                                                                                              |
| `curtain-couch-moon` | The controllers that became TycCurtain's first and TycCouch's read light.gc 2.8 on stock WLED 0.15.3 and 0.15.1 before their flash to 16.0.1 on 2026-10-05, and after it: the cfg migration of that flash changes no key under light.gc. TycCurtain's present controller took the first one's cfg on 2026-10-07. No file records where TycMoon's value comes from.                                                                                           |
| `exoy`               | The overlays write 2.8 since 2026-11-18 (commit 893bc4e: "as TycDodeca ran them"). The two controllers that drove the lamps from 2026-11-18 to 2026-11-20 read 2.2 as they came, on factory WLED 16.0.1, on 2026-11-17. The factory value of the controllers in service since 2026-11-20 is not recorded.                                                                                                                                                    |
| `glorb`              | 2.8 is the factory firmware's setting (WLED 0.14.4; glorb/factory-0.14.4-GLORB.1.3/cfg.json).                                                                                                                                                                                                                                                                                                                                                                |
| `cube`               | No file of this repository sets light.gc.val 2.8 on the cube; where it comes from is not recorded here.                                                                                                                                                                                                                                                                                                                                                      |
| decision             | None is recorded: no commit or file of this repository holds a decision for 2.8 or for 2.2. Which curve the lamps run is the owner's open decision.                                                                                                                                                                                                                                                                                                          |
| sources              | WLED v0.14.4 wled00/wled.h:345 and v0.15.4 wled00/wled.h:399: `gammaCorrectVal _INIT(2.8f)`; WLED v16.0.1 wled00/wled.h:414: `gammaCorrectVal _INIT(2.2f)`; wledlab.py cfg_migrate_015_to_16: no key under light.gc or if.live.no-gc among its changes; tycwled commit 8a2f624, fleet/README.md:409-481 (retained migration and controller-swap record); the flash snapshots of 2026-10-05 and 2026-11-17 (private, outside git): /json/cfg before and after |

<!-- origin: end -->

## How it is checked

What is run is listed here, and below it what nothing runs. A row the list does not name is not held.

- `tests/test_colour_contract.py` (`make test`):
  - **Curves.** The reader evaluates each formula as the file prints it (arithmetic only; `curve()` in
    `check_colour_contract.py`), and the vectors must be what it gives. The copies of table 2.8 in `mkgifs.py`,
    `tycstation_core.h` and `wledlab.py` must equal the formula's table, and `wledlab.py`'s inverse `ginv()` must
    give the lowest written value of each duty in the table-2.8 vector row.
  - **The squid usermod.** `outputGamma()`, `put()` and the class `TycStationFx` are taken out of
    `tycstation_fx.cpp` and compiled with the build flags this repository gives each family's `fleet_envs`, against
    stand-ins that record what they write: `put()` on a strip, called both ways, and on a matrix, with unequal
    channels, and the palette as `setup()` registers it and as `loop()` loads it again when the lamp's switch has
    turned. A text check holds that `put()` is the file's only pixel writer. What the lamp's output then does with
    the frame is taken from the family's rows, not run.
  - **The GIF generator.** `mkgifs.py`'s `main()` runs from a rendered frame to the file it writes, which is read
    back, for a look of each family, with one colour table and with one per frame. The frames are written for the
    test: `draw.js` needs Chromium and is not run.
  - **Settings.** What a rollout writes to each lamp (its cfg files) is compared with the family's keys, the GIF
    record in `tests/test_squid_gifs.py` with each family's output table, and every `light.gc.col` and
    `light.gc.bri` with 1 or `light.gc.val`.
- `fleet/check_colour_contract.py`, on the configured firmware source of a build (preprocessed with the build's own
  flags): on `fleet_glorb` the rows of `glorb`, on `fleet_esp32` those of every other family with that family's
  settings. It takes these out of the build and runs them on the host, joined by stand-ins for the segment, the
  frame and the bus:
  - `deserializeConfig()`'s own statements for `light.gc` and `if.live.no-gc`, which read the family's settings
    from a cfg document, from two opposite starting states. Beyond those starts the check supplies no switch and
    no exponent itself;
  - a segment colour (`beginDraw()`), palette 2 (`loadPalette()`), a per-LED colour, a stream pixel through
    `setRealtimePixel()` and `WS2812FX::setRealtimePixelColor()` down to the frame write, a value in the frame, and
    a drawn value through the usermod's own `outputGamma()` and `put()`; each then through `show()`'s own gamma
    decision and paint loop to the bus stand-in. A pixel holds four different written values in R, G, B and W, and
    every channel the path carries is compared;
  - `loadCustomPalettes()` on three files: plain, with a non-null `"builtin"`, and with `"builtin": null`.

  Then it plants five to seven faults in the contract per family and eight in the build's own text (seven on
  `fleet_glorb`), and each must be refused. With `COLOUR_CONTRACT_COMPILE_DB` set to a build's
  `compile_commands.json`, `make test` runs the same on a build at hand.

- When the check runs: the release workflow runs it on the `fleet_glorb` and the `fleet_esp32` leg of a pull request
  or a push to main that changes a path the workflow names: the firmware patches and usermods (`fleet/patches/**`,
  `glorb/patches/**`, `glorb/usermod/**`, `usermods/**`), the build files, the configured checks,
  `fleet/colour-contract.json` or the workflow itself. A change to this page alone, or to
  `glorb/wled16-port/effects.json`, starts no run. `fleet_gledopto` has no run of its own:
  it builds the same source files with other flags, and no run shows that those change nothing here. A tag whose
  images are all carried builds nothing and so runs no check on that run. The test of the workflow in `make test`
  reads its text: it holds that both steps exist, under their leg's condition and no other, and are not
  soft-failed. It cannot show that the command is reached: a line `exit 0` before it passes.
- Run by nothing here:
  - the lamps: no tool compares a lamp's `/json/cfg` and `/json/info` with this file after a rollout. The keys under
    "set by no cfg file here" (the cube's exponent and `if.live.maxbri` among them), every `/json/info` value and
    the Exoy lamps' image are what a read found on its date;
  - every `vendor-effect` row, and the Exoy and cube images themselves: `exoy` and `cube` are run as their settings
    on `fleet_esp32`'s code, which their images are built on, not on their own images with their own patches;
  - the compiled images: the check runs functions taken out of the source. What joins them on a lamp is stood in
    for: the blend of a segment into the frame, the bus with its colour order, and the effects and the Image
    effect's decoder that fill a segment;
  - the usermod's three effects: only `put()`, `outputGamma()` and the palette's registration run. The registration
    runs in `make test` only, with the flags of the build's ini files, not on the preprocessed source;
  - `draw.js`: that it marks each look with its family's `lampGamma` shows only in the committed files, which
    `tests/test_squid_gifs.py` compares with the record for the arm waves;
  - that a built-in palette takes no table at load on `fleet_glorb`: the check runs a value in the frame, not a
    palette's own stops;
  - a stream with `if.live.mso` on (it then fills the main segment; the check runs WLED's default, off), and what
    `if.live.maxbri` and `light.gc.bri` do to the brightness: no row uses them;
  - what the notes above take from WLED's source: the stock effects that use the inverse table, segment opacity,
    the brightness of a stream, the master brightness and the current limiter after the duty.

  No duty in this file was measured at an LED.

Regenerate these tables after changing the JSON:

```sh
python3 fleet/check_colour_contract.py --page
```

## From another repository

A fleet release bundle does not carry this file: a bundle holds the images, the rollout tool and what a rollout
writes to each lamp, and the rollout refuses an archive that holds any other file. Read it from this repository at
the release's tag, the commit `bundle.json` names: `fleet/colour-contract.json`. `schema` rises when a key changes
its meaning.
