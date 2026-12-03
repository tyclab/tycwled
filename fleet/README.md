# fleet — the firmware our own lamps run

| Lamp            | Syslog host (Loki `host`)              | Hardware                                                                                               | Env              |
| --------------- | -------------------------------------- | ------------------------------------------------------------------------------------------------------ | ---------------- |
| TycCouch        | `wled-couch` (also its mDNS name)      | DOMRAEM DOM-WLE-ADM, 300 LEDs on GPIO 16 (output 1)                                                    | `fleet_esp32`    |
| TycMoon         | `wled-moon`                            | ESP32, 8 MB flash in the 4 MB layout, 8×8 on GPIO 18                                                   | `fleet_esp32`    |
| TycGlorbLinks   | `wled-glorb-links`                     | ESP32-S3, 8 MB                                                                                         | `fleet_glorb`    |
| TycGlorbRechts  | `wled-glorb-rechts`                    | ESP32-S3, 8 MB                                                                                         | `fleet_glorb`    |
| TycCurtain      | `tyccurtain`                           | Gledopto GL-C-618WL (white), three 520-pixel outputs on GPIOs 16/4/12                                  | `fleet_gledopto` |
| TycDodecaLinks  | `tycdodecalinks` (also its mDNS name)  | DOMRAEM with I2S microphone, the left Exoy ONE lamp (kitchen end): 480 LEDs on GPIO 16, a 30×16 matrix | `exoy_domraem`   |
| TycDodecaRechts | `tycdodecarechts` (also its mDNS name) | DOMRAEM with I2S microphone, the right Exoy ONE lamp (window end): 480 LEDs on GPIO 16, a 30×16 matrix | `exoy_domraem`   |

All environments build WLED v16.0.1 with [`syslog_events`](../usermods/syslog_events/), which sends
events to the fleet collector on UDP port 1515, and [`tycstation_fx`](../usermods/tycstation_fx/),
which provides the squid effects. Controller addresses and hardware IDs are in the private inventory.

What a colour value in a preset, palette, GIF or stream means on each lamp, and where each lamp's curve acts, is in
the [colour contract](colour-contract.md) ([`colour-contract.json`](colour-contract.json)): read it before anything
about gamma, and state a lamp's curve there, not here.

The Lamp column is each controller's `id.name`, the name the WLED app shows (TycStation names since
2026-11-17). Its overlay carries it: the GLORBs' overlays hold only that name,
[`overlays/glorb-links.json`](overlays/glorb-links.json) and
[`overlays/glorb-rechts.json`](overlays/glorb-rechts.json), and the Moon's,
[`overlays/moon.json`](overlays/moon.json), that name and the keys of its row in the
[colour contract](colour-contract.md). Home Assistant and the lightshow reach
the controllers by host, so a name leaves hosts, mDNS names and Home Assistant entity ids alone.

The overlays below rely on #5885's partial-config fix (`patches/5885-partial-config.patch`, in every
fleet build since 2610050), so apply them only to such a build. Lamps are not updated by rebuilding
here: a release and a flash are (see Release and Flash).

Rebuilding applies every `patches/*.patch` in name order to the pinned v16.0.1 source, then
[`../glorb/patches/`](../glorb/patches/) to a checkout that builds a GLORB env and
[`bench/`](bench/) to one that builds `fleet_glorb_telemetry` (below); a repeated build accepts a
patch already applied, and a mismatch stops the build. Remove a patch only when the fleet's pinned
release includes its fix.

[`patches/5885-partial-config.patch`](patches/5885-partial-config.patch) is the pending
[WLED #5885](https://github.com/wled/WLED/pull/5885) fix at
`adffde4b8bf03f8a506ab0477a42b977215c3a34`. Partial configuration writes must preserve
paired remotes, FPS, global auto-white mode and gamma.

[`patches/image-heap-floor.patch`](patches/image-heap-floor.patch) and
[`patches/image-file-buffer.patch`](patches/image-file-buffer.patch) are named after what they fix; no
upstream issue covers it. The Image effect's GIF decoder (23,988 bytes on the ESP32) and open file (about
5 kB, 1.5 kB with the buffer patch) sit in the internal heap outside WLED's rule of keeping 15 kB
(`MIN_HEAP_SIZE`) of contiguous heap free; a GIF look left about 29 kB less than other looks on every lamp
that plays one, the lamp switched off included. On TycDodecaLinks at 18:52 UTC on 2026-11-29, while Home
Assistant reached none of the Wi-Fi lamps for about 25 s, something else took 45,580 of the 52,852 bytes
left beside the squid GIF (largest free block 1,460 bytes); WLED's heap guard switched the segment to Solid
(syslog error code 8), black in the squid look, until Home Assistant sent the look again. The buffer patch
keeps the file's stdio buffer at LittleFS's 512-byte cache instead of 4096 bytes. The floor patch gives the
decoder and the file back, and loads a GIF only where the load leaves 15 kB free:

- **Playing:** every 200 ms a draw reads the largest free block; under 15 kB it gives both back. The lamp
  shows the frame it showed last, still; brightness, opacity and on/off act on it as on any frame.
- **Not drawn for 2 s** (switched off after its fade, live data without override, a frozen segment):
  `WLED::loop()` reads the largest free block every 200 ms instead and gives both back only under 15 kB.
  With room the GIF stays loaded and plays on at once when it is drawn again. Under ESP-IDF 4.4's TLSF a
  freed decoder block takes the next decoder only if it merges with at least 572 bytes free beside it (the
  24,000-byte request rounds up to the class from 24,576 bytes), and long-lived blocks that arrive while the
  lamp is off fill such a block first; a GIF given back whenever it was not drawn could then stay a still
  frame after switching on where WLED without the patches plays on. Off shows dark, live data the stream,
  frozen the frozen frame. While draws ask for the GIF, `WLED::loop()` leaves the check to them: its check
  shares the 200 ms clock with a draw's retry of a refused load and runs several times per frame, so it
  would keep moving that retry and leave a given-back GIF still for seconds after room returns (1.5 to 3.4
  s in the model). A frame time above 2 s (a usermod's; WLED's longest is 1 s at fps 1) only moves
  the check from the draw to `WLED::loop()`. Nothing is given back while another task has the strip
  suspended (a segment change from the web server), and of two `endImagePlayback()` calls at once (the
  release and the web server's `~Segment`, `setGeometry()` or `resetSegments()`) only one frees.
- **Loading** (a new GIF look, switched on again, live data ended, unfrozen, room again after a release):
  the load's blocks are tried first with an allocation that fails softly (`new` would abort the lamp: the
  build has no C++ exceptions): the decoder and 1,648 bytes for the file. The file's five blocks and FILE
  lock take 1,536 bytes with their heap overhead (16 bytes each) for the longest segment name; 128 more
  cover TLSF remainders too small to split and LittleFS's growing descriptor cache; the probe asks for 16
  bytes less, as its one block carries that overhead itself. The GIF loads only if the
  largest free block is then still 15 kB or more, and starts at its first frame. Otherwise it is tried
  again every 200 ms without opening the file, and the segment keeps its pixels: the last frame of a GIF it
  showed before, black after a change of effect (WLED clears a segment then).
- A change to another effect runs that effect as usual. A squeeze that keeps the largest block under the
  guard's 14 kB for three 5 s checks even with the GIF given back still ends in Solid.
