"""The GLORB build runs WLED 0.14.4's transitions, as the factory firmware does (fleet/patches/glorb-transition.patch).

The patch's own code, as a build with WLED_TRANSITION_0_14 compiles it, runs on the host against oracles written from
the 0.14.4 source (fleet/check_glorb_transition.py, which also runs on the configured firmware source after the CI
build): the effect transition with the real pixel writes, the real Black Hole and Frizzles after an effect change, the
colour, palette and opacity blends, the brightness ramp, the cfg round trip and every call site WLED 16 reaches them
from. Every planted fault below must make a check fail. Outside the define the patch leaves every source line as it was.
"""
import json
import re
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "fleet"))
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT))
import check_glorb_transition as transition  # noqa: E402
import wledlab  # noqa: E402
from test_glorb_engine import glorb_flags  # noqa: E402

PATCH = ROOT / "fleet/patches/glorb-transition.patch"
DEFINE = transition.DEFINE


def sources():
    """The patch's lines as the define compiles them."""
    lines = []
    for line in PATCH.read_text().splitlines():
        if line.startswith(("diff ", "index ", "--- ", "+++ ")):
            continue
        if line.startswith("@@"):
            lines.append((False, ""))
        elif line[:1] in (" ", "+"):
            lines.append((line[0] == "+", line[1:]))
        elif line == "":
            lines.append((False, ""))
    return transition.Sources(raw=transition.with_define(lines))


PROGRAMS = {"helpers": transition.helper_program, "service": transition.service_program, "glorb": transition.glorb_program,
            "led": transition.led_program, "cfg": transition.cfg_program}


def run(check, code=None):
    """One check on the patch's code, or on `code` in its place (a planted fault)."""
    src = transition.Sources(raw=code) if code is not None else sources()
    if check == "hooks":
        transition.check_hooks(src)
    else:
        transition.engine.compile_and_run(PROGRAMS[check](src))


def hunks(patch_text):
    """(file, old lines, new lines as (added, text)) per hunk."""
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
                new.append((line.startswith("+"), line[1:]))
        out.append((name, old, new))
    return out


def without_define(lines, stack):
    """The lines a build without WLED_TRANSITION_0_14 compiles. Only added lines open or close a block: the patch's own
    #if blocks, which may span hunks of one file (`stack` holds those open at the start and at the end)."""
    out = []
    for added, line in lines:
        s = line.strip()
        live = all(keep for mine, keep in stack if mine)
        if added and s.startswith("#if"):
            mine = DEFINE in s
            stack.append((mine, s.startswith("#ifndef") if mine else None))
            if not mine and live:
                out.append(line)
        elif added and s.startswith("#else") and stack and stack[-1][0]:
            stack[-1] = (True, not stack[-1][1])
        elif added and s.startswith("#endif") and stack:
            mine, _ = stack.pop()
            if not mine and all(keep for m, keep in stack if m):
                out.append(line)
        elif live:
            out.append(line)
    return out


def check_unchanged_without_define(patch_text):
    stacks = {}
    for name, old, new in hunks(patch_text):
        if without_define(new, stacks.setdefault(name, [])) != old:
            raise AssertionError(f"{name}: a build without {DEFINE} compiles changed lines")
    for name, stack in stacks.items():
        if stack:
            raise AssertionError(f"{name}: an #if block of the patch does not end")


# Source lines the Exoy and cube builds patch after this one (tycExoyWled wled/patches/exoy-output-gamma.patch, its
# contexts at FX.h:540 and FX_fcn.cpp:218, 1350, 1361, 1454, 1747): they must stay as they are and side by side.
DOWNSTREAM = {
    "wled00/FX.h": ["""    inline void     setPixelColorXYRaw(unsigned x, unsigned y, uint32_t c) const  { auto XY = [](unsigned X, unsigned Y){ return X + Y*Segment::vWidth(); }; pixels[XY(x,y)] = c; }
    inline uint32_t getPixelColorXYRaw(unsigned x, unsigned y) const              { auto XY = [](unsigned X, unsigned Y){ return X + Y*Segment::vWidth(); }; return pixels[XY(x,y)]; };
  #endif
    void resetIfRequired();         // sets all SEGENV variables to 0 and clears data buffer"""],
    "wled00/FX_fcn.cpp": ["""  }
  if (pixels) for (size_t i = 0; i < length(); i++) pixels[i] = BLACK; // clear pixel buffer
  step = 0; call = 0; aux0 = 0; aux1 = 0;
  reset = false;""", """        seg.beginDraw(prog);                // set up parameters for get/setPixelColor() (will also blend colors and palette if blend style is FADE)
        _currentSegment = &seg;             // set current segment for effect functions (SEGMENT & SEGENV)
        // workaround for on/off transition to respect blending style
        _mode[seg.mode]();                  // run new/current mode (needed for bri workaround)
        seg.call++;""", """          segO->beginDraw(prog);            // set up palette & colors (also sets draw dimensions), parent segment has transition progress
          _currentSegment = segO;           // set current segment
          // workaround for on/off transition to respect blending style
          _mode[segO->mode]();              // run old mode (needed for bri workaround; semaphore!!)
          segO->call++;                     // increment old mode run counter""", """  const unsigned progInv   = 0xFFFFU - progress;
  uint8_t       opacity    = topSegment.currentBri(); // returns transitioned opacity for style FADE
  uint8_t       cct        = topSegment.currentCCT();""", """void WS2812FX::setRealtimePixelColor(unsigned i, uint32_t c) {
  if (useMainSegmentOnly) {
    const Segment &seg = getMainSegment();
    if (seg.isActive() && i < seg.length()) seg.setPixelColorRaw(i, c);"""],
}


