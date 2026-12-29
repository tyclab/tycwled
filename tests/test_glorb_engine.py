"""Host checks for selected WLED 0.14.4 dimming, limiter, timing and gamma paths.

The patches' own code is compiled on the host against 0.14.4's arithmetic: NeoPixelBusLg 2.7.5's dimming and
0.14.4's current limit, and beat88 on strip.now. fleet/check_glorb_engine.py runs these and the rest on the configured
firmware source after the CI build: the frame gate, the real BusDigital from its constructor on, and the gamma from
segment colours, palettes, per-LED JSON, realtime input and custom palette files to the bus.
"""
import json
import re
import shlex
import subprocess
import tempfile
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


class Effects(unittest.TestCase):
    # WLED 16.1.0's mode table as fleet_glorb configures it: MODE_COUNT 223, ids 142 and 169-171 left reserved, and
    # addEffect with FLEET_STOCK_FX_BELOW 220 (pinned-stock-effects.patch), which keeps 220 to 222 out
    PIN = ("uint8_t WS2812FX::addEffect(uint8_t id, mode_ptr mode_fn, const char *mode_name) {\n"
           "  if (id != 255 && id >= 220) return 255;\n  if (id == 255) {\n  }\n}\n")
    STOCK_TABLE = "_modeCount(223)\nvoid WS2812FX::setupEffectData() {\n" + "".join(
        f"  addEffect({i}, &mode, data);\n" for i in range(1, 223) if i not in (142, 169, 170, 171)) + "}\n"
    TABLE = PIN + STOCK_TABLE
    PINNED = json.loads((ROOT / "glorb/wled16-port/effects.json").read_text())

    def test_the_bundle_tools_table_of_wleds_own_ids_is_the_pinned_mode_table_however_many_ids_wled_adds(self):
        sys.path.insert(0, str(ROOT / "fleet"))
        import bundle
        engine.check_stock_effects(self.TABLE, bundle.WLED_EFFECTS)
        engine.check_stock_effects(self.TABLE.replace("_modeCount(223)", "_modeCount(230)"), bundle.WLED_EFFECTS)
        for other in (self.STOCK_TABLE,  # an image built without the pin takes WLED's effects 220 to 222
                      self.TABLE.replace(">= 220", ">= 221"),
                      self.TABLE.replace("  addEffect(141, &mode, data);\n", ""),
                      self.TABLE.replace("void WS2812FX::setupEffectData() {\n",
                                         "void WS2812FX::setupEffectData() {\n  addEffect(142, &mode, data);\n")):
            with self.assertRaisesRegex(ValueError, "WLED_EFFECTS says its own are below 220"):
                engine.check_stock_effects(other, bundle.WLED_EFFECTS)

    def test_without_the_pin_wleds_three_new_effects_move_the_fork_effects_off_their_pinned_ids(self):
        source = (ROOT / "glorb/usermod/glorb_fx/glorb_fx.cpp").read_text()
        with self.assertRaisesRegex(ValueError, "effects.json pins"):
            engine.check_effects(self.STOCK_TABLE, source, self.PINNED)

    def test_glorb_fx_registers_the_fork_effects_at_the_pinned_ids(self):
        source = (ROOT / "glorb/usermod/glorb_fx/glorb_fx.cpp").read_text()
        ids = engine.check_effects(self.TABLE, source, self.PINNED)
        self.assertEqual([i for i, _ in ids][:6], [142, 169, 170, 171, 220, 221])

    # WLED 16.1.0's stock effects under the names the fork took, at their ids; the other slots under other names
    STOCK = {8: "Colorloop@!,Saturation;;!;01", 15: "Running@!,Wave width;!,!;!", 52: "Running Dual@!,Wave width;L,!,R;!",
             67: "Colorwaves@!,Hue;!;!;;pal=26", 173: "Tartan@X scale,Y scale,,,Sharpness;;!;2",
             175: "Swirl@!,Sensitivity,Blur;,Bg Swirl;!;2v;ix=64,si=0", 177: "Frizzles@X frequency,Y frequency,Blur,,,Smear;;!;2",
             180: "Hiphotic@X scale,Y scale,,,Speed;!;!;2",
             183: "Black Hole@Fade rate,Outer Y freq.,Outer X freq.,Inner X freq.,Inner Y freq.,Solid,,Blur;!;!;2;pal=11"}

    def named_table(self, extra=()):
        stock = {i: f"Stock {i}@!;;!" for i in range(1, 223) if i not in (142, 169, 170, 171)}
        stock.update(self.STOCK)
        stock.update(extra)
        strings = 'static const char _data_FX_MODE_STATIC[] = "Solid";\nstatic const char _data_RESERVED[] = "RSVD";\n'
        strings += "".join(f'static const char _data_{i}[] = "{text}";\n' for i, text in stock.items())
        calls = "".join(f"  addEffect({i}, &mode, _data_{i});\n" for i in stock)
        return self.PIN + strings + "_modeCount(223)\nvoid WS2812FX::setupEffectData() {\n" + calls + "}\n"

    def test_the_stock_effects_the_fork_renamed_are_legacy_and_no_name_is_listed_twice(self):
        source = (ROOT / "glorb/usermod/glorb_fx/glorb_fx.cpp").read_text()
        self.assertEqual(engine.check_names(self.named_table(), source), sorted(engine.FACTORY_LEGACY))
        with self.assertRaisesRegex(ValueError, r"names \['Fold'\] more than once"):
            engine.check_names(self.named_table({60: "Fold@!;;!"}), source)

    def test_a_changed_slider_string_or_id_is_refused(self):
        source = (ROOT / "glorb/usermod/glorb_fx/glorb_fx.cpp").read_text()
        with self.assertRaisesRegex(ValueError, "registers the string 'Tartan@Y scale.*PORT_EFFECTS has"):
            engine.check_effects(self.TABLE, source.replace('"Tartan@X scale', '"Tartan@Y scale'), self.PINNED)
        with self.assertRaisesRegex(ValueError, "effects.json pins"):
            engine.check_effects(self.TABLE.replace("addEffect(1,", "addEffect(142,"), source, self.PINNED)

    def test_an_effect_registered_with_another_effects_function_is_refused(self):
        source = (ROOT / "glorb/usermod/glorb_fx/glorb_fx.cpp").read_text()
        with self.assertRaisesRegex(ValueError, "registers glorb_mode_static under _data_FX_MODE_GLORB_FOLD"):
            engine.check_effects(self.TABLE, source.replace("&glorb_mode_fold,", "&glorb_mode_static,"), self.PINNED)


