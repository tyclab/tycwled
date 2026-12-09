#include "wled.h"
#include <atomic>

// GLORB factory effects for WLED 16: the fork's fx 187-198 (0.14.4-GLORB.1.3) reimplemented from
// glorb/experiments/2026-08-31-reversing/NOTES.md, after stock WLED 0.14.4 (MIT) effects by
// Stepko/ldirko/Elliott Kember/Mark Kriegsman/Andrew Tuline; slider layouts are verbatim from the fork binary.
// The seven Sound Reactive branches require audioreactive, even though
// factory presets ship with the toggle off. Constants are pinned to disassembly.

#define PALETTE_SOLID_WRAP (paletteBlend == 1 || paletteBlend == 3)

// ---- Static (fork fx 187) and the fallback of the 2D effects -------------
// The fork registers 0.14.4's mode_static() itself (0x4203df64): SEGCOLOR(0), which fleet_glorb gammas at the
// source as 0.14.4 does. 0.14.4 calls it again after 350 ms, not every frame; the pixels are the same.
static void glorb_mode_static(void) {
  SEGMENT.fill(SEGCOLOR(0));
}
static const char _data_FX_MODE_GLORB_STATIC[] PROGMEM = "Static@;!;;g";
#define GLORB_FALLBACK { glorb_mode_static(); return; }

static um_data_t* glorb_getAudioData() {
  um_data_t *um_data;
  if (!UsermodManager::getUMData(&um_data, USERMOD_ID_AUDIOREACTIVE)) {
    um_data = simulateSound(SEGMENT.soundSim);
  }
  return um_data;
}

// fork's triangle(hPhase): fold a 16-bit phase into a triangle wave.
// The fold is a bitwise complement of the DOUBLED value (0x42043453 slli, 0x42043464 xor -1),
// not 65535-in doubled -- those differ by one, which shifts the palette index at 1 in 128 phases.
static inline uint16_t glorb_triwave16(uint16_t in) {
  const uint16_t v = (uint16_t)(in << 1);
  return (in & 0x8000) ? (uint16_t)~v : v;
}

// WLED 16 changed FastLED trig and +1 rounding. Preserve the 0.14.4 helpers:
// small per-frame differences compound in fade/blur loops. See NOTES.md section 12.

// FastLED sin8_C — table confirmed at DROM 0x3c167ab8 in the fork image
static uint8_t glorb_sin8(uint8_t theta) {
  static const uint8_t b_m16_interleave[] = {0, 49, 49, 41, 90, 27, 117, 10};
  uint8_t offset = theta;
  if (theta & 0x40) offset = (uint8_t)255 - offset;
  offset &= 0x3F;
  uint8_t secoffset = offset & 0x0F;
  if (theta & 0x40) secoffset++;
  const uint8_t section = offset >> 4;
  const uint8_t b = b_m16_interleave[section * 2];
  const uint8_t m16 = b_m16_interleave[section * 2 + 1];
  int8_t y = (int8_t)(((uint8_t)((m16 * secoffset) >> 4)) + b);
  if (theta & 0x80) y = -y;
  return (uint8_t)(y + 128);
}

// FastLED sin16_C — slope table confirmed at DROM 0x3c167ac0
static int16_t glorb_sin16(uint16_t theta) {
  static const uint16_t base[] = {0, 6393, 12539, 18204, 23170, 27245, 30273, 32137};
  static const uint8_t slope[] = {49, 48, 44, 38, 31, 23, 14, 4};
  uint16_t offset = (theta & 0x3FFF) >> 3;
  if (theta & 0x4000) offset = 2047 - offset;
  const uint8_t section = offset / 256;
  const uint8_t secoffset8 = (uint8_t)offset / 2;
  int16_t y = (int16_t)(slope[section] * secoffset8 + base[section]);
  if (theta & 0x8000) y = -y;
  return y;
}

// FastLED scale8/scale16 with FASTLED_SCALE8_FIXED: the "+1" WLED 16 dropped
static inline uint8_t glorb_scale8(uint8_t i, uint8_t s) { return ((uint16_t)i * (uint16_t)(s + 1)) >> 8; }
static inline uint16_t glorb_scale16(uint16_t i, uint16_t s) { return ((uint32_t)i * (uint32_t)(s + 1)) >> 16; }

// Original ColorFromPalette at 0x4214eb50 rounds each interpolation product
// separately and scales nonzero brightness below255 by brightness+2.
static uint32_t glorb_palette_color(uint8_t index, uint8_t brightness, TBlendType blend) {
  if (blend == LINEARBLEND_NOWRAP) index = (uint16_t(index) * 240) >> 8;
  const uint32_t first = uint32_t(SEGPALETTE[index >> 4]);
  const uint32_t next = uint32_t(SEGPALETTE[((index >> 4) + 1) & 15]);
  const uint8_t fraction = (index & 15) << 4;
  uint8_t channels[] = {R(first), G(first), B(first)};
  const uint8_t second[] = {R(next), G(next), B(next)};
  for (unsigned i = 0; i < 3; ++i) {
    if (fraction && blend != NOBLEND) {
      channels[i] = glorb_scale8(channels[i], 255 - fraction) + glorb_scale8(second[i], fraction);
    }
    if (brightness != 255) channels[i] = brightness ? glorb_scale8(channels[i], brightness + 1) : 0;
  }
  return RGBW32(channels[0], channels[1], channels[2], 0);
}

// The original Segment wrapper (0x42018ed4) uses scale8(index,240) before
// linear lookup: its nonwrap factor is241, unlike ColorFromPalette's240.
// Palette 0 dims the segment colour with FastLED's scale8_video (0x4214ff60); WLED 16's color_fade rounds otherwise.
static uint32_t glorb_color_from_palette(uint16_t index, bool mapping, bool wrap, uint8_t mcol, uint8_t brightness = 255) {
  if ((SEGMENT.palette == 0 && mcol < 3) || !SEGMENT.hasRGB()) {
    const uint32_t c = SEGCOLOR(mcol < 3 ? mcol : 0);
    if (brightness == 255) return c;
    const auto video = [brightness](uint8_t v) { return uint8_t(((v * brightness) >> 8) + (v && brightness ? 1 : 0)); };
    return RGBW32(video(R(c)), video(G(c)), video(B(c)), video(W(c)));
  }
  if (mapping && SEGLEN > 1) index = (uint32_t(index) * 255) / (SEGLEN - 1);
  uint8_t slot = index;
  if (!wrap && paletteBlend != 3) slot = glorb_scale8(slot, 240);
  return glorb_palette_color(slot, brightness, paletteBlend == 3 ? NOBLEND : LINEARBLEND);
}

