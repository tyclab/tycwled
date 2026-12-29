"""WLED 16.0.1 RGBCCT/16-bit readback (#6007) and CCT ABL scaling patch verification.

Compiles the patch's own PolyBus::scaleCCTPixel and PolyBus::getPixelColor logic against
exact pinned Makuna/NeoPixelBus 1d7ff38 color types (including RgbwColor's implicit
RgbwColor(uint8_t) constructor) and NeoGrbcwxFeature 6-byte wire order. Also checks
planted faults to confirm the harness catches regressions.
"""
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
PATCH = ROOT / "fleet" / "patches" / "6007-rgbcct-readback-abl.patch"

HOST_HARNESS = r"""
#include <algorithm>
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <utility>

using byte = uint8_t;
#define ARDUINO_ARCH_ESP32 1
#define RGBW32(r,g,b,w) (uint32_t((uint8_t(w) << 24) | (uint8_t(r) << 16) | (uint8_t(g) << 8) | (uint8_t(b))))
template <typename T> T max(T a, T b) { return a > b ? a : b; }

// Exact Makuna/NeoPixelBus#1d7ff38 RgbwColor constructor set: implicit uint8_t sets (0,0,0,brightness).
struct RgbwColor {
  uint8_t R, G, B, W;
  RgbwColor() : R(0), G(0), B(0), W(0) {}
  RgbwColor(uint8_t r, uint8_t g, uint8_t b, uint8_t w = 0) : R(r), G(g), B(b), W(w) {}
  RgbwColor(uint8_t brightness) : R(0), G(0), B(0), W(brightness) {}
};

struct RgbwwColor {
  uint8_t R, G, B, WW, CW;
  RgbwwColor() : R(0), G(0), B(0), WW(0), CW(0) {}
  RgbwwColor(uint8_t r, uint8_t g, uint8_t b, uint8_t ww, uint8_t cw) : R(r), G(g), B(b), WW(ww), CW(cw) {}
};

struct Rgbww80Color {
  uint16_t R, G, B, WW, CW;
  Rgbww80Color() : R(0), G(0), B(0), WW(0), CW(0) {}
  Rgbww80Color(uint16_t r, uint16_t g, uint16_t b, uint16_t ww, uint16_t cw) : R(r), G(g), B(b), WW(ww), CW(cw) {}
};

struct Rgb48Color { uint16_t R = 0, G = 0, B = 0; };
struct Rgbw64Color { uint16_t R = 0, G = 0, B = 0, W = 0; };

#define R(c) uint8_t((c) >> 16)
#define G(c) uint8_t((c) >> 8)
#define B(c) uint8_t((c) >> 0)
#define W(c) uint8_t((c) >> 24)

// NeoGrbcwxFeature = Neo6xByteFeature<G, R, B, CW, WW> (wire bytes [G, R, B, CW, WW, 0]).
struct BusFw6 {
  uint8_t wire[16][6] = {};
  void SetPixelColor(uint16_t pix, RgbwwColor c) {
    wire[pix][0] = c.G; wire[pix][1] = c.R; wire[pix][2] = c.B;
    wire[pix][3] = c.CW; wire[pix][4] = c.WW; wire[pix][5] = 0;
  }
  RgbwwColor GetPixelColor(uint16_t pix) const {
    return RgbwwColor(wire[pix][1], wire[pix][0], wire[pix][2], wire[pix][4], wire[pix][3]);
  }
};

template <typename Color>
struct BusGeneric {
  Color px[16] = {};
  void SetPixelColor(uint16_t pix, Color c) { px[pix] = c; }
  Color GetPixelColor(uint16_t pix) const { return px[pix]; }
};

using B_32_RN_UCS_3 = BusGeneric<Rgb48Color>;
using B_32_RN_UCS_4 = BusGeneric<Rgbw64Color>;
using B_32_RN_FW6_5 = BusFw6;
using B_32_RN_2805_5 = BusGeneric<RgbwwColor>;
using B_32_RN_SM16825_5 = BusGeneric<Rgbww80Color>;
using B_32_I2_FW6_5 = BusFw6;
using B_32_IP_FW6_5 = BusFw6;
using B_32_I2_2805_5 = BusGeneric<RgbwwColor>;
using B_32_IP_2805_5 = BusGeneric<RgbwwColor>;
using B_32_I2_SM16825_5 = BusGeneric<Rgbww80Color>;
using B_32_IP_SM16825_5 = BusGeneric<Rgbww80Color>;

enum {
  I_32_RN_UCS_3 = 21, I_32_RN_UCS_4 = 25, I_32_RN_FW6_5 = 29, I_32_I2_FW6_5 = 30,
  I_32_RN_2805_5 = 37, I_32_I2_2805_5 = 38, I_32_RN_SM16825_5 = 45, I_32_I2_SM16825_5 = 46
};

struct PolyBus {
  static inline bool _useParallelI2S = false;

  static void setPixelColorFw6(BusFw6* busPtr, uint16_t pix, uint32_t c, uint8_t co, uint16_t wwcw) {
    uint8_t r = R(c), g = G(c), b = B(c), w = W(c);
    RgbwColor col;
    uint8_t cctWW = wwcw & 0xFF, cctCW = (wwcw >> 8) & 0xFF;
    switch (co & 0x0F) {
      default: col.G = g; col.R = r; col.B = b; break;
      case  1: col.G = r; col.R = g; col.B = b; break;
      case  2: col.G = b; col.R = r; col.B = g; break;
      case  3: col.G = r; col.R = b; col.B = g; break;
      case  4: col.G = b; col.R = g; col.B = r; break;
      case  5: col.G = g; col.R = b; col.B = r; break;
    }
    switch (co >> 4) {
      default: col.W = w;                break;
      case  1: col.W = col.B; col.B = w; break;
      case  2: col.W = col.G; col.G = w; break;
      case  3: col.W = col.R; col.R = w; break;
      case  4: std::swap(cctWW, cctCW);  break;
    }
    busPtr->SetPixelColor(pix, RgbwwColor(col.R, col.G, col.B, cctWW, cctCW));
  }

  static uint32_t getPixelColor(void* busPtr, uint8_t busType, uint16_t pix, uint8_t co) {
    RgbwColor col(0, 0, 0, 0);
    switch (busType) {
__GET_CASES__
    }
    uint8_t w = col.W;
    switch (co >> 4) {
      case 1: col.W = col.B; col.B = w; break;
      case 2: col.W = col.G; col.G = w; break;
      case 3: col.W = col.R; col.R = w; break;
    }
    switch (co & 0x0F) {
      default: return ((col.W << 24) | (col.G << 8) | (col.R << 16) | (col.B));
      case  1: return ((col.W << 24) | (col.R << 8) | (col.G << 16) | (col.B));
      case  2: return ((col.W << 24) | (col.B << 8) | (col.R << 16) | (col.G));
      case  3: return ((col.W << 24) | (col.B << 8) | (col.G << 16) | (col.R));
      case  4: return ((col.W << 24) | (col.R << 8) | (col.B << 16) | (col.G));
      case  5: return ((col.W << 24) | (col.G << 8) | (col.B << 16) | (col.R));
    }
  }

__SCALE_METHODS__
};

int main() {
  // 1. Prove #6007 truncation mechanism on stock RgbwColor(uint8_t) implicit conversion.
  {
    volatile uint8_t v = 170;
    RgbwColor stock = RGBW32(v, 0, 0, 0);
    assert(stock.R == 0 && stock.G == 0 && stock.B == 0 && stock.W == 0);
    RgbwColor blueBug = RGBW32(0, 0, v, 0);
    assert(blueBug.R == 0 && blueBug.G == 0 && blueBug.B == 0 && blueBug.W == 170);
  }

  // 2. Verify BTF FCOB RGBCCT wire order (order=65: RGB + swap WW/CW => [R, G, B, WW, CW, 0]).
  BusFw6 fw;
  const uint8_t order = 65; // (4 << 4) | 1
  PolyBus::setPixelColorFw6(&fw, 0, RGBW32(170, 40, 10, 0), order, 0);
  assert(fw.wire[0][0] == 170 && fw.wire[0][1] == 40 && fw.wire[0][2] == 10);
  assert(fw.wire[0][3] == 0 && fw.wire[0][4] == 0 && fw.wire[0][5] == 0);
  // Warm white only (ww=255, cw=0) must land on wire byte 3 (WW), byte 4 (CW) stays 0.
  PolyBus::setPixelColorFw6(&fw, 1, RGBW32(0, 0, 0, 255), order, 0x00FF);
  assert(fw.wire[1][0] == 0 && fw.wire[1][1] == 0 && fw.wire[1][2] == 0);
  assert(fw.wire[1][3] == 255 && fw.wire[1][4] == 0 && fw.wire[1][5] == 0);
  // Cool white only (ww=0, cw=255) must land on wire byte 4 (CW), byte 3 (WW) stays 0.
  PolyBus::setPixelColorFw6(&fw, 2, RGBW32(0, 0, 0, 255), order, 0xFF00);
  assert(fw.wire[2][3] == 0 && fw.wire[2][4] == 255);
  // Neutral white (ww=127, cw=128)
  PolyBus::setPixelColorFw6(&fw, 3, RGBW32(0, 0, 0, 255), order, 0x807F);
  assert(fw.wire[3][3] == 127 && fw.wire[3][4] == 128);

  // 3. Verify patched PolyBus::getPixelColor returns exact RGB and W (no #6007 blackout).
  assert(PolyBus::getPixelColor(&fw, I_32_RN_FW6_5, 0, order) == RGBW32(170, 40, 10, 0));
  assert(PolyBus::getPixelColor(&fw, I_32_RN_FW6_5, 1, order) == RGBW32(0, 0, 0, 255));
  assert(PolyBus::getPixelColor(&fw, I_32_RN_FW6_5, 2, order) == RGBW32(0, 0, 0, 255));
  assert(PolyBus::getPixelColor(&fw, I_32_RN_FW6_5, 3, order) == RGBW32(0, 0, 0, 128));

  // 4. Verify scaleCCTPixel scales R, G, B, WW, CW independently without snapping CCT or halving mid-CCT.
  assert(PolyBus::scaleCCTPixel(&fw, I_32_RN_FW6_5, 0, 238));
  assert(fw.wire[0][0] == 158 && fw.wire[0][1] == 37 && fw.wire[0][2] == 9 && fw.wire[0][3] == 0 && fw.wire[0][4] == 0);
  assert(PolyBus::scaleCCTPixel(&fw, I_32_RN_FW6_5, 1, 200));
  assert(fw.wire[1][3] == 199 && fw.wire[1][4] == 0); // stays pure warm white!
  assert(PolyBus::scaleCCTPixel(&fw, I_32_RN_FW6_5, 2, 200));
  assert(fw.wire[2][3] == 0 && fw.wire[2][4] == 199); // stays pure cool white!
  assert(PolyBus::scaleCCTPixel(&fw, I_32_RN_FW6_5, 3, 200));
  assert(fw.wire[3][3] == 99 && fw.wire[3][4] == 100); // neutral white: no 50% double attenuation!

  // 5. Extreme ABL dimming (bri=1) preserves dominant white channel, keeps black dark,
  // and keeps the (max>>2)+1 threshold of WLED 16.0.1's color_fade so very dark (1,1,1) drops rather than graying out.
  // ww=100, cw=10: (100*1 + 127)>>8 == 0, so only the dominant-channel floor preserves ww=1 while dropping cw=0.
  PolyBus::setPixelColorFw6(&fw, 4, RGBW32(0, 0, 0, 255), order, 0x0A << 8 | 0x64);
  assert(PolyBus::scaleCCTPixel(&fw, I_32_RN_FW6_5, 4, 1));
  assert(fw.wire[4][3] == 1 && fw.wire[4][4] == 0);
  PolyBus::setPixelColorFw6(&fw, 5, RGBW32(0, 0, 0, 0), order, 0);
  assert(PolyBus::scaleCCTPixel(&fw, I_32_RN_FW6_5, 5, 1));
  assert(fw.wire[5][0] == 0 && fw.wire[5][1] == 0 && fw.wire[5][2] == 0 && fw.wire[5][3] == 0 && fw.wire[5][4] == 0);
  PolyBus::setPixelColorFw6(&fw, 6, RGBW32(1, 1, 1, 0), order, 0);
  assert(PolyBus::scaleCCTPixel(&fw, I_32_RN_FW6_5, 6, 1));
  assert(fw.wire[6][0] == 0 && fw.wire[6][1] == 0 && fw.wire[6][2] == 0);

  // 6. Verify 16-bit SM16825 readback (/257) and 16-bit scaleCCTPixel (zero overflow), plus I2S/parallel I2S paths.
  // 32768/257 == 127 while uint8_t(32768) == 0, so truncating without /257 fails.
  B_32_RN_SM16825_5 sm;
  sm.SetPixelColor(0, Rgbww80Color(65535, 32768, 0, 65535, 0));
  assert(PolyBus::getPixelColor(&sm, I_32_RN_SM16825_5, 0, 0) == RGBW32(255, 127, 0, 255));
  assert(PolyBus::scaleCCTPixel(&sm, I_32_RN_SM16825_5, 0, 200));
  Rgbww80Color smScaled = sm.GetPixelColor(0);
  assert(smScaled.R == 51199 && smScaled.WW == 51199 && smScaled.CW == 0 && smScaled.B == 0);
  for (bool parallel : {false, true}) {
    PolyBus::_useParallelI2S = parallel;
    BusFw6 i2sFw;
    PolyBus::setPixelColorFw6(&i2sFw, 0, RGBW32(0, 0, 0, 255), order, 0x00FF);
    assert(PolyBus::scaleCCTPixel(&i2sFw, I_32_I2_FW6_5, 0, 200));
    assert(i2sFw.wire[0][3] == 199 && i2sFw.wire[0][4] == 0);
    B_32_I2_2805_5 i2s2805;
    i2s2805.SetPixelColor(0, RgbwwColor(200, 0, 0, 200, 0));
    assert(PolyBus::scaleCCTPixel(&i2s2805, I_32_I2_2805_5, 0, 200));
    RgbwwColor s2805 = i2s2805.GetPixelColor(0);
    assert(s2805.R == 156 && s2805.WW == 156 && s2805.CW == 0);
    B_32_I2_SM16825_5 i2sSm;
    i2sSm.SetPixelColor(0, Rgbww80Color(65535, 0, 0, 65535, 0));
    assert(PolyBus::scaleCCTPixel(&i2sSm, I_32_I2_SM16825_5, 0, 200));
    assert(i2sSm.GetPixelColor(0).WW == 51199);
  }
  PolyBus::_useParallelI2S = false;

  // 7. Non-CCT bus returns false from scaleCCTPixel so ordinary ABL loop handles it.
  B_32_RN_UCS_3 ucs3;
  assert(!PolyBus::scaleCCTPixel(&ucs3, I_32_RN_UCS_3, 0, 200));
  return 0;
}
"""


