"""Check the configured GLORB engine against WLED 0.14.4, the factory firmware's base.

Runs the configured firmware code (fleet_glorb's compile database: patched, with the env's defines) on the host:
- frame timing: service()'s gate starts frames at the instants 0.14.4's `nowUp > next_time` does (FX_fcn.cpp:1176,1215);
- output stage: every byte BusDigital hands to NeoPixelBus is NeoPixelBusLg 2.7.5's (v * (bri + 1)) >> 8 of the colour
  before brightness (RgbColor.h:254-257, NeoPixelBusLg.h:67-71), with 0.14.4's current limit
  (FX_fcn.cpp:1263-1325), and WS2812FX::show() is the only writer of the bus;
- gamma: once, at the source, as gc.col/gc.val say (0.14.4 colors.cpp:362-381, FX_fcn.cpp:238-251,1189,
  json.cpp:292, udp.cpp:599-604; custom palettes and gamma8 take the raw table, fcn_declare.h:64), none on the
  output and no inverse table anywhere;
- beat88 reads strip.now, as 0.14.4's FastLED beat functions did through get_millisecond_timer();
- glorb_fx registers the effect strings PORT_EFFECTS lists, string for string and in that order (the fork's slider
  strings, Hiphotic with the port's Pace), and the effects the presets use get the ids effects.json pins;
- the effect list names no effect twice: the stock effects whose names the fork took are "<name> - Legacy", as on
  the factory image.
"""

import argparse
import json
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile


def preprocess(database, name):
    entries = json.loads(Path(database).read_text())
    entry, = [row for row in entries if Path(row["file"]).name == name]
    command = shlex.split(entry["command"])
    output = command.index("-o")
    del command[output:output + 2]
    command[command.index("-c")] = "-E"
    return subprocess.check_output([*command, "-P"], cwd=entry["directory"], text=True)


def raw_sources(database):
    """Every source and header in the configured compiler's dependency closure."""
    sources = set()
    for row in json.loads(Path(database).read_text()):
        flags = iter(row.get("arguments") or shlex.split(row["command"]))
        command = []
        for flag in flags:
            if flag in ("-o", "-MF", "-MT", "-MQ"):
                next(flags)
            elif flag not in ("-c", "-MD", "-MMD", "-MP") and not flag.startswith(("-MF", "-MT", "-MQ")):
                command.append(flag)
        dependencies = subprocess.check_output([*command, "-M", "-MT", "wled_sources"],
                                               cwd=row["directory"], text=True)
        if not dependencies.startswith("wled_sources:"):
            raise ValueError(f"No dependency list for {row['file']}")
        names = shlex.split(dependencies.split(":", 1)[1].replace("\\\n", ""))
        sources.update(Path(row["directory"], name).resolve() for name in names)
    return sources


def function(source, name):
    """The definition of `name` (a free function or Class::method), without IRAM section attributes."""
    match = re.search(r"(?m)^(?=\S)[^\n;{}]*\b" + re.escape(name) + r"\s*\([^;{}]*\)\s*(?:const\s*)?\{", source)
    if not match:
        raise ValueError(f"Configured definition missing: {name}")
    depth = 1
    for end in range(match.end(), len(source)):
        depth += (source[end] == "{") - (source[end] == "}")
        if depth == 0:
            text = source[match.start():end + 1]
            return re.sub(r"__attribute__\s*\(\(\s*section\([^()]*\)\s*\)\)", "", text)
    raise ValueError(f"Incomplete definition: {name}")


def compile_and_run(code, *args):
    with tempfile.TemporaryDirectory() as directory:
        cpp = Path(directory) / "check.cpp"
        cpp.write_text(code)
        binary = cpp.with_suffix("")
        subprocess.run(["c++", "-std=gnu++17", "-O2", "-ffp-contract=off", cpp, "-o", binary], check=True)
        subprocess.run([binary, *args], check=True)


COLOUR = r"""
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cmath>
#include <algorithm>
#include <cstring>
using byte = uint8_t;
#define R(c) (uint8_t((c) >> 16))
#define G(c) (uint8_t((c) >> 8))
#define B(c) (uint8_t(c))
#define W(c) (uint8_t((c) >> 24))
#define RGBW32(r,g,b,w) (uint32_t((uint8_t(w) << 24) | (uint8_t(r) << 16) | (uint8_t(g) << 8) | uint8_t(b)))
#define FAIL(...) do { std::fprintf(stderr, __VA_ARGS__); std::exit(1); } while (0)
"""

# WLED 0.14.4 FX_fcn.cpp:1263-1325 for one digital bus, with FastLED's scale8 (FASTLED_SCALE8_FIXED) and 32-bit size_t.
ORACLE_LIMIT = r"""
uint8_t oracle014(uint32_t sum, uint8_t bri, uint16_t ablMilliampsMax, uint8_t milliampsPerLed, uint32_t pLen,
                  bool white, uint32_t &currentMilliamps) {
  if (ablMilliampsMax < 150 || milliampsPerLed == 0) { currentMilliamps = 0; return bri; }
  uint32_t actual = milliampsPerLed == 255 ? 12 : milliampsPerLed;
  uint32_t powerBudget = ablMilliampsMax - 100;
  if (white) { sum *= 3; sum >>= 2; }
  if (powerBudget > pLen) powerBudget -= pLen; else powerBudget = 0;
  uint32_t powerSum = (sum * actual) / 765;
  uint8_t newBri = bri;
  if (powerSum * bri / 255 > powerBudget) {
    float scale = (float)(powerBudget * 255) / (float)(powerSum * bri);
    uint16_t scaleI = scale * 255;
    uint8_t scaleB = (scaleI > 255) ? 255 : scaleI;
    newBri = uint8_t((uint16_t(bri) * (1 + scaleB)) >> 8) + 1;
  }
  currentMilliamps = (powerSum * newBri) / 255 + 100 + pLen;
  return newBri;
}
"""