- **PSRAM** (the GLORBs, ESP32-S3): `malloc()` and `new` put blocks above 4 kB in PSRAM there
  (`CONFIG_SPIRAM_USE_MALLOC`), the decoder too, outside the internal heap the floor reads. The probe tries
  the decoder where `new` will put it and the file's blocks in internal RAM, and a decoder in PSRAM is
  never given back: that would free nothing the floor reads and only restart the GIF. The GLORBs' largest
  internal block stayed above about 82 kB for 7 days, so this keeps the rule right rather than fixing a
  failure seen. Without PSRAM (the classic ESP32s) the decoder lies in internal RAM and nothing changes.

The curtain plays its GIFs with a largest free block of 23,540 bytes (19,444 at its heap-low lines), so its
loads leave the floor free and stay allowed, also at the low: the decoder lands in a block other than the
largest, and the file's reserve takes 1.7 kB of it (a reserve of 5 kB refused them there).
[`check_image_heap.py`](check_image_heap.py) runs the configured source on the host after the release
build, in a heap model with fragments under two allocators (ESP-IDF 4.4's TLSF as the lamps run it, and
best fit): the theme cycle, heap squeezes while playing (also two in a row, and one to just under the
floor), switched off, live and frozen, long-lived blocks arriving while it is off with room, a GIF step at
the curtain's heap low, one free block swept in 8-byte steps across what a load needs (40,000 to 42,000
bytes), an effect change ending a given-back GIF, a squeeze that ends while `WLED::loop()` passes every 2 or
3 ms between frames (elsewhere it passes once a frame), another task suspending the strip for 3 s and ending
the image while the idle check frees it, the logged collapse and the reversed patches (which reproduce the
collapse). A third model adds a PSRAM pool for an ESP32-S3, with `malloc()`'s two tries and PSRAM first for
`MALLOC_CAP_DEFAULT`: a GIF look short of internal heap for the decoder, then the internal heap just under
the floor while it plays and while it is off. 27 planted faults are each caught (24 in both classic models,
3 with PSRAM), among them file reserves 256 and 640 bytes short. The model is one pool: on a lamp
`heap_caps_malloc()` tries the heap of each internal RAM region in turn and finds a fit only within one, so
where a block lands among the regions can differ from the model. The Exoy and cube images apply these
patches too.