static inline uint16_t glorb_beat88(uint32_t bpm88, uint32_t timebase) {
  return ((strip.now - timebase) * bpm88 * 280) >> 16;
}
static inline uint16_t glorb_beat16(uint32_t bpm, uint32_t timebase) {
  if (bpm < 256) bpm <<= 8;
  return glorb_beat88(bpm, timebase);
}
static uint8_t glorb_beatsin8(uint16_t bpm, uint8_t lowest = 0, uint8_t highest = 255,
                              uint32_t timebase = 0, uint8_t phase_offset = 0) {
  const uint8_t beat = glorb_beat16(bpm, timebase) >> 8;
  return lowest + glorb_scale8(glorb_sin8(beat + phase_offset), highest - lowest);
}
static uint16_t glorb_beatsin16(uint16_t bpm, uint16_t lowest = 0, uint16_t highest = 65535,
                                uint32_t timebase = 0, uint16_t phase_offset = 0) {
  const uint16_t beat = glorb_beat16(bpm, timebase);
  return lowest + glorb_scale16((uint16_t)(glorb_sin16(beat + phase_offset) + 32768), highest - lowest);
}
static uint16_t glorb_beatsin88(uint32_t bpm88, uint16_t lowest = 0, uint16_t highest = 65535,
                                uint32_t timebase = 0, uint16_t phase_offset = 0) {
  const uint16_t beat = glorb_beat88(bpm88, timebase);
  return lowest + glorb_scale16((uint16_t)(glorb_sin16(beat + phase_offset) + 32768), highest - lowest);
}

// 0.14.4 color_blend: weights sum to 255/256, so it bleeds slightly toward
// black each iteration where WLED 16's (256-b)/(b+1) pair is a fixed point
static inline uint32_t glorb_color_blend(uint32_t c1, uint32_t c2, uint8_t blend) {
  // 0.14.4 returns the endpoints untouched at blend 0/255; without the early
  // return, blend 255 computes (c2*255)>>8 and loses 1 LSB per channel
  // (reachable in Running at the sine crest, s == 255)
  if (blend == 0) return c1;
  if (blend == 255) return c2;
  const uint8_t inv = 255 - blend;
  return RGBW32((R(c1) * inv + R(c2) * blend) >> 8, (G(c1) * inv + G(c2) * blend) >> 8,
                (B(c1) * inv + B(c2) * blend) >> 8, (W(c1) * inv + W(c2) * blend) >> 8);
}

// FastLED nscale8x3: the "+1" rounding again
static inline uint32_t glorb_nscale8(uint32_t c, uint8_t s) {
  const uint16_t sc = (uint16_t)s + 1;
  return RGBW32((R(c) * sc) >> 8, (G(c) * sc) >> 8, (B(c) * sc) >> 8, (W(c) * sc) >> 8);
}

// Fork ledmap holes drop writes and read black immediately. WLED 16 maps only
// at show time, which leaves feedback reservoirs in those 40 cells unless gated.
// Measured 20-30% extra dim lit cells on blurred effects (Black Hole lit_r 1.29/1.21,
// Frizzles 1.11); blackhole_model.py reproduces it. This covers normal rendering;
// realtime mode can bypass mapping when realtimeRespectLedMaps is off.
static bool glorb_cellMapped(int x, int y) {
  if ((unsigned)x >= (unsigned)SEG_W || (unsigned)y >= (unsigned)SEG_H) return false;  // 0.14.4 drops these too
  const Segment &seg = SEGMENT;
  const unsigned logical = (seg.startY + (unsigned)y) * Segment::maxWidth + seg.start + (unsigned)x;
  return strip.getMappedPixelIndex(logical) < strip.getLengthTotal();
}
static inline uint32_t glorb_getPixelColorXY(int x, int y) {
  return glorb_cellMapped(x, y) ? SEGMENT.getPixelColorXY(x, y) : BLACK;
}
static inline void glorb_setPixelColorXY(int x, int y, uint32_t c) {
  if (glorb_cellMapped(x, y)) SEGMENT.setPixelColorXY(x, y, c);
}
// Original color_add (0x42026220) with fast=0, as all three adders call it: on overflow every
// channel becomes v*255/max, truncated. WLED 16's preserveCR add scales by ((255<<8)/max)>>8.
static uint32_t glorb_color_add(uint32_t c1, uint32_t c2) {
  const uint32_t r = R(c1) + R(c2), g = G(c1) + G(c2), b = B(c1) + B(c2), w = W(c1) + W(c2);
  uint32_t top = r > g ? r : g;
  top = top > b ? top : b;
  top = top > w ? top : w;
  if (top <= 255) return RGBW32(r, g, b, w);
  return RGBW32(r * 255 / top, g * 255 / top, b * 255 / top, w * 255 / top);
}
static inline void glorb_addPixelColorXY(int x, int y, uint32_t c) {
  if (glorb_cellMapped(x, y)) SEGMENT.setPixelColorXY(x, y, glorb_color_add(SEGMENT.getPixelColorXY(x, y), c));
}

// 0.14.4 keeps (v*(256-f))>>8, WLED 16 (v*(255-f))>>8. Delegating as fadeToBlackBy(f-1) fails at
// f=1: WLED treats 0 as no fade, so Black Hole preset 11 (custom2>>4 == 1) kept immortal trails (mean_r 1.72).
static void glorb_fadeToBlackBy(uint8_t fadeBy) {
  const uint8_t keep = 255 - fadeBy;
  const int cols = SEG_W;
  const int rows = SEG_H;
  for (int y = 0; y < rows; y++) {
    for (int x = 0; x < cols; x++) {
      glorb_setPixelColorXY(x, y, glorb_nscale8(glorb_getPixelColorXY(x, y), keep));
    }
  }
}

// 0.14.4 blur2d: blurRow over every row then blurCol over every column, with
// FastLED's rounding. WLED 16's blur2D uses fast_color_scale, which rounds down.
static void glorb_blur2d(uint8_t blur_amount) {
  const int cols = SEG_W;
  const int rows = SEG_H;
  const uint8_t keep = 255 - blur_amount;
  const uint8_t seep = blur_amount >> 1;
  for (int y = 0; y < rows; y++) {
    uint32_t carryover = BLACK;
    for (int x = 0; x < cols; x++) {
      const uint32_t cur = glorb_getPixelColorXY(x, y);
      const uint32_t part = glorb_nscale8(cur, seep);
      uint32_t out = color_add(glorb_nscale8(cur, keep), carryover, false);
      if (x > 0) glorb_setPixelColorXY(x - 1, y, color_add(glorb_getPixelColorXY(x - 1, y), part, false));
      glorb_setPixelColorXY(x, y, out);
      carryover = part;
    }
  }
  for (int x = 0; x < cols; x++) {
    uint32_t carryover = BLACK;
    for (int y = 0; y < rows; y++) {
      const uint32_t cur = glorb_getPixelColorXY(x, y);
      const uint32_t part = glorb_nscale8(cur, seep);
      uint32_t out = color_add(glorb_nscale8(cur, keep), carryover, false);
      if (y > 0) glorb_setPixelColorXY(x, y - 1, color_add(glorb_getPixelColorXY(x, y - 1), part, false));
      glorb_setPixelColorXY(x, y, out);
      carryover = part;
    }
  }
}

