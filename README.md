# tycwled

Tools and data for porting GLORB effect routines to WLED 16, restoring factory
firmware and configuring the lamp fleet. The repository is public.

## Process

```mermaid
flowchart LR
    Factory[Factory files and disassembly] --> Model[Prove mechanism offline]
    Model --> Port[Usermod and verbatim palettes]
    Port --> Checks[Offline tests and generated-file checks]
    Checks --> Build[Build WLED and flash target]
    Build --> Install[Install and read back configuration]
    Install --> Verify[Compare with factory lamp]
    Verify --> Evidence[Save acceptance evidence]
    Credentials[Private PIN and OTA credentials] --> Unlock[Unlock settings for maintenance]
    Unlock --> Maintain[Install files or flash firmware]
    Maintain --> Relock[Restore OTA lock and relock settings, including on failure]
```

Repository working rules: [AGENTS.md](AGENTS.md).

## GLORB effects and factory data

The GLORB ships a closed fork of WLED 0.14.4. Its twelve factory presets do not
use a single stock effect — every one of them calls a custom effect the fork
added at fx 189–193 and 195 (Colorwaves, Running, Frizzles, Black Hole, Hiphotic,
Tartan). There is no source release.

The six effects are disassembled out of the public factory firmware image and
reimplemented as a WLED 16 usermod, and the factory palettes are shipped
verbatim. Timing, physical output and microphone response have separate verification requirements.

Three pieces, all in this repo:

1. `glorb/usermod/glorb_fx/` — the six effects as a WLED 16 usermod. You build
   WLED with it or use the GLORB image in a matching [fleet release](fleet/README.md#release).
2. `glorb/wled16-port/` — `ledmap.json`, `presets.json`, six custom palettes and
   the cfg keys to post.
3. `glorb/factory-0.14.4-GLORB.1.3/` — the factory files, for rollback.

## GLORB owners: start here

You need a computer on the same network as the lamp (Python ≥ 3.10, `make`,
`curl`), the lamp's IP (router DHCP list, the WLED app, or
`http://wled-<xxxxxx>.local`), and PlatformIO to build the firmware. For
`verify` you also need a second GLORB still on factory firmware with its factory
presets — "ref" below is that lamp, "target" the ported one.

### 1. Build the firmware

```sh
git clone --depth 1 --branch v16.0.1 https://github.com/wled/WLED.git
for patch in fleet/patches/*.patch glorb/patches/*.patch; do git -C WLED apply "$PWD/$patch"; done
ln -s "$PWD/glorb/usermod/glorb_fx" WLED/usermods/glorb_fx
cp glorb/usermod/glorb_fx/platformio_override.ini WLED/
cd WLED && pio run -e glorb_port
```

`audioreactive` must stay in `custom_usermods` — two of the fork's effects have
Sound Reactive branches, and the GLORB has a PDM microphone (`dmType 5`). The
override sets `-D I2S_USE_16BIT_SAMPLES`; the recorded GLORB/S3 microphone
investigation found no usable response with its 32-bit sample configuration.

`glorb_fx/icache_32kb.py` selects a 32 KB instruction cache. On the 2026-11-21
bench S3, the retained instrumented UART record reports 549.3 loops/s at 16 KB
and 3,022.2 at 32 KB. It is not a benchmark of the present fleet image. See
`glorb/usermod/glorb_fx/README.md`, "Instruction cache".

### 2. Flash it

Upload `.pio/build/glorb_port/firmware.bin` at `http://<lamp>/update`. If the
lamp answers "Access Denied — Client is not on local subnet", you are on a
different VLAN than the lamp: either flash from the lamp's own subnet or clear
`ota.same-subnet` first. OTA does not touch the filesystem, so presets,
palettes and the ledmap survive.

### 3. Find the effect IDs

The usermod registers with `addEffect(255, …)`, and WLED fills the reserved
gaps in its own mode table first — so the IDs are assigned at boot and are
**not** guaranteed to be the ones below. Read them off your lamp:

```sh
curl -s http://<lamp>/json/eff | python3 -c 'import json,sys; [print(i,n) for i,n in enumerate(json.load(sys.stdin))]'
```

On WLED 16.0.1 they land at 142 Colorwaves, 169 Running, 170 Frizzles,
171 Black Hole, 220 Hiphotic, 221 Tartan. The committed `presets.json` uses
those. If yours differ, remap the `fx` values before installing.