BUS_MOCK = r"""
#include <cstring>
namespace PolyBus {
  uint32_t wire[512]; uint8_t order[512]; int shows = 0;
  void *create(uint8_t, uint8_t *, uint16_t len) { std::memset(wire, 0xEE, sizeof(wire)); return wire; }
  void cleanup(void *, uint8_t) {}
  void setPixelColor(void *, uint8_t, unsigned pix, uint32_t c, uint8_t co, uint16_t = 0) { wire[pix] = c; order[pix] = co; }
  uint32_t getPixelColor(void *, uint8_t, unsigned pix, uint8_t) { return wire[pix]; }
  bool scaleCCTPixel(void *, uint8_t, uint16_t, uint8_t) { return false; }
  void show(void *, uint8_t, bool) { ++shows; }
}
namespace BusManager { bool _useABL = true; uint16_t limit = 2800; uint16_t ablMilliampsMax() { return limit; } }
enum class PinOwner : uint8_t { BusDigital = 1 };
namespace PinManager {
  bool allocatePin(uint8_t, bool, PinOwner) { return true; }
  void deallocatePin(uint8_t, PinOwner) {}
}
uint32_t color_fade(uint32_t, uint8_t, bool) { FAIL("the GLORB output stage must not use color_fade\n"); }
uint32_t colorBalanceFromKelvin(uint16_t, uint32_t c) { return c; }
struct ColorOrderMap { uint8_t getPixelColorOrder(uint16_t, uint8_t co) const { return co; } };
struct BusConfig {  // the fields BusDigital's constructor reads (bus_manager.h)
  uint8_t type; uint16_t count; uint16_t start = 0; uint8_t colorOrder = 0; bool reversed = false; uint8_t skipAmount = 0;
  bool refreshReq = false; uint8_t autoWhite = 0; uint8_t pins[5] = {38, 255, 255, 255, 255}; uint16_t frequency = 0;
  uint8_t milliAmpsPerLed = 55; uint16_t milliAmpsMax = 2800; uint8_t driverType = 0; uint8_t iType = 1;
};
struct Bus {  // WLED 16.0.1 bus_manager.h: types 22 WS2812 RGB, 30 SK6812 RGBW (white), 19 WS2812 1CH X3
  static int16_t _cct;
  uint8_t _type, _bri = 255, _NPBbri = 255, _autoWhiteMode; uint16_t _start, _len; bool _reversed, _valid = false,
    _needsRefresh, _hasRgb = false, _hasWhite = false, _hasCCT = false;
  Bus(uint8_t type, uint16_t start, uint8_t aw, uint16_t len, bool reversed, bool refresh)
    : _type(type), _autoWhiteMode(aw), _start(start), _len(len ? len : 1), _reversed(reversed), _needsRefresh(refresh) {}
  static bool isDigital(uint8_t t) { return t >= 16 && t < 40; }
  static bool is2Pin(uint8_t) { return false; }
  static bool hasRGB(uint8_t) { return true; }
  static bool hasWhite(uint8_t t) { return t == 30; }
  static bool hasCCT(uint8_t) { return false; }
  bool hasWhite() const { return _hasWhite; } bool hasCCT() const { return _hasCCT; }
  uint16_t getLength() const { return _len; }
  uint32_t autoWhiteCalc(uint32_t c, uint8_t &, uint8_t &) const { return c; }  // manual white: the colour as set
  static void calculateCCT(uint32_t, uint8_t &, uint8_t &) {}
};
int16_t Bus::_cct = -1;
struct BusDigital : Bus {
  uint8_t _skip, _colorOrder, _pins[2] = {255, 255}, _iType = 0, _driverType; uint16_t _frequencykHz = 0;
  uint8_t _milliAmpsPerLed; uint16_t _milliAmpsMax, _milliAmpsLimit = 0;
  uint32_t _colorSum = 0; void *_busPtr = nullptr; ColorOrderMap _colorOrderMap;
  uint32_t *_pre = nullptr; uint8_t _briLimit = 0;
  static uint16_t _milliAmpsTotal;
  BusDigital(const BusConfig &bc);
  ~BusDigital() { cleanup(); }
  void cleanup();
  void setPixelColor(unsigned pix, uint32_t c);
  void estimateCurrent();
  void applyBriLimit(uint8_t newBri);
  void show();
};
uint16_t BusDigital::_milliAmpsTotal = 0;
"""

BUS_DRIVER = r"""
struct Case { const char *name; uint8_t type; uint8_t skip; bool reversed; uint8_t perLed; uint16_t global, output; };

static uint32_t colour(int v, unsigned i, bool white) {  // three channels apart; LEDs 80-119 dark, as on the ball
  return i < 80 ? RGBW32(v, (v + 85 * (i % 3)) & 255, (255 - v + i) & 255, white ? (v * 7 + i) & 255 : 0) : 0;
}

// One frame through the real bus: setPixelColor for the lit LEDs, BusManager::applyABL's calls (when a limiter is set
// up), show(). The wire must hold NeoPixelBusLg's bytes of the colours at 0.14.4's limited brightness.
static void frame(BusDigital &bus, const Case &k, int bri, int v, bool abl, uint8_t expectBri = 0) {
  bus._bri = bri;
  for (unsigned i = 0; i < 80; ++i) bus.setPixelColor(i, colour(v, i, k.type == 30));
  if (abl) { bus.estimateCurrent(); bus.applyBriLimit(1); }
  bus.show();
  uint32_t sum = 0;
  for (unsigned i = 0; i < 120; ++i) {
    const uint32_t c = colour(v, i, k.type == 30);
    sum += k.perLed == 255 ? std::max({R(c), G(c), B(c)}) * 3 : R(c) + G(c) + B(c) + W(c);
  }
  const uint16_t limit = k.global ? k.global : k.output;
  uint32_t milliamps;
  uint8_t shown = abl ? oracle014(sum, bri, limit, k.perLed, 120, k.type == 30, milliamps) : bri;
  if (expectBri) shown = expectBri;
  if (abl && limit >= 150 && uint32_t(BusDigital::_milliAmpsTotal) + 100 != milliamps)
    FAIL("%s bri %d v %d: estimate %u mA, 0.14.4 %u mA\n", k.name, bri, v, BusDigital::_milliAmpsTotal + 100u, milliamps);
  for (unsigned s = 0; s < k.skip; ++s)
    if (PolyBus::wire[s] != 0) FAIL("%s: skipped LED %u not black (%08x)\n", k.name, s, PolyBus::wire[s]);
  for (unsigned i = 0; i < 120; ++i) {
    const uint32_t c = colour(v, i, k.type == 30);
    const unsigned m = shown + 1;  // NeoPixelBusLg 2.7.5: (value * (ratio + 1)) >> 8
    const uint32_t want = RGBW32((R(c) * m) >> 8, (G(c) * m) >> 8, (B(c) * m) >> 8, (W(c) * m) >> 8);
    const unsigned at = k.skip + (k.reversed ? 119 - i : i);
    if (PolyBus::wire[at] != want)
      FAIL("%s bri %d v %d led %u: wire[%u] %08x, NeoPixelBusLg %08x\n", k.name, bri, v, i, at, PolyBus::wire[at], want);
  }
}

int main() {
  // GLORB's output (type 22, no CCT) with WLED 16's global and per-output limits, then the cases the GLORB lacks
  const Case cases[] = {{"glorb", 22, 0, false, 55, 2800, 2800}, {"no limit", 22, 0, false, 55, 0, 0},
                        {"output limit only", 22, 0, false, 55, 0, 2800}, {"tight global limit", 22, 0, false, 55, 400, 2800},
                        {"reversed", 22, 0, true, 55, 2800, 2800}, {"two skipped LEDs", 22, 2, false, 55, 2800, 2800},
                        {"RGBW", 30, 0, false, 55, 2800, 2800}, {"WS2815 model", 22, 0, false, 255, 400, 2800}};
  for (const Case &k : cases) {
    BusConfig bc; bc.type = k.type; bc.count = 120; bc.skipAmount = k.skip; bc.reversed = k.reversed;
    bc.milliAmpsPerLed = k.perLed; bc.milliAmpsMax = k.output;
    BusDigital bus(bc);  // the constructor allocates the colours before brightness
    BusManager::limit = k.global;
    const bool full = k.name[0] == 'g' || k.name[0] == 'n';
    for (int bri = 0; bri < 256; bri += full ? 1 : 15)
      for (int v = 0; v < 256; ++v) frame(bus, k, bri, v, true);
  }
  {  // a limited frame, then one without a current estimate (no limiter set up): the old limit must not stick
    const Case k = {"glorb", 22, 0, false, 55, 2800, 2800};
    BusConfig bc; bc.type = 22; bc.count = 120;
    BusDigital bus(bc);
    BusManager::limit = 2800;
    frame(bus, k, 255, 255, true);
    if (bus._briLimit) FAIL("the limit outlives its frame\n");
    frame(bus, k, 255, 255, false, 255);
  }
  std::puts("output stage: the real BusDigital, from its constructor on, equals NeoPixelBusLg with 0.14.4's limit "
            "(GLORB 256 x 256, reversed, skipped LEDs, RGBW, WS2815 model, a frame after a limited one)");
}
"""