// ---- Hiphotic (fork fx 193) — exact lift, HIGH confidence ----------------
// sx=Speed (per-frame step accumulator), ix=Hue variation (index compression
// shift + beat window), c1=X scale, c2=Y scale. Delta vs stock: persistent
// SEGENV.step phase instead of strip.now/custom3; per-axis steps (cN>>5)+8;
// palette index (v>>shift)+beatsin8(2,0,~(0xFF>>shift)); 64/255 temporal
// blend with the previous frame.
// c3=Pace is ours, not the fork's: the phase advances ((sx >> 6) + 1) x (c3 + 4) / 20 a frame, so 16 (WLED's
// default, on every factory look) is the fork's pace frame for frame and 12 is 0.8 of it (operator, 2026-11-30:
// "slow down all animations ... all down 20%"; speed alone has no step between half and full pace). The step
// counts twentieths and wraps where the phase does, at 65536.
static void glorb_mode_hiphotic(void) {
  if (!strip.isMatrix || !SEGMENT.is2D()) GLORB_FALLBACK;
  const int cols = SEG_W;
  const int rows = SEG_H;
  SEGENV.step = (SEGENV.step + ((SEGMENT.speed >> 6) + 1u) * (SEGMENT.custom3 + 4u)) % (20u * 65536u);
  const uint16_t a = (uint16_t)(SEGENV.step / 20u);
  const uint8_t shift  = 3 - (SEGMENT.intensity >> 6);
  const uint8_t himask = (uint8_t)~(0xFF >> shift);
  const uint8_t bwave  = glorb_beatsin8(2, 0, himask);
  const uint8_t xstep  = (SEGMENT.custom1 >> 5) + 8;
  const uint8_t ystep  = (SEGMENT.custom2 >> 5) + 8;
  uint8_t hx = (uint8_t)(a / 3) + 64;  // +64 folds cos8 into sin8
  for (int x = 0; x < cols; x++, hx += xstep) {
    uint8_t hy = (uint8_t)(a / 4);
    for (int y = 0; y < rows; y++, hy += ystep) {
      const uint8_t v = glorb_sin8(glorb_sin8(hy) + glorb_sin8(hx) + (uint8_t)a);
      const uint8_t idx = (v >> shift) + bwave;
      const uint32_t col = glorb_color_from_palette(idx, false, PALETTE_SOLID_WRAP, 0);
      glorb_setPixelColorXY(x, y, glorb_color_blend(glorb_getPixelColorXY(x, y), col, 64));
    }
  }
}
static const char _data_FX_MODE_GLORB_HIPHOTIC[] PROGMEM = "Hiphotic@Speed,Hue variation,X scale,Y scale,Pace;!;!;2g";

// ---- Black Hole (fork fx 192) — decompiled, HIGH -------------------------
// sx=X scale (bpm), ix=Y scale (bpm), c1=Intensity (star count 2..5),
// c2=Fade rate. Delta vs stock: single star loop (inner stars + white dot
// removed), X beat range widened to [cols/2, cols*5/2-1] then wrapped %cols,
// Y in [1, rows-2], palette index i*63 with mcol 0 (0x420431d9; check1 unread), blur 32.
static void glorb_mode_blackhole(void) {
  if (!strip.isMatrix || !SEGMENT.is2D()) GLORB_FALLBACK;
  const int cols = SEG_W;
  const int rows = SEG_H;
  glorb_fadeToBlackBy(SEGMENT.custom2 >> 4);
  // The star phase runs on millis(), not on strip.now: the original calls 0x420842f4 here (esp_timer time / 1000),
  // while its beat helpers read strip.now. The two differ after every switch-on from off (WLED resets its time base
  // then), a UDP time sync or a JSON "tb". Measured 2026-11-20 on an ESP32-S3 dev board, factory image against
  // this port with strip.now here: lit-LED overlap 0.81 before an off/on, 0.42 to 0.46 after it.
  const uint32_t t8 = millis() >> 7;
  const uint8_t count = (SEGMENT.custom1 >> 6) + 2;
  for (size_t i = 0; i < count; i++) {
    // Phases are the fork helper's 4th argument. That helper (0x4204307c) takes
    // (bpm, lowest, highest, phase_offset) and has NO timebase: after entry, arg4 lands in a5
    // and 0x420430a3 adds it straight to the beat angle before sin8. Passing these as a
    // timebase instead bunches the stars into near-unison and collapses the lit-cell count.
    const uint8_t xphase = (uint8_t)(i * (uint8_t)(t8 - 128));
    const uint8_t yphase = ((i & 1) ? 192 : 64) + (uint8_t)(i * t8);
    const int x = glorb_beatsin8((SEGMENT.speed >> 5) + 1, cols / 2, (cols * 5) / 2 - 1, 0, xphase);
    const int y = glorb_beatsin8((SEGMENT.intensity >> 4) + 1, 1, rows - 2, 0, yphase);
    const uint32_t col = glorb_color_from_palette(i * 63, false, PALETTE_SOLID_WRAP, 0);
    glorb_addPixelColorXY(x % cols, y, col);
  }
  glorb_blur2d(32);
}
static const char _data_FX_MODE_GLORB_BLACKHOLE[] PROGMEM = "Black Hole@X scale,Y scale,Intensity,Fade rate;!;!;2g";

// ---- Frizzles (fork fx 191) — decompiled, HIGH ---------------------------
// sx=X scale, ix=Y scale, c1=Blur, c2=Intensity (point count 1..8).
// Delta vs stock: variable count, X range widened + wrapped %cols,
// Y in [1, rows-2], fade 8, blur (c1>>4)+4.
static void glorb_mode_frizzles(void) {
  if (!strip.isMatrix || !SEGMENT.is2D()) GLORB_FALLBACK;
  const int cols = SEG_W;
  const int rows = SEG_H;
  glorb_fadeToBlackBy(8);
  const int count = (SEGMENT.custom2 >> 5) + 1;
  for (int i = count; i > 0; i--) {
    // both bpm terms confirmed against the binary (0x4204360b: i + speed>>5;
    // 0x42043632: (intensity>>6) + 8 - i), both with timebase 0
    const int x = glorb_beatsin8(i + (SEGMENT.speed >> 5), cols / 2, (cols * 5) / 2 - 1);
    const int y = glorb_beatsin8((SEGMENT.intensity >> 6) + 8 - i, 1, rows - 2);
    const uint32_t c = glorb_palette_color(glorb_beatsin8(12, 0, 255), 255, LINEARBLEND);
    glorb_addPixelColorXY(x % cols, y, c);
  }
  glorb_blur2d((SEGMENT.custom1 >> 4) + 4);
}
static const char _data_FX_MODE_GLORB_FRIZZLES[] PROGMEM = "Frizzles@X scale,Y scale,Blur,Intensity;!;!;2g";

