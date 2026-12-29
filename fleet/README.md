# Fleet builds and lamp content

This directory builds firmware and packages lamp content into release bundles.
`bundle-fleet.json` selects the files; tycstation/tyclamps selects deployed releases
in `lamps.yml`. Read `/tyclamps.json` and `/json/info` on a controller for its state.

Controller addresses and hardware IDs are in the private inventory.
The syslog host (the Loki `host` label) of each of the six fleet lamps is the first label of its host name in
the rollout repository's `lamps.yml`, which is also its mDNS name: `tyccouch`, `tycmoon`, `tycglorblinks`,
`tycglorbrechts`, `tyccurtain` and `tyckitchen` (the Tyc names since 2026-12-09; `tyckitchen` retains its
enrolled bundle/credential key `dodeca`, distinct from the Exoy dodecahedrons `exoy_left`/`exoy_right`).

Read the [colour contract](colour-contract.md) before changing colour content.

```mermaid
flowchart LR
    Files[Tracked source and content] --> Bundle[Fleet release bundle]
    Bundle --> Pins[tyclamps lamps.yml]
    Pins --> Deploy[One controller at a time]
    Deploy --> Readback[Marker and configuration readback]
```

## Build

```sh
git clone --depth 1 --branch "$(cat fleet/wled-tag)" https://github.com/wled/WLED.git ../WLED
nix shell nixpkgs#platformio-core nixpkgs#nodejs --command fleet/build.sh ../WLED
```

Keep this checkout apart from any WLED clone used for upstream work: build.sh refuses
anything but the tag `fleet/wled-tag` names.

Renovate moves `fleet/wled-tag` and merges patch and minor updates after checks pass. The cube and Exoys
take that tag through their tycwled pins. A release that breaks patches or changes preset IDs needs a port.

The required `test` check combines unit tests and firmware builds. Unrelated changes skip compilation. A WLED update builds
all three images. [check_cfg_compat.py](check_cfg_compat.py) compares the core configuration keys, arrays
and revision compiled for each image against the deployed schema, and the keys of `/wsec.json` (written and read),
which `/json/cfg` does not show: a renamed one costs a lamp its Wi-Fi password. It also stops on a comparison of the
stored settings version it does not list: `build.sh` stamps the build day as `VERSION`, so a migration a WLED release
keys on its own version is skipped on a lamp whose image was built after that date. Review migrations before
changing those lists. The rollout still compares actual values on each lamp after flashing. The unit tests run with
a checkout of the WLED release, so the patch tests that read WLED's source run on every pull request.

A usermod's `addEffect(255, ...)` takes the next free effect id, and WLED leaves the order in which usermods
register to the linker (`wled00/dynarray.h`). The effect id checks replay WLED's source for one order;
[check_usermod_order.py](check_usermod_order.py) reads the order a built image has from its ELF and stops a
release whose image registers them otherwise or holds another usermod. `fleet_glorb` is checked here, the cube and
the Exoys call it from their own build with the pinned checkout.

An image with an effect map (`fleet_glorb`, the cube's, the Exoys') is built with `FLEET_STOCK_FX_BELOW=220`
(`fleet/patches/pinned-stock-effects.patch`): it takes WLED's own effects below id 220, the ones of 16.0.1, so a
release that adds effects moves none of the usermods' ids. Its lamps do not get the added effects; `fleet_esp32`
and `fleet_gledopto` do.

Keep the ELF of whatever is on the
lamps: it decodes their crash lines.

`fleet_esp32` (couch, Moon) keeps the stock `ESP32` release name, so a stock WLED `ESP32` image still passes OTA
validation and would silently drop the fleet usermods and patches: never update these lamps with a stock image.

Remove a patch only when the fleet's pinned
release includes its fix.

The Exoy and cube builds share the fleet patches. tyclab/tycExoyWled's `wled/build.sh` and
tyclab/tycHyperWled's `port/wled/build.sh` each apply every `fleet/patches/*.patch` of the tycwled commit their
repository pins. A patch changed or removed here changes those builds when
that pin moves (`6007-rgbcct-readback-abl.patch` adds `PolyBus::scaleCCTPixel()`, which host harnesses mocking
`PolyBus` around `BusDigital::applyBriLimit()` must stub).