DIM_DRIVER = r"""
int main() {
  for (int bri = 0; bri < 256; ++bri)
    for (int v = 0; v < 256; ++v) {
      const uint32_t c = RGBW32(v, 255 - v, v ^ 0x5a, v ^ 0xa5);
      const uint32_t got = dimLikeWLED014(c, bri);
      const unsigned s = bri + 1;
      const uint32_t want = RGBW32((R(c) * s) >> 8, (G(c) * s) >> 8, (B(c) * s) >> 8, (W(c) * s) >> 8);
      if (got != want) FAIL("bri %d v %d: %08x, NeoPixelBusLg %08x\n", bri, v, got, want);
    }
  const uint16_t limits[] = {0, 149, 150, 400, 2800, 6000, 65535};
  const uint8_t perLed[] = {0, 12, 55, 255};
  for (uint16_t limit : limits) for (uint8_t mA : perLed) for (int white = 0; white < 2; ++white)
    for (uint16_t leds : {uint16_t(1), uint16_t(120), uint16_t(480)})
      for (int bri = 0; bri < 256; ++bri)
        for (uint32_t sum = 0; sum <= uint32_t(leds) * 1020; sum += 1 + sum / 64) {
          uint16_t got; uint32_t want;
          const uint8_t a = limitBriLikeWLED014(sum, bri, limit, mA, leds, white, got);
          const uint8_t b = oracle014(sum, bri, limit, mA, leds, white, want);
          if (a != b || (limit >= 150 && mA && uint32_t(got) + 100 != want))
            FAIL("limit %u mA/LED %u white %d leds %u bri %d sum %u: %u (%u mA), 0.14.4 %u (%u mA)\n",
                 limit, mA, white, leds, bri, sum, a, got, b, want);
        }
  std::puts("dimLikeWLED014 and limitBriLikeWLED014 equal NeoPixelBusLg 2.7.5 and 0.14.4 for every input checked");
}
"""

GAMMA_PRELUDE = r"""
bool gammaCorrectCol = true;
uint8_t realtimeMode = 0, realtimeOverride = 0;
bool arlsDisableGammaCorrection = false;
static int table014[256];
static void table(float g) {  // WLED 0.14.4 colors.cpp:362-366, recomputed here as the oracle
  for (int i = 0; i < 256; i++) table014[i] = (int)(powf((float)i / 255.0f, g) * 255.0f + 0.5f);
}
static uint32_t g014(uint32_t c) {  // gamma32 in 0.14.4: the table when gc.col is on, else the colour
  if (!gammaCorrectCol) return c;
  return RGBW32(table014[R(c)], table014[G(c)], table014[B(c)], table014[W(c)]);
}
"""

SEGMENT_MOCK = r"""
#include <vector>
struct CRGB { uint8_t r, g, b; CRGB(uint32_t c = 0) : r(c >> 16), g(c >> 8), b(c) {} };
struct TProgmemRGBPalette16 { uint32_t e[16]; };
struct CRGBPalette16 {  // records the colours a palette is built from
  CRGB in[16]; int n = 0;
  CRGBPalette16() {}
  CRGBPalette16(const TProgmemRGBPalette16 &) {}
  CRGBPalette16(const CRGB &a) : n(1) { in[0] = a; }
  CRGBPalette16(const CRGB &a, const CRGB &b, const CRGB &c) : n(3) { in[0] = a; in[1] = b; in[2] = c; }
  CRGBPalette16(const CRGB &a, const CRGB &b, const CRGB &c, const CRGB &d) : n(4) { in[0] = a; in[1] = b; in[2] = c; in[3] = d; }
  CRGBPalette16(const CRGB &a0, const CRGB &a1, const CRGB &a2, const CRGB &a3, const CRGB &a4, const CRGB &a5,
                const CRGB &a6, const CRGB &a7, const CRGB &a8, const CRGB &a9, const CRGB &a10, const CRGB &a11,
                const CRGB &a12, const CRGB &a13, const CRGB &a14, const CRGB &a15) : n(16) {
    const CRGB *all[] = {&a0, &a1, &a2, &a3, &a4, &a5, &a6, &a7, &a8, &a9, &a10, &a11, &a12, &a13, &a14, &a15};
    for (int i = 0; i < 16; i++) in[i] = *all[i];
  }
  CRGBPalette16 &loadDynamicGradientPalette(const uint8_t *) { return *this; }
};
struct UsermodPalette { CRGBPalette16 palette; };
std::vector<UsermodPalette> usermodPalettes;
std::vector<CRGBPalette16> customPalettes;
constexpr int FIXED_PALETTE_COUNT = @FIXED@, WLED_CUSTOM_PALETTE_ID_BASE = 200, WLED_USERMOD_PALETTE_ID_BASE = 255;
constexpr int DYNAMIC_PALETTE_COUNT = 6, FASTLED_PALETTE_COUNT = 7;
TProgmemRGBPalette16 PartyColors_gc22;
const TProgmemRGBPalette16 *fastledPalettes[7] = {&PartyColors_gc22};
const uint8_t *gGradientPalettes[64];
uint8_t blendingStyle = 0;
void nblendPaletteTowardPalette(CRGBPalette16 &, CRGBPalette16 &, uint8_t) {}
struct Transition { uint32_t _colors[3]; CRGBPalette16 _palT; unsigned _prevPaletteBlends = 0; uint8_t _palette = 0; };
struct Segment {
  uint32_t colors[3]; uint8_t palette = 0, _default_palette = 0; Transition *_t = nullptr; bool trans = false;
  static uint32_t _currentColors[3]; static CRGBPalette16 _currentPalette, _randomPalette;
  void setDrawDimensions() {}
  bool isInTransition() const { return trans; }
  void loadPalette(CRGBPalette16 &targetPalette, uint8_t pal);
  void beginDraw(uint16_t prog);
};
uint32_t Segment::_currentColors[3];
CRGBPalette16 Segment::_currentPalette, Segment::_randomPalette;
"""