// ---- Colorwaves (fork fx 189) — decompiled, HIGH -------------------------
// sx=Speed (duration=(sx>>4)+10), ix=Intensity (hue-gradient scale),
// check1=Sound Reactive: hueinc16=0 (gradient flattened) and volumeSmth
// speeds duration by vol/(12-(ix>>5)). The stock colorwaves engine (all
// beatsin88 constants byte-identical in the fork binary), but run as a 2D
// effect: the hue advances once per row, and its triangle fold spans the whole
// palette where stock's covers only the lower half.
static void glorb_mode_colorwaves(void) {
  if (!strip.isMatrix || !SEGMENT.is2D()) GLORB_FALLBACK;  // the fork checks this too (0x42042e51)
  uint16_t duration = (SEGMENT.speed >> 4) + 10;
  uint16_t sPseudotime = SEGENV.step;
  uint16_t sHue16 = SEGENV.aux0;
  const uint8_t brightdepth = glorb_beatsin88(341, 96, 224);
  const uint16_t brightnessthetainc16 = glorb_beatsin88(203, (25 * 256), (40 * 256));
  const uint8_t msmultiplier = glorb_beatsin88(147, 23, 60);
  uint16_t hue16 = sHue16;
  uint16_t hueinc16;
  if (SEGMENT.check1) {
    um_data_t *um_data = glorb_getAudioData();
    const float vol = *(float*)um_data->u_data[0];  // volumeSmth
    hueinc16 = 0;
    duration += (uint16_t)((uint32_t)vol / (12 - (SEGMENT.intensity >> 5)));
  } else {
    hueinc16 = glorb_beatsin88(113, 60, 300) * (SEGMENT.intensity >> 3) * 10 / 255;
  }
  sPseudotime += duration * msmultiplier;
  sHue16 += duration * glorb_beatsin88(400, 5, 9);
  uint16_t brightnesstheta16 = sPseudotime;
  const int cols = SEG_W;
  const int rows = SEG_H;
  for (int y = 0; y < rows; y++) {
    // the fork advances the hue once per ROW, so the gradient spans 6 steps, not 120
    hue16 += hueinc16;
    // full-range triangle: stock WLED folds to 0..127 and would only ever address
    // the lower half of the palette (0x42042f57: slli 1, then 65535 - 2*hue16)
    const uint8_t t = (uint8_t)(hue16 >> 7);
    const uint8_t hue8 = (hue16 & 0x8000) ? (uint8_t)(255 - t) : t;
    for (int x = 0; x < cols; x++) {
      brightnesstheta16 += brightnessthetainc16;
      const uint16_t b16 = glorb_sin16(brightnesstheta16) + 32768;
      const uint16_t bri16 = (uint32_t)((uint32_t)b16 * (uint32_t)b16) / 65536;
      uint8_t bri8 = (uint32_t)(((uint32_t)bri16) * brightdepth) / 65536;
      bri8 += (255 - brightdepth);
      const uint32_t col = glorb_color_from_palette(hue8, false, PALETTE_SOLID_WRAP, 0, bri8);
      glorb_setPixelColorXY(x, y, glorb_color_blend(glorb_getPixelColorXY(x, y), col, 128));
    }
  }
  SEGENV.step = sPseudotime;
  SEGENV.aux0 = sHue16;
}
static const char _data_FX_MODE_GLORB_COLORWAVES[] PROGMEM = "Colorwaves@Speed,Intensity,,,,Sound Reactive;!;!;2vg";

// ---- Running (fork fx 190) — decompiled, HIGH ----------------------------
// sx=Speed, ix=Wave width ((ix>>2)+12), check1=Sound Reactive (volumeSmth
// advances both phases by (vol>>5)&0x7FF and halves the base time-advance).
// Two persistent accumulators: aPhase (wave, step) and hPhase (hue, aux0).
// One time-evolving palette color for all pixels (triangle(hPhase)>>8,
// mapping=false), brightness = running sine wave, background BLACK.
static void glorb_mode_running(void) {
  const bool sr = SEGMENT.check1;
  uint32_t aPhase = (SEGMENT.speed >> (sr ? 7 : 6)) + 1;
  uint32_t hPhase = (SEGMENT.speed >> 1) + 10;
  if (sr) {
    um_data_t *um_data = glorb_getAudioData();
    const float vol = *(float*)um_data->u_data[0];  // volumeSmth
    const uint32_t k = ((uint32_t)vol >> 5) & 0x7FF;
    aPhase += k;
    hPhase += k;
  }
  aPhase = (aPhase + SEGENV.step) & 0xFFFF;
  hPhase = (hPhase + SEGENV.aux0) & 0xFFFF;
  const uint8_t x_scale = (SEGMENT.intensity >> 2) + 12;
  const uint8_t idx = glorb_triwave16((uint16_t)hPhase) >> 8;
  const uint32_t pcol = glorb_color_from_palette(idx, false, PALETTE_SOLID_WRAP, 0);
  for (int i = 0; i < (int)SEGLEN; i++) {
    const uint8_t s = glorb_sin8((uint8_t)(aPhase + (i + 1) * x_scale));
    SEGMENT.setPixelColor(i, glorb_color_blend(BLACK, pcol, s));
  }
  SEGENV.step = aPhase;
  SEGENV.aux0 = hPhase;
}
static const char _data_FX_MODE_GLORB_RUNNING[] PROGMEM = "Running@Speed,Wave width,,,,Sound Reactive;!;!;g";

// ---- Tartan (fork fx 195) — exact lift, HIGH confidence ------------------
// sx=X scale, ix=Y scale, c1=Sharpness (c1>>6), c2=Speed (offset amplitude
// ±(c2+232); c2=128 reproduces stock's ±360 exactly).
static void glorb_mode_tartan(void) {
  if (!strip.isMatrix || !SEGMENT.is2D()) GLORB_FALLBACK;
  const int cols = SEG_W;
  const int rows = SEG_H;
  if (SEGENV.call == 0) SEGMENT.fill(BLACK);
  const int amp = SEGMENT.custom2 + 232;
  const int offsetX = glorb_beatsin16(3, -amp, amp);
  const int offsetY = glorb_beatsin16(2, -amp, amp);
  const int sharpness = SEGMENT.custom1 >> 6;
  // One global palette index for the whole frame, mapped from the slow Y offset sine
  // (0x42043bd5 sign-extends it, 0x42043bde maps it to 0..255, 0x42043be1 stores it once
  // before both loops). Stock colours Tartan by position instead; the fork's sine dwells at
  // the palette ends, which is where Fairy Reaf keeps its magenta.
  const int16_t offYs = (int16_t)offsetY;
  const uint8_t ghue = (uint8_t)(((int32_t)(offYs + amp) * 255) / (2 * amp));
  for (int x = 0; x < cols; x++) {
    for (int y = 0; y < rows; y++) {
      uint8_t bri = glorb_sin8((uint8_t)(x * SEGMENT.speed / 2 + offsetX));
      size_t inten = bri;
      for (int i = 0; i < sharpness; i++) inten *= bri;
      inten >>= 8 * sharpness;
      glorb_setPixelColorXY(x, y, glorb_palette_color(ghue, inten, LINEARBLEND));
      bri = glorb_sin8((uint8_t)(y * SEGMENT.intensity / 2 + offsetY));
      inten = bri;
      for (int i = 0; i < sharpness; i++) inten *= bri;
      inten >>= 8 * sharpness;
      glorb_addPixelColorXY(x, y, glorb_palette_color(ghue, inten, LINEARBLEND));
    }
  }
}
static const char _data_FX_MODE_GLORB_TARTAN[] PROGMEM = "Tartan@X scale,Y scale,Sharpness,Speed;!;!;2g";

