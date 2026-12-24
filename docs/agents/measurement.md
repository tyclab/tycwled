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
- Sound off, the port beside the factory lamp, by effect: Colorloop, Swirl, Pulse Wave, Gradient Flow and Fold fit
  frame for frame (0.4 to 0.8 of 255 left after alignment, pace 0.995 to 1.000); Static is identical with the same
  segment colour; Black Hole's star rates and hue shares are equal, not compared frame for frame; Colorwaves' colour
  travels 29.8 against 30.2 palette steps a second. Hiphotic, Frizzles and Tartan have no frame comparison, only the
  operator's eye. Running is compared on the bench only.
- Sound on, Colorloop, five minutes of music, the port's colour pace against the factory lamp's: each on its own
  microphone 2.8 % slower (its sound value about 6 % lower while loud; on the bench below the port's code gives the
  factory's value on the same electrical sound, and TycGlorbLinks hears less on the factory firmware too, see below);
  the factory lamp sending over UDP sound sync and the port receiving, 13 % slower; the port sending and the
  factory lamp receiving, 1.9 % faster. Bench, LED wire, 2026-12-24, Colorloop fed the same sound-sync packets
  (level 200 for 0.5 s, 0 for 0.5 s, 200 for 2 s, 0 for 2 s), four runs per firmware, colour passes a minute: the
  factory image 5.75 to 5.76, `fleet-2612230` 5.55 to 5.66, `fleet-2612231` 5.92 to 5.98. `fleet-2612231` limited a
  received volume on the 429 us clock (#243); that is reverted, a received volume is limited by WLED 16's own code.
- Colorwaves, Running and Colorloop keep their colour phase as a sum per frame of the lamp's own sound value. Neither
  firmware pulls two lamps back into step with Sound Reactive on.
- Bench, 2026-12-24: one ESP32-S3 ran the factory image and `fleet-2612231` in turn, two runs each, while a second
  board fed its microphone pins the same PDM bits from the firmware's first microphone clock on (a fixed 64 s loop
  of beats, a pad tone, a break and a silence at 345, 689 and 1,378 Hz). Shift is the time offset at which one
  run's liveview frames fit the other's best, followed over two minutes.
  - Sound option off: every pair of runs stays locked, shift constant within 0.1 s, under 4 of 255 left.
  - Sound option on, the factory image against itself: the shift grows by 1.0 s (Colorloop), 1.3 s (Pulse Wave) and
    1.25 s (Fold). The port against itself: 0.05 to 0.25 s. The port against the factory image: 0 to 1.7 s,
    depending on which factory run. Colorwaves and Running stay locked in every pair, within 0.15 s.
  - Colorloop's sound value, read from the mean brightness of its dimming: factory 173.9 and 176.1, port 173.8 and
    173.1. Its colour pace per section of the loop agrees within 0.2 s per pass (9.5 s on the beat, 10.4 s on the
    louder beat, 10.7 to 10.9 s on a soft beat after silence).
    With sound the factory firmware does not repeat itself on identical input, so about a second of drift in two
    minutes between two lamps is what two factory lamps do as well. Not in the bench: music, the capsule, the room,
    and more than two runs per firmware.
- Both lamps on 0.14.4-GLORB.1.3, 2026-12-24, Colorloop with Sound Reactive, music from one PC in the room, joint
  start:
  - Each on its own microphone, 4.5 minutes: TycGlorbLinks' colour 15 % slower, slower in 9 of 9 half-minute
    windows, 3.4 passes apart at the end. Its sound value was above Colorloop's threshold of 64 for 16 % of the
    time, TycGlorbRechts' for 38 %. The operator's eye: drifts.
  - Both on one microphone over UDP sound sync, 2.5 minutes each: on TycGlorbRechts' the receiver 3.2 % slower
    (0.3 passes apart), on TycGlorbLinks' the receiver 2.0 % slower (0.14 passes). On TycGlorbLinks' microphone the
    value was above the threshold for 2 to 4 % of the time, on TycGlorbRechts' for 10 to 14 %.
  - Presets 1 and 3 (Colorwaves - Analogous, Colorwaves - Sunset) with the Sound Reactive option on, each lamp on
    its own microphone, music both lamps hear: the operator's eye says off for both. The time shift at which the two
    pictures fit: preset 1 under 0.3 s for the first 40 s, 3 s after a minute, 5.75 s after two; preset 3 3.4 s
    within 20 s and more than 5 s after 40 s. With a TV too quiet for the microphones he saw both presets as the
    same.
  - Colorloop again at noon with both lamps' own readings polled at the same time (`/json/info`: `AGC Gain`, frames
    per second), 2 minutes: frames per second 42.7 and 42.6; AGC gain TycGlorbLinks 3.48 (2.76 to 4.94),
    TycGlorbRechts 3.03 (2.78 to 3.24); sound level while above the threshold 120 against 98, at the same moment
    higher on TycGlorbLinks in 87 % of the cases; the two level curves move together (correlation 0.92, no delay).
    TycGlorbLinks' colour was 4.7 % faster, 12 % in the loud passages.

  - Both lamps side by side on the same PC's USB, Colorloop, 3 minutes each: TycGlorbLinks' colour 0.4 % slower,
    0.07 passes apart at the end; after the two had traded places 2.7 % faster, within 0.1 passes for 150 s. Level
    while above the threshold 133 against 141, then 132 against 129; AGC gain 3.33 against 3.59, then 3.90 against
    4.11. The level difference changed sides with the swap, the gain difference did not. Per half minute the pace
    still differs by up to 7 % in either direction.

  Two lamps on the factory firmware part as well: their firmware, settings, gamma and frame rate are equal, and the
  sound level each one works with differs in size. Where the lamp stands makes most of it: apart in the room the
  colour pace differed by 15 % and 4.7 % (the higher level on TycGlorbRechts in the morning, on TycGlorbLinks at
  noon), side by side by under 3 %. The firmware shows the level only after its gain; the raw microphone signal is
  not measured. Both lamps were erased and written with the same installer images, so nothing in them is set per
  device.

- Bench traps: opening the USB serial port of a bare ESP32-S3 board resets it (`rst:0x15`), so reset it through its
  UART bridge and stay off the USB port during a run. While the S3 is in reset its clock pin floats, and the
  generator can count a short burst of stray clocks. A LittleFS image edited with littlefs-python needs
  `disk_version=0x00020000`; without it the file system becomes version 2.1, the firmware cannot mount it and
  starts with defaults as `WLED-AP`.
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