GAMMA_DRIVER = r"""
static uint32_t rgb(const CRGB &c) { return RGBW32(c.r, c.g, c.b, 0); }
static void same(const char *what, uint32_t got, uint32_t want) {
  if (got != want) FAIL("%s: %08x, the gamma once (0.14.4) %08x\n", what, got, want);
}
int main() {
  const uint32_t now[3] = {0x80402010, 0x00ff7f01, 0x123456c8}, before[3] = {0x10204080, 0x7f00ff02, 0xc8563412};
  const struct { bool on; float val; } settings[] = {{true, 2.8f}, {true, 2.2f}, {false, 2.8f}};
  for (const auto &st : settings) {
    gammaCorrectCol = st.on; NeoGammaWLEDMethod::calcGammaTable(st.val); table(st.val);
    Segment seg; Transition t; seg._t = &t;
    for (int i = 0; i < 3; i++) { seg.colors[i] = now[i]; t._colors[i] = before[i]; }
    seg.beginDraw(0xFFFF);  // no transition
    for (int i = 0; i < 3; i++) same("segment colour", Segment::_currentColors[i], g014(now[i]));
    seg.trans = true;  // a colour transition: the blend first, then the gamma, once
    for (unsigned prog : {0u, 1u, 0x4000u, 0x8000u, 0xC000u, 0xFFFEu}) {
      seg.beginDraw(prog);
      for (int i = 0; i < 3; i++) same("segment colour in a transition", Segment::_currentColors[i],
                                       g014(color_blend16(before[i], now[i], prog)));
    }
    seg.trans = false;
    // every entry of palettes 2-5 against the gamma of the segment colour it comes from (FX_fcn.cpp loadPalette)
    const int layout2[] = {0}, layout3[] = {0, 0, 1, 1}, layout4[] = {2, 1, 0};
    const int layout5[] = {0, 0, 0, 0, 0, 1, 1, 1, 1, 1, 2, 2, 2, 2, 2, 0};
    const int layout5two[] = {0, 0, 0, 0, 0, 0, 0, 0, 1, 1, 1, 1, 1, 1, 1, 1};  // colour 3 off
    const struct { int pal; const int *from; int n; bool third; } palettes[] = {
      {2, layout2, 1, true}, {3, layout3, 4, true}, {4, layout4, 3, true}, {5, layout5, 16, true}, {5, layout5two, 16, false}};
    for (const auto &q : palettes) {
      seg.colors[2] = q.third ? now[2] : 0;
      CRGBPalette16 p;
      seg.loadPalette(p, q.pal);
      if (p.n != q.n) FAIL("palette %d built from %d colours, not %d\n", q.pal, p.n, q.n);
      for (int e = 0; e < q.n; e++) {
        char what[48]; std::snprintf(what, sizeof what, "palette %d entry %d", q.pal, e);
        same(what, rgb(p.in[e]), g014(seg.colors[q.from[e]]) & 0xFFFFFF);
      }
    }
    seg.colors[2] = now[2];
    for (int rt = 0; rt < 2; rt++) for (int no = 0; no < 2; no++) for (int ov = 0; ov < 2; ov++) {
      realtimeMode = rt; arlsDisableGammaCorrection = no; realtimeOverride = ov;
      if (outputGamma()) FAIL("show() puts a gamma on the output\n");
    }
    for (int o = 0; o < 256; o++) if (opacityAfterGamma(o) != o) FAIL("the opacity %d is inverse-gamma corrected\n", o);
    for (int v = 0; v < 256; v++) {
      uint8_t px[4] = {uint8_t(v), uint8_t(255 - v), uint8_t(v ^ 0x5a), uint8_t(v ^ 0xa5)};
      same("per-LED JSON colour", perLed(px), g014(RGBW32(px[0], px[1], px[2], px[3])));
      for (int no = 0; no < 2; no++) {
        arlsDisableGammaCorrection = no;
        setRealtimePixel(0, px[0], px[1], px[2], px[3]);
        const uint32_t c = RGBW32(px[0], px[1], px[2], px[3]);
        same("realtime pixel", strip.last, no ? c : g014(c));
      }
    }
  }
  std::puts("gamma once, on the source as 0.14.4 and as gc.col/gc.val say: segment colours (in transitions too), "
            "palettes 2-5, per-LED JSON, realtime input; no output gamma and no inverse gamma on the opacity");
}
"""

BEAT_PRELUDE = r"""
struct Strip { unsigned long now; } strip;
unsigned long fakeMillis;
unsigned long millis() { return fakeMillis; }
"""

BEAT_DRIVER = r"""
int main() {
  // follows strip.now: with millis() elsewhere the result must not move
  for (uint32_t t : {0u, 1u, 999u, 65535u, 123456789u, 4294967295u}) {
    for (uint32_t bpm : {1u, 256u, 30720u, 65535u}) {
      strip.now = t;
      fakeMillis = t + 777;
      const uint16_t a = beat88(bpm, 0);
      fakeMillis = t - 4242;
      if (beat88(bpm, 0) != a) FAIL("beat88 reads millis(), not strip.now\n");
      if (a != uint16_t(((t - 0) * bpm * 280) >> 16)) FAIL("beat88(%u) at %u: %u\n", bpm, t, a);
      strip.now = t + 100;
      if (beat88(bpm, 100) != a) FAIL("beat88 timebase argument\n");
    }
  }
  std::puts("beat88 follows strip.now");
}
"""

