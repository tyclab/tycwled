"""The GLORB build runs WLED 0.14.4's transitions and boot, as the factory firmware does (fleet/patches/glorb-transition.patch).

The patch's own code is compiled on the host against oracles written from the 0.14.4 source: color_blend with 16-bit
weights, the segment's progress, and Segment::setPixelColorXY's opacity and old-effect blend. Every planted fault
below must make its check fail. Outside the define the patch must leave every WLED source line as it was.
"""
import random
import re
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "fleet"))
sys.path.insert(0, str(ROOT / "tests"))
import check_glorb_engine as engine  # noqa: E402
from test_glorb_engine import glorb_flags, new_side  # noqa: E402

PATCH = ROOT / "fleet/patches/glorb-transition.patch"
DEFINE = "WLED_TRANSITION_0_14"

# WLED 0.14.4 colors.cpp:49-72 (b16) and FX_fcn.cpp:345-351, FX_2Dfcn.cpp setPixelColorXY with FastLED scale8 (fixed)
ORACLE = r"""
uint32_t blend014(uint32_t c1, uint32_t c2, uint16_t b) {
  if (b == 0) return c1;
  if (b == 0xFFFF) return c2;
  uint32_t r = ((R(c2) * b) + (R(c1) * (0xFFFFu - b))) >> 16, g = ((G(c2) * b) + (G(c1) * (0xFFFFu - b))) >> 16;
  uint32_t bl = ((B(c2) * b) + (B(c1) * (0xFFFFu - b))) >> 16, w = ((W(c2) * b) + (W(c1) * (0xFFFFu - b))) >> 16;
  return RGBW32(r, g, bl, w);
}
uint16_t progress014(bool inT, unsigned long now, unsigned long start, uint16_t dur) {
  if (inT) { unsigned diff = now - start; if (dur > 0 && diff < dur) return diff * 0xFFFFU / dur; }
  return 0xFFFFU;
}
uint8_t scale8(uint8_t i, uint8_t s) { return (uint16_t(i) * (1 + uint16_t(s))) >> 8; }
uint32_t write014(uint32_t under, uint32_t c, bool on, uint8_t opacity, bool inT, uint8_t briT, uint16_t prog, bool old) {
  uint8_t bri;
  if (prog < 0xFFFFU) { uint32_t cur = (on ? opacity : 0) * prog; cur += briT * (0xFFFFU - prog); bri = cur / 0xFFFFU; }
  else bri = on ? opacity : 0;
  if (bri < 255) c = RGBW32(scale8(R(c), bri), scale8(G(c), bri), scale8(B(c), bri), scale8(W(c), bri));
  return old ? blend014(under, c, 0xFFFFU - prog) : c;
}
"""

MOCK = r"""
unsigned long fakeMillis = 0;
unsigned long millis() { return fakeMillis; }
struct Segment {
  struct Transition { unsigned long _start; uint16_t _dur; uint8_t _bri; } *_t = nullptr;
  uint8_t opacity = 255; bool on = true;
  static const Segment *_paint014; static bool _paintOn014, _modeBlend;
  bool isInTransition() const { return _t != nullptr; }
  uint16_t progress() const;
  static uint32_t paint014(uint32_t under, uint32_t c);
};
const Segment *Segment::_paint014 = nullptr; bool Segment::_paintOn014 = true, Segment::_modeBlend = false;
"""

DRIVER = r"""
int main() {
  for (uint32_t c1 : {0x00000000u, 0x00FF00FFu, 0x12345678u, 0xFFFFFFFFu, 0x000000D2u})
    for (uint32_t c2 : {0x00000000u, 0x000000FFu, 0x87654321u, 0xFFFFFFFFu})
      for (unsigned b = 0; b < 65536; b += 7) {
        const uint16_t bb = b == 65534 ? 65535 : b;
        if (color_blend014(c1, c2, bb) != blend014(c1, c2, bb)) FAIL("color_blend014 %08x %08x %u\n", c1, c2, bb);
      }
  if (color_blend014(0x0000FFu, 0x0000FFu, 1000) != 0x0000FEu) FAIL("0.14.4 loses one step blending a colour with itself\n");
  Segment s; Segment::Transition t; s._t = &t;
  unsigned seed = 1;
  auto rnd = [&]() { seed = seed * 1103515245u + 12345u; return seed >> 8; };
  for (int k = 0; k < 400000; ++k) {
    t._start = rnd() % 5000; t._dur = (k % 17 == 0) ? 0 : rnd() % 2000; t._bri = rnd();
    fakeMillis = t._start + rnd() % 2500;
    const bool inT = (k % 5) != 0; s._t = inT ? &t : nullptr;
    s.opacity = rnd(); s.on = rnd() & 1;
    const uint16_t want = progress014(inT, fakeMillis, t._start, t._dur);
    if (s.progress() != want) FAIL("progress %u, 0.14.4 %u\n", s.progress(), want);
    Segment::_paint014 = &s; Segment::_modeBlend = rnd() & 1; Segment::_paintOn014 = Segment::_modeBlend ? (rnd() & 1) : s.on;
    const uint32_t under = rnd() ^ (rnd() << 8), c = rnd() ^ (rnd() << 8);
    const uint32_t got = Segment::paint014(under, c);
    const uint32_t exp = write014(under, c, Segment::_paintOn014, s.opacity, inT, t._bri, want, Segment::_modeBlend);
    if (got != exp) FAIL("paint014 %08x over %08x: %08x, 0.14.4 %08x\n", c, under, got, exp);
  }
  std::printf("color_blend014, progress and paint014 equal WLED 0.14.4\n");
}
"""


