"""The GLORB build runs WLED 0.14.4's engine around the effects, as the factory firmware does.

The patches' own code is compiled on the host against 0.14.4's arithmetic: NeoPixelBusLg 2.7.5's dimming and
0.14.4's current limit, its gamma table and beat88 on strip.now. fleet/check_glorb_engine.py runs the same checks, the
frame gate and the whole bus path on the configured firmware source after the CI build.
"""
import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "fleet"))
import check_glorb_engine as engine  # noqa: E402

PATCHES = ROOT / "fleet" / "patches"
INI = (ROOT / "glorb/usermod/glorb_fx/platformio_override.ini").read_text()
GLORB_DEFINES = ("WLED_FRAME_AFTER_FRAMETIME", "WLED_GAMMA_AT_SOURCE", "WLED_OUTPUT_0_14")


def new_side(patch):
    """The patched lines of every hunk, the hunks one after the other."""
    lines = []
    for line in (PATCHES / patch).read_text().splitlines():
        if line.startswith(("diff ", "index ", "--- ", "+++ ")):
            continue
        if line.startswith("@@"):
            lines.append("")
        elif line[:1] in (" ", "+"):
            lines.append(line[1:])
        elif line == "":
            lines.append("")
    return "\n".join(lines)


def glorb_flags():
    env = INI.split("[env:glorb_port]", 1)[1].split("\n[", 1)[0]
    return dict(re.findall(r"-D\s*(\w+)(?:=(\S+))?", env))


class Helpers(unittest.TestCase):
    def test_bus_dimming_and_current_limit_equal_neopixelbuslg_and_0_14_4(self):
        source = new_side("glorb-output-stage.patch")
        helpers = "#define IRAM_ATTR\n" + engine.function(source, "dimLikeWLED014") + "\n" + engine.function(
            source, "limitBriLikeWLED014")
        engine.compile_and_run(engine.COLOUR + engine.ORACLE_LIMIT + helpers + engine.DIM_DRIVER)

    def test_source_gamma_is_0_14_4s_table_at_the_built_value(self):
        gamma = glorb_flags()["WLED_GAMMA_AT_SOURCE"]
        self.assertEqual(gamma, "2.8f")  # glorb/factory-0.14.4-GLORB.1.3/cfg.json light.gc.col
        source = f"#define WLED_GAMMA_AT_SOURCE {gamma}\n" + engine.function(new_side("glorb-source-gamma.patch"),
                                                                             "gammaAtSource32")
        engine.compile_and_run(engine.COLOUR + source + engine.GAMMA_DRIVER)

    def test_beat88_follows_strip_now(self):
        source = engine.function(new_side("beat88-strip-now.patch"), "beat88")
        engine.compile_and_run(engine.COLOUR + engine.BEAT_PRELUDE + source + engine.BEAT_DRIVER)


class Configuration(unittest.TestCase):
    def test_only_the_glorb_build_runs_the_0_14_4_engine(self):
        flags = glorb_flags()
        for define in GLORB_DEFINES:
            self.assertIn(define, flags)
            self.assertNotIn(define, (ROOT / "fleet/platformio_override.ini").read_text())
            patched = [p.name for p in PATCHES.glob("*.patch") if define in p.read_text()]
            self.assertTrue(patched, define)
        self.assertEqual(flags["MA_FOR_ESP"], "100")  # 0.14.4 FX_fcn.cpp:1260

    def test_output_gamma_stays_off_so_the_source_gamma_is_the_only_one(self):
        cfg = json.loads((ROOT / "glorb/wled16-port/cfg-overrides.json").read_text())
        self.assertEqual(cfg["light"]["gc"], {"bri": 1.0, "col": 1.0, "val": 1.0})

    def test_the_microphone_squelch_is_the_factorys(self):
        port = json.loads((ROOT / "glorb/wled16-port/cfg-overrides.json").read_text())
        factory = json.loads((ROOT / "glorb/factory-0.14.4-GLORB.1.3/cfg.json").read_text())
        self.assertEqual(port["um"]["AudioReactive"]["config"]["squelch"],
                         factory["um"]["AudioReactive"]["config"]["squelch"])


if __name__ == "__main__":
    unittest.main()