GATE_DRIVER = r"""
unsigned long fakeMillisValue;
unsigned long millis() { return fakeMillisValue; }
unsigned long now = 0, timebase = 0, _lastServiceShow = 0;
uint16_t _frametime; uint8_t _targetFps; bool _triggered = false, _suspend = false;
%(gate)s
int main(int argc, char **argv) {
  const unsigned fps = std::strtoul(argv[1], nullptr, 10), loopUs = std::strtoul(argv[2], nullptr, 10);
  _targetFps = fps; _frametime = 1000 / fps;
  // 0.14.4: a segment runs when nowUp > next_time and sets next_time = nowUp + FRAMETIME (FX_fcn.cpp:1176,1215)
  unsigned long next014 = 0; bool first014 = true;
  unsigned frames = 0;
  unsigned long firstUs = 0, lastUs = 0;
  for (unsigned long us = 1000000; us < 61000000; us += loopUs + (us * 2654435761u >> 28) % 97) {
    fakeMillisValue = us / 1000;
    const bool runs = gate();
    const bool runs014 = first014 || fakeMillisValue > next014;
    if (runs) _lastServiceShow = fakeMillisValue;  // service(): _lastServiceShow = nowUp when it shows
    if (runs014) { next014 = fakeMillisValue + _frametime; first014 = false; }
    if (runs != runs014) FAIL("fps %u loop %u us: at %lu us the port %s a frame, 0.14.4 %s\n", fps, loopUs, us,
                              runs ? "starts" : "skips", runs014 ? "starts" : "skips");
    if (runs) { if (!frames) firstUs = us; lastUs = us; ++frames; }
  }
  std::printf("fps %u, main loop every %u us (+0-96 us): %u frames, mean %.4f ms, the same instants as 0.14.4\n",
              fps, loopUs, frames, (lastUs - firstUs) / 1000.0 / (frames - 1));
}
"""


def gate(source):
    body = function(source, "WS2812FX::service")
    if "_lastServiceShow = nowUp;" not in body:
        raise ValueError("service() no longer stamps _lastServiceShow with nowUp")
    prefix = body.partition("_isServicing = true;")[0]
    prefix = prefix.replace("return;", "return false;")
    prefix = re.sub(r"^void\s+WS2812FX::service\s*\(\s*\)", "bool gate()", prefix.strip())
    return prefix + "\n  return true;\n}\n"


def constructor(source, name):
    """A constructor's definition with its initializer list."""
    start = source.index(name + "(")
    body = source.index("\n{", start) + 1
    depth = 1
    for end in range(body + 1, len(source)):
        depth += (source[end] == "{") - (source[end] == "}")
        if depth == 0:
            return source[start:end + 1]
    raise ValueError(f"Incomplete constructor: {name}")


def bus_methods(source):
    names = ["BusDigital::cleanup", "BusDigital::setPixelColor", "BusDigital::estimateCurrent",
             "BusDigital::applyBriLimit", "BusDigital::show"]
    return constructor(source, "BusDigital::BusDigital") + "\n" + "\n".join(function(source, name) for name in names)


def between(text, start, stop):
    i = text.index(start)
    return text[i:text.index(stop, i)]


def gamma_program(fx, col, js, udp):
    """The configured gamma code on its way from the source to the wire, around one host driver."""
    klass = re.search(r"class NeoGammaWLEDMethod \{.*?\n\};", fx, re.S).group(0)
    tables = "uint8_t NeoGammaWLEDMethod::gammaT[256];\nuint8_t NeoGammaWLEDMethod::gammaT_inv[256];\n"
    blend16 = re.search(r"inline uint32_t color_blend16\([^\n]*", fx).group(0)
    show = function(fx, "WS2812FX::show")
    blend = function(fx, "WS2812FX::blendSegment")
    opacity = between(blend, "uint8_t cct", "Segment::setClippingRect(0, 0);").split(";", 1)[1]
    per_led = between(js, "uint32_t c = (uint32_t((byte(rgbw[3]) << 24)", "while (iStart < iStop)")
    # WLED's built-in palettes end where the custom ones begin: the count is the source's (72 in 16.0.1, 73 in 16.1.0)
    counts = [re.search(rf"\bconstexpr\s+size_t\s+{name}_PALETTE_COUNT\s*=\s*(\d+)\s*;", fx)
              for name in ("DYNAMIC", "FASTLED", "GRADIENT")]
    if not all(counts):
        raise ValueError("Configured palette counts missing: DYNAMIC, FASTLED and GRADIENT_PALETTE_COUNT")
    mock = SEGMENT_MOCK.replace("@FIXED@", str(sum(int(count[1]) for count in counts)))
    return "\n".join([
        COLOUR, GAMMA_PRELUDE, klass, tables, function(col, "NeoGammaWLEDMethod::calcGammaTable"),
        function(col, "NeoGammaWLEDMethod::Correct"), function(col, "color_blend"), blend16, mock,
        function(fx, "Segment::loadPalette"), function(fx, "Segment::beginDraw"),
        "bool outputGamma() {", between(show, "bool useGammaCorrection", "for (size_t i = 0; i < totalLen"),
        "return useGammaCorrection; }",
        "uint8_t opacityAfterGamma(uint8_t o) { uint8_t opacity = o;", opacity, "return opacity; }",
        "uint32_t perLed(uint8_t *rgbw) {", per_led, "return c; }",
        "struct { uint32_t last; void setRealtimePixelColor(unsigned, uint32_t c) { last = c; } } strip;",
        "uint16_t arlsOffset = 0;", function(udp, "setRealtimePixel"), GAMMA_DRIVER])


