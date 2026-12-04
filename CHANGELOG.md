# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog]. Fleet bundle tags use `fleet-YYMMDDN-sha`.

## [Unreleased]

- `wledlab.py` no longer reports results it did not check:
  - `rescore` exits 1 on a missing pair, an unhealthy capture or a failed score, and a capture without a finite,
    positive window is unhealthy; `verify` refuses the same controller as reference and target;
    `calibrate-speed` needs a positive `--iterations`; `capture` exits 1 and records `capture.complete: false`
    when HTTP requests failed.
  - A file read that does not complete is read again and then an error, never an empty file; a file the lamp does
    not hold is its own case. Uploads, the preset comparison of `flash` and the install checks no longer pass on
    bytes that were not read; a look is put back before such an error ends the run.
  - `flash` needs `--expected-vid` and fails when the lamp reports another build afterwards. When the lamp
    already reported that number before the upload it says that the number cannot show which image booted. It
    refuses a lamp without `/presets.json` before the upload.
  - Install verification refuses an empty effect map and a presets file with nothing to recall, and compares a recalled
    preset's power, brightness and current-preset marker; a restored look is checked for every segment field
    the restore writes.
  - `deploy`'s `current` result gives its reason: the build number and the done marker match, installed files and
    locks are not checked. A bundle whose image has no positive build number is refused before anything is written.
    Its `look` is `left` whenever the tool changed the lamp's look (power, brightness, segments, preset marker) and no
    restore took afterwards, whatever ended the run.
- `fleet/bundle.py` refuses a bundle without images or lamps; `fleet/check_image_heap.py` needs every named phase
  in all six cycles and a child that exited as expected, and names the Exoy fixture it runs at the curtain's heap
  pressures; `fleet/check_glorb_engine.py` scans the compiler's dependency closure of each source; `curtain/squid/mkgifs.py` fails on an
  empty rendering or a failed decoder; `tools/check_private_lamp_data.py` fails on a listed object it cannot read.