class BusWriters(unittest.TestCase):
    FX = "void WS2812FX::show() { BusManager::setPixelColor(0, 0); bypass(); }\n"
    BUS = ("void BusDigital::setPixelColor() { if (_pre) return; color_fade(); }\n"
           "void BusDigital::applyBriLimit() { if (_pre) return; }\n")

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name) / "compiled inputs"
        (self.root / "nested").mkdir(parents=True)
        (self.root / "FX_fcn.cpp").write_text('#include "nested/bypass.h"\n' + self.FX)
        (self.root / "bus_manager.cpp").write_text(self.BUS)
        self.header = self.root / "nested/bypass.h"
        self.header.write_text("inline void bypass() {}\n")
        self.database = self.root / "compile_commands.json"
        self.entries = [{"directory": str(self.root), "file": name,
                         "command": shlex.join(["c++", "-MMD", "-MF", "unused.d", "-c", name, "-o", "unused.o"])}
                        for name in ("FX_fcn.cpp", "bus_manager.cpp")]
        self.database.write_text(json.dumps(self.entries))

    def test_an_included_nested_header_cannot_bypass_the_bus_writer(self):
        self.header.write_text("inline void bypass() { PolyBus::setPixelColor(nullptr, 0, 0, 1, 0); }\n")
        with self.assertRaisesRegex(ValueError, "bypass.h writes NeoPixelBus directly"):
            engine.only_writer(self.database, self.FX, self.BUS)

    def test_a_missing_compiled_source_cannot_be_skipped(self):
        self.entries.append({"directory": str(self.root), "file": "missing.cpp",
                             "command": "c++ -c missing.cpp -o missing.o"})
        self.database.write_text(json.dumps(self.entries))
        with self.assertRaises((OSError, subprocess.CalledProcessError)):
            engine.only_writer(self.database, self.FX, self.BUS)

    def test_the_dependency_scan_does_not_write_build_outputs(self):
        engine.only_writer(self.database, self.FX, self.BUS)
        self.assertIn(self.header, engine.raw_sources(self.database))
        self.assertFalse((self.root / "unused.d").exists())
        self.assertFalse((self.root / "unused.o").exists())


class Configuration(unittest.TestCase):
    def test_only_the_glorb_build_enables_the_three_port_defines(self):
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