// The float effects below must round as the factory build did: its compiler fused a*b+c into MADD.S (one rounding),
// which fmaf() states here; every other product rounds on its own, on the ESP32 as on a host.
#pragma GCC push_options
#pragma GCC optimize("fp-contract=off")

// UTRUNC.S, the factory's float-to-unsigned conversion: truncation, a negative value converts as a signed integer.
// The host branch is QEMU's model of it (target/xtensa ftoui_s, tests/tcg/xtensa/test_fp0_conv.S).
static inline uint32_t glorb_utrunc(float f) {
#ifdef __XTENSA__
  return (uint32_t)f;
#else
  if (!(f < 4294967296.0f)) return UINT32_MAX;
  if (!(f > -2147483648.0f)) return 0x80000000u;
  return f >= 0.0f ? (uint32_t)f : (uint32_t)(int32_t)f;
#endif
}

// ---- Colorloop (fork fx 188) — exact lift, 0x4203df90 ------------------
// One palette colour for the whole segment, triangle(step) >> 8, each pixel eased 32/256 toward it. sx=Speed (step
// (sx>>1)+10 per frame), ix=Intensity (below 128 the colour goes 32-(ix>>2) of 256 toward white), check1=Sound
// Reactive: above volumeSmth 64, ix*vol/128 adds up to 128 steps and darkens by up to 192. Stock Colorloop
// (mode_rainbow) shares only the name.
static void glorb_mode_colorloop(void) {
  uint16_t counter = (SEGMENT.speed >> 1) + 10;
  uint8_t pbri = 255;
  if (SEGMENT.check1) {
    um_data_t *um_data = glorb_getAudioData();
    const float vol = *(float*)um_data->u_data[0];  // volumeSmth
    if (vol > 64.0f) {
      const float level = (float)SEGMENT.intensity * vol * 0.0078125f;
      counter += level < 0.0f ? 0 : level > 128.0f ? 128 : glorb_utrunc(level);
      pbri = 255 - (level < 0.0f ? 0 : level > 192.0f ? 192 : glorb_utrunc(level));
    }
  }
  counter += SEGENV.step;
  uint32_t color = glorb_color_from_palette(glorb_triwave16(counter) >> 8, false, PALETTE_SOLID_WRAP, 0, pbri);
  if (SEGMENT.intensity < 128 && !SEGMENT.check1) color = glorb_color_blend(color, 0xFFFFFF, 32 - (SEGMENT.intensity >> 2));
  for (int i = 0; i < (int)SEGLEN; i++) SEGMENT.setPixelColor(i, glorb_color_blend(SEGMENT.getPixelColor(i), color, 32));
  SEGENV.step = counter;
}
static const char _data_FX_MODE_GLORB_COLORLOOP[] PROGMEM = "Colorloop@Speed,Intensity,,,,Sound Reactive;!;!;g";

// ---- Swirl (fork fx 194) — exact lift, 0x420436e0 ------------------------
// The fork's own Swirl (stock moved to "Swirl - Legacy"): sx=Speed, ix=Sensitivity, c1=Blur ((c1>>1)+32),
// check1=Sound Reactive. Delta vs stock mode_2DSwirl: X spans [2, 2*(cols-2)] and its mirror 2*(cols-1)-x, both
// wrapped %cols (Y and its mirror are not, so points past the bottom row drop); without Sound Reactive the volume
// is 0 and volumeRaw is beatsin8(5,32,64), with it AudioReactive's volumeSmth and volumeRaw as in stock.
static void glorb_mode_swirl(void) {
  if (!strip.isMatrix || !SEGMENT.is2D()) GLORB_FALLBACK;
  const int cols = SEG_W;
  const int rows = SEG_H;
  if (SEGENV.call == 0) SEGMENT.fill(BLACK);
  glorb_blur2d((SEGMENT.custom1 >> 1) + 32);
  const uint8_t i = glorb_beatsin8(27 * SEGMENT.speed / 255, 2, 2 * (cols - 2));
  const uint8_t j = glorb_beatsin8(41 * SEGMENT.speed / 255, 1, rows - 2);
  const uint8_t ni = 2 * (cols - 1) - i;
  const uint8_t nj = 2 * (cols - 1) - j;
  const uint16_t ms = millis();  // millis() as in stock and the fork (0x420842f4), not strip.now
  float volumeSmth = 0.0f;
  int16_t volumeRaw = glorb_beatsin8(5, 32, 64);
  if (SEGMENT.check1) {
    um_data_t *um_data = glorb_getAudioData();
    volumeSmth = *(float*)um_data->u_data[0];
    volumeRaw = *(int16_t*)um_data->u_data[1];
  }
  const uint8_t bri = volumeRaw * SEGMENT.intensity / 64;
  const uint8_t xy[6][2] = {{uint8_t(i % cols), j}, {uint8_t(j % cols), i}, {uint8_t(ni % cols), nj},
                            {uint8_t(nj % cols), ni}, {uint8_t(i % cols), nj}, {uint8_t(ni % cols), j}};
  const uint8_t divisor[6] = {11, 13, 17, 29, 37, 41};
  for (unsigned k = 0; k < 6; k++) {
    const uint8_t index = glorb_utrunc(fmaf(volumeSmth, 4.0f, (float)(ms / divisor[k])));
    glorb_addPixelColorXY(xy[k][0], xy[k][1], glorb_palette_color(index, bri, LINEARBLEND));
  }
}
static const char _data_FX_MODE_GLORB_SWIRL[] PROGMEM = "Swirl@Speed,Sensitivity,Blur,,,Sound Reactive;!;!;2vg";