def check_downstream_contexts(patch_text):
    """Every pair of neighbouring DOWNSTREAM lines a hunk shows stays neighbours, unchanged, on its new side."""
    for name, old, new in hunks(patch_text):
        new_lines = [line for _, line in new]
        for block in DOWNSTREAM.get(name, []):
            lines = block.split("\n")
            for a, b in zip(lines, lines[1:]):
                pair = lambda side: sum(1 for x, y in zip(side, side[1:]) if (x, y) == (a, b))
                if pair(new_lines) < pair(old):
                    raise AssertionError(f"{name}: the patch separates or changes lines the Exoy/cube patches need: {a.strip()[:60]!r}")


# Faults, each in the patch, with the check that must catch it. The first twelve are the review's (2026-11-30) on this
# code, the rest cover the review's later findings.
FAULTS = {
    "a change during a transition restarts it": ("service", "  if (isInTransition()) return;\n  _t = new(std::nothrow) Transition(dur);",
                                                 "  _t = new(std::nothrow) Transition(dur);"),
    "the old effect runs before the new one": ("service", "  strip._mode[mode]();\n  if (oldMode != mode) {",
                                               "  if (oldMode != mode) {"),
    "the brightness refresh step 0.04": ("led", "if (tper - tperLast014 < 0.004f) return;", "if (tper - tperLast014 < 0.04f) return;"),
    "a restart keeps the refresh step's start": ("led", "      briOld = briT;\n      tperLast014 = 0;", "      briOld = briT;"),
    "the boot freezes its transitions (16's setTransition(0))": ("hooks", "  // queues the boot preset for the first loop pass, colorUpdated() applies col[] and starts the transitions\n  strip.finalizeInit();",
                                                                 "  strip.setTransition(0);\n  strip.finalizeInit();"),
    "light.tr.fx and light.tr.pal swapped on read": ("cfg", 'CJSON(Segment::modeBlending014, light_tr["fx"]);\n  CJSON(Segment::paletteFade014, light_tr["pal"]);',
                                                     'CJSON(Segment::modeBlending014, light_tr["pal"]);\n  CJSON(Segment::paletteFade014, light_tr["fx"]);'),
    "palettes blend without light.tr.pal": ("helpers", "  if (paletteFade014 && prog < 0xFFFFU) {", "  if (prog < 0xFFFFU) {"),
    "an effect change transitions without light.tr.fx": ("service", "(kind == TR014_FX && !modeBlending014) || ", ""),
    "the old effect's call counter advances": ("service", "    strip._mode[oldMode]();\n    swapEnv014(*old);",
                                               "    strip._mode[oldMode]();\n    call++;\n    swapEnv014(*old);"),
    "transitionStartTime 50 ms early": ("led", "    transitionStartTime = millis();", "    transitionStartTime = millis() - 50;"),
    "the end of a transition asks for a frame": ("led", "  applyBri();\n}\n\nstatic float tperLast014", "  applyBri();\n  strip.trigger();\n}\n\nstatic float tperLast014"),
    "transition colours with WLED 16's 8-bit blend": ("helpers", "_currentColors[i] = color_blend014(_t->_colors[i], colors[i], progress());",
                                                      "_currentColors[i] = color_blend16(_t->_colors[i], colors[i], progress());"),
    "setPixelColorRaw() skips paint014()": ("service", "{ pixels[i] = _paint014 ? paint014(pixels[i], c) : c; }", "{ pixels[i] = c; }"),
    "blendSegment() applies the opacity again": ("hooks", "  return 255; // WLED 0.14.4 applies", "  // WLED 0.14.4 applies"),
    "an effect change clears the LEDs": ("glorb", "  deallocateData();\n  next014 = 0;",
                                         "  deallocateData();\n  for (unsigned i = 0; i < length(); i++) pixels[i] = BLACK;\n  next014 = 0;"),
    "the old effect runs with the new effect's state": ("service", "    swapEnv014(*old);\n    setDrawDimensions();\n    strip._mode[oldMode]();",
                                                       "    setDrawDimensions();\n    strip._mode[oldMode]();"),
    "the options word stays with the new effect": ("service", "  std::swap(options, o.options);\n", ""),
    "one progress() for the opacity and the blend": ("helpers", "  return _modeBlend ? color_blend014(under, c, 0xFFFFU - s.progress()) : c;",
                                                     "  return _modeBlend ? color_blend014(under, c, 0xFFFFU - prog) : c;"),
    "the image effect washes out between its ticks": ("service", "  if (image && imageOwn014) memcpy(pixels, old->pixels, length() * sizeof(uint32_t));\n", ""),
    "the image effect ends on the last blend": ("service", "  if (imageOwn014 && mode == FX_MODE_IMAGE && _t->_oldSegment) memcpy(", "  if (false) memcpy("),
    "the image effect starts from the copy, not the LEDs": ("service", "  if (image && imageOwn014) memcpy(", "  if (image) memcpy("),
    "next_time from the last frame (the old stand-in)": ("service", "  if (nowUp > next014 || strip._triggered) next014 = nowUp + (solid ? 350 : strip.getFrameTime());",
                                                         "  next014 = nowUp + strip.getFrameTime();"),
    "setBrightness() back on WLED 16's condition": ("hooks", "if (_segments[0].next014 > t + 22 && t - _lastShow > MIN_SHOW_DELAY) trigger();",
                                                    "if (t - _lastShow > min(_frametime, uint16_t(FRAMETIME_FIXED))) trigger();"),
    "light.tr.pal read as a bool": ("cfg", "static uint8_t paletteFade014;", "static bool paletteFade014;"),
    "light.tr.mode not read": ("cfg", '  CJSON(Segment::fadeTransition014, light_tr["mode"]); // WLED 0.14.4 cfg.cpp:360-365\n', ""),
    "per-LED JSON without the segment's opacity": ("hooks", "    Segment::_paint014 = &seg; // WLED 0.14.4 json.cpp:293", "    // WLED 0.14.4 json.cpp:293"),
    "realtime data without the main segment's opacity": ("hooks", "  if (useMainSegmentOnly) Segment::_paint014 = &strip.getMainSegment();", "  if (useMainSegmentOnly) {}"),
    "the blending style stays selectable": ("hooks", "  blendingStyle = TRANSITION_FADE; // WLED 0.14.4 fades only\n", ""),
    "setMode() with the colour switch": ("hooks", "    startTransition014(strip.getTransition(), TR014_FX);", "    startTransition014(strip.getTransition(), TR014_FADE);"),
}