PALETTE_MOCK = r"""
#include <cstring>
#include <string>
#include <vector>
#include <unistd.h>
#include "ArduinoJson-v6.h"
using namespace ArduinoJson;
#define F(x) x
#define PSTR(x) x
#define sprintf_P sprintf
#define DEBUGFX_PRINTF_P(...)
#define DEBUGFX_PRINTLN(...)
#define MIN(a, b) ((a) < (b) ? (a) : (b))
#define WLED_MAX_CUSTOM_PALETTES 10
#define WLED_MAX_CUSTOM_PALETTE_GAP 20
std::string dir;
struct { bool exists(const char *f) { return access((dir + f).c_str(), R_OK) == 0; } } WLED_FS;
bool readObjectFromFile(const char *f, const char *, JsonDocument *doc) {
  FILE *in = fopen((dir + f).c_str(), "rb"); std::string text; char buf[512]; size_t n;
  while ((n = fread(buf, 1, sizeof buf, in)) > 0) text.append(buf, n);
  fclose(in);
  return !deserializeJson(*doc, text);
}
struct CRGB { uint8_t r, g, b; CRGB(uint8_t R, uint8_t G, uint8_t B) : r(R), g(G), b(B) {} };
struct CRGBPalette16 {
  uint8_t stops[72]; CRGBPalette16() {} CRGBPalette16(CRGB) { std::memset(stops, 0, 72); }
  CRGBPalette16 &loadDynamicGradientPalette(const uint8_t *t) { std::memcpy(stops, t, 72); return *this; }
};
std::vector<CRGBPalette16> customPalettes;
bool gammaCorrectCol = true;
"""

PALETTE_DRIVER = r"""
int main(int argc, char **argv) {
  dir = argv[1];
  for (int on = 1; on >= 0; on--) {
    gammaCorrectCol = on; NeoGammaWLEDMethod::calcGammaTable(2.8f);
    // 0.14.4 loads a custom palette's stops through gamma8, its raw table (fcn_declare.h:64), whatever gc.col says
    int table014[256];
    for (int i = 0; i < 256; i++) table014[i] = (int)(powf((float)i / 255.0f, 2.8f) * 255.0f + 0.5f);
    loadCustomPalettes();
    if (customPalettes.size() != 8) FAIL("%zu custom palettes loaded\n", customPalettes.size());
    for (int slot = 0; slot < 8; slot++) {
      const uint8_t *want = factory[slot < 6 ? slot : 0], *got = customPalettes[slot].stops;
      const bool keep = slot < 6;  // the six port palettes carry "builtin"; 6 and 7 are a user's (numbers, hex)
      for (int i = 0; i < 4 * stopCount[slot < 6 ? slot : 0]; i++) {
        const int w = (i % 4 == 0 || keep) ? want[i] : table014[want[i]];
        if (got[i] != w) FAIL("gc.col %d palette%d byte %d: %d, 0.14.4 %d\n", on, slot, i, got[i], w);
      }
    }
  }
  std::puts("custom palettes: the six port files keep the factory stops; a user's palette takes 0.14.4's table at load, "
            "gc.col on or off");
}
"""


