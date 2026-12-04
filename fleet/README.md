# Fleet builds and lamp content

This directory builds firmware and packages lamp content into release bundles.
`bundle-fleet.json` selects the files; tycstation/tyclamps selects deployed releases
in `lamps.yml`. Read `/tyclamps.json` and `/json/info` on a controller for its state.

Controller addresses and hardware IDs are in the private inventory.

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
git clone --depth 1 --branch v16.0.1 https://github.com/wled/WLED.git ../WLED-v16.0.1
nix shell nixpkgs#platformio-core nixpkgs#nodejs --command fleet/build.sh ../WLED-v16.0.1
```

Keep this checkout apart from any WLED clone used for upstream work: build.sh refuses
anything but the exact tag.

Keep the ELF of whatever is on the
lamps: it decodes their crash lines.

- The couch and Moon use the family build. Update them
  by rebuilding here on the new WLED tag.

Remove a patch only when the fleet's pinned
release includes its fix.

Partial configuration writes must preserve
paired remotes, FPS, global auto-white mode and gamma.

## Release

The tag starts [fleet-release.yml](../.github/workflows/fleet-release.yml).
Use a new daily sequence digit after an earlier release that day:

```sh
git fetch origin
tag=fleet-$(date -u +%y%m%d)0-$(git rev-parse --short=7 origin/main)
git tag "$tag" origin/main
git push origin "$tag"
```

A release tags the top of the family's history, and a rollback is a hold where the lamps' pins live.

A lamp file's
name is a plain file name, not `tyclamps.json` or `presets.json`, without `cfg.json` or `sec` in it and not starting
with `index.`: WLED restarts on an upload whose name holds `cfg.json`, never serves one that holds `sec`, and takes
`index.*` for its own page.

## Flash

Deployment uses the family bundles pinned in tycstation/tyclamps.
For a manual recovery,
set `COUCH_HOST` or `GLORB_LEFT_HOST` from the private inventory and `VID` to the build number the image was
built with (`WLED_VID` of `fleet/build.sh`, without it the build day as `YYMMDD0`, or the image's `vid` in the
release's `bundle.json`). Flash one lamp at a time and stop if it does not come back.

```sh
python3 wledlab.py flash --host "$COUCH_HOST" --firmware fleet/out/fleet_esp32.bin --expected-vid "$VID" --release ESP32 --credentials-file /path/to/private-couch.json
python3 wledlab.py flash --host "$GLORB_LEFT_HOST" --firmware fleet/out/fleet_glorb.bin --expected-vid "$VID" --release ESP32-S3_8MB_qspi --credentials-file /path/to/private-glorb-left.json
```

`flash` fails when the lamp reports another build number than `--expected-vid` after the upload. When the
lamp reported that number before the upload too, the check cannot show which image booted; the flash prints so.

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

Credentials: [protected maintenance](../README.md#protected-fleet-maintenance).

## Configuration and wiring

The overlays below rely on #5885's partial-config fix (`patches/5885-partial-config.patch`, in every
fleet build since 2610050), so apply them only to such a build.

- Preserve the Wi-Fi settings and use the controller's Wi-Fi
  MAC for the host reservation.

For the curtain overlay:
Apply it with
the patched fleet build, which preserves unrelated settings on a partial configuration write.
Set `CURTAIN_HOST` to the address from the private inventory.

```sh
python3 wledlab.py install --host "$CURTAIN_HOST" --cfg curtain/h70b5-gledopto.json --credentials-file /path/to/private-curtain.json
```

The cable's 36 V and GND conductors and the three panels'
converter boards stay as built; GND is shared between the controller and the panels.

The 36 V adapter never
connects to the Gledopto (5–24 V input).

The old couch ESP32 remains retired. Its retained record reports brownout resets on
that strip and supply; the DOMRAEM record reports none during its stated white and
strobe trials (`git show 8a2f624:fleet/README.md`, lines 470–475).

The retained curtain record reports about 118 W at the plug, an adapter trip and
a middle converter failure during its full-white trial. It gives no per-converter
rating. The controller has a separate USB supply. The original observation and
estimator calculation remain in `git show 8a2f624:fleet/README.md`, lines 686–694.

## Spares

Putting a spare into
service needs its role's configuration, a settings PIN and OTA password, and a test of the outputs
the role uses.

Operator: "drop spares, we add them when needed"

## Content rules and retained quotations

Operator: sync stays off where the lightshow does not need it.

Exoy controllers: one controller per
dodecahedron.

Exoy current limit: "set limit back to 6A".

Exoy boot behavior: "if we have power outage this happens and this an antipatern"

It stays dark until someone switches it on and then shows the first of them, not one plain
colour (operator, 2026-11-17).

Exoy brightness: "exoy brightness is artefact of stupid agent in the beginning. give full brightness range free."

TycStation: "THeme of tycstation follfolws the
website theme", "red blue"

Orientation, operator 2026-11-24, with column 0 green, column 10 blue and rows 0 to 2 red: "green atz wall directly behuind", "blue circles straight up
front", "red bottom blue top half fort both."

GLORB layout: "a
'front' display and backside ambient"

GLORB motion: "window sided with colour turning animation should 1/2 speed", "No both
glorbs ship window side", "clour should rotate in the other direction on left one"

White: "no white except it is white really
selected"

Completed controller replacement, operator 2026-11-20: "switch over to them and make the other spares"

Theme consistency: "no living room light scenes all devices should
match"

One-time speed reduction, operator 2026-11-30: "slow down all animations ... all down 20%"

Remote integration: "fully integrate both into house
modes etc. also on remotes"