// Pulse Wave, Gradient Flow and Fold light the 80 LEDs by their place on the ball: unit-sphere positions and the
// mapped cells of the 20x6 grid, both as the factory image holds them (0x3c167530, 0x3c1678f0 in the debug build).
static const float glorb_led_xyz[80][3] = {
    {0.3f, 0.0f, -0.954f}, {0.093f, 0.286f, -0.954f}, {-0.243f, 0.177f, -0.954f}, {-0.243f, -0.177f, -0.954f},
    {0.093f, -0.286f, -0.954f}, {0.607f, 0.0f, -0.795f}, {0.706f, 0.295f, -0.644f}, {0.498f, 0.58f, -0.644f},
    {0.188f, 0.577f, -0.795f}, {-0.062f, 0.763f, -0.644f}, {-0.398f, 0.653f, -0.644f}, {-0.491f, 0.357f, -0.795f},
    {-0.744f, 0.177f, -0.644f}, {-0.744f, -0.177f, -0.644f}, {-0.491f, -0.357f, -0.795f}, {-0.398f, -0.653f, -0.644f},
    {-0.062f, -0.763f, -0.644f}, {0.188f, -0.577f, -0.795f}, {0.498f, -0.58f, -0.644f}, {0.706f, -0.295f, -0.644f},
    {0.982f, 0.0f, -0.188f}, {0.892f, 0.295f, -0.344f}, {0.799f, 0.58f, -0.158f}, {0.556f, 0.757f, -0.344f},
    {0.304f, 0.934f, -0.188f}, {-0.005f, 0.939f, -0.344f}, {-0.305f, 0.939f, -0.158f}, {-0.548f, 0.763f, -0.344f},
    {-0.795f, 0.577f, -0.188f}, {-0.895f, 0.286f, -0.344f}, {-0.987f, 0.0f, -0.158f}, {-0.895f, -0.286f, -0.344f},
    {-0.795f, -0.577f, -0.188f}, {-0.548f, -0.763f, -0.344f}, {-0.305f, -0.939f, -0.158f}, {-0.005f, -0.939f, -0.344f},
    {0.304f, -0.934f, -0.188f}, {0.556f, -0.757f, -0.344f}, {0.799f, -0.58f, -0.158f}, {0.892f, -0.295f, -0.344f},
    {0.987f, 0.0f, 0.158f}, {0.895f, 0.286f, 0.344f}, {0.795f, 0.577f, 0.188f}, {0.548f, 0.763f, 0.344f},
    {0.305f, 0.939f, 0.158f}, {0.005f, 0.939f, 0.344f}, {-0.304f, 0.934f, 0.188f}, {-0.556f, 0.757f, 0.344f},
    {-0.799f, 0.58f, 0.158f}, {-0.892f, 0.295f, 0.344f}, {-0.982f, 0.0f, 0.188f}, {-0.892f, -0.295f, 0.344f},
    {-0.799f, -0.58f, 0.158f}, {-0.556f, -0.757f, 0.344f}, {-0.304f, -0.934f, 0.188f}, {0.005f, -0.939f, 0.344f},
    {0.305f, -0.939f, 0.158f}, {0.548f, -0.763f, 0.344f}, {0.795f, -0.577f, 0.188f}, {0.895f, -0.286f, 0.344f},
    {0.744f, 0.177f, 0.644f}, {0.491f, 0.357f, 0.795f}, {0.398f, 0.653f, 0.644f}, {0.062f, 0.763f, 0.644f},
    {-0.188f, 0.577f, 0.795f}, {-0.498f, 0.58f, 0.644f}, {-0.706f, 0.295f, 0.644f}, {-0.607f, 0.0f, 0.795f},
    {-0.706f, -0.295f, 0.644f}, {-0.498f, -0.58f, 0.644f}, {-0.188f, -0.577f, 0.795f}, {0.062f, -0.763f, 0.644f},
    {0.398f, -0.653f, 0.644f}, {0.491f, -0.357f, 0.795f}, {0.744f, -0.177f, 0.644f}, {0.243f, 0.177f, 0.954f},
    {-0.093f, 0.286f, 0.954f}, {-0.3f, 0.0f, 0.954f}, {-0.093f, -0.286f, 0.954f}, {0.243f, -0.177f, 0.954f}};
static const uint8_t glorb_led_cell[80] = {
    0, 4, 8, 12, 16, 20, 21, 23, 24, 25, 27, 28, 29, 31, 32, 33, 35, 36, 37, 39, 40, 41, 42, 43, 44, 45, 46,
    47, 48, 49, 50, 51, 52, 53, 54, 55, 56, 57, 58, 59, 60, 61, 62, 63, 64, 65, 66, 67, 68, 69, 70, 71, 72, 73,
    74, 75, 76, 77, 78, 79, 81, 82, 83, 85, 86, 87, 89, 90, 91, 93, 94, 95, 97, 98, 99, 102, 106, 110, 114, 118};

// WLED 0.14.4 wled_math.cpp cos_t()/sin_t() (MIT), which WLED 16 replaced: a 6-term series in float after a
// reduction in double (Arduino's PI constants are doubles).
static constexpr double GLORB_PI = 3.1415926535897932384626433832795;
static constexpr double GLORB_HALF_PI = 1.5707963267948966192313216916398;
static constexpr double GLORB_TWO_PI = 6.283185307179586476925286766559;
static float glorb_cos_t(float phi) {
  float x = phi - (int)(phi / GLORB_TWO_PI) * GLORB_TWO_PI;
  if (x < 0) x = -1 * x;
  int8_t sign = 1;
  if (x > GLORB_PI) {
    x -= GLORB_PI;
    sign = -1;
  }
  const float xx = x * x;
  return sign * (1 - ((xx) / (2)) + ((xx * xx) / (24)) - ((xx * xx * xx) / (720)) + ((xx * xx * xx * xx) / (40320))
                 - ((xx * xx * xx * xx * xx) / (3628800)) + ((xx * xx * xx * xx * xx * xx) / (479001600)));
}
static float glorb_sin_t(float x) {
  return glorb_cos_t(GLORB_HALF_PI - x);
}

// ---- Pulse Wave (fork fx 196) — exact lift, 0x42042bf0 ------------------
// Fork-own: a wave over the ball's surface in t = step/1000, step += (sx>>3)+8 a frame. ix=Hue scale (a pixel's
// level spans 255/2^(7-(ix>>5)) of the palette, from where sin(2pi t/100) puts the span). check1=Sound Reactive:
// step += (sx>>4)+8+volumeSmth/4.
static void glorb_mode_pulsewave(void) {
  uint16_t inc = (SEGMENT.speed >> (SEGMENT.check1 ? 4 : 3)) + 8;
  if (SEGMENT.check1) {
    um_data_t *um_data = glorb_getAudioData();
    inc += uint16_t(glorb_utrunc(*(float*)um_data->u_data[0])) >> 2;  // volumeSmth
  }
  const uint32_t step = SEGENV.step + inc;
  const float t = (float)step * 0.001f;
  const float width = 1 << (7 - (SEGMENT.intensity >> 5));
  const float start = (255.0f - 255.0f / width) * fmaf(glorb_sin_t(t * 0.01f * GLORB_TWO_PI), 0.5f, 0.5f);
  const float ax = glorb_sin_t(t * 0.5f), ay = glorb_cos_t(t * 0.33f), az = glorb_sin_t(t * 0.25f);
  for (unsigned i = 0; i < 80; i++) {
    const float *p = glorb_led_xyz[i];
    const float level = fmaf(glorb_sin_t(fmaf(az, p[2], fmaf(ax, p[0], ay * p[1])) + t), 0.5f, 0.5f) * 255.0f;
    SEGMENT.setPixelColor(glorb_led_cell[i], glorb_color_from_palette(uint8_t(glorb_utrunc(level / width + start)),
                                                                      false, PALETTE_SOLID_WRAP, 0, glorb_utrunc(level)));
  }
  SEGENV.step = step;
}
static const char _data_FX_MODE_GLORB_PULSEWAVE[] PROGMEM = "Pulse Wave@Speed,Hue scale,,,,Sound Reactive;!;!;g";

