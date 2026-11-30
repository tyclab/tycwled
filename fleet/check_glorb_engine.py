"""Check the configured GLORB engine against WLED 0.14.4, the factory firmware's base.

Runs the configured firmware code (fleet_glorb's compile database: patched, with the env's defines) on the host:
- frame timing: service()'s gate starts frames at the instants 0.14.4's `nowUp > next_time` does (FX_fcn.cpp:1176,1215);
- output stage: every byte BusDigital hands to NeoPixelBus is NeoPixelBusLg 2.7.5's (v * (bri + 1)) >> 8 of the colour
  before brightness (RgbColor.h:254-257, NeoPixelBusLg.h:67-71), with 0.14.4's current limit
  (FX_fcn.cpp:1263-1325), and WS2812FX::show() is the only writer of the bus;
- gamma: segment colours and palettes 2-5 take 0.14.4's table (colors.cpp:362-366, FX_fcn.cpp:238-251,1189);
- beat88 reads strip.now, as 0.14.4's FastLED beat functions did through get_millisecond_timer().
"""

import argparse
import json
from pathlib import Path
import re
import shlex
import subprocess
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
    """Every compiled file and the headers beside it."""
    entries = json.loads(Path(database).read_text())
    compiled = {Path(row["directory"], row["file"]).resolve() for row in entries}
    return compiled | {header for path in compiled for header in path.parent.glob("*.h")}


def function(source, name):
    """The definition of `name` (a free function or Class::method), without IRAM section attributes."""
    match = re.search(r"(?m)^[^\n;{}]*\b" + re.escape(name) + r"\s*\([^;{}]*\)\s*(?:const\s*)?\{", source)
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
        subprocess.run(["c++", "-std=c++17", "-O2", "-ffp-contract=off", cpp, "-o", binary], check=True)
        subprocess.run([binary, *args], check=True)


COLOUR = r"""
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cmath>
#include <algorithm>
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
namespace PolyBus {
  uint32_t wire[512]; uint8_t order[512]; int shows = 0;
  void setPixelColor(void*, uint8_t, unsigned pix, uint32_t c, uint8_t co, uint16_t = 0) { wire[pix] = c; order[pix] = co; }
  uint32_t getPixelColor(void*, uint8_t, unsigned pix, uint8_t) { return wire[pix]; }
  void show(void*, uint8_t, bool) { ++shows; }
}
namespace BusManager { bool _useABL = true; uint16_t limit = 2800; uint16_t ablMilliampsMax() { return limit; } }
uint32_t color_fade(uint32_t, uint8_t, bool) { FAIL("the GLORB output stage must not use color_fade\n"); }
uint32_t colorBalanceFromKelvin(uint16_t, uint32_t c) { return c; }
struct ColorOrderMap { uint8_t getPixelColorOrder(uint16_t, uint8_t co) const { return co; } };
struct Bus {
  static int16_t _cct;
  uint8_t _type = 22, _bri = 255, _NPBbri = 255; uint16_t _start = 0, _len = 120; bool _reversed = false, _valid = true;
  bool hasWhite() const { return false; } bool hasCCT() const { return false; }
  uint16_t getLength() const { return _len; }
  uint32_t autoWhiteCalc(uint32_t c, uint8_t &, uint8_t &) const { return c; }
  static void calculateCCT(uint32_t, uint8_t &, uint8_t &) {}
};
int16_t Bus::_cct = -1;
struct BusDigital : Bus {
  uint8_t _skip = 0, _colorOrder = 0, _iType = 1, _milliAmpsPerLed = 55;
  uint16_t _milliAmpsMax = 2800, _milliAmpsLimit = 0;
  uint32_t _colorSum = 0; void *_busPtr = nullptr; ColorOrderMap _colorOrderMap;
  uint32_t *_pre = nullptr; uint8_t _briLimit = 0;
  static uint16_t _milliAmpsTotal;
  void setPixelColor(unsigned pix, uint32_t c);
  void estimateCurrent();
  void applyBriLimit(uint8_t newBri);
  void show();
};
uint16_t BusDigital::_milliAmpsTotal = 0;
"""