def added_lines(patch_text, filename):
    """Lines with '+' (without the prefix) inside the diff hunk for `filename`."""
    in_file, out = False, []
    for line in patch_text.splitlines():
        if line.startswith("diff --git "):
            in_file = line.endswith(f" b/{filename}")
        elif in_file and line.startswith("+") and not line.startswith("+++"):
            out.append(line[1:])
    return out


def extract_from_patch(patch_text):
    bw_added = added_lines(patch_text, "wled00/bus_wrapper.h")
    start = next(i for i, line in enumerate(bw_added) if "scaleChan8(" in line)
    get_cases = "\n".join(line for line in bw_added[:start]
                          if re.match(r"\s*case I_32_RN_(UCS_3|UCS_4|FW6_5|2805_5|SM16825_5):", line))
    scale_methods = "\n".join(bw_added[start:])
    return get_cases, scale_methods


def run_cpp(get_cases, scale_methods):
    src = HOST_HARNESS.replace("__GET_CASES__", get_cases).replace("__SCALE_METHODS__", scale_methods)
    with tempfile.TemporaryDirectory() as tmp:
        cpp = Path(tmp) / "test.cpp"
        exe = Path(tmp) / "test"
        cpp.write_text(src)
        subprocess.run(["c++", "-std=gnu++17", "-O1", "-Wall", "-Werror", str(cpp), "-o", str(exe)], check=True)
        return subprocess.run([str(exe)], capture_output=True, text=True, check=False)