// ---- Gradient Flow (fork fx 197) — exact lift, 0x4203e130 ---------------
// Fork-own: each LED's palette index is the mean of three sin16 waves of its position, drifting with t = step/1000
// (step += (sx>>4)+5 a frame). ix=Hue scale (position weight ix/100). check1=Sound Reactive: step +=
// (sx>>5)+5+volumeSmth/5. The phases leave the 16-bit range and wrap, negative ones as UTRUNC.S converts them.
static void glorb_mode_gradientflow(void) {
  uint16_t inc = (SEGMENT.speed >> (SEGMENT.check1 ? 5 : 4)) + 5;
  if (SEGMENT.check1) {
    um_data_t *um_data = glorb_getAudioData();
    inc += uint16_t(glorb_utrunc(*(float*)um_data->u_data[0])) / 5;  // volumeSmth
  }
  const uint32_t step = SEGENV.step + inc;
  const float t = (float)step * 0.001f;
  const float scale = (float)SEGMENT.intensity * 0.01f;
  const float ax = glorb_cos_t(t), ay = glorb_sin_t(t), az = glorb_sin_t(t * 0.7f);
  const float by = -(t * 0.7f), bz = t * 1.1f;
  for (unsigned i = 0; i < 80; i++) {
    const float *p = glorb_led_xyz[i];
    const int16_t wx = glorb_sin16(glorb_utrunc((fmaf(scale, p[0], ax) + t) * 10430.378f));
    const int16_t wy = glorb_sin16(glorb_utrunc(fmaf(fmaf(scale, p[1], ay), 1.3f, by) * 10430.378f));
    const int16_t wz = glorb_sin16(glorb_utrunc(fmaf(fmaf(scale, p[2], az), 0.7f, bz) * 10430.378f));
    const float mean = fmaf(wz, 0x1p-15f, fmaf(wx, 0x1p-15f, wy * 0x1p-15f)) * 0.333333f;
    SEGMENT.setPixelColor(glorb_led_cell[i], glorb_color_from_palette(uint8_t(glorb_utrunc(fmaf(mean, 0.5f, 0.5f) * 255.0f)),
                                                                      false, PALETTE_SOLID_WRAP, 0));
  }
  SEGENV.step = step;
}
static const char _data_FX_MODE_GLORB_GRADIENTFLOW[] PROGMEM = "Gradient Flow@Speed,Hue scale,,,,Sound Reactive;!;!;g";

// newlib's expf (fdlibm e_expf.c, (C) 1993 Sun Microsystems: "Permission to use, copy, modify, and distribute this
// software is freely granted, provided that this notice is preserved."), as the factory compiled it (0x42130900):
// fused where fmaf() stands. Its wrapper returns this unchanged, _LIB_VERSION being _IEEE_ in the image.
static float glorb_expf(float x) {
  static const float halF[2] = {0.5f, -0.5f}, ln2HI[2] = {6.9313812256e-01f, -6.9313812256e-01f},
                     ln2LO[2] = {9.0580006145e-06f, -9.0580006145e-06f};
  uint32_t sx;
  memcpy(&sx, &x, sizeof sx);
  const uint32_t xsb = sx >> 31, hx = sx & 0x7fffffff;
  if (hx > 0x7f800000) return x + x;
  if (hx == 0x7f800000) return xsb ? 0.0f : x;
  if ((int32_t)sx > 0x42b17217) return INFINITY;
  if (xsb && hx > 0x42cff1b5) return 0.0f;
  float hi = 0.0f, lo = 0.0f;
  int32_t k = 0;
  if (hx > 0x3eb17218) {
    if (hx < 0x3F851592) {
      hi = x - ln2HI[xsb];
      lo = ln2LO[xsb];
      k = 1 - xsb - xsb;
    } else {
      k = (int32_t)fmaf(x, 1.4426950216e+00f, halF[xsb]);
      const float t = k;
      hi = fmaf(-t, ln2HI[0], x);
      lo = t * ln2LO[0];
    }
    x = hi - lo;
  } else if (hx < 0x31800000) {
    if (1.0e+30f + x > 1.0f) return 1.0f + x;
  }
  const float t = x * x;
  const float poly = fmaf(fmaf(fmaf(fmaf(t, 4.1381369442e-08f, -1.6533901999e-06f), t, 6.6137559770e-05f), t,
                               -2.7777778450e-03f), t, 1.6666667163e-01f);
  const float c = fmaf(-poly, t, x);
  if (k == 0) return 1.0f - ((x * c) / (c - 2.0f) - x);
  const float y = 1.0f - ((lo - (x * c) / (2.0f - c)) - hi);
  uint32_t hy;
  memcpy(&hy, &y, sizeof hy);
  float out;
  if (k >= -125) {
    hy += (uint32_t)k << 23;
    memcpy(&out, &hy, sizeof out);
    return out;
  }
  hy += (uint32_t)(k + 100) << 23;
  memcpy(&out, &hy, sizeof out);
  return out * 7.8886090522e-31f;
}

// ---- Fold (fork fx 198) — exact lift, 0x4203e350 ------------------------
// Fork-own: a plane through the ball's centre tumbles (normal sin(4t)cos t, sin(4t)sin t, cos 4t; t = step/1000,
// step += (sx>>5)+3 a frame); each LED adds the palette colour of its two Gaussian bands around the plane's poles,
// then everything fades by 64. ix=Hue scale (band colours (255-ix)/2 apart, drifting with sin(2pi t/20)).
// check1=Sound Reactive: step += (sx>>6)+3+volumeSmth/12.
static void glorb_mode_fold(void) {
  uint16_t inc = (SEGMENT.speed >> (SEGMENT.check1 ? 6 : 5)) + 3;
  if (SEGMENT.check1) {
    um_data_t *um_data = glorb_getAudioData();
    inc += uint16_t(glorb_utrunc(*(float*)um_data->u_data[0])) / 12;  // volumeSmth
  }
  const uint32_t step = SEGENV.step + inc;
  const float t = (float)step * 0.001f;
  const float nx = glorb_sin_t(t * 4.0f) * glorb_cos_t(t), ny = glorb_sin_t(t * 4.0f) * glorb_sin_t(t);
  const float nz = glorb_cos_t(t * 4.0f);
  const float low = (255 - SEGMENT.intensity) >> 1;
  const float base = fmaf(fmaf(glorb_sin_t(t * 0.05f * GLORB_TWO_PI), 0.5f, 0.5f), (255.0f - low) - low, low);
  for (unsigned i = 0; i < 80; i++) {
    const float *p = glorb_led_xyz[i];
    const float d = fmaf(nz, p[2], fmaf(nx, p[0], ny * p[1]));
    const float up = glorb_expf(-((1.0f - d) * (1.0f - d)) * 4.5f) * 255.0f;
    const float down = glorb_expf(-((d + 1.0f) * (d + 1.0f)) * 4.5f) * 255.0f;
    const float level = up + down;
    const float hue = level > 0.0f ? fmaf(base, up, (255.0f - base) * down) / level : base;
    const uint8_t pbri = level > 255.0f ? 255 : glorb_utrunc(level);
    const int cell = glorb_led_cell[i];
    SEGMENT.setPixelColor(cell, glorb_color_add(SEGMENT.getPixelColor(cell),
                                                glorb_color_from_palette(uint8_t(glorb_utrunc(hue)), false, PALETTE_SOLID_WRAP, 0, pbri)));
  }
  glorb_fadeToBlackBy(64);
  SEGENV.step = step;
}
static const char _data_FX_MODE_GLORB_FOLD[] PROGMEM = "Fold@Speed,Hue scale,,,,Sound Reactive;!;!;g";