def patched_code(source):
    return (engine.function(source, "color_blend014") + "\n" + engine.function(source, "Segment::progress") + "\n"
            + engine.function(source, "Segment::paint014"))


def run_helpers(source):
    engine.compile_and_run(engine.COLOUR + ORACLE + MOCK + patched_code(source) + DRIVER)


def hunks(patch_text):
    """(file, old lines, new lines) per hunk."""
    out, name = [], None
    for block in re.split(r"(?m)^(?=@@|diff --git)", patch_text):
        if block.startswith("diff --git"):
            name = block.split()[2][2:]
            continue
        if not block.startswith("@@"):
            continue
        old, new = [], []
        for line in block.splitlines()[1:]:
            if line.startswith(("-", " ")) or line == "":
                old.append(line[1:])
            if line.startswith(("+", " ")) or line == "":
                new.append(line[1:])
        out.append((name, old, new))
    return out


def without_define(lines):
    """The lines a build without WLED_TRANSITION_0_14 compiles (its #ifdef/#ifndef blocks resolved)."""
    out, stack = [], []
    for line in lines:
        s = line.strip()
        if s.startswith("#if"):
            mine = DEFINE in s
            stack.append((mine, s.startswith("#ifndef") if mine else None))
            if not mine:
                out.append(line)
            continue
        if s.startswith("#else") and stack and stack[-1][0]:
            stack[-1] = (True, not stack[-1][1])
            continue
        if s.startswith("#endif") and stack:
            mine, _ = stack.pop()
            if not mine:
                out.append(line)
            continue
        if all(keep for mine, keep in stack if mine):
            out.append(line)
    return out


def check_unchanged_without_define(patch_text):
    for name, old, new in hunks(patch_text):
        if without_define(new) != old:
            raise AssertionError(f"{name}: a build without {DEFINE} compiles changed lines")


class Helpers(unittest.TestCase):
    def test_blend_progress_and_write_equal_0_14_4(self):
        run_helpers(new_side(PATCH.name))

    def test_planted_faults_are_caught(self):
        source = new_side(PATCH.name)
        faults = {
            "WLED 16 colour blend": ("if (blend == 0xFFFF) return color2;", ""),
            "scale8 without its +1": ("const unsigned k = bri + 1;", "const unsigned k = bri;"),
            "old effect blended the wrong way": ("color_blend014(under, c, 0xFFFFU - prog)", "color_blend014(under, c, prog)"),
            "cached progress": ("unsigned diff = millis() - _t->_start;", "unsigned diff = millis() - _t->_start + 1;"),
            "opacity of the new effect for the old one": ("_paintOn014 ? s.opacity : 0", "s.on ? s.opacity : 0"),
        }
        for name, (good, bad) in faults.items():
            self.assertEqual(source.count(good), 1, name)
            with self.subTest(name), self.assertRaises(subprocess.CalledProcessError):
                run_helpers(source.replace(good, bad))


class Configuration(unittest.TestCase):
    def test_only_the_glorb_build_defines_it(self):
        self.assertIn(DEFINE, glorb_flags())
        self.assertNotIn(DEFINE, (ROOT / "fleet/platformio_override.ini").read_text())

    def test_other_builds_compile_the_unpatched_lines(self):
        check_unchanged_without_define(PATCH.read_text())

    def test_a_planted_ungated_change_is_caught(self):
        text = PATCH.read_text()
        planted = text.replace("+  strip.setTransition(transitionDelayDefault);\n",
                               "+  strip.setTransition(transitionDelayDefault);\n+#endif\n+  bri = 0;\n+#ifdef " + DEFINE + "\n", 1)
        self.assertNotEqual(planted, text)
        with self.assertRaises(AssertionError):
            check_unchanged_without_define(planted)

    def test_the_boot_follows_the_factory(self):
        source = new_side(PATCH.name)
        begin = source[source.index("void WLED::beginStrip()"):source.index("  return;\n  #endif", source.index("void WLED::beginStrip()"))]
        self.assertNotIn("strip.show();\n  }\n  if (bootPreset", begin.replace("    strip.show();\n  }", "SHOW_OFF"))
        self.assertIn("if (turnOnAtBoot) {", begin)  # black frame only for a lamp that boots off, as 0.14.4
        self.assertIn("endTransition014()", begin)   # the boot preset meets a segment in no transition
        self.assertIn("#define DEFAULT_COLOR      (uint32_t)0x0000FF", source)

    def test_transition_settings_round_trip_through_the_config(self):
        source = new_side(PATCH.name)
        for key in ('light_tr["fx"]', 'light_tr["pal"]'):
            self.assertEqual(source.count(key), 2, key)  # read and written back

    def test_random_glorb_cfg_keeps_the_factory_transition(self):
        import json
        port = json.loads((ROOT / "glorb/wled16-port/cfg-overrides.json").read_text())
        factory = json.loads((ROOT / "glorb/factory-0.14.4-GLORB.1.3/cfg.json").read_text())
        tr = port.get("light", {}).get("tr", factory["light"]["tr"])
        self.assertEqual({k: tr.get(k, factory["light"]["tr"][k]) for k in ("dur", "fx", "pal")},
                         {k: factory["light"]["tr"][k] for k in ("dur", "fx", "pal")})
        random.seed(0)


if __name__ == "__main__":
    unittest.main()