- `fleet/colour-contract.json` (page: `fleet/colour-contract.md`) says what a written colour value means on each
  lamp family: the two kinds of value (written value, duty) and the curves between them as formulas, per family the
  `light.gc` and realtime settings, the `/json/info` markers and where the curve acts on each kind of content, nine
  written values with their duty under each curve, one meaning per word, and where 2.8 comes from. It records what
  the lamps run and chooses no curve. The page lists what is run against it and what nothing runs. Run in
  `make test` (`tests/test_colour_contract.py`): the formulas as printed, the copies of table 2.8 and `wledlab.py`'s
  inverse; the squid usermod's own `outputGamma()`, `put()` and palette registration, compiled with each family's
  build flags; `mkgifs.py`'s `main()` from a rendered frame to the file it writes; what a rollout writes to each
  lamp. Run by `fleet/check_colour_contract.py` on the configured source of the `fleet_glorb` and `fleet_esp32`
  builds in CI: the settings read by the build's own parser, then a segment colour, palette 2, a per-LED colour, a
  stream pixel, a value in the frame, a custom palette file and a drawn value of the usermod, through the build's
  own functions and `show()`'s paint loop, every channel compared. Not run: the lamps themselves, the vendor
  effects, the Exoy and cube images, `fleet_gledopto`, the usermod's three effects, `draw.js`. The Curtain's, the
  Couch's and the Moon's overlays set `light.gc` and `if.live.no-gc` (the Moon's also `if.live.maxbri`) to what the
  lamps hold. No value a lamp sends changes.
- `fleet/build.sh` applies common patches to every image, GLORB patches only to
  a checkout building a GLORB environment, and telemetry patches only for the
  telemetry environment. A comparison of function bodies does not establish
  equality of loaded literals, allocated data or the complete image.
- A `README.md` is no source of an image (`fleet/bundle.py`): a wording fix in a usermod's README no longer rebuilds
  its images and reflashes their lamps. This also holds for a table that names this repository as its base.

- A fleet release is one bundle: `bundle.json` and `bundle.tar.gz` carry the images, the tool and each lamp's cfg,
  presets and files with their sha256 (`fleet/bundle.py`, `fleet/bundle-fleet.json`). Tags are
  `fleet-<YYMMDDN>-<short sha>`; only an image whose sources changed is built, with the stamp as its `vid`, the
  others are carried from the previous bundle. The first bundle, `fleet-2612010-30daae0`, adopted the images the
  lamps ran; its seed is gone, and a tag without a previous bundle is refused. Every lamp's cfg ends with
  `fleet/remotes.json` (the three remotes, Wi-Fi sleep off).
- The fleet table lists no spare controller: the lamps `dodeca`, `dodeca_left` and `dodeca_right` (the spare
  overlays `fleet/overlays/spare4-gledopto.json`, `spare5-domraem.json` and `spare6-domraem.json`) are gone, so a
  bundle names only lamps in service. The images and their sources are unchanged; the overlays stay as the record
  of each spare's setup, and a spare that becomes a lamp gets a row again.
- The GLORBs' Hiphotic has a Pace slider (custom3): the phase advances ((speed >> 6) + 1) × (custom3 + 4) / 20
  a frame, so 16, WLED's default and every factory look's value, keeps the fork's pace frame for frame and 12
  is 0.8 of it; speed alone has no step between half and full pace. The GLORBs' slot 6 (Hiphotic on Ocean)
  sets 12 (operator, 2026-11-30: "slow down all animations ... all down 20%").
- Curtain and GLORB looks now retain the brightness set on the lamp, including across playlist steps.

### Changed

- The GLORB build adapts selected WLED 0.14.4 timing, gamma, output and envelope
  paths (`glorb/patches/`). Host checks execute those extracted paths. A frame
  becomes due after more than 1000 / fps ms; channels scale as
  `(v × (bri + 1)) >> 8`. The configuration sets microphone squelch 4 and
  the source-gamma settings in the [colour contract](fleet/colour-contract.md).
  The earlier extra-output-table experiment reported lower ABL current estimates,
  not measured light. Both GLORBs report vid 2612030 in the 2026-12-03 device
  GETs; this readback does not establish physical output equivalence.
- `wledlab.py install --cfg` sends an override's `um` block over the lamp's own usermod blocks: a write
  with `um` runs every usermod's settings reader, and Syslog's reset a host, port or name it lacked.
- `wledlab.py flash` turns an Exoy lamp's `um.Exoy.orig_limit` off just before an image without
  `"exoy_output": "original-direct"` goes on, and back on only where the old image still runs.
- `fleet_glorb_telemetry` builds the GLORB image with per-frame LFT1 records on its USB serial for bench
  comparisons (`fleet/bench/telemetry-frames.patch`); no release builds it.
- `beat88()` and the beat functions on it read `strip.now`, as WLED 0.14 did, in every fleet build and
  the Exoy and cube images: WLED sync and a JSON `tb` now move stock effects such as Colorwaves, and
  without sync their phase restarts when the lamp is switched on from off.

- The GLORBs' arm waves run at half speed with the colour turning round the ball, and the two balls
  turn it opposite ways (operator, 2026-11-25, with the frames streamed to the lamps: "window sided
  with colour turning animation should 1/2 speed", "No both glorbs ship window side", "clour should
  rotate in the other direction on left one", "looks good ship it"). A wave takes 4 s instead of 2; the
  gradient lies once round the ball and turns once in 40 s. `squid-arms-20x6.gif` is replaced by
  `squid-arms-rechts-20x6.gif` (TycGlorbRechts, by the window) and `squid-arms-links-20x6.gif`
  (TycGlorbLinks, its mirror image), 1720 frames each, and `overlays/glorb-presets.json` by one presets
  file per ball that names its file. Both files have 20 ms frame delays; playback depends on Image speed, render scheduling and decoder compensation.
- The GLORBs' arm waves move in single output steps (operator, 2026-11-24: "make a better animation
  for glorb"). `tests/test_squid_gifs.py` bounds successive decoded channel values
  under modeled brightness-45 scaling. The recorded old/new step figures
  (10/2 counts; ΔL* maxima 16.8/6.6 and medians 10.1/2.8) are calculations,
  not optical measurements. GIF frame delays do not establish presentation timing.
- Committed GIF pixels pass the drawn-value pale rule (operator, 2026-11-23: "why the fuck is white in
  this?"; rule of 2026-11-18: "no white except it is white really selected"). Computed from GIF pixels
  under the stated table assumptions, the pale share of non-black pixels was Squid Eyes 100 %, Ink Burst 46 %, Breathing 26 %,
  Chromatophores 13 %, Water 10 %, Deep Sea 2 %, the logo 4 % and the arm waves 3 to 15 %; now 0 %
  in every file. The eyes and highlights take the mark's gradient instead of the lavender `#b48cf5`,
  overlapping cells keep the brighter colour instead of adding up to white, and `mkgifs.py` holds every
  colour at least as saturated as `--violet` and refuses a pale colour table; `tests/test_squid_gifs.py`
  checks every committed GIF. Squid Plankton's third speck colour follows the drawing (red).
- TycStation files still use mixed website anchors, without pure blue/red lamp anchors (operator, 2026-11-23: "THeme of
  tycstation follfolws the website theme", "red blue"): button 7 plays `fleet/squid/tycstation-<size>.gif`
  there, the gradient running out and back along the lamp, and the curtain's logo is the mark in the same
  colours, one still frame. The couch (DJ Light) and the Exoys (Edge Colorwaves) keep their own looks on
  button 7. The GLORBs' port preset 1 moved from 7 to 19.
- The GLORBs' arm waves are drawn on the ball (operator, 2026-11-09: "a 'front' display and backside
  ambient"): each LED by its ring and longitude, the front display on two thirds of the ball, the back
  mirroring it at 35 %; their TycStation look the same way. Loop times, speeds and the ball's front are
  one `LOOK` block in `curtain/squid/draw.js`.
- A capture no longer carries the lamp's address or its Wi-Fi details: `wledlab.py capture` and
  `verify --save-captures` stamp firmware version, fps, power limit, palette count and state only.
  Scoring reads none of the dropped fields; older captures still load.
- `tools/check_private_lamp_data.py` reads content, not only paths: recordings in every capture format,
  compressed or renamed, device backups, MAC addresses, private network addresses, Wi-Fi names and
  coordinates are refused in the staged tree, in every commit of a push and of a pull request, and so
  is a branch that starts from the history before the recordings were removed. `make install-hooks`
  installs the push hook too. The factory config is checked by content like any other file.

- The remotes switch the HyperCube too (operator, 2026-11-20: "Pair cube"): `fleet/overlays/cube-gl015.json`
  turns ESP-NOW on and pairs the operator's three remotes, as the couch's and the Exoy lamps' overlays do.
  Its presets 1 to 4 are the cube's own looks; buttons 5 to 7 leave it as it is.
- The HyperCube takes an OTA upload from another subnet: `fleet/overlays/cube-gl015.json` sets
  `ota.same-subnet` false. Deployment runs through tycstation/tyclamps with the
  family bundle and the controller credentials supplied inside CI.
- The Exoy lamps run on DOMRAEM controllers with an I2S microphone since 2026-11-20 (operator:
  "switch over to them and make the other spares"): both overlays set AudioReactive's microphone,
  generic I2S on SD 26, WS 5, SCK 21, and sound sync off (`sync.mode` 0); until now they received
  the couch's sound sync (mode 2). The couch no longer sends it (`sync.mode` 0 in its overlay, was 1);
  no other controller received it. The two DOM-WLE-As that drove the lamps become TycLedSpare5 and
  TycLedSpare6: new overlays `fleet/overlays/spare5-domraem.json` and `spare6-domraem.json` (name,
  mDNS, syslog host, boots off at brightness 16, `ota.same-subnet` false). Host table and Spares
  section in `fleet/README.md`.
- The HyperCube boots off: new overlay `fleet/overlays/cube-gl015.json` with `def` `{ps: 0, on: false,
bri: 150}`, consumed by the cube family bundle.
- The Exoy lamps boot off (operator, 2026-11-19: "if we have power outage this happens and this an
  antipatern"): `def.on` is false in both overlays and the boot preset is the new 250, the calm
  cycle's playlist without power. A lamp stays dark after power comes back and shows the cycle's
  first look when someone switches it on. Until now both came up lit on playlist 20.
- The Exoy lamps' brightness is free across 1 to 255 (operator, 2026-11-19: "exoy brightness is
  artefact of stupid agent in the beginning. give full brightness range free."): no preset in
  `fleet/overlays/exoy-presets.json` sets `bri` any more (every look set 45 since 2026-11-11, the
  squid buttons 1 to 5 and 8 since 2026-11-18; the test patterns 30 and 31 set 60), so a recall, a
  remote button or a playlist step keeps the brightness the remote, the app or Home Assistant set.
  Every non-boot Exoy preset keeps `"on": true`, which now alone switches a lamp that is off back on. Both
  Exoy overlays set `if.sync.recv.bri` false, so a WLED controller sending sync in group 1 does not
  set their brightness. After power-on a lamp shows its `def.bri` (128, unchanged) until someone
  sets another. Couch and Moon looks set 45 and 200; GLORB and curtain looks retain existing brightness.
  `tests/test_presets.py` holds the presets' rules.

- Both Exoy overlays configure 40 FPS for WLED stock effects. Vendor scenes use
  their own scheduling path; this setting does not establish their frame rate.

- The Exoy lamps follow the remote's button rule like the couch, the Moon and the GLORBs (operator,
  2026-11-18: "fully integrate both into house modes etc. also on remotes"): presets 1 to 5 and 8 of
  `fleet/overlays/exoy-presets.json` play the squid's arm waves under the curtain's look names, from
  the new `fleet/squid/squid-arms-30x16.gif` (an Exoy lamp's 30×16 matrix, gamma 2.8) on one segment
  over the window lamp's columns X 0–29, retaining the current brightness. Presets 6 and 7 keep Edge Twinklefox and
  Edge Colorwaves. The looks that stood on 1 to 5 and 8 keep their names and fields in 23 to 28, and
  playlist 20 ("Exoy calm cycle") plays the same ten looks in the same order.
  `tests/test_presets.py` holds the Exoys to the rule and checks that every playlist step names a
  preset. The other squid GIFs render byte-identical.

- Both Exoys use their configured I2S microphones and have sound sync off. The
  earlier controller instruction was (operator, 2026-11-18): "they don't have mic use
  sound sharing".

- The couch and both Exoy lamps pair three ESP-NOW remotes again. The third remote was
  unpaired on 2026-11-11 when its address was unknown. The two Exoy lamps' overlays turn
  ESP-NOW on; their controllers came with it off and heard no remote.

- Each Exoy has a separate DOMRAEM controller with an I2S microphone. The
  overlays configure one 480-LED output on GPIO 16 with a 6000 mA estimate
  limit, a 30×16 matrix and boot preset 250.

- The lamps in service carry TycStation names as `id.name`, the name the WLED app shows: TycCouch,
  TycMoon, TycGlorbLinks, TycGlorbRechts, TycCurtain and TycDodeca. The Moon and the GLORBs get
  overlays that hold only the name (`fleet/overlays/moon.json`, `glorb-links.json`,
  `glorb-rechts.json`). Hosts, mDNS names and the spares' names stay.
- The couch overlay receives no WLED UDP sync, as the couch has since 2026-11-06, and the curtain
  overlay puts output 2 on GPIO 4 and output 3 on GPIO 12, as the curtain runs: writing either
  overlay changes nothing on its lamp but the name (the curtain's sync receive of brightness goes
  off, with no receive group set).
- `wledlab.py flash --cfg-migration 0.15-to-16.0.1` also accepts a classic ESP32 on WLED 0.15.4
  (Gledopto's factory firmware on a GL-C-015WL reports it). The prediction is unchanged:
  v0.15.3..v0.15.4 changes no `cfg.cpp`, `json.cpp` or `set.cpp`, and that controller's stored cfg
  has the key paths of the reviewed 0.15.1 snapshot (`fleet/README.md`, Flash). One 0.15.4
  controller has been flashed with it, once: on 2026-11-17 the GL-C-015WL went from its factory
  0.15.4 image (vid 2508020) to a 16.0.1 image (release `ESP32`, an env that extends `fleet_esp32`)
  at 3d331d6; the tool reported `cfg: matches reviewed migration | presets.json: byte-identical`,
  and the controller came back as 16.0.1, release `ESP32`. Other 0.15 versions are still refused
  before upload.
- The curtain's seven remote buttons now show Breathing, Ink Burst, Deep Sea,
  Chromatophores, Water, PS Fuzzy Noise and TycStation, in that order. Eyes
  remains in slot 8; the duplicate Fuzzy Noise is removed. Companion lamps
  match the squid slots and keep every native look.
- Installing reordered presets preserves the displayed look with its new preset
  number, or clears that marker if the look was removed.

- The usermod implements six recovered effect routines: Colorwaves, Running,
  Frizzles, Black Hole, Hiphotic and Tartan. Comparisons cover the named
  settings and supplied inputs in the reversing notes.
- The six palettes the factory presets use ship as custom palettes 200–195
  with the factory stop values verbatim (WLED regenerated its built-in
  gradients after 0.14; only Atlantica survived byte-identical).
- The GLORB build uses source gamma and no output table; its settings and
  observation point are in the [colour contract](fleet/colour-contract.md).
- The usermod gates every pixel access on the ledmap (`glorb_cellMapped`):
  0.14.4 gives unmapped raster cells no storage, and losing that topology made
  the blurred effects light 20–30 % extra dim cells.
- The curtain ledmap approximates physical spacing with selected photo
  coordinates, interpolation and rounding: 68 × 42 cells, 1560 mapped.
  `mkledmap.py` contains the coordinate inputs.

### Removed

- The TycStation palette as custom palette files (`fleet/tycstation/`: slot 0 for the curtain,
  the couch and the Moon, slot 6 for the GLORBs) with their generator, their `check-palettes`
  step and `install`'s slot check for a palette sent with `--file`. Every lamp runs a build whose
  usermod registers the same stops as palette 255 ("TycStation 0"), and no preset used the files.
- `wledlab.py install --remove-palette <slot>`, which took those files off the five lamps on
  2026-11-11 (`/palette0.json` off the curtain, the couch and the Moon, `/palette6.json` off both
  GLORBs); nothing passes it any more.

### Added

- `wledlab.py deploy` (`--bundle`, `--lamp`, `--host`, `--mac`, `--credentials-file`, optional `--plan`,
  `--force`, `--workdir`) rolls one lamp onto its part of a release bundle (`bundle.json`, schema 1): every file
  checked against its sha256, another controller, WLED version or release refused, a live stream held. It
  marks the lamp in `/tyclamps.json` (`deploying` before the first other write, `done` last, `paused` where it
  stopped itself before a file a playlist sent whole shows), flashes when the build differs and checks the
  build after, installs without recalling a preset on screen, writes the look back only where its own change
  disturbed it and nobody else has set the lamp since, locks settings and OTA before `done`, and ends every run
  with one JSON line (`current`, `deployed`, `pending`, `held`, `unreachable`, `latched`, `failed` with its
  stage). A lamp that plays a playlist sent whole is held where the rollout would end it.

- `wledlab.py flash --usermods AudioReactive,Syslog`: the usermod settings blocks (`/json/cfg`
  `um`) the image carries. The lamp must then have exactly these after the flash; a block from
  before that is not among them may go with its usermod, and the tool names it. A declared block
  that is missing, or a block present that is not declared, is drift; inside a block that stays
  every value is compared as before. Without the option nothing changes: a block that goes is
  drift. For a controller whose image drops a usermod, such as Spare 4 going from the Exoy image
  `exoy_eth` (AudioReactive, Exoy, Syslog) back to `fleet_gledopto`, whose flash otherwise ends
  as "flash changed more than the firmware" on `um.Exoy` alone.
- `usermods/tycstation_fx/`: the squid patterns as WLED 16 effects for every fleet build. Squid
  Arms (the arm waves), Squid Skin (the chromatophore cells) and Squid Plankton (the deep-sea
  water) run on 1D and 2D segments of any size, follow AudioReactive's volume through a Sound
  slider and keep moving in silence. The usermod registers the TycStation palette as usermod
  palette 255. Where the output table is off, including the GLORBs, it encodes
  pixels and stops for the computed pre-brightness values in the colour contract. Tests render the
  patterns on the host against the committed squid GIFs. On the Moon, the couch, the curtain and
  both GLORBs since release fleet-20261110-90019c5.
- Curtain: six squid loops as animated GIFs for the Image effect, drawn from the TycStation
  mark by `curtain/squid/mkgifs.py` (presets 4 to 9: Squid Breathing, Squid Ink Burst,
  Squid Deep Sea, Squid Eyes, Squid Chromatophores, Squid Water; no blur, brightness 160).
  Each loop is a sequence of stages (hover, jet, glide, wave; swim in, burst, dart, burst
  again; and so on) with motion several LEDs wide. Squid Breathing tours the four corners,
  reaching every edge of the curtain. Squid Water is the skin cells as slow water, swells
  rolling through them, with the squid drifting through as a dark shape.
- The squid's arm waves for the other lamps, as GIFs for the Image effect at each lamp's own size
  (`fleet/squid/`: 300x1 for the couch strip, 20x6 for a GLORB, 8x8 for the Moon): the mark's
  gradient along the row, blue end to red end, with waves running outward from the middle.
  `curtain/squid/mkgifs.py` stores table-2.8 values in GLORB files and drawn
  values in the other GIFs, which pass an output table.
- `install` skips files and presets the lamp already holds and recalls presets only when they or a
  file they show changed, so adding a file leaves the look alone.
- `wledlab.py install --file` uploads other files (GIFs) and reads them back, checks that an
  uploaded animated GIF moves in liveview, and `--restore` puts the lamp's look back afterwards.
  A preset mismatch now makes `install` exit non-zero.
- Curtain: the TycStation logo GIF and the controller's presets (preset 1 "TycStation",
  the Image effect on the segment named `tycstation.gif`).
- Curtain: presets 2 and 3 "PS Fuzzy Noise", the operator's pick of 2026-10-07 (palette
  Ocean, Speed 62, Particles 26, Bounce 104, Friction 67, Scale 5, Collide on, brightness
  28). hatyc's Evening look of that name recalls preset 3.

- `usermods/syslog_events/`: boot with reset reason and the previous run's last
  breadcrumb, a panic-hook crash record with backtrace, Wi-Fi loss/reconnect with
  RSSI and reason, heap-low crossings, OTA, WLED error codes and an hourly status
  line, as RFC3164 over UDP, rate-limited and kept off the LED output path.
- `usermods/syslog_events/`: a `live override: <old> -> <new>` line on every change
  of WLED's live override (`lor`), warning while set, naming the request path, and
  `lor=` at the end of the status line: a lamp ignoring its live stream shows in Loki.
- `curtain/`: configuration overlay and ledmap for the three-panel H70B5
  curtain on the Gledopto GL-C-618WL, with the generator `mkledmap.py`; `make lint`
  checks the committed map against it.
- `fleet/`: build envs for our four lamps (stock-equivalent `ESP32` plus syslog for
  the Couch strip and the Moon, `glorb_port` plus syslog for the GLORBs) and
  `fleet/build.sh`.
- `wledlab.py flash`: OTA with a before-snapshot, then fails on any cfg change
  beyond the build stamp and a new usermod block, or any presets change.
- `wledlab.py verify`: structural acceptance gate (brightness histogram, hue
  EMD, saturation, spatial structure, activity, peak, lit cells, mean V,
  current ratio) over a simultaneous 100 s window per preset; refuses
  unhealthy captures and re-measures them; `rescore` re-runs the same
  criteria offline over saved captures.
- `glorb/experiments/2026-08-31-reversing/`: disassembly notes and the
  [historical liveview and ABL results](glorb/experiments/acceptance.md).

### Fixed

- `wledlab.py flash` lets a setting pass that is new inside a usermod block that stays, at any depth, with
  and without `--usermods`, and names it (`new usermod settings of this image: um.Syslog.heap-low-kb = 20`).
  An image whose usermod gained a setting writes its default on first boot, as a new usermod writes its
  block; the flash counted it as drift and ended as "flash changed more than the firmware" with the image
  already on the lamp, which stopped a rollout. A value that changed, a key that went, the declared blocks
  and every path outside `um` are checked as before.
- `wledlab.py install` and `flash` put a look back as the lamp had it: a segment the last preset or a restart
  left ends, the preset marker comes back also where the look is already on the lamp, the lamp's own answer to
  the write decides, and a lamp that plays a playlist sent whole (playlist 0) gets its presets written and not
  recalled, as nothing could start it again. After a restart or an ended playback the tool's own change goes back
  field by field where the lamp still shows it, never lighting a lamp another writer keeps dark; what another
  writer set since stays. A changed file is written over
  its old copy where both fit, else the old copy
  goes first; the old copy must read whole by the lamp's file list, and every failure puts it back and reads it
  back. The PIN session opens again after every restart.

- `wledlab.py flash` exits nonzero when its saved-state readback differs after restoration,
  even if configuration and presets are unchanged. It retains the `state: DIFFERS` diagnostic.
- `wledlab.py flash` checks the look it puts back by the rule `install --restore` uses. A lamp that played a
  playlist gets the playlist recalled, and its first (or shuffled) entry sets brightness and segments: the
  flash now asks for power and that playlist only, and no longer fails a correct flash when the entry is
  another. Any other look also reads back its segments' names, the GIF an Image look plays, and the sliders
  and options (`c1`-`c3`, `o1`-`o3`, `m12` and the rest), which the flash's own list left out.
- `wledlab.py install --restore` and `flash` fail when a segment comes back switched on or off otherwise
  than before, or the lamp has more or fewer segments than the look (a preset recalled for its check can
  leave a second one): the flash's own list caught both, `install` neither.
- `wledlab.py flash` reads the state back after it puts the look back from a failed upload, and reports
  "got its look back" only when it reads back; otherwise the report says it does not.
- `wledlab.py install` no longer replaces a GIF under WLED's Image effect. The effect keeps the file it
  plays open (image_loader.cpp); a file replaced under that handle keeps its old bytes for it while its
  size is read from the path, so the decoder reads short at the old end, fails, and the segment stands on
  one frame until its name changes or it is reset (replayed on the host with the GLORB image's GIF
  library). A segment that plays a file about to change now gets another effect with no transition before
  the upload, which resets it also on a lamp that is off, and its look back afterwards. A preset check on
  a lamp that something else switched off again now fails with that reason instead of "1 different
  liveview frames": on 2026-11-24 a home automation switched a GLORB off about 70 ms after each recall. A
  preset that switches the lamp off itself (`"on": false`, the couch's boot layout) is left out of that.
- `wledlab.py install` recalls a preset once more when the lamp names another preset after the recall, and
  fails with that reason when it does so twice: on 2026-11-25 Home Assistant's theme rule set an Exoy lamp
  to its theme look one second after the recall of preset 125, and the reading was taken for that preset.
- `wledlab.py install` checks the name of every segment it puts back, the GIF an Image look plays. Two
  Image looks differ only in that name, and the check compared the effect fields alone, so a lamp left on
  the last recalled preset's GIF still read "look restored: OK" (reproduced with the repo's fake lamp).
  WLED 16.0.1 writes and reports the name (json.cpp), though its own `differs()` does not compare it.
- The GLORBs' looks face the room: their front display was centred on column 0, which faces the wall
  behind both balls (operator's optical test, 2026-11-24: "green atz wall directly behuind", "blue
  circles straight up front"), so the room saw the dimmed back. `LOOK.ball.front` is column 10 now;
  `squid-arms-20x6.gif` and `tycstation-20x6.gif` are their previous frames turned by 10 columns, pixel
  for pixel, and every other GIF is unchanged. Row 0 is the bottom ring ("red bottom blue top half fort
  both."); the looks are the same both ways up, so only the docs change for it.
- `wledlab.py install --cfg` restarts the lamp once when the write changes `nw.espnow`, `wifi.sleep`,
  `wifi.txpwr`, `id.mdns` or `id.inv`, which WLED 16 uses only when it connects, and puts back what the lamp
  showed. TycDodecaLinks and TycDodecaRechts came with ESP-NOW off, got it from their install on 2026-11-20
  and heard no remote press until they were restarted. While a live stream plays, such a write is refused
  before anything is written; the install ends red and names the settings.

- `wledlab.py flash` checks the image's release name itself, before anything is written, and tells
  the lamp to skip its own check. WLED 16.0.1 compares the uploaded name with the bytes that follow
  it on the stack (`bufToString` ends its copy at the buffer's end), so TycDodecaRechts refused an
  image of its own release on 2026-11-18 (`current='ESP32', uploaded='ESP32\xe9…'`), and the tool
  ended in a `UnicodeDecodeError` on that answer instead of reporting it. The refused upload had
  already reset the lamp's segments, which then show no colours or palettes until a restart. Now an
  image of another release, one that declares none, one whose description is newer than version 1
  (the lamp skips its whole check, and from version 2 on that check covers more than the name) or a
  missing file is refused before the upload; the lamp's answer is reported as text, before the undo
  begins; and after an upload that ends without the new firmware the lamp is restarted and gets its
  look back, whatever it answers on the way. A request whose answer was cut short is tried again
  like one that timed out.

- Exoy scene periods come from emulator runs, not a hardware-calibrated
  factory pace: the recorded means are 18.4–19.9 ms for 67 scenes and 22.5 ms
  for Rhythm Run and Gloze. A reported TycDodecaRechts run with a fixed 18.5 ms
  period counted 54.1 engine frames/s against 55 reported shown, compared with
  62.5 against 43 in the earlier configuration. These counts do not establish
  that every frame reached the LEDs.

- `wledlab.py install --cfg` accepts a remote list the overlay names: it checks it like every other key
  instead of reporting the change as dropped remotes (TycDodecaLinks, 2026-11-18: a new controller got
  its three remotes from its overlay and the install ended red). A list the write dropped still fails it.

- `wledlab.py install --cfg` sets a locked controller's OTA switches (`ota.lock`, `lock-wifi`, `aota`,
  `same-subnet`) through the security form with the OTA password. WLED 16.0.1 hears them in a
  `/json/cfg` body only with the OTA lock off (`cfg.cpp`), so on a locked controller the write
  ended with `cfg: MISMATCH` although everything else had landed.
- GLORB effects preserve the original palette interpolation, brightness scaling
  and nonwrap index arithmetic when built against WLED 16.
- GLORB Black Hole, Frizzles and Tartan add pixels with the original rounding:
  on overflow each channel becomes `v*255/max`. WLED 16's ratio-preserving add
  landed one step lower (Tartan: 254 where the original code renders 255).
- GLORB Black Hole no longer reads its first checkbox, which the original ignores:
  with palette 0 its stars take the primary colour whether or not it is ticked.

- GLORB Running now advances the spatial phase before its first sine sample,
  matching the original loop. The correction removes a one-cell brightness-wave
  offset while preserving the phase saved between frames.
- `fleet/` builds apply `patches/frozen-segment-reset.patch`: on WLED 16 a `/json/state`
  request that changes the effect and sets pixels with `i` left the segment frozen and black,
  and an effect change blanked a frozen segment. The reset now waits until the segment is
  unfrozen.
- `wledlab.py install --restore` and `flash` put the look back with the preset it was: the
  request names the preset (`pd`) and uses the one-shot transition (`tt`). Before, the lamp
  reported no preset afterwards, so Home Assistant lost the curtain's look and ended the squid
  scene while the squid still played, and `transition: 0` stayed as the lamp's setting.
- Fleet releases cut on one day get different build stamps (`YYMMDDn`). Both would have been
  `YYMMDD0`, and `wled:flash` proves the flashed image by that stamp.
- Remote button 2 no longer switches the couch strip off: the couch's boot
  layout moved from preset 2 to 250, out of the slots the remote's number
  buttons call. The `fleet/remote.json` map and `install --remote` added with
  it are gone again: they rested on a fallback effect WLED 16.0.1 never shows,
  and the map cost the re-press of a current preset and the end of night mode.
- `verify` refuses a non-positive `--samples` or `--interval` before it touches
  either lamp, instead of switching both through every preset and failing each
  on an empty sample window.
- `install --cfg` replaces the README's bare `curl` of `cfg-overrides.json`.
  Unpatched WLED 16.0.1 clears paired ESP-NOW remotes when a `/json/cfg` write
  omits `nw`; fleet images carry the fix and the tool also carries the lamp's
  `espnow` flag and remote list along and reads each override back.

- The historical sample-format record reports AGC variation with room sound
  after enabling `I2S_USE_16BIT_SAMPLES`. Reported AGC/dBA correlations were
  -0.903 for the patched setup and -0.968 for the reference microphone; the
  paired samples and alignment are not supplied here. These figures do not
  establish the microphone transfer or current firmware equivalence.

[Keep a Changelog]: https://keepachangelog.com/en/1.1.0/
