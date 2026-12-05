# Measurement and firmware traps

What a colour value means on each lamp family, where its curve acts and what a realtime stream gets is in
the [colour contract](../../fleet/colour-contract.md): read it before any statement about gamma, on any lamp.

- The GLORB's PDM mic (ESP32-S3) needs `-D I2S_USE_16BIT_SAMPLES` in
  `glorb/usermod/glorb_fx/platformio_override.ini`; keep the flag across WLED version changes. Recorded on both
  lamps (commit `a0fc459`, 2026-09-11): with WLED's 32-bit samples `/json/info` read `PDM digital - quiet`, the AGC
  gain stayed at `1.00 x` and the sound-reactive effects stayed black; with the flag the AGC gain followed an
  independent sound-level meter. The mechanism was not established.
- 0.14 writes effects THROUGH the ledmap: the 40 unmapped cells drop writes and read black —
  energy sinks in fade/blur loops. The usermod reproduces this via `glorb_cellMapped()` in
  `glorb_fx.cpp`; do not remove that gating.
- Prove a mic with AGC gain correlated against an independent sound meter, with a known-good mic
  as positive control. `peak %` is post-AGC and frame-change is gated on `sampleAvg > 0.25` — both
  produced false positives, and a working mic scores near zero on `peak %`.
- AudioReactive reads a changed microphone setting only at boot.
- Measure over >= 100 s: colour cycles run 30–50 s and short windows swing hue phase +-25 %.
- Liveview shows the frame, the value before `show()`'s output table (WLED 16.0.1 `ws.cpp:231` reads
  `strip.getPixelColor()`). On `fleet_glorb`, whose output has no table, that value is the duty; on a lamp with
  an output table it is what the table then takes. On no lamp does it show the bus bytes that the master
  brightness and the current limiter make of the duty. `leds.pwr` is a firmware current estimate;
  neither endpoint measures the data line or LED light.
- Set a preset with `POST /json/state {"ps":N}`; a Home Assistant `light.turn_on` overrides it.
  One measurement job per lamp at a time. WLED silently ignores a JSON POST without
  `Content-Type: application/json` (a bare `curl -d`).
- WLED 16's Swirl (fx 175 on the fleet builds) is the 2D audio-reactive one (fxdata
  `!,Sensitivity,Blur;,Bg Swirl;!;2v;ix=64,si=0`): `ix` is Sensitivity, `c1` Blur is the only
  trail decay (0 accumulates into a solid fill; the UI applies 128 when picked). With
  AudioReactive on and a quiet mic it draws nothing new. `{"AudioReactive":{"enabled":false}}`
  on `/json/state` (not `on`, though the readback reports `on`) hands it to the sound
  simulation `si`; the toggle is not persisted. The 4th fxdata field holds the flags (`2` = 2D,
  `v`/`f` = needs audio): read it before judging an effect in a silent room. `fxdef:true` on a
  segment applies the effect's own slider defaults.
- The curtain answers `/json/live` with 501. Its websocket liveview (`wledlab.py capture`)
  arrives downsampled 2:1 per row (1428 cells) at about 10–12 Hz, so strobes above ~5 Hz
  alias; Solid lights 27.3 % of those cells, so normalise coverage by that.
- Over a tunnel with a small MTU, large frames vanish without an error: DDP at 1440 data bytes
  per packet lit three rows, ≤ 1200 lit the panel, and `/json/info`, `/json/cfg`, `/json/eff`
  hang while `/json/state` works. Keep DDP packets ≤ 1200 bytes; use an HTTP client that sets
  `TCP_MAXSEG` around 1100.

Identify a controller by MAC or IP (`/json/info`) before any write, never by role words: use the device's reported identity.

For acquisition commands, see [Verifying against a factory lamp](../../README.md#verifying-against-a-factory-lamp).
