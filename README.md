# tycwled

Tools for building WLED images, installing lamp content and comparing liveview captures.
The GLORB port implements recovered effect routines; its retained comparisons cover the
named inputs and software boundaries, not whole-lamp or microphone equivalence.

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

## GLORB factory-file rules

- Custom palettes are the factory stops verbatim, ≤18 stops, first index 0, last 255, committed file = generator output
- No preset may point at a built-in palette ID
- Ledmap: exact bytes `"map":[`, valid JSON, `width`/`height` before `map`
- Ledmap and palettes read back byte-exact, presets compared JSON-equal; every preset applied and all segments compared
