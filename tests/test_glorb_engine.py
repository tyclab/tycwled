"""The GLORB build runs WLED 0.14.4's engine around the effects, as the factory firmware does.

The patches' own code is compiled on the host against 0.14.4's arithmetic: NeoPixelBusLg 2.7.5's dimming and
0.14.4's current limit, and beat88 on strip.now. fleet/check_glorb_engine.py runs these and the rest on the configured
firmware source after the CI build: the frame gate, the real BusDigital from its constructor on, and the gamma from
segment colours, palettes, per-LED JSON, realtime input and custom palette files to the bus.
"""
import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "fleet"))
import check_glorb_engine as engine  # noqa: E402

SHARED = ROOT / "fleet" / "patches"  # every image's
GLORB = ROOT / "glorb" / "patches"  # applied by build.sh to a GLORB env's tree only
INI = (ROOT / "glorb/usermod/glorb_fx/platformio_override.ini").read_text()
GLORB_DEFINES = ("WLED_FRAME_AFTER_FRAMETIME", "WLED_GAMMA_AT_SOURCE", "WLED_OUTPUT_0_14")


def new_side(patch):
    """The patched lines of every hunk, the hunks one after the other."""
    lines = []
    for line in patch.read_text().splitlines():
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
        source = new_side(GLORB / "glorb-output-stage.patch")
        helpers = (f"#define IRAM_ATTR\n#define MA_FOR_ESP {glorb_flags()['MA_FOR_ESP']}\n"
                   + engine.function(source, "dimLikeWLED014") + "\n" + engine.function(source, "limitBriLikeWLED014"))
        engine.compile_and_run(engine.COLOUR + engine.ORACLE_LIMIT + helpers + engine.DIM_DRIVER)

    def test_beat88_follows_strip_now(self):
        source = engine.function(new_side(SHARED / "beat88-strip-now.patch"), "beat88")
        engine.compile_and_run(engine.COLOUR + engine.BEAT_PRELUDE + source + engine.BEAT_DRIVER)


class Configuration(unittest.TestCase):
    def test_only_the_glorb_build_runs_the_0_14_4_engine(self):
        flags = glorb_flags()
        for define in GLORB_DEFINES:
            self.assertIn(define, flags)
            self.assertNotIn(define, (ROOT / "fleet/platformio_override.ini").read_text())
            self.assertTrue([p.name for p in GLORB.glob("*.patch") if define in p.read_text()], define)
            self.assertFalse([p.name for p in SHARED.glob("*.patch") if define in p.read_text()], define)
        self.assertEqual(flags["MA_FOR_ESP"], "100")  # 0.14.4 FX_fcn.cpp:1260

    def test_the_gamma_settings_are_the_factorys_and_the_build_puts_them_on_the_source(self):
        cfg = json.loads((ROOT / "glorb/wled16-port/cfg-overrides.json").read_text())
        factory = json.loads((ROOT / "glorb/factory-0.14.4-GLORB.1.3/cfg.json").read_text())
        self.assertEqual(cfg["light"]["gc"], factory["light"]["gc"])
        self.assertIn("useGammaCorrection = false;", new_side(GLORB / "glorb-source-gamma.patch"))

    def test_the_tycstation_looks_see_no_output_gamma_on_the_glorb(self):
        # The arm waves and the TycStation palette hold duty on a lamp whose show() puts no table on the output.
        source = (ROOT / "usermods/tycstation_fx/tycstation_fx.cpp").read_text()
        self.assertEqual(source.count("gammaCorrectCol"), 1)
        self.assertRegex(source, r"#ifdef WLED_GAMMA_AT_SOURCE\s+return false;\s+#else\s+return gammaCorrectCol;")

    def test_frame_telemetry_is_a_bench_env_the_release_never_builds(self):
        fleet = (ROOT / "fleet/platformio_override.ini").read_text()
        env = fleet.split("[env:fleet_glorb_telemetry]", 1)[1].split("\n[", 1)[0]
        self.assertIn("-D LAMP_FRAME_TELEMETRY", env)
        self.assertEqual(fleet.count("LAMP_FRAME_TELEMETRY"), 1)
        self.assertNotIn("LAMP_FRAME_TELEMETRY", INI)
        for patches in (SHARED, GLORB):
            self.assertFalse([p.name for p in patches.glob("*.patch") if "LAMP_FRAME_TELEMETRY" in p.read_text()])
        release = (ROOT / ".github/workflows/fleet-release.yml").read_text()
        self.assertNotIn("telemetry", release)

    def test_realtime_data_stays_without_the_colour_gamma_as_on_the_factory(self):
        # With gc.col 2.8 the build gammas DDP, E1.31 and Art-Net input unless if.live.no-gc is on (0.14.4 udp.cpp).
        port = json.loads((ROOT / "glorb/wled16-port/cfg-overrides.json").read_text())
        factory = json.loads((ROOT / "glorb/factory-0.14.4-GLORB.1.3/cfg.json").read_text())
        self.assertIs(port["if"]["live"]["no-gc"], True)
        self.assertEqual(port["if"]["live"]["no-gc"], factory["if"]["live"]["no-gc"])

    def test_the_overrides_ask_for_an_image_with_the_gamma_on_the_source(self):
        port = json.loads((ROOT / "glorb/wled16-port/cfg-overrides.json").read_text())
        self.assertEqual(port["wledlab"], {"info": {"gamma": "source-0.14.4"}})
        self.assertIn('root[F("gamma")] = F("source-0.14.4");', new_side(GLORB / "glorb-source-gamma.patch"))

    def test_the_microphone_squelch_is_the_factorys(self):
        port = json.loads((ROOT / "glorb/wled16-port/cfg-overrides.json").read_text())
        factory = json.loads((ROOT / "glorb/factory-0.14.4-GLORB.1.3/cfg.json").read_text())
        self.assertEqual(port["um"]["AudioReactive"]["config"]["squelch"],
                         factory["um"]["AudioReactive"]["config"]["squelch"])


if __name__ == "__main__":
    unittest.main()
