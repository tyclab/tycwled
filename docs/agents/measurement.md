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

## A GLORB beside a lamp on the factory firmware

Measured on 2026-12-23, TycGlorbRechts on 0.14.4-GLORB.1.3 beside TycGlorbLinks on `fleet-2612230` and
`fleet-2612231`. Frame values are each lamp's liveview, not LED light and not the operator's eye.

- Start both lamps in one joint call from the same state: both to Solid, then the effect with `"tb": 0`, the same
  segment colours and the same sliders. Without `tb` each lamp animates from its own clock. An effect that started
  half a second earlier on one lamp ran 6 s apart (Colorloop). Static shows the segment colour, which a boot preset
  sets on the factory lamp and nothing sets on a fleet lamp.
- Black Hole takes the phase of four of its five stars from `millis()`: reboot both lamps in the same call
  (`{"rb": true}`) before comparing it.
- 0.14.4 scales its liveview by the master brightness (`ws.cpp:206-208`), 16.0.1 does not: compare at brightness 255
  or scale by 255 / brightness.
- 0.14.4 runs AudioReactive's limiter once per main-loop pass, and the limiter counts a pass as at least 1 ms. Its
  sound response therefore changes with what else the lamp does: sending sound sync, a liveview capture, Wi-Fi
  traffic. A capture loads the lamp it measures. TycGlorbLinks made 4,192 passes a second while receiving sound.
- In house mode Evening hatyc's `automation.wohnzimmer_accents_follow_the_room` sends the room look to both GLORBs at
  each curtain theme change and each Home Assistant start. Read both lamps again after the operator has answered.
- Sound off: the twelve fork effects fit the factory lamp frame for frame (under 1 of 255 left after alignment,
  pace within 0.5 %).
- Sound on, Colorloop, five minutes of music, the port's colour pace against the factory lamp's: each on its own
  microphone 2.8 % slower (its sound value about 6 % lower while loud; microphone code or capsule not told apart);
  the factory lamp sending over UDP sound sync and the port receiving, 13 % slower; the port sending and the
  factory lamp receiving, 1.9 % faster. `fleet-2612231` limits a received volume on the 429 us clock
  (`glorb-pdm-envelope.patch`); that passes `check_glorb_envelope.py` and is not measured on the lamps.
- Colorwaves, Running and Colorloop keep their colour phase as a sum per frame of the lamp's own sound value. Neither
  firmware pulls two lamps back into step with Sound Reactive on. How far two lamps on the factory firmware part is
  not measured.
- The factory firmware has seven effects of its own with a Sound Reactive option (Colorloop, Colorwaves, Running,
  Swirl, Pulse Wave, Gradient Flow, Fold) and the usermods `GLORB`, `Bluetooth Control` and `HomeKit`; the port has
  the seven effects and none of the three usermods.
- UDP sound sync packets of 0.14.4 and 16.0.1 are the same (header `00002`). The sender transmits the volume from
  before its limiter; the receiver limits it itself.
- A `/json/cfg` write to 0.14.4 that leaves `light.gc` out switches the colour gamma off (`cfg.cpp`), and one that
  leaves `if.hue.ip` out stores the lamp's own subnet there: send the lamp's current values along. On a fleet build
  a `um` write that leaves a usermod's block out resets that usermod to the build's defaults (Syslog host): send the
  whole `um` block.

Identify a controller by MAC or IP (`/json/info`) before any write, never by role words: use the device's reported identity.

For acquisition commands, see [Verifying against a factory lamp](../../README.md#verifying-against-a-factory-lamp).
