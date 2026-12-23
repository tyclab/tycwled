# tycwled

Tools for building WLED images, installing lamp content and comparing liveview captures.
The GLORB port implements recovered effect routines; its retained comparisons cover the
named inputs and software boundaries, not whole-lamp or microphone equivalence.

Per factory preset and layer, what is checked and what the port does differently on purpose:
[glorb/LEDGER.md](glorb/LEDGER.md). Rules for what may be claimed: [AGENTS.md](AGENTS.md).

## Read a lamp

Set `LAMP_HOST` to the controller host without a scheme, `CONTROLLER_MAC` to its
Wi-Fi MAC and `CREDENTIALS_FILE` to its private credential file. Read the device
before choosing a bundle:

```sh
curl --fail "http://$LAMP_HOST/json/info"
curl --fail "http://$LAMP_HOST/tyclamps.json"
curl --fail "http://$LAMP_HOST/json/eff"
```

[Build, release and recovery](fleet/README.md) covers firmware operations.
[AGENTS.md](AGENTS.md) holds working rules; read the
[colour contract](fleet/colour-contract.md) before changing colour content.

## Build and flash the GLORB port

```sh
git clone --depth 1 --branch v16.0.1 https://github.com/wled/WLED.git ../WLED-v16.0.1
fleet/build.sh ../WLED-v16.0.1 glorb_port
```

`build.sh` needs `pio` and `node` on PATH. `glorb_port` carries neither the fleet's syslog collector nor the
TycStation effects. `audioreactive` must stay in `custom_usermods`. Upload `fleet/out/glorb_port.bin` at
`http://<lamp>/update`; OTA leaves presets, palettes and the ledmap in place. If the lamp answers "Access Denied —
Client is not on local subnet", flash from the lamp's own subnet or clear `ota.same-subnet` first.

## Install GLORB content

Check the IDs (`GET /json/eff`) before running `install` on a new build.
The command below is for a build whose IDs match `glorb/wled16-port/effects.json`.
For other IDs, supply matching local copies of both the preset file and effect map.

The command installs the reference port: `glorb/wled16-port/presets.json` holds the ported factory presets under
the factory's slot numbers. A fleet GLORB holds `fleet/overlays/glorb-links-presets.json` or
`fleet/overlays/glorb-rechts-presets.json` from its release bundle: on a fleet lamp leave out `--presets`.
`deploy` reports a lamp `current` when its build number and done marker match and does not check the installed
files, so a later rollout of the same release does not put the fleet presets back.

```sh
python3 wledlab.py install --host "$LAMP_HOST" \
  --ledmap glorb/wled16-port/ledmap.json \
  --presets glorb/wled16-port/presets.json \
  --effects glorb/wled16-port/effects.json \
  $(for n in 0 1 2 3 4 5; do echo --palette glorb/wled16-port/palette$n.json; done) \
  --cfg glorb/wled16-port/cfg-overrides.json --credentials-file "$CREDENTIALS_FILE"
```

With `--restore`, an active playlist that changes or disappears is refused before uploading: stop it first.

Do not post `glorb/wled16-port/cfg-overrides.json` or any cfg overlay with a bare `curl`: unpatched WLED 16.0.1
drops every paired ESP-NOW remote on a `/json/cfg` write that carries no
`nw` block (`cfg.cpp` clears the list before it looks for one, since
PR 4654), so `--cfg` sends the lamp's own `espnow` flag and remote list
along with the overrides; fleet images also carry the partial-config fix.

A `--file` replacement overwrites when old and new copies fit together; otherwise it deletes
the old copy before upload. The old copy must read whole against the lamp's own file list before either, and when the new bytes
do not read back, after three tries, the old ones go back and are read back, unless the lamp still holds
them whole. A copy that would not fit even with the old one gone, with one block kept for the marker
`deploy` writes last, fails before anything is deleted.

### Protected fleet maintenance

The fleet uses WLED 16.0.1's settings PIN and OTA/Wi-Fi locks. State controls,
presets and realtime lightshow input remain available. WLED's PIN unlock is a
global device flag, so maintenance briefly opens settings to the local network;
the tool relocks it when finished. Keep these devices on the trusted IoT network.

The credential
file contains `pin` (four digits, other than `0000`) and `ota_password` (16–32
ASCII characters). Store it privately; do not commit it or pass secrets as
command-line arguments.

Fleet credentials are generated in tycpve's OpenBao CI
seed job and passed to the tool in temporary files that CI removes afterwards.

```mermaid
flowchart LR
    Unlock[Unlock for maintenance] --> Apply[Apply files or firmware]
    Apply --> Relock[Restore OTA lock and relock settings, including on failure]
```

```sh
python3 wledlab.py secure --host "$LAMP_HOST" --mac "$CONTROLLER_MAC" --credentials-file "$CREDENTIALS_FILE"
```

Add `--credentials-file <private.json>` to `install` or `flash` for a protected
lamp. `flash` temporarily opens OTA and restores its original locks after reboot,
before comparing configuration; both commands relock settings on failure too.
If the lamp cannot be reached to restore its lock, the command fails: recover
that lamp before continuing with the fleet.

### Rolling back to factory firmware

Use the vendor image from
[GLORB-WebInstaller](https://github.com/snrgy-studios/GLORB-WebInstaller),
`bin/GLORB_0_14_4-1_3/firmware_gma_83.bin`. Upload it at `/update` with the
extra form field `skipValidation=1`. Then restore
`glorb/factory-0.14.4-GLORB.1.3/{presets,ledmap}.json`. The `cfg.json` there is
a scrubbed reference (SSID, mDNS name, coordinates, Hue IP and remote MAC
emptied) — set those in the UI, do not upload it verbatim.

Factory `presets.json`/`ledmap.json`/`palx.json` are SNRGY's data, redistributed
so owners can restore their lamps; the tooling is MIT (see `LICENSE`). The
factory firmware images are not redistributed here — fetch them from SNRGY.

## Verifying against a factory lamp

This command changes both lamps. Set `REF` to the factory lamp and `TARGET` to the port.
It compares liveview statistics and firmware ABL estimates, not electrical or optical output.

```sh
mkdir -p captures
python3 wledlab.py verify --ref "$REF" --target "$TARGET" \
  --presets-file glorb/wled16-port/presets.json --restore-preset 4 \
  --save-captures captures >verify-summary.log 2>captures/diagnostics.log
```

To publish a new run, save verify's standard output. Device diagnostics go to
standard error.

Keep raw recordings and device backups in private storage.

A failed verify run is the finding; do not tune by eye on top of it.

For saved captures, use `python3 wledlab.py rescore --help`.
[Retained result table](glorb/experiments/acceptance.md).

## GLORB facts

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
  429 µs microphone step, as 0.14.4 runs it once per main-loop pass, also on a
  volume received over UDP sound sync. WLED 16's
  built-in palette tables (0, 6, 11, 12 and 13-71) still differ from 0.14.4's;
  the ported factory presets use none of them: they name the custom palettes 200–195.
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
- `ota.same-subnet` is a
  WLED 16 setting (default true; the factory 0.14.4 cfg has no such key) that
  blocks cross-VLAN OTA while no settings PIN is set; `cfg-overrides.json` sets it false.

## GLORB factory-file rules

- Custom palettes are the factory stops verbatim, ≤18 stops, first index 0, last 255, committed file = generator output
- No preset may point at a built-in palette ID
- Ledmap: exact bytes `"map":[`, valid JSON, `width`/`height` before `map`
- Ledmap and palettes read back byte-exact, presets compared JSON-equal; every preset applied and all segments compared