| Patch                                                                                                                    | Fixes                                                                                                                                                                                                                                                         | Upstream                                                                                                          |
| ------------------------------------------------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------- |
| [`5885-partial-config.patch`](patches/5885-partial-config.patch)                                                         | A partial `/json/cfg` write that loses paired remotes, FPS, global auto-white mode or gamma                                                                                                                                                                   | Pending [WLED #5885](https://github.com/wled/WLED/pull/5885), taken at `adffde4b8bf03f8a506ab0477a42b977215c3a34` |
| [`6007-rgbcct-readback-abl.patch`](patches/6007-rgbcct-readback-abl.patch)                                               | `PolyBus::getPixelColor()` truncating 32-bit `RGBW32()` through `RgbwColor(uint8_t)` on 16-bit/RGBCCT buses (blacking out non-blue pixels under ABL) and `BusDigital::applyBriLimit()` losing per-pixel WW/CW ratio via global `Bus::_cct`                    | [WLED #6007](https://github.com/wled/WLED/issues/6007); fixed by buffer scaling on upstream `main`                |
| [`cfg-persist-race.patch`](patches/cfg-persist-race.patch)                                                               | `serializeConfigToFS()` clearing `configNeedsWrite` after flash write (losing a concurrent `/settings/2D` or settings save on Core 0), `doReboot` `\|\|` guard skipping pending writes, and `ota.same-subnet` omitted from `/wsec.json` on OTA-locked reboots | No upstream issue                                                                                                 |
| [`image-heap-floor.patch`](patches/image-heap-floor.patch), [`image-file-buffer.patch`](patches/image-file-buffer.patch) | The Image effect's GIF decoder and open file taking the internal heap below WLED's 15 kB floor (the heap guard switched a GIF look to Solid)                                                                                                                  | No upstream issue                                                                                                 |
| [`frozen-segment-reset.patch`](patches/frozen-segment-reset.patch)                                                       | Since WLED 16 (upstream `ee9ac947`, [WLED #4658](https://github.com/wled/WLED/pull/4658)) a reset blanks a frozen segment's pixels                                                                                                                            | No upstream issue or PR                                                                                           |
| [`beat88-strip-now.patch`](patches/beat88-strip-now.patch)                                                               | `beat88()` and the beat functions read `millis()` instead of `strip.now`, so sync and `tb` do not move stock effects                                                                                                                                          | None named                                                                                                        |
| [`build-vid.patch`](patches/build-vid.patch)                                                                             | `/json/info` reported the `VERSION` constant, which nothing in the image names for a tool to read: it now reports the one `WLED-VID-v1` record the image compiles in                                                                                          | Fleet only                                                                                                        |

Partial configuration writes must preserve
paired remotes, FPS, global auto-white mode and gamma.

### Unbuilt firmware finding: curtain DDP handover flash

Offline reproduction on fleet build `5a84b8c` (`tyccurtain`, WLED 16.0.1) showed a core-0/core-1 race on stream handover: DDP packets are handled on core 0 while the render loop runs on core 1 with no shared lock (`e131.cpp:78`, `udp.cpp:423`, `FX_fcn.cpp:1695`). A first DDP packet arriving during a native `show()`, or during `exitRealtime()`, sends native pixels at brightness 255 past the output table (computed channel maxima 219/138/243 vs. steady 29/8/39). That forced native-render/DDP-receive overlap reproduced an offline brightness spike with no white pixel; its causal link to the observed white flash remains unproved. Proposed fix, not built (operator dropped the flash for now): one task-level mutex around `show()`, accepted DDP writes and realtime exit, with the timeout decision inside it.

## Release

A push to main releases the fleet family by itself when the bundle of its commit differs from the newest published
release: an image whose source changed or whose published image lacks its build record, or lamp content the manifest
lists (cfg, presets, files, the tool `wledlab.py`). [fleet-release.yml](../.github/workflows/fleet-release.yml)
decides with `bundle.py release`, names the tag `fleet-<YYMMDDN>-<short sha>` with the next stamp of the UTC day,
builds and publishes the release, and calls tycstation/tyclamps' rollout trigger (the secret `ROLLOUT_HOOK_URL`;
tyclamps README, "Rollout trigger"), which rolls it out. A push whose bundle equals the newest release prints
`Nothing to release: …` and builds nothing. Release runs go one at a time in order and none is cancelled, so two merges close together get
two stamps. The stamp holds one digit for the day's count: the eleventh release of a UTC day fails with that reason,
and main's next push after midnight UTC releases the change, since it compares with the newest published bundle.
The secret is the trigger webhook of tycstation/lamp-rollout-trigger, kept in the environment `rollout`, which admits
main and the `fleet-*` tags alone. When the trigger step fails for a missing or revoked secret, the release is
published and tyclamps takes it at its hourly schedule, and the pipe in tycpve's `tofu/lamp_rollout_trigger.tf`
makes the secret again.

A tag pushed by hand still publishes its commit's bundle, for a re-release or after a failed run; take a digit above
every fleet stamp of the day:

```sh
git fetch origin --tags
tag=fleet-$(date -u +%y%m%d)0-$(git rev-parse --short=7 origin/main)
git tag "$tag" origin/main
git push origin "$tag"
```

A release of the fleet family is one bundle: `bundle.json` names each image, the tool `wledlab.py` and each lamp's
cfg files (in order, a later file's key winning), presets and files with their sha256, and `bundle.tar.gz` holds it
and every file it names.

The images and the bundle name no syslog collector: it is an address of the network the lamps are in. A rollout names
it in the lamp's private file, beside the PIN and the OTA password (`"collector": {"host": "<IPv4>", "port": <n>}`),
and `deploy` writes it to `um.Syslog` on a lamp whose image carries the usermod, before the lamp's cfg files. A lamp
keeps the host it stored, so with a collector named `deploy` also reads a current lamp's `um.Syslog` and rolls out
again when it holds another: a moved or a lost collector reaches the lamp with the next run.

A tag `fleet-<YYMMDDN>-<short sha>` on a commit of main (the day and a digit that rises within it), the workflow's
own or one pushed by hand, names the commit whose bundle is published. The workflow refuses a tag whose short sha is not the tagged commit, whose commit is not on main, whose stamp is not above the stamp of every
family tag on main, or when a family tag on main sits on a commit that is neither the tagged one nor its ancestor: a
release tags the top of the family's history, and a rollback is a hold where the lamps' pins live. A family tag off main
never published and counts for nothing; a mistyped high stamp on main holds every later stamp above it. It builds only
the images whose source differs from the previous bundle's (the newest earlier release with a `bundle.json`) or that lack
the image record there (`vid_source` is not `"image-record"`). An image's
source is the hash of the tracked files its inputs name (build script, overrides, patches, usermods and the checks its
build runs; not the release workflow and no `README.md`), its effect map, its table entry and the WLED version. A built
image is built with the stamp as its `vid`, which the tool reads back from the record the image compiles in
([`build-vid.patch`](patches/build-vid.patch), what `/json/info` reports); it is a release asset with its `.elf`; the others keep their file, `vid` and
`built_by`, the release whose assets hold their `.elf`. So a change to a look, the tool, a test or a document outside
the inputs reflashes no lamp; raising an image's `epoch` rebuilds it on unchanged sources. The build fails when a listed
file is not tracked, when a preset names an effect id that is neither WLED's own nor in its image's effect map, or when
the lamp's cfg files, merged, ask for a `/json/info` value (`"wledlab"`) its image does not carry. The release is
created as a draft, gets its assets, and is then published.

A lamp file's
name is a plain file name, not `tyclamps.json` or `presets.json`, without `cfg.json` or `sec` in it and not starting
with `index.`: WLED restarts on an upload whose name holds `cfg.json`, never serves one that holds `sec`, and takes
`index.*` for its own page.

## Flash

Deployment uses the family bundles pinned in tycstation/tyclamps.
For a manual recovery,
set `COUCH_HOST` or `GLORB_LEFT_HOST` from the private inventory. Flash one lamp at a time and stop if it does not
come back.

```sh
python3 wledlab.py flash --host "$COUCH_HOST" --firmware fleet/out/fleet_esp32.bin --release ESP32 --credentials-file /path/to/private-couch.json
python3 wledlab.py flash --host "$GLORB_LEFT_HOST" --firmware fleet/out/fleet_glorb.bin --release ESP32-S3_8MB_qspi --credentials-file /path/to/private-glorb-left.json
```

`flash` reads the build number from the record the image compiles in ([`build-vid.patch`](patches/build-vid.patch)),
refuses before the upload when `--expected-vid` names another, and fails when the lamp reports another number after
the upload. An image built before that patch carries no record: `flash` then needs `--expected-vid`, the number the
image was built with (`WLED_VID` of `fleet/build.sh`, without it the build day as `YYMMDD0`, or the image's `vid` in
the release's `bundle.json`), and `deploy` takes the manifest's `vid`; the lamp must report that number after the
upload, and the result line names which of them it matched. When the lamp reported that number before the upload
too, the check cannot show which image booted; the flash prints so.

On a GLORB, also run
`install --effects glorb/wled16-port/effects.json` afterwards with the same
`--credentials-file`: the port presets need the glorb_fx IDs.

Pass `--skip-validation` only when the release name changes on purpose.

The updater temporarily unlocks OTA, restores its protection before checking
configuration, and relocks settings even after a failed upload. If the device
cannot be reached to relock it, recover that device before continuing.

For the reviewed classic-ESP32 upgrades from 0.15.1, 0.15.3 or 0.15.4 only, add
`--cfg-migration 0.15-to-16.0.1`. This predicts v16's configuration from the original
snapshot and still compares every resulting field.

Pass `--mac` to verify the controller identity before upload; after a
reboot the MAC must always match. Snapshots are private files under `captures/flash/`.

Neither GPIO changes nor lost microphone, Wi-Fi or preset settings are ignored.

A controller with `ota.same-subnet` true and no settings PIN (a factory DOM-WLE-A, or any such controller right
after the 0.15 migration) refuses an upload from another subnet ("Access Denied", "Client is not on local
subnet.") and changes nothing: first post `{"ota": {"same-subnet": false}}` with `wledlab.py install --cfg`, or
flash from the lamp's subnet.

The fleet's settings PIN and OTA password are stored per device in OpenBao's `secret/hatyc/creds` by tycpve's
`bao:seed-wled-security` job.
Credentials: [protected maintenance](../README.md#protected-fleet-maintenance).

## Configuration and wiring

The overlays below rely on #5885's partial-config fix (`patches/5885-partial-config.patch`, in every
fleet build since 2610050), so apply them only to such a build.

The overlays of the couch, the curtain and the Moon write no relay setting and no microphone type or pin, and the
Moon's writes no output: these stay in each controller's own cfg. Read from `/json/cfg` (HTTP GET) on 2026-12-05: TycCouch
(DOM-WLE-A) relay pin 12 `rev: false`, digital mic type 1 on 26/5/21; TycCurtain (GL-C-618WL) relay pin 18
`rev: false`, PDM mic type 5 on 32/15; TycMoon relay pin 2 `rev: false`, 64 LEDs as 8 × 8 on GPIO 18.
This README until 2026-12-04 explained `rev: false` as the ticked Invert box, which the GL-C-618WL manual
prescribes: WLED loads the key as the opposite of its relay mode (WLED 16.0.1 `cfg.cpp`:
`rlyMde = !relay["rev"]`). It recorded TycMoon as an ESP32 with 8 MB flash in the 4 MB layout. The manual and
the flash layout were not re-read.

- On the curtain's GL-C-618WL (`fleet_gledopto`, an Ethernet build run on Wi-Fi), preserve the Wi-Fi settings and
  use the controller's Wi-Fi MAC for the host reservation. Ethernet is off (`eth.type` 0 in the overlay, read
  from the curtain on 2026-12-05). Recorded when it was switched off (commit `574f2cf`, 2026-10-05): the idle
  Gledopto Ethernet driver held about 23 KB of heap, which the 68 × 42 canvas, the Image effect's GIF decoder
  (about 24 KB) and the sound-reactive 2D effects need; with it on, effects failed with "effect RAM depleted"
  (syslog error code 8).

For the curtain overlay:
Apply it with
the patched fleet build, which preserves unrelated settings on a partial configuration write.
Set `CURTAIN_HOST` to the address from the private inventory.

```sh
python3 wledlab.py install --host "$CURTAIN_HOST" --cfg curtain/h70b5-gledopto.json --credentials-file /path/to/private-curtain.json
```

No bundle carries the curtain's ledmap and `deploy` installs none. After a filesystem loss or a controller change:

```sh
python3 wledlab.py install --host "$CURTAIN_HOST" --ledmap curtain/ledmap.json --credentials-file /path/to/private-curtain.json
```

Without a `ledmap.json` on the controller the cfg matrix applies: three 20 × 26 panels at
x = 40 / 20 / 0 in output order, vertical, string 0 on the right, a 60 × 26 canvas of
evenly spaced strings and rows.

A realtime stream to the curtain addresses its LEDs, not its canvas: "Respect LED Maps" (`if.live.rlm`) is off, so
pixel k of a DDP stream is LED k of the three outputs, 0 to 1559 (WLED 16.0.1 `FX.h:952-954`). The 1,296 canvas cells
without an LED are not sent: a frame is 4 datagrams of 1440 bytes instead of 6. Effects, presets and GIFs keep the
ledmap. Two things look wrong while a stream plays, and only then: Peek and `wledlab.py capture` lay the LEDs out as if
they were canvas cells (`ws.cpp:231`), and a live override (`lor`) shows the lamp's own effect without the ledmap. A
sender follows the setting: the lightshow reads it at every arm.

The cable's 36 V and GND conductors and the three panels'
converter boards stay as built; GND is shared between the controller and the panels.

The 36 V adapter never
connects to the Gledopto (5–24 V input).

The old couch ESP32 remains retired. Its retained record reports brownout resets on
that strip and supply; the DOMRAEM record reports none during its stated white and
strobe trials (`git show 8a2f624:fleet/README.md`, lines 470–475).

The DOMRAEM is the permanent couch controller. Its per-LED current is
the 5 V model (`ledma` 55) with an 8 A global limit, the supply's rating: WLED estimates full white
at 16.8 A and scales it to about 120/255. Operator, 2026-10-07: at this setting the far third no
longer shows the yellow-green cast it had at full white under the WS2815 model (`ledma` 255,
12 mA per LED, where the cap never engaged), and raising the limit brings the cast back.

Curtain power:

The global limit `hw.led.maxpwr` is 0, so each output limits itself: 2500 mA at 30 mA per
LED. WLED 16 applies a non-zero global limit instead of the per-output ones
(`BusManager::applyABL`), and a global limit that leaves less than 1 mA per LED (WLED's idle
estimate, 1560 mA here) after the ESP's reserve holds the curtain near black.

The historical plug observation reports about 118 W at full white with 4000 mA
per output and ledma 15, and a trip of the Govee 36 V 3 A adapter. It does not
measure LED current or per-panel conversion efficiency. The current settings
are 2500 mA per output at ledma 30; `3 × 2.5 A × 5 V = 37.5 W` is a nominal
calculation from those estimator limits, not a measured wall-power ceiling.
The controller has a separate USB supply.

The middle converter failed during that test and was replaced with the same
kind of board. No per-board power rating is recorded here.

Keep the per-output limits at or below 2500 mA at `ledma` 30: the full-white test at 4000 mA and `ledma` 15
tripped the adapter, and the middle converter failed in it.

## Remote

The release bundle ships [remotes.json](remotes.json) as the final configuration overlay.
It enables the two paired ESP-NOW remotes. `wledlab.py remotes` shows the last sender a lamp heard.
The overlays that write `nw` (the couch, the two Exoy lamps and the HyperCube) carry ESP-NOW on and the
same two remotes, because a `/json/cfg` write with an `nw` block replaces the lamp's paired list. The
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

The seven non-cube lamps have remote looks in slots 1–7; the cube has slots 1–4.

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
but the boot playlist 250 carries `"on": true`, the look as much as the playlist and the test pattern: without a brightness it
is what switches a lamp that is off back on. A WLED controller that sends sync in group 1 does not
set their brightness: both overlays set `if.sync.recv.bri` false (the curtain and the couch receive
no sync at all). This holds while the lamp receives colour, effect or palette by sync: with all four
off WLED takes the sender's brightness anyway (`udp.cpp`, `someSel`).

`tests/test_presets.py` checks each lamp’s recall behaviour. The family bundles carry the files to tycstation/tyclamps.

## Spares

Putting a spare into
service needs its role's configuration, a settings PIN and OTA password, and a test of the outputs
the role uses.
A spare that becomes a lamp gets a row in
[`bundle-fleet.json`](bundle-fleet.json) (its image, and as cfg its overlay, then
[`remotes.json`](remotes.json)) and a place in the rollout repository's lamp list.

Operator, 2026-12-02: "drop spares, we add them when needed"

## Content rules and retained quotations

The dated quotations below retain their original scope; they do not prescribe reapplying a completed change.

Operator, 2026-11-06: sync stays off where the lightshow does not need it.

Exoy controllers, operator 2026-11-18: one controller per
dodecahedron.

Each Exoy controller has its own I2S microphone since 2026-11-20 (AudioReactive type 1, SD 26, WS 5, SCK 21,
`overlays/exoy-*-domraem.json`); sound sync is off.

Exoy current limit: 6000 mA at 55 mA per LED (operator, 2026-11-18: "set limit back to 6A").

Exoy boot behavior, operator 2026-11-19: "if we have power outage this happens and this an antipatern"

Each Exoy lamp boots off with its preset 250 loaded (the ten looks of "Exoy calm cycle" at five minutes each,
without power).
It stays dark until someone switches it on and then shows the first of them, not one plain
colour (operator, 2026-11-17).

Exoy brightness, operator 2026-11-19: "exoy brightness is artefact of stupid agent in the beginning. give full brightness range free."

TycStation, operator 2026-11-23: "THeme of tycstation follfolws the
website theme", "red blue"

The TycStation GIFs and the usermod palette use mixed website RGB anchors (`--blue`, `--violet`, `--red`); pure
blue/red lamp anchors are not implemented.

Orientation, operator 2026-11-24, with column 0 green, column 10 blue and rows 0 to 2 red: "green atz wall directly behuind", "blue circles straight up
front", "red bottom blue top half fort both."

GLORB layout, operator 2026-11-09: "a
'front' display and backside ambient"

GLORB motion, operator 2026-11-25: "window sided with colour turning animation should 1/2 speed", "No both
glorbs ship window side", "clour should rotate in the other direction on left one"

White, operator 2026-11-18: "no white except it is white really
selected"

Completed controller replacement, operator 2026-11-20: "switch over to them and make the other spares"

Theme consistency, operator 2026-11-30: "no living room light scenes all devices should
match"

One-time speed reduction, operator 2026-11-30: "slow down all animations ... all down 20%"

Remote integration, operator 2026-11-18: "fully integrate both into house
modes etc. also on remotes"

GLORB frames, operator 2026-11-25: "looks good ship it"

GLORB animation request, operator 2026-11-24: "make a better animation
for glorb"

GIF colour complaint, operator 2026-11-23: "why the fuck is white in
this?"

Cube pairing request, operator 2026-11-20: "Pair cube"

Superseded microphone-less controllers, operator 2026-11-18: "they don't have mic use
sound sharing"

Historical curtain slot assignment, 2026-10-07: presets 2 and 3 "PS Fuzzy Noise", the operator's pick of 2026-10-07 (palette
Ocean, Speed 62, Particles 26, Bounce 104, Friction 67, Scale 5, Collide on, brightness
28).