[`patches/frozen-segment-reset.patch`](patches/frozen-segment-reset.patch) is named after what it
fixes: no upstream issue or PR covers it yet. Since WLED 16 (upstream `ee9ac947`,
[WLED #4658](https://github.com/wled/WLED/pull/4658)) `Segment::resetIfRequired()` blanks the
segment's pixels, and `WS2812FX::service()` runs it before the freeze check: a `/json/state` request
that changes the effect and sets pixels with `i` leaves the segment frozen and black, and an effect
change blanks a frozen segment; 0.15.3 kept the pixels. The patch defers the reset until the
segment is unfrozen and clears the pixel buffer a resize allocates. On the black GL-C-618WL, then
the spare, stock build 2610050 lit 0 of 120 pixels after such a request, the patched build 2611092
all 120.

[`patches/beat88-strip-now.patch`](patches/beat88-strip-now.patch) makes `beat88()` (and `beat16`,
`beat8` and the `beatsin` functions on it) read `strip.now`, the effect clock, as WLED 0.14 did through
FastLED's `get_millisecond_timer()`; WLED 16 reads `millis()`, so neither WLED sync nor a JSON `tb` moved
stock effects such as Colorwaves, and two controllers on one preset differed by their boot times. Without
sync the phase now restarts when the lamp is switched on from off (WLED resets `strip.now` then, as 0.14
did), and every call in one frame reads that frame's time. The Exoy and cube images apply it too.

The GLORB patches, [`../glorb/patches/`](../glorb/patches/) (0.14.4 engine, microphone), act only under
defines that `glorb_port` sets (`glorb/usermod/glorb_fx/platformio_override.ini`), and only `fleet_glorb`'s source
names them: the release builds each image alone in its own checkout, so `fleet_esp32` and
`fleet_gledopto` are built without them. A local build of both kinds in one checkout (build.sh's
default, `fleet_esp32 fleet_glorb`) applies them once for both; in the other env their few lines outside the
defines do what the stock code does.
[`bench/telemetry-frames.patch`](bench/telemetry-frames.patch) writes one LFT1 record per frame
(render counters, `millis()`, `strip.now`, the bus start, random draws, sound inputs) to the S3's USB
serial for bench comparisons, only in `fleet_glorb_telemetry`, an env no release builds; only that
env's build applies it, and it is no image's input.

- `fleet_esp32` is the stock `ESP32` release env (`esp32dev` with
  `audioreactive`) with the same release name. The Couch strip and the Moon
  **follow tycwled builds now, not stock updates.** A stock `ESP32` image
  still passes OTA validation and would silently drop the usermod. Update them
  by rebuilding here on the new WLED tag.
- `fleet_glorb` is `glorb_port` (glorb_fx, audioreactive, 16-bit PDM samples) with the factory's WLED
  0.14.4 engine around the effects (README, GLORB facts).
- `fleet_gledopto` is the stock `esp32_eth` environment with AudioReactive and syslog,
  retaining the `ESP32_Ethernet` release name for the GL-C-618WL. Its GPIOs, Ethernet
  type, relay polarity and microphone settings remain device configuration. Gledopto
  Ethernet support is already in v16.0.1; no vendor firmware overlay is needed.
  The curtain runs on Wi-Fi. The `ESP32_Ethernet` build supports Wi-Fi too;
  Ethernet cabling is optional. Preserve the Wi-Fi settings and use the controller's Wi-Fi
  MAC for the host reservation.
  Build it explicitly with `fleet/build.sh ../WLED-v16.0.1 fleet_gledopto`.

The DOMRAEM DOM-WLE-ADM uses `fleet_esp32`, retaining its `ESP32` release name and
its own microphone, relay and output configuration. As the couch controller its identity,
output, limits, remotes and central OTA access are in
[`overlays/couch-domraem.json`](overlays/couch-domraem.json). It receives no WLED UDP sync
(`if.sync.recv`): sync stays off where the lightshow does not need it (operator, 2026-11-06, when
it was switched off on the lamps). It sends no AudioReactive sound sync (`sync.mode` 0): from
2026-11-18 to 2026-11-20 its microphone was the Exoy lamps' sound source, until each lamp got a
controller with its own microphone.

Each Exoy lamp has its own DOMRAEM controller (operator, 2026-11-18: one controller per
dodecahedron; since 2026-11-20 one with an I2S microphone, order "ESP32 Mic UART", in place of the
DOM-WLE-A without one): TycDodecaLinks drives the left lamp at the kitchen end, TycDodecaRechts the right
lamp at the window end; the data wire is on GPIO 16. Their identity, boot preset, the one output,
its limit, the 30×16 matrix (one vertical panel, top start, not serpentine: row y is LED y of an
edge), the `light.gc` and `if.live.maxbri` of their row in the [colour contract](colour-contract.md), no brightness
from WLED sync (`if.sync.recv.bri` false, see Remote) and AudioReactive are in
[`overlays/exoy-links-domraem.json`](overlays/exoy-links-domraem.json) and
[`overlays/exoy-rechts-domraem.json`](overlays/exoy-rechts-domraem.json). Each lamp hears its own
microphone: generic I2S (AudioReactive type 1) on SD 26, WS 5, SCK 21, as the controllers came and as
the couch's DOM-WLE-ADM has it; AudioReactive reads a changed microphone setting only at boot.
Sound sync is off (`sync.mode` 0). From 2026-11-18 to 2026-11-20 the DOM-WLE-As, which have no
microphone, received the couch's sound sync. The output is limited to
6000 mA at 55 mA per LED (operator, 2026-11-18: "set limit back to 6A"; 6500 mA each while one
black GL-C-618WL drove both lamps from one 5 V 12 A supply). The overlays set `um.Exoy.orig_limit` true and ask
for an image that reports `/json/info` `"exoy_output": "original-direct"` (`"wledlab"`; tyclab/tycExoyWled, branch
`fix/exoy-factory-engine-20261130` and later): `install --cfg` refuses them on an Exoy image without it, which
would process the output twice. What the Exoy effects' pixels pass on an image with that value and on one without
is in the [colour contract](colour-contract.md) (`exoy`, `vendor-effect`), and so is which of the two the lamps ran
when they were last read. On an image with it WLED's brightness 60
to 255 goes into the engine as the original's brightness (below 60 the engine runs at 60 and WLED dims the rest),
and the same 6000 mA limit caps the effects. A flash keeps the `orig_limit` a lamp has saved, and `flash` sets it
false before an image without the value goes on (Flash); check a lamp with tycExoyWled
`wled/tools/check_lamp.py`. The Exoy engine renders each scene
at its own frame period (`um.Exoy.period_us` 0, for image vid 2611181 and later; an older image
reads 0 as 11 ms): the unchanged original firmware's mean frame time in that scene in the emulator,
18.4 to 19.9 ms for 67 scenes, 22.5 ms for Rhythm Run and Gloze and 16.0 ms for the static Custom
Hue (tyclab/tycExoyWled `wled/scene-periods.tsv`; the emulator's CPU speed is not calibrated against
the chip, and the image's earlier single 16 ms was never measured). WLED shows a frame once per
frame time, 1000 / FPS in whole ms, on its own timer. From image vid 2611201 the Exoy usermod sets
that frame time itself, to the longest period in effect of the lamps it steps, rounded up to whole
ms, plus 1 ms, and asks WLED for a frame when a lamp's next one is due, so each scene is shown at
its own period whatever the FPS setting (tyclab/tycExoyWled `738896e`). The overlays' 40 FPS
(`hw.led.fps`) is WLED's frame time while the usermod steps no lamp.
Each boots off (operator, 2026-11-19, on a
lamp lit after a power cut: "if we have power outage this happens and this an antipatern") with
its preset 250 loaded: the ten stock looks of "Exoy calm cycle" (20) at five minutes each, without
power. It stays dark until someone switches it on and then shows the first of them, not one plain
colour (operator, 2026-11-17). No preset sets a brightness (see Remote), so a lamp switched on
after power-on shows its `def.bri` (128) until someone sets another. Their image `exoy_domraem` (`fleet_esp32` plus the 70 Exoy effects) and
their presets come from tyclab/tycExoyWled, not from this repository.

Pin, LED and mic settings live in each lamp's cfg.json, not in the build. OTA retains
the filesystem, but a new WLED version can migrate its configuration schema on boot.

## Squid arm waves and TycStation looks

`squid/` holds the looks the other lamps show with the curtain's themes, as animated GIFs for the
Image effect, one per lamp shape: `squid-arms-<size>.gif`, the squid's arm waves, and
`tycstation-<size>.gif`, the TycStation look: the website's gradient (`--blue`, `--violet` between,
`--red`) running out and back along the lamp (operator, 2026-11-23: "THeme of tycstation follfolws the
website theme", "red blue"). The arm waves come in `300x1` (the couch strip as one 300-LED segment),
`links-20x6` and `rechts-20x6` (a GLORB's raster, one file per ball), `8x8` (the Moon) and `30x16` (an Exoy lamp's 30×16 matrix: X is the edge, so
every edge shows one colour along its 16 LEDs and the waves run through the edges in wire order);
TycStation in `20x6` and `8x8`, on the GLORBs' and the Moon's button 7 (the couch and the Exoys keep
their own looks there). Each matches its segment's size, so WLED plays it unscaled.
`curtain/squid/mkgifs.py` draws them together with the curtain's loops; their loop times, speeds and
the GLORB's front are the `LOOK` block at the top of `curtain/squid/draw.js`. The Image effect plays
on one segment per controller.

A GLORB's files are drawn on the ball: row y is a ring at latitude π((y + 0.5)/6 − 0.5), column x a
longitude 2π(x + 0.5)/20, as the lightshow places it (lightshow #124). Row 0 is at the bottom and
column 0 faces the wall behind the ball, on both GLORBs (operator, 2026-11-24, with column 0 green,
column 10 blue and rows 0 to 2 red: "green atz wall directly behuind", "blue circles straight up
front", "red bottom blue top half fort both."). The front display covers `LOOK.ball.span` of each
side round `LOOK.ball.front`, column 10, the one facing the room, on both balls. Every
LED behind shows its mirror image on the front at `LOOK.ball.backLevel` (operator, 2026-11-09: "a
'front' display and backside ambient"). The arm waves run out from the front's centre over the sphere.
Their colour is the gradient out to red and back to blue laid once round the ball, turning round it once
a loop: one way on TycGlorbRechts (`squid-arms-rechts-20x6.gif`, the ball by the window), the other way
on TycGlorbLinks (`squid-arms-links-20x6.gif`), which is the same file seen in a mirror (operator,
2026-11-25, on the lamps: "window sided with colour turning animation should 1/2 speed", "No both
glorbs ship window side", "clour should rotate in the other direction on left one"). TycStation is one
file for both balls.

The GLORBs' arm waves are timed for the lamp as it plays them (`LOOK.glorb`). The Image effect shows
a GIF frame only when WLED draws and at Speed 128 shows the next one on the first draw at least one
frame delay after the last; a 50 ms frame therefore showed for 46 or 69 ms on 23 ms draws. The file's
2 cs delay is under one draw, so each frame shows for exactly one: a wave takes 172 frames (half the
other lamps' speed) and the loop is one turn of the colour, 10 waves, 1720 frames (about 510 kB of the
ball's 4 MB filesystem). The waves were made for draws every 1000 / fps ms (fps 42: 23 ms, a wave 4 s,
the loop 40 s); since the GLORB build runs the factory's timing (README, GLORB facts) it draws once
more than that has passed, every 24 ms, so a wave takes 4.1 s and the loop 41 s. The waves were drawn
for WLED 16's output scaling, which at brightness 45 kept an LED's brightest channel odd, 23 levels:
the level is set in light, never below a quarter of the crest, and every LED moves by at most one of
those 2-count steps a frame. The GLORB build now scales as the factory does, 46 levels at 45 one count
apart, so a frame still moves each LED by at most one of the reviewed steps of light (2/255 of a
channel's full light), now in at most two smaller ones. One colour table for the loop would round the
levels by more than a step, so the file carries one table per frame (`frameTables` in draw.js; WLED's
decoder reads them).

No look carries white or a pale colour (operator, 2026-11-18: "no white except it is white really
selected"). Pale is the lowest channel half the highest or more, tested on the drawn values; the lightshow's
`isPale` tests the same ratio on duty ([colour contract](colour-contract.md), Words). Canvas and
CSS mix the website's colours channel by channel and meet slightly below that line between blue and
violet and between violet and red, so `mkgifs.py` holds every drawn colour at least as saturated as
`--violet` and refuses a colour table with a pale entry; `tests/test_squid_gifs.py` checks the drawn values of
every committed GIF.

The looks are drawn values ([colour contract](colour-contract.md), Drawn values). A file holds them where its
lamp's output table acts on GIF pixels. Where no table does, on the GLORBs, the `20x6` files hold the duty that the
other lamps' table makes of them, so every lamp hands its LEDs the same duty. Which table that is, on which family,
and where it comes from is in the contract; a lamp whose row there changes needs its file regenerated.

## TycStation effects

[`tycstation_fx`](../usermods/tycstation_fx/) runs the squid's patterns as code: Squid Arms
(the arm waves above), Squid Skin (the curtain's chromatophore cells) and Squid Plankton (the
deep-sea loop's water), on any segment, with Speed, a Sound slider for AudioReactive's volume
and one size slider each. It also registers the TycStation palette as usermod palette 255; its stops
follow whether the lamp's output table is on ([colour contract](colour-contract.md), `squid-usermod`).
WLED assigns the effect IDs at boot (142, 169 and 170 on `fleet_esp32` and `fleet_gledopto` and 222 to
224 on `fleet_glorb`, by the v16.0.1 effect table), so presets name them. The squid figure stays a GIF.

Every lamp runs a build with it. The palette is "TycStation 0" in a lamp's palette list, so
any stock effect can run in the brand colours.

## Build

```sh
git clone --depth 1 --branch v16.0.1 https://github.com/wled/WLED.git ../WLED-v16.0.1
nix shell nixpkgs#platformio-core nixpkgs#nodejs --command fleet/build.sh ../WLED-v16.0.1
```

Keep this checkout apart from any WLED clone used for upstream work: build.sh refuses
anything but the exact tag.

This produces `fleet/out/{fleet_esp32,fleet_glorb}.{bin,elf}`. It is untracked. Keep the ELF of whatever is on the
lamps: it decodes their crash lines. `WLED_VID=<vid>` rebuilds a given stamp.

## Release

A release of the fleet family is one bundle: `bundle.json` names each image, the tool `wledlab.py` and each lamp's
cfg files (in order, a later file's key winning), presets and files with their sha256, and `bundle.tar.gz` holds it
and every file it names. [`bundle-fleet.json`](bundle-fleet.json) is the family's table: per image its release name,
usermods, effect map, inputs and `epoch`, per lamp its image and content. Every lamp's cfg ends with
[`remotes.json`](remotes.json): the three remotes tycpve's `wled:remotes` pairs, Wi-Fi sleep off as it sets it, and
ESP-NOW on, which that job left as each lamp had it (on 2026-12-01 every reachable lamp had it on). A lamp file's
name is a plain file name, not `tyclamps.json` or `presets.json`, without `cfg.json` or `sec` in it and not starting
with `index.`: WLED restarts on an upload whose name holds `cfg.json`, never serves one that holds `sec`, and takes
`index.*` for its own page. [`bundle.py`](bundle.py) assembles and checks the bundle from the files tracked at the
tagged commit. The [colour contract](colour-contract.md) and its check, `check_colour_contract.py`, which the
`fleet_glorb` and `fleet_esp32` builds run in CI, are no part of a bundle and no image input: a change to them
rebuilds no image. Read the contract from the repository at the release's tag.

A tag `fleet-<YYMMDDN>-<short sha>` on a commit of main (the day and a digit that rises within it) makes
[`fleet-release.yml`](../.github/workflows/fleet-release.yml) publish that commit's bundle. The workflow refuses a tag
whose short sha is not the tagged commit, whose commit is not on main, whose stamp is not above the stamp of every
family tag on main, or when a family tag on main sits on a commit that is neither the tagged one nor its ancestor: a
release tags the top of the family's history, and a rollback is a hold where the lamps' pins live. A family tag off main
never published and counts for nothing; a mistyped high stamp on main holds every later stamp above it. It builds only
the images whose source differs from the previous bundle's (the newest earlier release with a `bundle.json`). An image's
source is the hash of the tracked files its inputs name (build script, overrides, patches, usermods and the checks its
build runs; not the release workflow and no `README.md`), its effect map, its table entry and the WLED version. A built
image carries the stamp as its `vid` and is a release asset with its `.elf`; the others keep their file, `vid` and
`built_by`, the release whose assets hold their `.elf`. So a change to a look, the tool, a test or a document outside
the inputs reflashes no lamp; raising an image's `epoch` rebuilds it on unchanged sources. The build fails when a listed
file is not tracked, when a preset names an effect id that is neither WLED's own nor in its image's effect map, or when
the lamp's cfg files, merged, ask for a `/json/info` value (`"wledlab"`) its image does not carry. The release is
created as a draft, gets its assets, and is then published.

The first bundle is `fleet-2612010-30daae0`: it adopted the builds the lamps ran (`fleet_esp32` and `fleet_gledopto`
of `fleet-20261130-5b76b6d`, vid 2611300; `fleet_glorb` of `fleet-20261130-50fb217`, vid 2611301). Every later tag
builds on the previous bundle; the workflow refuses a tag that has none. `bundle.py --seed` stays for a family's first
bundle elsewhere: it adopts an image whose source at the seed's commit equals the source at the tag.

```sh
tag=fleet-$(date -u +%y%m%d)0-$(git rev-parse --short=7 origin/main)   # a later release that day: 1, 2, ...
git tag "$tag" origin/main && git push origin "$tag"
```

Pull requests and main pushes that change the build build all three images without publishing. A build takes about
2.5 minutes from a cold cache and about 1 minute warm. Two builds of the same source are not byte-identical, so the
manifest's sha256 names the bytes that are flashed.

## Flash

tycpve's on-demand `wled:flash` job flashes a release: it pins the release's images by sha256,
reads only the selected lamp's PIN and OTA password from OpenBao inside CI, and runs the
`flash` below (and on a GLORB the effect-ID check). No credential is needed on a PC. For a manual flash,
set `COUCH_HOST` or `GLORB_LEFT_HOST` from the private inventory. Flash one lamp at a time and
stop if it does not come back.

```sh
python3 wledlab.py flash --host "$COUCH_HOST" --firmware fleet/out/fleet_esp32.bin --release ESP32 --credentials-file /path/to/private-couch.json
python3 wledlab.py flash --host "$GLORB_LEFT_HOST" --firmware fleet/out/fleet_glorb.bin --release ESP32-S3_8MB_qspi --credentials-file /path/to/private-glorb-left.json
```

On a GLORB whose image puts the colour gamma on the source (`/json/info` `"gamma"`), `flash` sets
`light.gc` to 1 just before the upload when the new image does not carry that string: it would put the
factory's 2.8 on every pixel. The old gamma goes back only where the old image still runs: after a
failed upload when the lamp reports that image's `vid` and `"gamma"`, after an accepted one when the lamp
booted an image with `"gamma"` again (the flash says so), and when unlocking OTA fails before the upload.
An Exoy lamp's `um.Exoy.orig_limit` true goes the same way: `flash` sets it false just before the upload
of an image that does not carry `"exoy_output": "original-direct"`, and true again only where the lamp
still runs the old image (same `vid` and `exoy_output`).

`flash` snapshots `/json/info`, `/json/cfg` and `presets.json` under
`captures/flash/`, checks that the image declares the lamp's release name, uploads
to `/update`, waits for the reboot, then fails unless cfg is unchanged apart from
`vid`, a new usermod block and a setting new inside a usermod block that stays, at any depth (a
usermod that gained a setting writes its default on first boot; the flash names each, as in
`new usermod settings of this image: um.Syslog.heap-low-kb = 20`), presets are byte-identical,
and the saved state is restored. A value that changed and a key that went are drift, inside `um`
as everywhere else.
A state mismatch still prints `state: DIFFERS from before the flash` and now exits nonzero.
On a GLORB, also run
`install --effects glorb/wled16-port/effects.json` afterwards with the same
`--credentials-file`: the port presets need the glorb_fx IDs.

An image without a usermod the lamp had takes that usermod's block in `/json/cfg` `um` with it.
`--usermods AudioReactive,Syslog` names the blocks the image carries (`fleet_*`: AudioReactive
and Syslog; `tycstation_fx` writes none): after the flash the lamp must have exactly these, a block
from before that is not among them may go and the tool names it, and inside a block that stays
the rule is the same as without the option: a new setting passes and is named, every other value
is compared. tycpve passes an image's list when its
`wled_flash_images` entry declares one. Without `--usermods` a block that goes is drift.

The release check is the tool's: on the image file, before anything is written, by
the firmware's rule (equal names, a trailing `_V4` ignored); the upload tells the
lamp to skip its own. WLED 16.0.1's own check compares the uploaded name with the
bytes that follow it on the stack (`bufToString` in `wled_metadata.cpp` ends its
copy at the buffer's end, not the name's), so some builds refuse an image of their
own release (TycDodecaRechts, 2026-11-18: `current='ESP32', uploaded='ESP32\xe9…'`).
By then WLED has reset the lamp's segments, and a segment made that way has no
colours or palettes until the lamp restarts. The lamp skips its whole check, so an
image whose description is newer than version 1 is refused too: from version 2 on
WLED also checks which version an update may come from, and the tool does not.
Pass `--skip-validation` only when the release name changes on purpose. After an
upload that ends without the new firmware the tool prints the lamp's answer, then
restarts the lamp, which undoes that reset, and puts its look back; a refusal for
access (OTA lock, PIN, subnet) comes before the reset and leaves the lamp as it
was. A line after the lamp's answer says how the lamp was left.

The fleet's settings PIN and OTA password are stored per device in OpenBao's
`secret/hatyc/creds` by tycpve's `bao:seed-wled-security` job. The private JSON
file contains `pin` and `ota_password`; see
[protected fleet maintenance](../README.md#protected-fleet-maintenance).
The updater temporarily unlocks OTA, restores its protection before checking
configuration, and relocks settings even after a failed upload. If the device
cannot be reached to relock it, recover that device before continuing.

For the reviewed classic-ESP32 upgrades from 0.15.1, 0.15.3 or 0.15.4 only, add
`--cfg-migration 0.15-to-16.0.1`. This predicts v16's configuration from the original
snapshot and still compares every resulting field. It checks source version, hardware,
release and the target version; configured timers or unreviewed LED types are refused
before upload. Pass `--mac` to verify the controller identity before upload; after a
reboot the MAC must always match. Snapshots are private files under `captures/flash/`.

The migration follows v16.0.1's `cfg.cpp`, `const.h`, `network.cpp` and `wled.cpp`:
remotes become a list; new BSSID pinning is empty; unused button slots disappear and
the reported button capacity becomes 32; obsolete global LED/transition fields
disappear; outputs gain RMT driver/text fields; DMX input gains unassigned pins; and
an unset Hue IP prefix follows the connected interface. OTA defaults to same-subnet
access. Neither GPIO changes nor lost microphone, Wi-Fi or preset settings are ignored.
The fleet config overlays then explicitly retain cross-subnet OTA access for updates
from the management network, matching the existing fleet.

The black GL-C-618WL and the DOM-WLE-ADM, both spares at the time, passed this migration and
retained byte-identical presets. The GL-C-618WL
was verified against its saved before/after snapshots after the initial strict check
identified the capacity/default/runtime-format differences above. Hardware preserved:
Gledopto relay 18 and DOMRAEM relay 12, both cfg `rev: false`, which is the ticked Invert box
(WLED loads the key as the opposite of its relay mode; the GL-C-618WL manual prescribes Invert);
Gledopto PDM mic 32/15, DOMRAEM digital mic 26/5/21. Image hashes (build 2610050; the second Gledopto
image is the 2026-10-07 rebuild at the same stamp, flashed to the white controller):

```text
35179a8e089edfccde25703b53e25f2748d36b54c00ec25fd9877e56d098380e  fleet_gledopto.bin (2026-10-05)
895bbaf45f50a8912f2c607661b5157cdcc9b50a8a8e03111f2f6dc94de91616  fleet_gledopto.bin (2026-10-07 rebuild)
be0e2a5b532bc03f44e31bc22959a15418ce409b0c59e8fcc079f6a115b3a17b  fleet_esp32.bin
```

One 0.15.4 controller has been flashed with this migration, once: on 2026-11-17 a Gledopto
GL-C-015WL on its factory 0.15.4 image (vid 2508020) was flashed over the air to a 16.0.1 image
(release `ESP32`, an env that extends `fleet_esp32`) with `wledlab.py flash --cfg-migration
0.15-to-16.0.1` at 3d331d6. The tool reported `cfg: matches reviewed migration | presets.json:
byte-identical`, and the controller came back as 16.0.1, release `ESP32`. Before that flash, 0.15.4
was accepted on the sources and on that controller's stored configuration.

WLED v0.15.3..v0.15.4 changes no `cfg.cpp`, `json.cpp` or `set.cpp`. Its `const.h` and
`network.cpp` hunks add Ethernet type 13 (Gledopto), whose board entry v16.0.1 carries unchanged,
and give Ethernet builds GPIO 4 as the default LED pin, which WLED uses whenever no LED output was
created (`FX_fcn.cpp`, `finalizeInit`); the other hunks change the Ethernet env's build defaults
and runtime code (OTA, web UI, Wi-Fi scan, UDP sync parsing, file writes, segment fills,
AudioReactive's PDM clock). Gledopto's published
0.15.4 source (`GLEDOPTO/WLED` branch `gledopto-0.15.4`, one commit on v0.15.4) adds PlatformIO
envs, compile-time defaults (LED pins, type and count, button, relay, microphone, AudioReactive
AGC) and WiZmote buttons 5-7, and changes no `cfg.cpp` either.

The controller checked is a Gledopto GL-C-015WL with Gledopto's factory 0.15.4, release `ESP32`.
It reports the product name `GLEDOPTO`, which that source does not set (its envs set `GLED` and
`GLED_Ethernet`), and Gledopto's `v0.15.4-gledopto` release has no GL-C-015WL image. So its
image was built with a configuration that is not published, and whether it carries other source
changes is not known. Its stored `/json/cfg` has exactly the key paths (list entries compared by
their keys, not their number) of the DOMRAEM's 0.15.1 snapshot this migration
was reviewed on, and those of the Gledopto's 0.15.3 snapshot without `eth`. Its values differ
from both only in leaves the migration leaves as they are, apart from `hw.led.prl` against the
0.15.3 snapshot, which the migration drops whatever its value. It reports the same ESP-IDF
version (`core`, `ESP.getSdkVersion()`: `v3.3.6-16-gcc5440f6a2`) as those two controllers.

### Controller swap, 2026-10-07

The white GL-C-618WL took over the curtain: flashed from stock 0.15.3 with
`wledlab.py flash --cfg-migration 0.15-to-16.0.1`, then the first controller's `/json/cfg`
(outputs, matrix, power limits, Ethernet off, live input, sync, OTA, syslog name), `ledmap.json`,
`presets.json`, `tycstation.gif` and `pftools.json` were installed byte-exact; the only keys that
differ from the black one afterwards are the MQTT client id and topic, which WLED derives from
the MAC. The black GL-C-618WL became the spare, with four 30-pixel outputs; switching 2D off
(`/settings/2D`, which drops the matrix) and deleting `ledmap.json` and `tycstation.gif` were
manual steps an overlay cannot express. Since 2026-11-09 it drives the Exoy lamps.
The DOMRAEM became the couch controller: [`overlays/couch-domraem.json`](overlays/couch-domraem.json)
holds every key the swap changed on it (identity, output 1 on GPIO 16, limits, ESP-NOW remotes,
node and sync settings, AudioReactive options), checked key by key against the live controller;
[`overlays/couch-presets.json`](overlays/couch-presets.json) are the couch's presets. The strip
moved from the old ESP32's GPIO 2 to the DOMRAEM's output 1. The reservations moved with the roles in tycnetwork !998. Full
pre-swap file sets of all four controllers are kept outside git in
`~/.local/share/tycwled/backups/2026-10-07-swap/` (they hold no Wi-Fi secrets; WLED keeps
those in `wsec.json`, which it never serves). The old couch ESP32 is
retired for good: on the couch strip and its 8 A supply it logged a brownout reset 6 s into white at
brightness 128 (and ten brownout resets on 6 and 7 October), while the DOMRAEM on the same strip
and supply did not reset during white stepped up to brightness 255 nor during a 30 s strobe at 255
(uptime polled every 2 s). The DOMRAEM is the permanent couch controller. Its per-LED current is
the 5 V model (`ledma` 55) with an 8 A global limit, the supply's rating: WLED estimates full white
at 16.8 A and scales it to about 120/255. Operator, 2026-10-07: at this setting the far third no
longer shows the yellow-green cast it had at full white under the WS2815 model (`ledma` 255,
12 mA per LED, where the cap never engaged), and raising the limit brings the cast back.

### Spares, 2026-11-17 and 2026-11-20

Three controllers became spares on 2026-11-17. On 2026-11-18 Spares 1 and 2 became TycDodecaLinks
and TycDodecaRechts (above), and the black GL-C-618WL that had driven both Exoy lamps as TycDodeca
became Spare 4. Spare 3 has no LEDs attached and none of its outputs, buttons, relay or microphone
has been tested, and it has no settings PIN or OTA password (it is not in
`bao:seed-wled-security`). Spare 4 keeps the settings PIN and OTA password of its TycDodeca days
(tycstation/tycpve, controller `dodeca`) and runs the Exoy image `exoy_eth` until it is flashed
with `fleet_gledopto`.

| Spare        | mDNS and syslog host | Hardware                    | Firmware before its spare days                | Overlay                                                          |
| ------------ | -------------------- | --------------------------- | --------------------------------------------- | ---------------------------------------------------------------- |
| TycLedSpare3 | `tycledspare3`       | Gledopto GL-C-015WL         | factory WLED 0.15.1, vid 2507300              | [`overlays/spare3-gledopto.json`](overlays/spare3-gledopto.json) |
| TycLedSpare4 | `tycledspare4`       | Gledopto GL-C-618WL (black) | `exoy_eth` (TycDodeca), vid 2611140           | [`overlays/spare4-gledopto.json`](overlays/spare4-gledopto.json) |
| TycLedSpare5 | `tycledspare5`       | DOMRAEM DOM-WLE-A           | `exoy_domraem` (TycDodecaLinks), vid 2611190  | [`overlays/spare5-domraem.json`](overlays/spare5-domraem.json)   |
| TycLedSpare6 | `tycledspare6`       | DOMRAEM DOM-WLE-A           | `exoy_domraem` (TycDodecaRechts), vid 2611190 | [`overlays/spare6-domraem.json`](overlays/spare6-domraem.json)   |

On 2026-11-20 the two DOM-WLE-As that had driven the Exoy lamps since 2026-11-18 became Spares 5
and 6 (operator: "switch over to them and make the other spares"). They keep the settings PIN and
OTA password of their lamp days (tycstation/tycpve, controllers `dodeca_left` and `dodeca_right`),
get `fleet_esp32` and the overlay below; their Exoy presets and the 480-LED output stay until
someone clears them.

Spares 1 and 2 (DOMRAEM DOM-WLE-A, factory WLED 16.0.1,
vid 2605010) are described below as they were set up as spares.

Spares 1 to 3 got `fleet_esp32` of release `fleet-20261115-6e18eb5`: 16.0.1, vid 2611150, release
`ESP32`, 4 MB flash, and `/json/info` lists the usermods AudioReactive and Syslog. The pins,
lengths and types of their outputs, the button, the relay and the microphone are as shipped; on the
GL-C-015WL the 0.15 migration changed how the outputs and buttons are stored (Flash, above):

- DOM-WLE-A: the factory image reports `repo` `guoyanyan25/Wled_v16.0.1_firmware`, release
  `ESP32`. Outputs on GPIO 16 and GPIO 2, 30 LEDs each, both starting at LED 0, so WLED counts 30
  LEDs and both outputs carry the same pixels. Button GPIO 0; relay GPIO 12 with `rev: false`; a
  PDM microphone (type 5) on 26/21 is stored with AudioReactive disabled. By the maker's listing
  the DOM-WLE-A has no microphone, and with that setting AudioReactive read no sound on either board
  (2026-11-18). The two factory
  configurations differ only in the mDNS name and the MQTT client id and topic.
- GL-C-015WL: stock WLED 0.15.1, release `ESP32`. Outputs on GPIO 16 (LEDs 0–29) and GPIO 2
  (LEDs 30–59); button GPIO 17; relay GPIO 18 with `rev: false`; PDM microphone on 32/15 with
  AudioReactive enabled.

The DOM-WLE-A's factory configuration has `ota.same-subnet: true` and no settings PIN. On Spare 1
the first `wledlab.py flash` from another subnet was refused (the controller's message page:
"Access Denied", "Client is not on local subnet.") and changed nothing. Both DOM-WLE-As then got
`{"ota": {"same-subnet": false}}` with `wledlab.py install --cfg` before their flash, which ran:

```sh
python3 wledlab.py flash --host <spare> --mac <mac> --firmware fleet_esp32.bin --release ESP32
```

On both DOM-WLE-As it reported `cfg: unchanged (vid / new usermod block only) | presets.json:
byte-identical`. The GL-C-015WL was flashed with `--cfg-migration 0.15-to-16.0.1` added and
reported `cfg: matches reviewed migration | presets.json: byte-identical`. The image matched the
release's `SHA256SUMS`:

```text
e31f7536052171375f17f8a89c85afb6d00c2fbe5f3a13425c2bdd156de2a695  fleet_esp32.bin (fleet-20261115-6e18eb5)
```

Each spare's overlay holds every key set on it besides the flash, written with
`wledlab.py install --cfg` and read back key by key: `id.name`, `id.mdns` and
`um.Syslog.hostname` as in the table, `def` `{ps: 0, on: false, bri: 16}` (it boots off at
brightness 16) and `ota.same-subnet` false. The DOM-WLE-As got that last key before their flash
(above), the GL-C-015WL after it: the 0.15 migration comes up with it true. Putting a spare into
service needs its role's configuration, a settings PIN and OTA password, and a test of the outputs
the role uses.

No spare is in the bundle table (operator, 2026-12-02: "drop spares, we add them when needed"), so
no release carries one and no rollout reaches one. A spare that becomes a lamp gets a row in
[`bundle-fleet.json`](bundle-fleet.json) (its image, and as cfg its overlay, then
[`remotes.json`](remotes.json)) and a place in the rollout repository's lamp list.

## Remote

Every lamp pairs the three ESP-NOW remotes declared in tycpve's `wled:remotes` job.
A lamp ignores any other sender (until
2026-11-10 the second remote was unpaired and moved no lamp; the third was unpaired from 2026-11-11
to 2026-11-18 as an address that belonged to neither remote, until the operator said: "there is a
3rd remote that must be paired with all"; `wledlab.py remotes` shows the last sender a lamp heard).
The overlays that write `nw` (the couch, the two Exoy lamps and the HyperCube) carry ESP-NOW on and the
same three remotes, because a `/json/cfg` write with an `nw` block replaces the lamp's paired list. The
cube holds presets 1 to 4 (its own looks), so buttons 5 to 7 leave it as it is. No lamp carries a `remote.json`, so WLED
16.0.1's own handler runs (`remote.cpp`): number button N calls preset N, and on, off, night and
the brightness buttons act on the whole lamp. A lamp with no preset in that slot stays as it is
and logs `error: code=12 (preset does not exist)`. The fallback effects named in `remote.cpp`
are never shown: `handlePresets()` ends in `stateUpdated()`, which reads the effect back from
the segment before anything applies it (`presets.cpp`, `led.cpp`; on 2026-11-10 the couch's
segment did not change on the buttons it has no preset for).

A `remote.json` that sends `{"ps": N}` for those buttons gains nothing and loses two things the
stock handler does: the JSON path skips a preset that is already current (`json.cpp`), and it
does not end the remote's night mode, which then blocks the brightness buttons (`remote.cpp`).

Presets 1 to 7 are the remote's looks on every lamp. The curtain uses this order:

| Button | Curtain look                                    |
| ------ | ----------------------------------------------- |
| 1      | Squid Breathing                                 |
| 2      | Squid Ink Burst                                 |
| 3      | Squid Deep Sea                                  |
| 4      | Squid Chromatophores — dark squid, bright cells |
| 5      | Squid Water — slower drifting background        |
| 6      | PS Fuzzy Noise                                  |
| 7      | TycStation                                      |

Squid Eyes stays available as preset 8 in WLED and Home Assistant. The old curtain presets 2
and 3 were identical; their single remaining copy is 6. On the couch, the Moon, the GLORBs and
the Exoys, slots 1–5 and 8 play the squid's arm waves with matching names and 6 shows the lamp's own
look on the curtain's palette, Ocean (Moon Blurz, GLORBs Hiphotic, Exoys Edge Twinklefox). On the Moon
and the GLORBs 7 "TycStation" plays the lamp's `tycstation-<size>.gif` (since 2026-11-23); the Exoys play
Edge Colorwaves on the TycStation palette (ID 255). The couch's DJ Light on 6 and 7 takes its colours
from the sound and no palette. Operator, 2026-11-30: "no living room light scenes all devices should
match". Every GIF plays at Image speed 96 and the couch's, the GLORBs' and the Exoys' looks on 6 and 7 at 0.8
of their earlier pace (operator, 2026-11-30: "slow down all animations ... all down 20%"; the GLORBs' Hiphotic
through its Pace slider, custom3 12, from the `fleet_glorb` release after fleet-20261130-5b76b6d;
`tests/test_presets.py` `Themes`). The Exoys follow the rule since 2026-11-18 (operator: "fully integrate both into house
modes etc. also on remotes"): the looks that stood on their squid slots keep their names and fields in
23 to 28 (Exoy both from 1, Edge Flow from 2, Edge Aurora from 3, Edge Pacifica from 4, Edge Plasma
from 5, Edge Comets from 8), and the boot playlist 20 plays the same ten looks in the same order.

The GLORBs' installed presets are [`overlays/glorb-links-presets.json`](overlays/glorb-links-presets.json)
and [`overlays/glorb-rechts-presets.json`](overlays/glorb-rechts-presets.json): the same presets, each
naming its ball's arm-wave file (`tests/test_presets.py` keeps them equal otherwise).
Every port look (`glorb/wled16-port/presets.json`, the factory's field for field) is preserved:
original slots 1, 2, 3, 4, 5 and 7 live in 19, 20, 18, 15, 16 and 17 respectively. Anything that
is not a look (a boot layout, a test pattern) belongs above 7. The couch's boot layout is
preset 250; in slot 2 it switched the strip off from the remote (2026-11-10).

The curtain and both GLORBs keep their current brightness when a remote button or playlist recalls a
look. Their saved looks set power on, so an off lamp returns at its last brightness. The couch and
Moon looks still set their own levels, 45 and 200 respectively.

The Exoys' presets, [`overlays/exoy-presets.json`](overlays/exoy-presets.json) (read from
tycdodeca on 2026-11-11, whose looks stood at 128; tyclab/tycExoyWled's `wled/mkpresets.py` makes
each Exoy lamp's presets from it, keeping the parts on X 0–29, the window lamp's columns, where its
squid looks have their one segment), carry power and no brightness since 2026-11-19 (operator:
"exoy brightness is artefact of stupid agent in the beginning. give full brightness range free.";
from 2026-11-11 every look set 45). A recall, a remote button or a playlist step keeps the lamp's
brightness, and one that turns the lamp on brings back the brightness it had before it was switched
off (WLED 16.0.1 `json.cpp` `deserializeState`, `led.cpp` `toggleOnOff`), so the remote's brightness
buttons (6 to 255), the app and Home Assistant set it across the whole range. Every Exoy preset
carries `"on": true`, the look as much as the playlist and the test pattern: without a brightness it
is what switches a lamp that is off back on. A WLED controller that sends sync in group 1 does not
set their brightness: both overlays set `if.sync.recv.bri` false (the curtain and the couch receive
no sync at all). This holds while the lamp receives colour, effect or palette by sync: with all four
off WLED takes the sender's brightness anyway (`udp.cpp`, `someSel`).

`tests/test_presets.py` checks each lamp’s recall behaviour. The install job puts the files on the lamps.

## Curtain

The Govee H70B5 curtain hangs as three panels of 20 vertical strings × 26 LEDs on the
GL-C-618WL. [`h70b5-gledopto.json`](../curtain/h70b5-gledopto.json) is its configuration
overlay, [`ledmap.json`](../curtain/ledmap.json) its 2D map, generated by
[`mkledmap.py`](../curtain/mkledmap.py); `make lint` fails when the committed map differs
from the generator output. `id.name` is `TycCurtain`; Home Assistant shows the device under the
name set there, "Curtain", which `id.name` does not change. The overlay switches Ethernet off (see Memory) and leaves relay, microphone and Wi-Fi settings alone. Apply it with
the patched fleet build, which preserves unrelated settings on a partial configuration write.
Set `CURTAIN_HOST` to the address from the private inventory.

```sh
python3 wledlab.py install --host "$CURTAIN_HOST" --cfg curtain/h70b5-gledopto.json
```

### Wiring

Each panel has its own data line from the controller, on the data conductor of the panel's
original 3-wire cable. The pixels carry factory addresses 0–519 in every panel, so panels on
a shared line repeat one picture. The cable's 36 V and GND conductors and the three panels'
converter boards stay as built; GND is shared between the controller and the panels. The
middle panel's converter board failed in the full-white test (see Power) and was replaced with
a new board of the same kind, so the three panels are built identically (operator,
2026-11-02); the 5 V 8 A supply once planned in its place was never wired. The epoxy blob at
the end of the top string, a resistor on the data line, is cut off. The 36 V adapter never
connects to the Gledopto (5–24 V input).

### Outputs and panel order

| Output | GPIO | LEDs      | Panel, seen from inside the room |
| ------ | ---- | --------- | -------------------------------- |
| 1      | 16   | 0–519     | right                            |
| 2      | 4    | 520–1039  | middle, over the balcony door    |
| 3      | 12   | 1040–1559 | left                             |

Until 2026-11-17 the overlay put output 2 on GPIO 12 and output 3 on GPIO 4, as on the first
controller on 2026-10-05; the controller read GPIO 4 and 12 on 2026-11-17, and the operator
confirmed that night that every panel shows its part of the picture.

Every output is WS281x (type 22), RGB (order 1), 520 pixels. Each panel runs vertical, top
first, non-serpentine, with string 0 on the panel's right side, so the curtain is the mirror
image of the [Curtain Lights 2 community recipe](https://www.reddit.com/r/WLED/comments/1poi691/)'s
"first pixel top left". At each join the left panel's string 0 hangs next to the right
panel's string 19.

### Memory

Ethernet is off (`eth.type` 0): the curtain runs on Wi-Fi, and the idle Gledopto Ethernet
driver held about 23 KB of heap, which the 68 × 42 canvas, the Image effect's GIF decoder
(about 24 KB) and the sound-reactive 2D effects need; with it on, effects failed with
"effect RAM depleted" (syslog error code 8).

### Power

The global limit `hw.led.maxpwr` is 0, so each output limits itself: 2500 mA at 30 mA per
LED. WLED 16 applies a non-zero global limit instead of the per-output ones
(`BusManager::applyABL`), and a global limit that leaves less than 1 mA per LED (WLED's idle
estimate, 1560 mA here) after the ESP's reserve holds the curtain near black.

Measured on a metering plug: with 4000 mA per output at 15 mA per LED, full white drew about
118 W at the wall and tripped the Govee 36 V 3 A (108 W) adapter's protection, so the real
current is about twice that estimate. 30 mA per LED keeps WLED's estimate close to the real
draw, and three 2.5 A outputs at 5 V cap full white at about 38 W, under half the adapter.
The controller runs on its own USB supply, so an adapter trip does not reset it.

That test also killed the middle panel's Govee converter board (36 V to 5 V): the stock
boards are built for Govee's own brightness ceiling, about 39 W per panel at the wall, so
the per-output limits stay well under that. The middle panel runs on a new board of the same
kind, and the limits are uniform across the three outputs.

The curtain boots off at brightness 16 and ignores incoming WLED sync. Realtime input (DDP
from the lightshow) runs at full brightness (`if.live.maxbri`) through the ledmap
(`if.live.rlm`).

### Geometry

On the floor plan the window front is 2.78 m: left pane ≈ 0.86 m, balcony door ≈ 1.10 m
frame to frame, right pane ≈ 0.82 m. The left panel extends ≈ 0.4 m past the window and the
right panel ≈ 0.25 m, both behind the sheers.

The string positions are measured from a straight-on photo with every 5th string and each
panel's last string lit (`LIT` in [`mkledmap.py`](../curtain/mkledmap.py), px at 4000 px
wide); the strings between are interpolated. String spacing relative to the door panel:

| Part                                   | Spacing                                            |
| -------------------------------------- | -------------------------------------------------- |
| left panel, outer half (strings 0–10)  | ≈ 1.5×, near Govee's 7.5 cm, behind the sheer      |
| left panel, inner half (strings 10–19) | ≈ 1.1×                                             |
| middle (door) panel (strings 20–39)    | 1.0×, ≈ 5.1 cm (the door is 1.10 m frame to frame) |
| right panel (strings 40–59)            | ≈ 1.05–1.1×                                        |
| panel joins (19–20, 39–40)             | ≈ 1.3×                                             |

The LED rows are 53 px apart in every panel, 1.66× the door-panel spacing (≈ 8.5 cm); the
string heights are as built.

### Ledmap

The ledmap is a 68 × 42 grid of square cells, one door-panel string spacing (32 px) each way,
so a shape square on the grid is square on the curtain. The strings take columns left to
right at their measured position, rounded, each at least one column past its neighbour. A
column stays empty where the rounded positions skip one: every second gap in the left panel's
outer half (1.4–1.6 spacings; columns 1, 4, 7, 10, 13), and where the wider spacing of the
left panel's inner half and the right panel adds up to a whole column (23, 48, 60). The
joins skip none. LED row r sits on grid row r × 53/32 rounded half up (0, 2, 3, 5, 7, 8, …
41), so 16 of the 42 rows are empty. All three panels sit level. No two empty columns and no
two empty rows are adjacent: content drawn with strokes at least 2 cells wide in both
directions always reaches LEDs, a line 1 cell thin can fall into a gap. WLED reports a
68 × 42 matrix of 2856 cells, 1560 of them mapped.

The lightshow's `Curtain` fixture is patched from WLED's own report (`POST /api/wled/add`
with `mode: "pixels"`), so it takes the grid size WLED reports: 68 × 42, 2856 cells.

```sh
python3 wledlab.py install --host "$CURTAIN_HOST" --ledmap curtain/ledmap.json
```

`install` refuses a map without the exact bytes `"map":[`, uploads it as `/ledmap.json`, reads
it back byte for byte and reloads it. By hand:
`curl -F "data=@curtain/ledmap.json;filename=/ledmap.json" "http://${CURTAIN_HOST}/upload"`, then
`POST /json/state` with `{"ledmap":0}`.

Without a `ledmap.json` on the controller the cfg matrix applies: three 20 × 26 panels at
x = 40 / 20 / 0 in output order, vertical, string 0 on the right, a 60 × 26 canvas of
evenly spaced strings and rows.

### Door

In strings counted from the left (0–59, seen from inside the room), the door frame spans
about 19.5–40.5: string 20 hangs in front of its left side, strings 39 and 40 in front of its
right side. The door glass spans about 20.5–38.5. In ledmap columns string 20 sits on column
26 and strings 39 and 40 on columns 45 and 46; the door panel's strings take one column each,
26–45.

### Logo

[`tycstation.gif`](../curtain/tycstation.gif) is the TycStation Krake mark (the site's
`favicon.svg` without its tile), about 46 × 40 cells from x 13, y 1 of a 68 × 42 frame, so it
sits centred on the door in the ledmap grid. Since 2026-11-23 `curtain/squid/mkgifs.py` draws it
(`LOOPS.t` in `draw.js`): one still frame, the mark's own arms in the website's gradient (`MARK`:
`--blue`, `--violet` at 48 %, `--red`) from left to right; the eyes take the gradient too, not the
favicon's pale `#b48cf5`. It has no frame delay and does not move. WLED's Image effect (fx 53) draws the GIF named by its segment, so the
segment is named `tycstation.gif`; [`presets.json`](../curtain/presets.json) keeps that as preset 7
"TycStation", which Home Assistant's Evening look "TycStation" recalls. tycpve's `wled:install`
puts both on the curtain.