class Helpers(unittest.TestCase):
    def test_the_transitions_equal_0_14_4(self):
        for check in ("hooks", "helpers", "service", "glorb", "led", "cfg"):
            with self.subTest(check):
                run(check)

    def test_planted_faults_are_caught(self):
        code = sources().raw
        for name, (check, good, bad) in FAULTS.items():
            self.assertEqual(code.count(good), 1, name)
            with self.subTest(name), self.assertRaises((subprocess.CalledProcessError, ValueError)):
                run(check, code.replace(good, bad))


class Configuration(unittest.TestCase):
    def test_only_the_glorb_build_defines_it(self):
        self.assertIn(DEFINE, glorb_flags())
        self.assertNotIn(DEFINE, (ROOT / "fleet/platformio_override.ini").read_text())

    def test_other_builds_compile_the_unpatched_lines(self):
        check_unchanged_without_define(PATCH.read_text())

    def test_the_exoy_and_cube_patches_find_their_lines(self):
        check_downstream_contexts(PATCH.read_text())

    def test_a_planted_ungated_change_is_caught(self):
        text = PATCH.read_text()
        planted = text.replace("+  strip.finalizeInit();\n", "+  strip.finalizeInit();\n+#endif\n+  bri = 0;\n+#ifdef " + DEFINE + "\n", 1)
        self.assertNotEqual(planted, text)
        with self.assertRaises(AssertionError):
            check_unchanged_without_define(planted)

    def test_the_image_starts_light_tr_where_the_factory_cfg_has_it(self):
        factory = json.loads((ROOT / "glorb/factory-0.14.4-GLORB.1.3/cfg.json").read_text())["light"]["tr"]
        self.assertEqual({k: (factory[k], type(factory[k])) for k in ("mode", "fx", "pal")},
                         {k: (v, type(v)) for k, v in wledlab.TRANSITION_014_DEFAULTS.items()})
        text = sources().raw
        found = {k: transition.json_value(re.search(r"(?m)^\s*(?:bool|uint8_t)\s+" + v + r"\s*;", text))
                 for k, v in (("mode", r"Segment::fadeTransition014\s*=\s*(true|false)"),
                              ("fx", r"Segment::modeBlending014\s*=\s*(true|false)"), ("pal", r"Segment::paletteFade014\s*=\s*(\d+)"))}
        self.assertEqual(found, wledlab.TRANSITION_014_DEFAULTS)
        self.assertIn(f'F("{wledlab.TRANSITION_014}")', text)


if __name__ == "__main__":
    unittest.main()