#pragma GCC pop_options

// The fork took eight stock effects' names and calls those stock effects "<name> - Legacy" (ba2decaa's strings).
// So does this build, before it adds its own: a name selects one effect, as Home Assistant and python-wled select by
// name, first match.
static void glorb_rename_stock_effects() {
  static const char *const taken[] = {"Colorloop", "Running", "Colorwaves", "Black Hole", "Frizzles", "Hiphotic",
                                      "Tartan", "Swirl"};
  const char **modes = strip.getModeDataSrc();
  for (unsigned id = 1; id < strip.getModeCount(); id++) {
    const size_t length = strcspn(modes[id], "@");
    for (const char *name : taken) {
      if (strlen(name) != length || strncmp(modes[id], name, length) != 0) continue;
      char *renamed = new char[strlen(modes[id]) + sizeof(" - Legacy")];
      memcpy(renamed, modes[id], length);
      strcpy(renamed + length, " - Legacy");
      strcat(renamed, modes[id] + length);
      modes[id] = renamed;
      break;
    }
  }
}

#ifdef GLORB_ICACHE_32KB
// With the SDK's 16 KB instruction cache the main loop runs about five times slower than with 32 KB
// (fleet_glorb on an ESP32-S3, 2026-11-21: 629-663 loops/s against 3,010-3,055). icache_32kb.py links RAM
// code after both cache banks, sets this define and checks the linked ELF; the second bank's RAM is kept
// out of the heap here.
#include "esp32s3/rom/cache.h"
#include "soc/soc_memory_layout.h"
SOC_RESERVE_MEMORY_REGION(0x40374000, 0x40378000, glorb_icache_bank1);
extern "C" void spi_flash_disable_interrupts_caches_and_other_cpu(void);
extern "C" void spi_flash_enable_interrupts_caches_and_other_cpu(void);
// Runs with both caches and the other core stopped: RAM code and ROM calls only, so never inlined.
// The ROM header asks for no cache mode change while a cache is suspended; ESP-IDF 4.4 changes modes in
// that state itself (cpu_start.c for the S3's data cache, cache_utils.c for the S2's instruction cache).
static void IRAM_ATTR __attribute__((noinline)) glorb_icache_32kb() {
  spi_flash_disable_interrupts_caches_and_other_cpu();
  Cache_Occupy_ICache_MEMORY(CACHE_MEMORY_IBANK0, CACHE_MEMORY_IBANK1);
  Cache_Set_ICache_Mode(CACHE_SIZE_FULL, CACHE_8WAYS_ASSOC, CACHE_LINE_SIZE_32B);
  Cache_Invalidate_ICache_All();
  spi_flash_enable_interrupts_caches_and_other_cpu();
}
// The instruction cache's size as the chip reports it.
static uint32_t glorb_icache_bytes() {
  struct cache_mode mode;
  mode.icache = 1;
  Cache_Get_Mode(&mode);
  return mode.cache_size;
}
#endif

class GlorbFxUsermod : public Usermod {
  uint32_t loops = 0, loopsSince = 0;
  std::atomic<uint32_t> loopsPerSecond{0};  // written in loop(), read by /json/info on the web server's task

 public:
  void setup() override {
#ifdef GLORB_ICACHE_32KB
    glorb_icache_32kb();
#endif
    glorb_rename_stock_effects();
    strip.addEffect(255, &glorb_mode_colorwaves, _data_FX_MODE_GLORB_COLORWAVES);
    strip.addEffect(255, &glorb_mode_running, _data_FX_MODE_GLORB_RUNNING);
    strip.addEffect(255, &glorb_mode_frizzles, _data_FX_MODE_GLORB_FRIZZLES);
    strip.addEffect(255, &glorb_mode_blackhole, _data_FX_MODE_GLORB_BLACKHOLE);
    strip.addEffect(255, &glorb_mode_hiphotic, _data_FX_MODE_GLORB_HIPHOTIC);
    strip.addEffect(255, &glorb_mode_tartan, _data_FX_MODE_GLORB_TARTAN);
    strip.addEffect(255, &glorb_mode_static, _data_FX_MODE_GLORB_STATIC);
    strip.addEffect(255, &glorb_mode_colorloop, _data_FX_MODE_GLORB_COLORLOOP);
    strip.addEffect(255, &glorb_mode_swirl, _data_FX_MODE_GLORB_SWIRL);
    strip.addEffect(255, &glorb_mode_pulsewave, _data_FX_MODE_GLORB_PULSEWAVE);
    strip.addEffect(255, &glorb_mode_gradientflow, _data_FX_MODE_GLORB_GRADIENTFLOW);
    strip.addEffect(255, &glorb_mode_fold, _data_FX_MODE_GLORB_FOLD);
  }
  void loop() override {
    ++loops;
    const uint32_t now = millis();
    if (now - loopsSince >= 1000) {
      loopsPerSecond.store(loops * 1000 / (now - loopsSince), std::memory_order_relaxed);
      loops = 0;
      loopsSince = now;
    }
  }
  // The main-loop rate shows whether the loop's code fits the instruction cache.
  void addToJsonInfo(JsonObject &root) override {
    JsonObject user = root["u"];
    if (user.isNull()) user = root.createNestedObject("u");
    JsonArray row = user.createNestedArray(F("Main loop"));
    row.add(loopsPerSecond.load(std::memory_order_relaxed));
#ifdef GLORB_ICACHE_32KB
    row.add(String(F(" /s, ")) + glorb_icache_bytes() / 1024 + F(" KB code cache"));
#else
    row.add(F(" /s"));
#endif
  }
  uint16_t getId() override { return USERMOD_ID_USER_FX; }
};

static GlorbFxUsermod glorb_fx;
REGISTER_USERMOD(glorb_fx);
