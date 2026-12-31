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
  alias; Solid lights 27.3 % of those cells, so normalise coverage by that. A capture of a realtime
  stream holds LEDs, not canvas cells (`if.live.rlm` off, [fleet README](../../fleet/README.md#configuration-and-wiring)).
- Over a tunnel with a small MTU, large frames vanish without an error: DDP at 1440 data bytes
  per packet lit three rows, ≤ 1200 lit the panel, and `/json/info`, `/json/cfg`, `/json/eff`
  hang while `/json/state` works. Keep DDP packets ≤ 1200 bytes; use an HTTP client that sets
  `TCP_MAXSEG` around 1100.

## A port beside its original firmware: what carries over

What the GLORB comparison of December 2026 showed and what holds for any lamp's port; numbers and recordings are in
the next section. The Exoy and HyperCube repositories say what differs for their lamps (README, "Before a side-by-side
with the original").

- The original against itself comes first. Two lamps on the factory firmware with music and their own microphones
  lay 15 % apart, 0.4 % side by side on the PC's USB, 2.7 % after trading places. Without sound two equal calls of
  the original gave Hiphotic identical in 93 % of the frames and Colorwaves-Sunset in none (it adds clock terms up
  frame by frame, so one frame's difference stays; 11 % of the values one step off). With sound no effect repeated
  in three runs. A port's difference says something only beyond the original's own, recorded the same way.
- An effect reads up to five inputs: frame counter, effect clock, `millis()`, random numbers, sound. The way it is
  started sets them apart: after a boot the port's effect clock stood 1.05 s further behind `millis()`, a switch-on
  from dark restarts the effect clock, a preset called by number starts 20 to 24 ms after its clock value on the
  original and 32 to 40 ms on the port. 12 to 24 ms of clock alone put 10 to 19 % of the values one step off.
- Identical frames under pinned inputs settle effect code on hardware; a percentage does not. One board ran both
  firmwares in turn, got the values and the clock value in one call, and its LED wire was recorded: Hiphotic came
  out identical in every frame without its clock wave, and with it in every frame at one clock value (1.4 to 5.7 %
  of the values one step off at the others). A setting that takes one input out of an effect separates code from
  timing.
- A difference that grows with a clock offset, or follows the rhythm of a clock wave, is timing: sweep the clock
  value before reading code (0, 40, 80 and 160 ms left 0.004, 0.38, 0.69 and 1.33 of 255).
- Differences that were not effect code: the first picture after a reset 0.37 s later, about 1 % late frames, a
  preset's load time, the clocks' distance after a boot, one black frame first, received sound sync 1.5 to 3.7 %
  slower, the current limit (white leaves as 150).
- The recording: check the tap before every session (`tap_check.py`: solid colours, single cells, frame rate, wire
  against preview), number frames by the recorder's counter (15 of 48 recordings lost frames in the transfer), and
  take the wire, not the liveview.
- Two reviews found five statements of the sessions too strong. A number carries its layer, the number of pairs and
  the original's own value beside it.

## A GLORB beside a lamp on the factory firmware

Each value names its source: a lamp's liveview, the bench board's LED wire or the operator's eye. Recordings,
comparison outputs and tools are in the operator's Documente, `tycstation/Notizen/glorb-side-by-side-20261212/`
(`evidence/`, `bench/`, `scripts/`), not in this repository.

### Comparing two lamps

- Start both lamps in one joint call from the same state: both to Solid, then the effect with `"tb": 0`, the same
  segment colours and the same sliders. Without `tb` each lamp animates from its own clock. Static shows the
  segment colour, which a boot preset sets on the factory lamp and nothing sets on a fleet lamp.
- Black Hole's star `i` takes its phase from `i * (millis() >> 7)`, and Swirl its colours from `millis()`, which
  `tb` does not reset: reboot both lamps in the same call (`{"rb": true}`) before comparing them.
- 0.14.4 scales its liveview by the master brightness (`ws.cpp:206-208`), 16.0.1 does not: compare at brightness 255
  or scale by 255 / brightness.
- 0.14.4 runs AudioReactive's limiter once per main-loop pass, and the limiter counts a pass as at least 1 ms. Its
  sound response therefore changes with what else the lamp does: sending sound sync, a liveview capture, Wi-Fi
  traffic. A capture loads the lamp it measures.
- Colorloop's brightness is no reading of the lamp's sound value: every pixel is eased by 32/256 per frame. Its
  colour passes are countable.
- In house mode Evening hatyc's `automation.wohnzimmer_accents_follow_the_room` sends the room look to both GLORBs at
  each curtain theme change and each Home Assistant start. Read both lamps again after the operator has answered.
- A `/json/cfg` write to 0.14.4 that leaves `light.gc` out switches the colour gamma off (`cfg.cpp`), and one that
  leaves `if.hue.ip` out stores the lamp's own subnet there: send the lamp's current values along. On a fleet build
  a `um` write that leaves a usermod's block out resets that usermod to the build's defaults (Syslog: no host, so the
  lamp sends nothing until a rollout names the collector again): send the whole `um` block.
- The factory firmware has twelve effects of its own, seven with a Sound Reactive option (Colorloop, Colorwaves,
  Running, Swirl, Pulse Wave, Gradient Flow, Fold), and the usermods `GLORB`, `Bluetooth Control` and `HomeKit`;
  the port has the twelve effects and none of the three usermods.
- UDP sound sync packets of 0.14.4 and 16.0.1 are the same (header `00002`). The sender transmits the volume from
  before its limiter; the receiver limits it itself.

### Two lamps in the room, with music (liveview, 2026-12-23 and 24)

Colorloop with Sound Reactive, joint start, the colour pace of one lamp against the other:

- Both lamps on 0.14.4-GLORB.1.3, each on its own microphone: apart in the room TycGlorbLinks 15 to 17 % slower in
  the morning (4.5 minutes, 3.4 passes apart at the end) and 4.7 % faster at noon; side by side on one PC's USB
  0.4 % slower, after trading places 2.7 % faster. Both on one microphone over UDP sound sync: the receiver 2.0 and 3.2 %
  slower. The operator's eye on the first: drifts. Both lamps' settings, gamma, frame rate and firmware are equal.
- Presets 1 and 3 (Colorwaves) with the Sound Reactive option on, two factory lamps, music: the operator's eye says
  off for both; with a TV too quiet for the microphones, the same.
- TycGlorbLinks on `fleet-2612230` beside TycGlorbRechts on the factory firmware, five minutes: each on its own
  microphone the port 2.8 % slower; the factory lamp sending over UDP sound sync and the port receiving, 13 %
  slower; the port sending and the factory lamp receiving, 1.9 % faster.

Two lamps on the factory firmware part as well. What sets the size is not separated: the place, the music and
restarts changed between these runs, and the direction turned from morning to noon with both lamps where they
were. The raw microphone signal is not measured; the firmware shows only its gain (`AGC Gain`, 3.0 to 4.1 on both
lamps).

### One board, both firmwares, on the LED wire (2026-12-24)

One ESP32-S3 ran the factory image and `fleet-2612231` in turn. A second board feeds its microphone pins a fixed
64 s PDM loop from the firmware's first microphone clock on and records the LED data line (8 MHz, each bit by the
majority of six samples), every frame with the sound position it started at. `bench/tap_check.py` proves the tap
before a set of runs. Two or three runs per firmware; the original against itself is the baseline for every
figure. Differences are means per colour value, of 255, over the bus's 120 positions, of which 80 carry an LED.

- Sound off, each effect from the boot preset, default sliders, 48 s (`factory-off-*`, `port-off-*`): Static,
  Colorloop, Pulse Wave, Gradient Flow and Fold are equal in every byte of every frame between the port and the
  original, Running in 95 to 100 % of the frames (the original against itself: 95 %). Frizzles, Tartan and Swirl fit
  at a fixed shift of 1.4 s with 0.5 to 0.8, 0.1 to 0.5 and 1.6 to 1.8 left (the original against itself 0.8, 0.1,
  0.5): at the same picture the port's clock is 1.4 s further on. After a reset the port sends a black frame about
  0.35 s before the moment the original shows its first picture, and its own first picture about 0.37 s after it.
  Colorwaves, Hiphotic and Black Hole mix a frame counter with the clock and fit at no single shift from a boot
  start. Swirl draws its positions on the effect clock and its colours on `millis()`: between the port and the
  original its brightness pattern and its colour mix fit at shifts 1.03 to 1.09 s apart, between two runs of one
  firmware at the same shift, and so does Frizzles (one clock) in every pair (`bench/two_clocks.py`). The effect
  clock starts anew when the lamp goes from dark to lit (`stateUpdated()` in `led.cpp`, 0.14.4 and 16.0.1 alike),
  `millis()` does not: after a boot the port's effect clock stands 1.05 s further behind `millis()` than the
  original's.
- The same by one call with `"tb": 0` after the boot (`factory-call-1`, `port-call-1`, one run each, no repeat of
  the original): Colorwaves 0.07 left, Hiphotic 0.03, Running and Colorloop equal in every byte.
- The twelve shipped presets by call, brightness 128 (`factory-presets-*`, `port-presets-*`): presets 4 and 5
  (Running) equal in every byte. The others 0.01 to 0.45 where the original against itself has 0.02 to 0.43.
  Presets 1, 2 and 3 lie above their own baseline (0.10 to 0.20 against 0.02 to 0.07): 13 to 21 % of the values
  are off by one step against 1 to 10 %, with a signed mean of 0.00 to 0.06 per channel. Preset 10 (Black Hole, five stars) has 1.8 left when the port's call comes 0.17 s earlier after
  the boot than the original's, and 0.10 to 0.46 when it comes at the same moment (`port-bh10-*`).
- Presets 1 to 3 again, 40 s each, 48 recordings (`wire-20261226`, `clock-gap-presets.txt`): a preset call sets
  the clock in the request (`"tb"`) and starts the effect later, from the main loop after the file read
  (`handlePresets()`, 0.14.4 and 16.0.1 alike). The original's preset call equals a direct call of the same values
  with the clock 20 to 24 ms ahead, the port's one with 32 to 40 ms (63 to 92 % of the frames identical, against
  0.3 to 1.2 % at clock 0). A clock offset of 12 to 24 ms alone puts 10 to 19 % of the values one step off on
  either firmware. With the values sent directly and the same clock value, port and original are identical in
  every frame without Hiphotic's clock wave (intensity 200, four pairs) and in all 1,963 frames with it at 80 ms;
  at 20, 24, 40 and 160 ms 1.4 to 2.8 % of the values are one step off, at 0 ms 4.6 to 5.7 % (the original
  against itself 0.4 %, the port 0.8 %). Colorwaves adds clock terms up frame by frame, so one frame's difference
  stays: the original against itself has 0.7 % (preset 1) and 11.3 % (preset 3) one step off, port against
  original 3.1 to 5.4 % and 1.7 to 10.6 %. More than one step off are up to 0.02 % of the values in preset 1 and
  up to 0.36 % in preset 3, where the original against itself has 0.35 %. Whole frames equal: preset 1 0.4 to
  8.4 % (the original against itself 68.4 %), preset 3 0 to 11.8 % (0 %), preset 2 45 to 53 % (93 %).
- Sound option on, the effect called when the board has clocked out 10 s of sound, 60 s, three runs per firmware
  (`factory-callon-*`, `port-callon-*`, `compare-sound-callon-all.txt`): the original does not repeat itself. Drift
  is how far the best time shift moves between two 12 s windows 44 s apart; the largest among the original's three
  pairs and among the nine port / original pairs: Colorloop 0.52 and 0.50 s, Colorwaves 0.50 and 0.68, Running 0.94
  and 0.98, Swirl 0.00 and 0.02, Pulse Wave 0.30 and 0.42, Gradient Flow 0.78 and 0.60, Fold 0.34 and 0.82. Three
  runs a firmware show neither that the port equals the original with sound nor that it differs. Colorloop makes
  5.08 to 5.16 passes a minute on the original and 5.10 to 5.13 on the port.
- What sound added to Fold's counter (`bench/fold_counter.py` reads the counter back from the frames; the code adds
  5 + volumeSmth / 12 in whole steps per frame, so this is a coarse reading of the sound value; with the sound
  option off it reads the code's 7 steps a frame on both firmwares). Call start, 11 to 71 s of sound: original
  14,958, 14,953, 15,281; port 15,899, 15,328, 15,633 (2.5 to 6.3 % above the original's lowest, the means 3.7 %
  apart). Boot start, 7 to 67 s: original 15,432, 15,605, 15,882; port 16,012, 15,372, 15,385 (the means 0.3 %
  apart). Not shown: that the port's sound value is the original's, or that it is higher.
- Frame timing: both firmwares average 24.00 ms a frame. In the runs with sound and the preset runs, intervals
  over 25 ms are 0.04 to 0.07 % of the original's and 0.9 to 1.0 % of the port's (on the port most 1 to 2 ms late,
  the largest 64 ms, no frame missing). On the port a late frame is followed by one about 1 ms short, so the 24 ms
  grid holds; they come 0.1 to 3 s apart at no fixed rhythm, with Static as well. Cause not traced.
- Sound-sync receive, Colorloop fed the same packets (level 200 for 0.5 s, 0 for 0.5 s, 200 for 2 s, 0 for 2 s),
  four runs per firmware, colour passes a minute (`compare-sync-243.txt`): the original 5.75 to 5.76,
  `fleet-2612230` 5.55 to 5.66, `fleet-2612231` 5.92 to 5.98. `fleet-2612231` limited a received volume on the
  429 us clock (#243); `fleet-2612240` takes that out again.
- Sound option on, port against original in alternating blocks, 2026-12-31 (`wire-20261231`: `ANALYSIS-PLAN.md`
  written before the blocks were read, `RESULTS.txt`). The port is the application of `fleet-2612292` (WLED 16.1.0)
  in the bench image. Blocks original, port, original, port; per block five or more runs of Fold and of the segments
  of factory presets 1 and 3 with the option on (read back as `true`), each by one call at 10 s of sound with
  `"tb": 0`, 60 s, and one set with the option off. Readouts: Fold's counter growth between 12 and 62 s of sound;
  Colorwaves' pace between its first and fifth rising mark (the colour ratio rising through 0.5; two marks are
  65,536 hue units apart). Port against original, with the 95 % interval of runs resampled within their blocks:
  Fold +0.07 % (-0.54 to +0.70), preset 1 +0.58 % (+0.35 to +0.80), preset 3 -0.17 % (-0.61 to +0.30); with the
  option off +0.04, +0.01 and 0.00 %. Two runs of the original lie 0.67, 0.22 and 0.64 % apart, a port run and an
  original run 0.99, 0.63 and 0.65 %; the original's second block against its first +0.38, +0.15 and +0.10 %.
  Preset 1's interval does not hold zero: the port's fifth mark comes 0.3 s earlier after 47 s. One generated
  sound on one board: nothing about the sound value itself, a microphone capsule or a room.
- The usermod's FastLED helpers (`glorb_sin8`, `glorb_sin16`, `glorb_scale8`, `glorb_scale16`, the five beat
  functions, `glorb_palette_color`, `glorb_nscale8`) against FastLED 3.6.0's own source, the release WLED 0.14.4
  pins, both compiled on the host (`bench/fastled_compare.py`, 2026-12-31): no differing value in 191 million
  cases; with FastLED built as `FASTLED_SCALE8_FIXED 0` seven of the eleven differ. 0.14.4's AudioReactive calls
  FastLED only for its simulated microphone (`inoise8` under `WLED_DISABLE_SOUND`).

Bench traps:

- Opening the USB serial port of a bare ESP32-S3 board resets it (`rst:0x15`): reset it through its UART bridge and
  stay off the USB port during a run. While the S3 is in reset its clock pin floats, and the generator can count a
  short burst of stray clocks.
- A LittleFS image edited with littlefs-python needs `disk_version=0x00020000`; without it the file system becomes
  version 2.1, the firmware cannot mount it and starts with defaults as `WLED-AP`.
- The LED wire sampled once per bit gave about one wrong bit in two frames (a single low sample inside one of
  1,600 pulses); the majority of six samples gives none.
- The factory firmware sends a still picture every 350 ms, the port every frame. The port sends one black frame
  first. White on 80 LEDs leaves as 150 (current limit).
- A start by call lands 0.1 to 0.6 s apart in sound between runs unless the call is tied to the sound position.
  The serial link over usbip can replay a chunk of the run before: take only what follows the recorder's HELLO.
- From a boot start no shift lays the port on the original in an effect that mixes clock, frame counter and sound;
  compare those from a call.
- A preset called by its number starts 20 to 40 ms after its clock value is set, and not equally late on both
  firmwares: to compare frame by frame, send the preset's values in the call that carries `"tb"`.
- The serial link drops single frames under load: number frames by the recorder's counter (`pair_course.py`).
  Over usbip 13 of 32 runs of 2026-12-31 had counter gaps, and a tap check at a load average of 31 on 16 threads
  had 182; `wire_capture.py --port COM10` reads the recorder through Windows' own serial driver (`wincap.ps1`):
  no gap in 66 runs.
- WLED reads a segment's sound option only from a Boolean (`getBoolVal`, 16.1.0 `util.cpp:126`; 0.14.4
  `json.cpp:244`): `"o1": 1` leaves it as it was. `run_wire.py` sends the entry's on or off as a Boolean, sets Solid
  with the option off and reads it back.
- The recorder's `late` is a warning with two blocks of margin left; only `missed` means old sound went out again.
  The port drew late warnings in 13 of 38 accepted runs, the original in 2 of 30; no run missed a block.

Open: where in its boot the port starts its effect clock 1.05 s later against `millis()` than the original (Swirl from
a boot start, 1.6 to 1.8 against the original's 0.5), why the port starts a preset's effect 8 to 20 ms later after the
call than the original, the 4.6 to 5.7 % between the two at clock 0, the port's late frames, the 0.6 % by which
preset 1's colour ran faster on the port with sound, the sound value itself (only the movement it drives is
compared), its sound-sync receive (1.5 to 3.7 % slower than the original on `fleet-2612230`) and the raw
microphone signal of the two lamps are not traced.

Identify a controller by MAC or IP (`/json/info`) before any write, never by role words: use the device's reported identity.

For acquisition commands, see [Verifying against a factory lamp](../../README.md#verifying-against-a-factory-lamp).