class Fw1906AblPatch(unittest.TestCase):
    def setUp(self):
        self.text = PATCH.read_text()

    def test_patch_fixes_all_30_getpixelcolor_rgbw32_cases_and_hooks_applybrilimit(self):
        bw_added = added_lines(self.text, "wled00/bus_wrapper.h")
        fixed_cases = [line for line in bw_added if "col = RgbwColor(" in line]
        self.assertEqual(len(fixed_cases), 30)
        self.assertEqual([line for line in bw_added if "col = RGBW32(" in line], [])
        sm8266 = [line for line in fixed_cases if "I_8266_" in line and "_SM16825_5:" in line]
        self.assertEqual(len(sm8266), 4)
        self.assertTrue(all("/257" in line for line in sm8266))
        scale_cases = [line for line in bw_added if "scaleRgbww" in line and "case I_" in line]
        self.assertEqual(len(scale_cases), 15)  # 12 ESP8266 + 3 ESP32 RMT; 3 ESP32 I2S span two lines
        _, scale_methods = extract_from_patch(self.text)
        i2s_cases = [line for line in scale_methods.splitlines() if re.match(r"\s*case I_32_I2_(FW6_5|2805_5|SM16825_5):", line)]
        self.assertEqual(len(i2s_cases), 3)
        bm_added = added_lines(self.text, "wled00/bus_manager.cpp")
        self.assertEqual(bm_added, ["      if (hasCCT() && PolyBus::scaleCCTPixel(_busPtr, _iType, i + _skip, newBri)) continue;"])

    def test_host_cpp_passes_and_catches_four_planted_faults(self):
        get_cases, scale_methods = extract_from_patch(self.text)
        res = run_cpp(get_cases, scale_methods)
        self.assertEqual(res.returncode, 0, res.stderr)

        faults = {
            "stock_6007_rgbw32": (
                get_cases.replace("I_32_RN_FW6_5: { RgbwwColor c = (static_cast<B_32_RN_FW6_5*>(busPtr))->GetPixelColor(pix); col = RgbwColor(",
                                  "I_32_RN_FW6_5: { RgbwwColor c = (static_cast<B_32_RN_FW6_5*>(busPtr))->GetPixelColor(pix); col = RGBW32("),
                scale_methods,
            ),
            "missing_sm16825_div257": (
                get_cases.replace("c.R/257,c.G/257,c.B/257,max(c.WW,c.CW)/257", "c.R,c.G,c.B,max(c.WW,c.CW)"),
                scale_methods,
            ),
            "scale_cct_disabled": (
                get_cases,
                scale_methods.replace("case I_32_RN_FW6_5:", "case 254:"),
            ),
            "drop_low_bri_floor": (
                get_cases,
                scale_methods.replace("return (out == 0 && v > thr) ? 1 : out;", "return out;"),
            ),
        }
        for name, (bad_get, bad_scale) in faults.items():
            with self.subTest(fault=name):
                self.assertNotEqual((bad_get, bad_scale), (get_cases, scale_methods), f"{name} did not mutate")
                bad = run_cpp(bad_get, bad_scale)
                self.assertNotEqual(bad.returncode, 0, f"planted fault {name} unexpectedly passed")

    def test_patch_applies_cleanly_to_local_wled_checkout_if_present(self):
        wled = Path(os.environ.get("WLED_SOURCE_DIR", ROOT.parent / "WLED"))
        if not (wled / ".git").exists():
            self.skipTest("no local checkout of the WLED release fleet/wled-tag names")
        res = subprocess.run(["git", "-C", str(wled), "apply", "--check", str(PATCH)], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)


if __name__ == "__main__":
    unittest.main()