BUS_DRIVER = r"""
int main() {
  static uint32_t pre[120];
  BusDigital bus; bus._pre = pre;
  // (global, output) current limits; WLED 16 has both, 0.14.4 only the global one: the output's stands in for a global 0
  const uint16_t limits[][2] = {{0, 0}, {2800, 2800}, {0, 2800}, {2800, 0}, {400, 2800}};
  for (const auto &pair : limits) {
    BusManager::limit = pair[0];
    bus._milliAmpsMax = pair[1];
    const uint16_t limit = pair[0] ? pair[0] : pair[1];
    for (int bri = 0; bri < 256; ++bri) {
      bus._bri = bri;
      for (int v = 0; v < 256; ++v) {
        uint32_t sum = 0;
        for (unsigned i = 0; i < 120; ++i) {
          // three channels apart, LEDs 80-119 dark as on the ball (40 never written)
          const uint32_t c = i < 80 ? RGBW32(v, (v + 85 * (i % 3)) & 255, (255 - v + i) & 255, 0) : 0;
          if (i < 80) bus.setPixelColor(i, c);
          sum += R(c) + G(c) + B(c);
        }
        bus.estimateCurrent();
        bus.applyBriLimit(1);
        bus.show();
        uint32_t milliamps;
        const uint8_t shown = oracle014(sum, bri, limit, 55, 120, false, milliamps);
        if (limit && uint32_t(BusDigital::_milliAmpsTotal) + 100 != milliamps)
          FAIL("bri %d v %d: estimate %u mA, 0.14.4 %u mA\n", bri, v, BusDigital::_milliAmpsTotal + 100u, milliamps);
        for (unsigned i = 0; i < 120; ++i) {
          const uint32_t c = i < 80 ? RGBW32(v, (v + 85 * (i % 3)) & 255, (255 - v + i) & 255, 0) : 0;
          const unsigned s = shown + 1;  // NeoPixelBusLg 2.7.5: (value * (ratio + 1)) >> 8
          const uint32_t want = RGBW32((R(c) * s) >> 8, (G(c) * s) >> 8, (B(c) * s) >> 8, 0);
          if (PolyBus::wire[i] != want) FAIL("bri %d v %d led %u: wire %06x, NeoPixelBusLg %06x\n", bri, v, i, PolyBus::wire[i], want);
        }
      }
    }
  }
  std::puts("output stage: 5 limit settings x 256 brightness x 256 values x 120 LEDs equal NeoPixelBusLg with 0.14.4's limit");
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

GAMMA_DRIVER = r"""
int main() {
  for (int v = 0; v < 256; ++v) {
    // 0.14.4 colors.cpp:362-366 with gc.col 2.8 (glorb/factory-0.14.4-GLORB.1.3/cfg.json)
    const int want = (int)(powf((float)v / 255.0f, 2.8f) * 255.0f + 0.5f);
    const double exact = std::pow(v / 255.0, 2.8) * 255.0 + 0.5;
    if (std::fabs(exact - std::floor(exact)) < 1e-4) FAIL("entry %d lies on a rounding boundary\n", v);
    const uint32_t got = gammaAtSource32(RGBW32(v, v, v, v));
    if (got != RGBW32(want, want, want, want)) FAIL("gamma %d: %08x, 0.14.4 %d\n", v, got, want);
    if (int(exact) != want) FAIL("gamma %d: float table %d, exact %d\n", v, want, int(exact));
  }
  std::puts("gammaAtSource32 equals 0.14.4's gamma table (2.8) for all 256 values");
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


def bus_methods(source):
    names = ["BusDigital::setPixelColor", "BusDigital::estimateCurrent", "BusDigital::applyBriLimit", "BusDigital::show"]
    return "\n".join(function(source, name) for name in names)


def only_writer(database, fx_source, bus_source):
    """WS2812FX::show() is the only caller of BusManager::setPixelColor, and the bus's only pixel writes are its own."""
    callers = []
    for path in sorted(raw_sources(database)):
        if path.suffix not in (".cpp", ".h") or not path.exists():
            continue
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


def verify(database):
    fx = preprocess(database, "FX_fcn.cpp")
    bus = preprocess(database, "bus_manager.cpp")
    util = preprocess(database, "util.cpp")
    for fps, loop in ((42, 50), (42, 280), (42, 450), (42, 900), (41, 280), (60, 280)):
        compile_and_run(COLOUR + GATE_DRIVER.replace("%(gate)s", gate(fx)), str(fps), str(loop))
    helpers = function(bus, "dimLikeWLED014") + "\n" + function(bus, "limitBriLikeWLED014")
    compile_and_run(COLOUR + ORACLE_LIMIT + helpers + DIM_DRIVER)
    compile_and_run(COLOUR + ORACLE_LIMIT + helpers + BUS_MOCK + bus_methods(bus) + BUS_DRIVER)
    only_writer(database, fx, bus)
    print("WS2812FX::show() is the only writer of the bus: every effect, the Image (GIF) effect included, "
          "goes through it", flush=True)
    compile_and_run(COLOUR + function(fx, "gammaAtSource32") + GAMMA_DRIVER)
    begin = function(fx, "Segment::beginDraw")
    if not re.search(r"_currentColors\[i\]\s*=\s*gammaAtSource32\(_currentColors\[i\]\);\s*\}\s*$", begin):
        raise ValueError("beginDraw() does not end by putting the gamma on the blended segment colours")
    palette = function(fx, "Segment::loadPalette")
    if palette.count("paletteColor(") != 9 or "gammaAtSource32(colors[i])" not in palette:
        raise ValueError("palettes 2-5 do not take the gamma on the segment colours")
    print("segment colours and palettes 2-5 carry 0.14.4's gamma", flush=True)
    compile_and_run(COLOUR + BEAT_PRELUDE + function(util, "beat88") + BEAT_DRIVER)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compile_database", type=Path)
    verify(parser.parse_args().compile_database)