def palette_program(database):
    """The configured loadCustomPalettes() from its source file, compiled on the host with ArduinoJson."""
    entries = json.loads(Path(database).read_text())
    entry, = [row for row in entries if Path(row["file"]).name == "colors.cpp"]
    flags = [f for f in shlex.split(entry["command"]) if f == "-DWLED_GAMMA_AT_SOURCE"]
    source = Path(entry["directory"], entry["file"]).resolve()
    colors_cpp, colors_h = source.read_text(), source.with_name("colors.h").read_text()
    gamma = colors_h[colors_h.index("extern bool gammaCorrectCol;"):colors_h.index("[[gnu::hot, gnu::pure]] uint32_t color_blend(")]
    factory = json.loads((Path(__file__).resolve().parents[1] / "glorb/factory-0.14.4-GLORB.1.3/palx.json").read_text())
    plan = json.loads(subprocess.check_output(
        ["python3", "-c", "import json,sys; sys.path.insert(0,'glorb'); import mkpalettes as m; "
         "print(json.dumps({s: b[2] for s, b in m.build().items()}))"],
        cwd=Path(__file__).resolve().parents[1], text=True))
    stops = [[v for stop in factory["palettes"][str(plan[str(s)])] for v in stop] for s in range(6)]
    arrays = "static const uint8_t factory[6][72] = {" + ",".join("{" + ",".join(map(str, st)) + "}" for st in stops) + "};\n"
    arrays += "static const int stopCount[6] = {" + ",".join(str(len(st) // 4) for st in stops) + "};\n"
    code = "\n".join([COLOUR, PALETTE_MOCK, gamma, "uint8_t NeoGammaWLEDMethod::gammaT[256];",
                      "uint8_t NeoGammaWLEDMethod::gammaT_inv[256];", function(colors_cpp, "NeoGammaWLEDMethod::calcGammaTable"),
                      function(colors_cpp, "NeoGammaWLEDMethod::Correct"), function(colors_cpp, "colorFromHexString"),
                      function(colors_cpp, "loadCustomPalettes"), arrays, PALETTE_DRIVER])
    return code, flags, source.parent / "src/dependencies/json", stops


def run_palettes(database):
    code, flags, include, stops = palette_program(database)
    # The host's ArduinoJson slots are 32 bytes, the ESP32's 16 (a value, 2 + 1 bytes of links, a 4-byte key pointer):
    # the document the firmware allocates gets twice the room here, and the ESP32 bound is checked by count below.
    assert code.count("StaticJsonDocument<1536> pDoc;") == 1, "loadCustomPalettes() changed its document size"
    code = code.replace("StaticJsonDocument<1536> pDoc;", "StaticJsonDocument<3072> pDoc;")
    root = Path(__file__).resolve().parents[1] / "glorb/wled16-port"
    for slot in range(6):
        doc = json.loads((root / f"palette{slot}.json").read_text())
        need = 16 * (len(doc["palette"]) + len(doc)) + sum(len(k) + 1 for k in doc)
        if need > 1536:
            raise ValueError(f"palette{slot}.json needs {need} bytes of the ESP32's 1536-byte palette document")
    with tempfile.TemporaryDirectory() as directory:
        lamp = Path(directory, "fs")
        lamp.mkdir()
        for slot in range(6):
            (lamp / f"palette{slot}.json").write_bytes((root / f"palette{slot}.json").read_bytes())
        (lamp / "palette6.json").write_text(json.dumps({"palette": stops[0]}))  # a user's palette, numbers
        hexes = [x for i in range(0, len(stops[0]), 4) for x in (stops[0][i], "%02x%02x%02x" % tuple(stops[0][i + 1:i + 4]))]
        (lamp / "palette7.json").write_text(json.dumps({"palette": hexes}))  # a user's palette, hex strings
        cpp = Path(directory, "palettes.cpp")
        cpp.write_text(code)
        binary = cpp.with_suffix("")
        subprocess.run(["c++", "-std=gnu++17", "-O1", *flags, f"-I{include}", cpp, "-o", binary], check=True)
        subprocess.run([binary, str(lamp) + "/"], check=True)


def only_writer(database, fx_source, bus_source):
    """WS2812FX::show() is the only caller of BusManager::setPixelColor, and the bus's only pixel writes are its own."""
    callers = []
    for path in sorted(raw_sources(database)):
        text = path.read_text(errors="replace")
        if "PolyBus::setPixelColor" in text and path.name not in ("bus_manager.cpp", "bus_wrapper.h"):
            raise ValueError(f"{path.name} writes NeoPixelBus directly")
        for found in re.finditer(r"BusManager::setPixelColor\s*\(", text):
            depth, end = 1, found.end()
            while depth and end < len(text):
                depth += (text[end] == "(") - (text[end] == ")")
                end += 1
            if not text[end:].lstrip().startswith("{"):  # a call, not the definition
                callers.append(path.name)
    if callers != ["FX_fcn.cpp"]:
        raise ValueError(f"BusManager::setPixelColor callers: {callers}, expected FX_fcn.cpp (WS2812FX::show) only")
    show = function(fx_source, "WS2812FX::show")
    if "BusManager::setPixelColor(" not in show:
        raise ValueError("WS2812FX::show() does not paint through BusManager::setPixelColor")
    set_pixel = function(bus_source, "BusDigital::setPixelColor")
    pre = set_pixel.index("if (_pre)")
    if not (pre < set_pixel.index("return;", pre) < set_pixel.index("color_fade(")):
        raise ValueError("BusDigital::setPixelColor fades before the 0.14.4 stage returns")
    limit = function(bus_source, "BusDigital::applyBriLimit")
    if not re.search(r"if\s*\(_pre\)\s*return;", limit):
        raise ValueError("applyBriLimit() repaints the 0.14.4 stage's bus")


# The strings glorb_fx registers, in its order: the fork's, as ba2decaa's mode table (0x4203d9d8) holds them, with
# the sliders the port adds (Hiphotic's Pace, #209).
PORT_EFFECTS = (
    (189, "Colorwaves@Speed,Intensity,,,,Sound Reactive;!;!;2vg"),
    (190, "Running@Speed,Wave width,,,,Sound Reactive;!;!;g"),
    (191, "Frizzles@X scale,Y scale,Blur,Intensity;!;!;2g"),
    (192, "Black Hole@X scale,Y scale,Intensity,Fade rate;!;!;2g"),
    (193, "Hiphotic@Speed,Hue variation,X scale,Y scale,Pace;!;!;2g"),
    (195, "Tartan@X scale,Y scale,Sharpness,Speed;!;!;2g"),
    (187, "Static@;!;;g"),
    (188, "Colorloop@Speed,Intensity,,,,Sound Reactive;!;!;g"),
    (194, "Swirl@Speed,Sensitivity,Blur,,,Sound Reactive;!;!;2vg"),
    (196, "Pulse Wave@Speed,Hue scale,,,,Sound Reactive;!;!;g"),
    (197, "Gradient Flow@Speed,Hue scale,,,,Sound Reactive;!;!;g"),
    (198, "Fold@Speed,Hue scale,,,,Sound Reactive;!;!;g"),
)


def mode_table(fx):
    """WLED's mode table as this build configures it: MODE_COUNT and the ids below it that WLED's own effects leave
    free. addEffect takes none of them at or above FLEET_STOCK_FX_BELOW (pinned-stock-effects.patch)."""
    count = int(re.search(r"_modeCount\(\s*(\d+)\s*\)", fx).group(1))
    taken = {int(i) for i in re.findall(r"\baddEffect\(\s*(\d+)\s*,", function(fx, "WS2812FX::setupEffectData"))}
    pin = re.search(r"\buint8_t\s+WS2812FX::addEffect\([^)]*\)\s*\{\s*if\s*\(\s*id\s*!=\s*255\s*&&\s*id\s*>=\s*(\d+)\s*\)\s*"
                    r"return\s+255\s*;", fx)
    if pin:
        taken = {i for i in taken if i < int(pin.group(1))}
    return count, frozenset(i for i in range(1, count) if i not in taken)


def check_stock_effects(fx, table):
    """bundle.py checks the presets' effect ids against `table`: WLED's own are the ids below its number without
    its free ones, and the image has none above."""
    below, free = table
    count, left = mode_table(fx)
    if left != free | frozenset(range(below, count)):
        raise ValueError(f"WLED's mode table holds {count} ids and its own effects leave {sorted(left)} free; "
                         f"fleet/bundle.py's WLED_EFFECTS says its own are below {below} without {sorted(free)}")


def effect_ids(fx, glorb):
    """The ids WLED gives glorb_fx's effects: addEffect(255, ...) fills the table's reserved gaps first, then appends."""
    count, free = mode_table(fx)
    free = sorted(free)
    strings = dict(re.findall(r"(_data_FX_MODE_GLORB_\w+)\[\][^=;]*=\s*\"([^\"]*)\"", glorb))
    ids, size = [], count
    for mode, data in re.findall(r"\baddEffect\(\s*255\s*,\s*&(\w+)\s*,\s*(_data_FX_MODE_GLORB_\w+)\s*\)", glorb):
        if mode != "glorb_mode_" + data.removeprefix("_data_FX_MODE_GLORB_").lower():
            raise ValueError(f"glorb_fx registers {mode} under {data}")
        if free:
            ids.append((free.pop(0), strings[data]))
        else:
            ids.append((size, strings[data]))
            size += 1
    return ids


def check_effects(fx, glorb, pinned):
    """glorb_fx registers PORT_EFFECTS' strings in their order; the ids the presets use stay where effects.json pins."""
    ids = effect_ids(fx, glorb)
    got, want = [data for _, data in ids], [data for _, data in PORT_EFFECTS]
    for number, (registered, listed) in enumerate(zip(got, want), 1):
        if registered != listed:
            raise ValueError(f"glorb_fx's effect {number} registers the string {registered!r}, PORT_EFFECTS has {listed!r}")
    if len(got) != len(want):
        raise ValueError(f"glorb_fx registers {len(got)} effect strings, PORT_EFFECTS has {len(want)}")
    got = {str(i): data.split("@")[0] for i, data in ids}
    if any(got.get(i) != name for i, name in pinned.items()):
        raise ValueError(f"WLED assigns glorb_fx's effects {got}, effects.json pins {pinned}")
    return ids


# The stock effects whose names the fork took; ba2decaa calls them "<name> - Legacy".
FACTORY_LEGACY = ("Black Hole", "Colorloop", "Colorwaves", "Frizzles", "Hiphotic", "Running", "Swirl", "Tartan")

RENAME_DRIVER = r"""
#include <cstdio>
#include <cstring>
#include <vector>
struct {
  std::vector<const char *> modes;
  const char **getModeDataSrc() { return modes.data(); }
  unsigned getModeCount() const { return modes.size(); }
} strip;
%(rename)s
int main() {
  strip.modes = {%(table)s};
  glorb_rename_stock_effects();
  for (const char *mode : strip.modes) std::puts(mode);
}
"""


def stock_effects(fx):
    """WLED's effect strings by id, as setupEffectData() leaves the table before a usermod's setup()."""
    strings = dict(re.findall(r'static const char (_data_\w+)\[\][^=;"]*=\s*"((?:[^"\\]|\\.)*)"\s*;', fx))
    count = int(re.search(r"_modeCount\(\s*(\d+)\s*\)", fx).group(1))
    table = [strings["_data_FX_MODE_STATIC"]] + [strings["_data_RESERVED"]] * (count - 1)
    for i, data in re.findall(r"\baddEffect\(\s*(\d+)\s*,\s*&\w+\s*,\s*(\w+)\s*\)", function(fx, "WS2812FX::setupEffectData")):
        table[int(i)] = strings[data]
    return table


def check_names(fx, glorb):
    """glorb_fx renames the stock effects ba2decaa renamed, and the GLORB build's effect list holds no name twice."""
    table = stock_effects(fx)
    code = RENAME_DRIVER % {"rename": function(glorb, "glorb_rename_stock_effects"),
                            "table": ", ".join('"' + entry + '"' for entry in table)}
    with tempfile.TemporaryDirectory() as directory:
        cpp = Path(directory) / "rename.cpp"
        cpp.write_text(code)
        subprocess.run(["c++", "-std=gnu++17", "-O1", cpp, "-o", cpp.with_suffix("")], check=True)
        renamed = subprocess.run([cpp.with_suffix("")], check=True, capture_output=True, text=True).stdout.split("\n")[:-1]
    if len(renamed) != len(table):
        raise ValueError(f"the rename left {len(renamed)} of {len(table)} effect strings")
    changed = sorted(before.split("@")[0] for before, after in zip(table, renamed) if before != after)
    if changed != sorted(FACTORY_LEGACY):
        raise ValueError(f"glorb_fx renames the stock effects {changed}, ba2decaa renamed {sorted(FACTORY_LEGACY)}")
    names = [entry.split("@")[0] for entry in renamed]
    for i, data in effect_ids(fx, glorb):  # appended ids follow the table's end
        if i < len(names):
            names[i] = data.split("@")[0]
        else:
            names.append(data.split("@")[0])
    twice = sorted({name for name in names if name != "RSVD" and names.count(name) > 1})
    if twice:
        raise ValueError(f"the GLORB build's effect list names {twice} more than once")
    return changed


def verify(database):
    fx = preprocess(database, "FX_fcn.cpp")
    bus = preprocess(database, "bus_manager.cpp")
    for fps, loop in ((42, 50), (42, 280), (42, 450), (42, 900), (41, 280), (60, 280)):
        compile_and_run(COLOUR + GATE_DRIVER.replace("%(gate)s", gate(fx)), str(fps), str(loop))
    helpers = function(bus, "dimLikeWLED014") + "\n" + function(bus, "limitBriLikeWLED014")
    compile_and_run(COLOUR + ORACLE_LIMIT + helpers + DIM_DRIVER)
    compile_and_run(COLOUR + ORACLE_LIMIT + helpers + BUS_MOCK + bus_methods(bus) + BUS_DRIVER)
    only_writer(database, fx, bus)
    print("WS2812FX::show() is the only writer of the bus: every effect, the Image (GIF) effect included, "
          "goes through it", flush=True)
    compile_and_run(gamma_program(fx, preprocess(database, "colors.cpp"), preprocess(database, "json.cpp"),
                                  preprocess(database, "udp.cpp")))
    for name in ("FX.cpp", "FXparticleSystem.cpp", "FX_fcn.cpp"):
        text = preprocess(database, name)
        klass = re.search(r"class NeoGammaWLEDMethod \{.*?\n\};", text, re.S).group(0)
        if text.count("rawInverseGamma8(") + text.count("inverseGamma32(") != klass.count("rawInverseGamma8(") + klass.count("inverseGamma32("):
            raise ValueError(f"{name} still inverts an output gamma the build no longer applies")
    print("no effect inverts a gamma: FX.cpp, FXparticleSystem.cpp and FX_fcn.cpp call no inverse table", flush=True)
    run_palettes(database)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import wledlab  # noqa: E402 -- stdlib only
    info = function(preprocess(database, "json.cpp"), "serializeInfo")
    if f'"{wledlab.SOURCE_GAMMA}"' not in info or '"gamma"' not in info:
        raise ValueError(f"/json/info does not report gamma {wledlab.SOURCE_GAMMA!r}, which wledlab install and flash read")
    print(f"/json/info reports gamma {wledlab.SOURCE_GAMMA!r}, the string wledlab install and flash look for", flush=True)
    compile_and_run(COLOUR + BEAT_PRELUDE + function(preprocess(database, "util.cpp"), "beat88") + BEAT_DRIVER)
    import bundle  # noqa: E402 -- beside this script
    check_stock_effects(preprocess(database, "FX.cpp"), bundle.WLED_EFFECTS)
    print(f"WLED's own effects are the ids below {bundle.WLED_EFFECTS[0]} without {sorted(bundle.WLED_EFFECTS[1])}, "
          "as bundle.py checks presets", flush=True)
    pinned = json.loads((Path(__file__).resolve().parents[1] / "glorb/wled16-port/effects.json").read_text())
    ids = check_effects(preprocess(database, "FX.cpp"), preprocess(database, "glorb_fx.cpp"), pinned)
    print(f"glorb_fx registers the {len(ids)} strings PORT_EFFECTS lists, string for string; the presets' effects are "
          "at the ids effects.json pins: " + ", ".join(f"{i} {data.split('@')[0]}" for i, data in ids), flush=True)
    renamed = check_names(preprocess(database, "FX.cpp"), preprocess(database, "glorb_fx.cpp"))
    print(f"the stock {', '.join(renamed)} are '<name> - Legacy' as on ba2decaa, and no effect name is listed twice",
          flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compile_database", type=Path)
    verify(parser.parse_args().compile_database)