### 4. Install the files and the cfg

```sh
python3 wledlab.py install --host <lamp> \
  --ledmap glorb/wled16-port/ledmap.json \
  --presets glorb/wled16-port/presets.json \
  --effects glorb/wled16-port/effects.json \
  $(for n in 0 1 2 3 4 5; do echo --palette glorb/wled16-port/palette$n.json; done) \
  --cfg glorb/wled16-port/cfg-overrides.json
```

`--file <path>` (repeatable) stores any other file under its own name, such as a GIF
for the Image effect; an animated GIF a preset names must then show at least three
different liveview frames in three seconds. WLED's Image effect keeps the GIF it plays
open, and a file replaced under it stops the effect on one frame until the segment is
reset, so a segment that plays a file about to change gets another effect for the
upload and its look back afterwards, also on a lamp that is off; where something else has set
the lamp meanwhile, only the fields the tool changed and the lamp still shows go back. A lamp that something
else switches off during the check (a home automation, a remote) fails it with that
reason. `--restore` puts back the power,
brightness and segments the lamp had before the presets were recalled, ends a segment the last
preset left that the look lacks, and judges by the lamp's answer to that write: a look something
else sets afterwards passes. If that preset moves,
its marker follows the unchanged look to its new slot; if removed, the marker is cleared.
An active playlist that changes or disappears is refused before uploading: stop it first. A playlist
sent to the lamp whole (playlist 0, Home Assistant's curtain cycle) is not ended: its presets are
written and not recalled, and it reads each from the file when it comes to it. A preset that
does not read back as written makes `install` exit non-zero.

A file the lamp already holds byte for byte is not sent again. A changed one is written over its old
copy where both fit side by side, as WLED's file system keeps the old copy until the new one is
complete; where they do not (the curtain has room for no GIF twice), the old copy is deleted first.
The old copy must read whole against the lamp's own file list before either, and when the new bytes
do not read back, after three tries, the old ones go back and are read back, unless the lamp still holds
them whole. A copy that would not fit even with the old one gone, with one block kept for the marker
`deploy` writes last, fails before anything is deleted.
`presets.json` goes up compact, as
WLED writes it itself; what the lamp reads back decides whether it arrived, not the upload's
answer, and the upload is repeated until it has. If it never does, the earlier presets go back and
`install` exits non-zero. Presets are
recalled only when `presets.json` changed or a file a preset shows (a segment name) changed, so
adding a palette or another file leaves the lamp's look alone.

`install` reads every file back byte-for-byte, then recalls each preset and
compares every segment field. `--effects` compares the lamp's `/json/eff`
against `effects.json` only after the uploads and exits on a mismatch, so
check the IDs (`GET /json/eff`) before running `install` on a new build.
`--cfg` posts the overrides — the factory's gamma, FPS, the power cap and the
factory's microphone squelch 4; see the gamma note under "GLORB facts" for why
only a `fleet_glorb` image may carry that gamma — and reads every key back. An
override with a `um` block goes out over the lamp's own usermod blocks: such a
write runs every usermod's settings reader, and Syslog's resets what it lacks. Do not post that file with a bare `curl`: unpatched WLED 16.0.1
drops every paired ESP-NOW remote on a `/json/cfg` write that carries no
`nw` block (`cfg.cpp` clears the list before it looks for one, since
PR 4654), so `--cfg` sends the lamp's own `espnow` flag and remote list
along with the overrides; fleet images also carry the partial-config fix. WLED uses `nw.espnow`, `wifi.sleep`, `wifi.txpwr`,
`id.mdns` and `id.inv` only when it connects (`wled.cpp` `initConnection`,
`initInterfaces`; a `/json/cfg` write stores them and does not reconnect), so
`--cfg` restarts the lamp once when it changes one of them and then puts back
what the lamp showed (a recall with `--restore` does that itself). While the
lamp plays a live stream such a write is refused before anything is written,
so a run after the show still restarts it. A lamp that got ESP-NOW from an
install and was never restarted hears no remote.

### Protected fleet maintenance

The fleet uses WLED 16.0.1's settings PIN and OTA/Wi-Fi locks. State controls,
presets and realtime lightshow input remain available. WLED's PIN unlock is a
global device flag, so maintenance briefly opens settings to the local network;
the tool relocks it when finished. Keep these devices on the trusted IoT network.

`secure --host <lamp> --mac <controller-mac> --credentials-file <private.json>`
sets the locks and checks that anonymous settings and OTA pages return 401,
while configuration, presets and the state API remain intact. The credential
file contains `pin` (four digits, other than `0000`) and `ota_password` (16–32
ASCII characters). Store it privately; do not commit it or pass secrets as
command-line arguments. Fleet credentials are generated in tycpve's OpenBao CI
seed job and passed to the tool in temporary files that CI removes afterwards.

Add `--credentials-file <private.json>` to `install` or `flash` for a protected
lamp. `flash` temporarily opens OTA and restores its original locks after reboot,
before comparing configuration; both commands relock settings on failure too.
If the lamp cannot be reached to restore its lock, the command fails: recover
that lamp before continuing with the fleet. `secure` uses the security form,
preserves the Arduino OTA and subnet settings, and never sends a partial
`/json/cfg` update. No firmware flash is needed to enable this protection.

`remotes --host <lamp> --mac <controller-mac> --credentials-file <private.json>`
prints the paired ESP-NOW remotes and the last sender the lamp heard. WLED
records every sender before it drops an unpaired one, but shows it only on the
PIN-locked Wi-Fi settings page, so this is how to learn a remote's address:
press one of its buttons, then run `remotes`. `--link <address>...` replaces the
paired list with exactly those addresses through `/json/cfg` (with the lamp's
`espnow` flag, which that write would otherwise drop) and fails unless the lamp
reads back the new list with nothing else changed.

### Rolling back to factory firmware

The images are in SNRGY's
[GLORB-WebInstaller](https://github.com/snrgy-studios/GLORB-WebInstaller)
(`bin/GLORB_0_14_4-1_3/firmware_gma_83.bin`). From WLED 16 upload it at
`/update` with the extra form field `skipValidation=1`; the partition table is
unchanged so OTA works. Then restore
`glorb/factory-0.14.4-GLORB.1.3/{presets,ledmap}.json`. The `cfg.json` there is
a scrubbed reference (SSID, mDNS name, coordinates, Hue IP and remote MAC
emptied) — set those in the UI, do not upload it verbatim.

Factory `presets.json`/`ledmap.json`/`palx.json` are SNRGY's data, redistributed
so owners can restore their lamps; the tooling is MIT (see `LICENSE`). The
factory firmware images are not redistributed here — fetch them from SNRGY.

## Verifying against a factory lamp

`make verify REF=<factory> TARGET=<ported>` recalls all twelve presets on both
lamps and captures them over the same window (100 s each, ~24 min), scoring
brightness distribution, hue, saturation, spatial structure, activity, peak and
lit-cell count, plus the current ratio. Both lamps end on preset 4.
`wledlab.py rescore` re-runs the structural criteria offline over saved
captures, so a tolerance change never costs another 24 minutes on the lamps.

`make verify` runs `make lint` first (pre-commit over the whole tree).
It passes `--restore-preset 4`; `wledlab.py verify` alone defaults to 1.
The [historical acceptance summary](glorb/experiments/acceptance.md) records all four sweeps.

To publish a new run, save verify's standard output. Device diagnostics go to
standard error. For private recordings and subsequent offline scoring:

```sh
mkdir -p captures
python3 wledlab.py verify --ref "$REF" --target "$TARGET" \
  --presets-file glorb/wled16-port/presets.json --restore-preset 4 \
  --save-captures captures >verify-summary.log 2>captures/diagnostics.log
```

Keep raw recordings and device backups in private storage. The historical
August measurement scripts also read the lamp addresses from `REF` and `TARGET`.

A failed verify run is the finding; do not tune by eye on top of it.

`verify` compares liveview statistics and each firmware’s ABL current estimate.
A current-ratio difference can come from the modeled output path; it does not
identify gamma or measure emitted light. Saturation is checked separately from V.
`rgbsum_r` is a normalized RGB sum, not a current measurement.

## Layout

- `wledlab.py` — stdlib-only CLI (`--help` documents every subcommand,
  including `analyse`, `calibrate-speed`, `check-ledmap` and `push-frame`).
- `glorb/usermod/glorb_fx/` — the six decompiled effects as a WLED 16 usermod.
- `glorb/experiments/2026-08-31-reversing/` — how they were recovered from the
  firmware image: disassembly and bounded comparison records.
- `glorb/factory-0.14.4-GLORB.1.3/` — factory `cfg.json`, `presets.json`,
  `ledmap.json`, `palx.json` (rollback set and source of truth for the port).
- `glorb/wled16-port/` — what to upload: byte-exact `ledmap.json`, translated
  `presets.json`, the six palettes `mkpalettes.py` emits, and `cfg-overrides.json`.
- `usermods/syslog_events/` — WLED events (boot and crash reason, Wi-Fi, heap,
  OTA, errors, live override) as RFC3164 syslog, for any ESP32 WLED 16 build.
- `usermods/tycstation_fx/` — the TycStation squid patterns as effects and the
  TycStation palette as a usermod palette, in every fleet build.
- `fleet/` — the builds our fleet runs, how they are released (a `fleet-*` tag)
  and deployed to the configured lamps by tycstation/tyclamps.
  `fleet/colour-contract.json` says what a written colour value means on each
  lamp family and where its curve acts (`fleet/colour-contract.md`).

## GLORB hardware and rendering

- 80 face LEDs on a 20×6 raster; physical pixels 0/21/62 are non-face and
  unmapped in the factory effect map. The
  cfg bus total stays 120. `ledmap1.json` on some lamps is a linear 0..82 map
  for app/sACN streaming; it plays no part in effect rendering.
- **The built-in palettes are not the same palettes.** WLED regenerated most of
  its built-in gradients from cpt-city `.c3g` sources after 0.14 and stores them
  brighter. Analogous 18, red channel, is `3,23,67,142,255` in the fork and
  `38,86,139,196,255` in WLED 16 — roughly the fork's values with a 2.2 gamma
  removed. Of the six palettes the factory presets use, only Atlantica 51 is
  byte-identical, and Atlantica was the only preset that matched before this was
  found. So the port ships the factory stops verbatim as custom palettes
  200–195; WLED loads a custom palette through the same
  `loadDynamicGradientPalette` as a built-in gradient, so identical stops give
  an identical `CRGBPalette16`.
- **On the GLORB build the table sits at the source, never at the output.**
  The other lamp families differ: what a colour value means on each, and where
  its curve acts, is in the [colour contract](fleet/colour-contract.md). WLED
  0.14.4 gamma-corrects user-set colours, palettes 2-5, per-LED JSON colours,
  realtime input (unless `no-gc`) and custom palette files at load, never
  rendered effect output; stock WLED 16 gamma-corrects the whole frame in
  `show()`, a realtime stream only while `if.live.no-gc` is false. On a
  stock 16 build the factory's `gc 2.8` therefore acted on every effect pixel as well
  (current ratios on presets 4/2/9 0.473/0.588/0.699, 1.047/1.104/0.979 at
  `gc` 1.0). `fleet_glorb` (`WLED_GAMMA_AT_SOURCE`) puts the gamma where
  0.14.4 does, as `gc.col`/`gc.val` say, forces the output gamma off and
  inverts none, so `cfg-overrides.json` carries the factory's `gc` exactly,
  and `if.live.no-gc` (the factory's too), which keeps realtime streams out of
  that gamma. Such an image reports `"gamma": "source-0.14.4"` in `/json/info`:
  `install --cfg` refuses those overrides on a lamp that does not (their
  `"wledlab"` block asks for it), and `flash` sets such a lamp's `gc` to 1
  before it puts on an image without that string. The six port palettes name
  their factory palette (`"builtin"`), which keeps their stops as they are, as
  0.14.4 keeps its built-ins. WLED's palette editor writes a palette without
  that key (`cpal.htm` `toJSON`), so a port palette saved from it takes the
  gamma at the next load and shows darker; reinstall it with `install`.
- **`fleet_glorb` adapts selected WLED 0.14.4 timing, gamma, output and envelope paths**
  (in `glorb/patches/`, defines set only in `glorb_port`;
  `fleet/check_glorb_engine.py` runs the configured code against 0.14.4 after
  every CI build). A frame starts once more than 1000 / fps ms have passed
  (0.14.4 `nowUp > next_time`): 24 ms at fps 42, as the factory image recorded
  on the bench (24.00 ms mean in all 24 recordings of the 12 presets; every one
  of the six effects returns `FRAMETIME`), where WLED 16 drew every 23 ms. The
  gamma is 0.14.4's (above). Each channel leaves as
  NeoPixelBusLg dims it, (v × (bri + 1)) >> 8 of the colour before brightness,
  with 0.14.4's current limit, instead of WLED 16's video scaling (rounded, the
  lowest bit kept on every channel above a quarter of the brightest, which at
  brightness 45 lit 14 % more LEDs). AudioReactive's limiter runs once per
  429 µs microphone step, as 0.14.4 runs it once per main-loop pass. WLED 16's
  built-in palette tables (0, 6, 11, 12 and 13-71) still differ from 0.14.4's;
  the factory presets use none of them.
- **Unmapped raster cells are part of the algorithm.** The ledmap sends 40 of
  the 120 raster cells to -1, and 0.14.4 maps every effect pixel access through
  the ledmap immediately — writes to those cells are dropped and reads come
  back black, so they drain the fade/blur feedback loop. WLED 16 renders into
  a full segment buffer and maps only at show, which kept those cells alive as
  blur reservoirs and lit 20-30% extra dim cells on the blurred effects. The
  usermod gates every pixel access on the engine's mapping table to restore
  the fork's topology (`glorb_cellMapped`).
- Every factory preset is single-segment at `bri 255`, `c3 16`, with `o1/o2/o3`
  off. The reference port changes segment `fx` and `pal` and adds top-level
  `on=true` and `bri=45`. Fleet overlays have separate slot and recall policy.
- The fork's effect metadata strings (slider names, the `2`/`v`/`g` flags) are
  in the firmware image as plain strings; the `g` flag is a UI badge, not
  something the render code reads.
- The debug image’s GLORB usermod vtable identifies JSON state and configuration
  handlers; its overlay slot points to the base no-op. Effects dispatch through
  their mode-table function pointers.
- Liveview reads the rendered frame before the output table; source conversions
  may already have acted. The archived runs record achieved sampling rates, not
  guaranteed renderer rates. A historical summary reports saturation 0.910/0.909;
  those two means do not establish equal colour processing.
- The recorded GLORB/S3 microphone setup required `I2S_USE_16BIT_SAMPLES` for a
  usable PDM response. The mechanism was not established. The historical record
  reports AGC variation with room sound, but the paired samples and alignment
  needed to reproduce its correlation are not retained at the cited location.
  The summary also reports peak-percentage/meter correlation −0.299.
  This does not establish the full microphone transfer or current firmware equivalence.
- Rollback OTA needs form field `skipValidation=1` (16 rejects unsigned images
  otherwise); the partition table is still factory. `ota.same-subnet` is a
  WLED 16 setting (default true; the factory 0.14.4 cfg has no such key) that
  blocks cross-VLAN OTA; `cfg-overrides.json` sets it false.

## Checks

| Rule                                                                                                                  | Enforced by                                                     |
| --------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------- |
| Never claim "by construction" — same palette ID ≠ same colours, same effect name ≠ same algorithm                     | `verify` structural criteria                                    |
| Custom palettes are the factory stops verbatim, ≤18 stops, first index 0, last 255, committed file = generator output | `make lint` → `mkpalettes.py --check`, `tests/test_palettes.py` |
| No preset may point at a built-in palette ID                                                                          | `tests/test_palettes.py`                                        |
| Ledmap: exact bytes `"map":[`, valid JSON, `width`/`height` before `map`                                              | `make lint`, `install` refuses                                  |
| Ledmap and palettes read back byte-exact, presets compared JSON-equal; every preset applied and all segments compared | `install`                                                       |
| Current ratio within ±15 % (n/a under 50 mA ABL estimate); brightness and saturation measured from the frames         | `verify`                                                        |
| Both lamps captured simultaneously over the same window; hue/saturation only from cells bright enough to have a hue   | `verify`, `compare`                                             |
| A written colour value's meaning is stated in one file; what its page lists as run is held against it                 | `tests/test_colour_contract.py`, `check_colour_contract.py`     |

CI (`.github/workflows/ci.yml`) runs `make lint`, the private-data check on every
commit of a pull request, `make test` and a gitleaks
scan of the full git history on every pull request and push to main.

`check-ledmap` requires a white-fill ABL ratio strictly between 0.9 and 1.1
and the byte marker `"map":[` in the target file; it does not compare the full map. It attempts to restore both lamps to
the requested preset even when a measurement or readback fails.
