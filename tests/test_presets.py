"""Reference port segment fields match the factory except fx/pal.

The reference port adds on=true and bri=45 at the top level. Fleet overlays have
separate slot and recall policies. These tests compare the committed JSON files.
"""
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "glorb"))
import mkpalettes as mk  # noqa: E402
from test_look import LampCase, wired  # noqa: E402
import wledlab  # noqa: E402

FACTORY = json.load(open(os.path.join(HERE, "..", "glorb", "factory-0.14.4-GLORB.1.3", "presets.json")))
PORT = json.load(open(os.path.join(HERE, "..", "glorb", "wled16-port", "presets.json")))

# the only two fields a segment may differ in, and why
TRANSLATED = {"fx", "pal"}
# The reference port adds power and brightness; fleet overlays keep their own recall policy.
POWER = {"on": True, "bri": 45}
EXOY = "fleet/overlays/exoy-presets.json"
# Preset sources examined here: brightness (None: unset) and non-look slots. The cube is outside this inventory.
FLEET = {"fleet/overlays/glorb-links-presets.json": (None, ()), "fleet/overlays/glorb-rechts-presets.json": (None, ()),
         "curtain/presets.json": (None, ()),
         "fleet/overlays/moon-presets.json": (200, ()),
         "fleet/overlays/couch-presets.json": (45, ("250",)),  # the couch's boot layout, which starts off
         # The Exoys' looks turn the lamp on and keep its brightness (operator, 2026-11-19: "exoy brightness is
         # artefact of stupid agent in the beginning. give full brightness range free."); 20-22 are playlists,
         # 30 and 31 test patterns.
         # 250 is the boot preset: the calm cycle without power, for a lamp that boots off (test_cfg.py).
         EXOY: (None, ("20", "21", "22", "30", "31", "250"))}


# Image speed 96 requests 1.25 times the file delay; render scheduling and lateness compensation affect playback
# (WLED 16.0.1 image_loader.cpp). Operator, 2026-11-30: "slow down all
# animations ... all down 20%".
IMAGE_SPEED = 96


def effect_segments(preset):
    return [s for s in preset.get("seg", []) if s.get("stop") != 0]


class Verbatim(unittest.TestCase):
    def test_same_preset_slots(self):
        self.assertEqual(sorted(FACTORY), sorted(PORT), "preset slots differ from the factory file")

    def test_toplevel_fields_are_factory_verbatim(self):
        for k, f in FACTORY.items():
            if not isinstance(f, dict) or not f:
                continue
            p = PORT[k]
            self.assertEqual({x: v for x, v in f.items() if x != "seg"},
                             {x: v for x, v in p.items() if x not in ("seg", *POWER)},
                             f"preset {k}: top-level fields differ from factory")

    def test_segments_are_factory_verbatim_except_fx_and_pal(self):
        for k, f in FACTORY.items():
            if not isinstance(f, dict) or not f:
                continue
            p = PORT[k]
            self.assertEqual(len(f["seg"]), len(p["seg"]), f"preset {k}: segment count differs")
            for n, (fs, ps) in enumerate(zip(f["seg"], p["seg"])):
                self.assertEqual({x: v for x, v in fs.items() if x not in TRANSLATED},
                                 {x: v for x, v in ps.items() if x not in TRANSLATED},
                                 f"preset {k} seg {n}: fields beyond fx/pal differ from factory")


class Power(unittest.TestCase):
    def test_every_listed_look_sets_power_and_its_configured_brightness(self):
        for path, (brightness, layouts) in FLEET.items():
            presets = json.load(open(os.path.join(HERE, "..", path)))
            looks = {k: p for k, p in presets.items() if p and k not in layouts}
            self.assertTrue(looks, path)
            for k, p in looks.items():
                self.assertEqual((p.get("on"), p.get("bri")), (True, brightness), f"{path} preset {k} ({p.get('n')})")

    def test_every_exoy_preset_turns_the_lamp_on_and_sets_no_brightness(self):
        # A preset without "bri" leaves the lamp's brightness as it is, and "on": true on a lamp that is off turns it
        # on at the brightness it had (WLED 16.0.1 json.cpp deserializeState, led.cpp toggleOnOff): a recall, a
        # remote button or a playlist step keeps what the remote, the app or Home Assistant set, 1 to 255. Without
        # "bri", "on": true is what switches an off lamp on: every look, test pattern and playlist carries it.
        presets = json.load(open(os.path.join(HERE, "..", EXOY)))
        self.assertEqual([f"{k} ({p.get('n')})" for k, p in presets.items()
                          if p and k != "250" and p.get("on") is not True], [])
        self.assertEqual([f"{k} ({p.get('n')})" for k, p in presets.items() if "bri" in p], [])
        # Nor does a segment dim its part of the lamp: every segment that is not deleted shows at full opacity.
        self.assertEqual([f"{k} segment {s.get('id')}" for k, p in presets.items() for s in effect_segments(p)
                          if s.get("bri", 255) != 255], [])


class Buttons(unittest.TestCase):
    """The listed non-cube preset sources define looks in slots 1–7.

    The Exoy source is converted to one lamp by its firmware repository.
    Operator: "fully integrate both into house modes etc. also on remotes".
    """

    # The Exoy file holds two lamps (X 0-29 the window lamp, from X 30 the kitchen lamp); each lamp's own controller
    # gets tycExoyWled's one-lamp conversion of it, which keeps the parts on X 0-29: the waves play there.
    FOLLOWERS = {"fleet/overlays/couch-presets.json": ("squid-arms-300x1.gif", 300, None),
                 "fleet/overlays/moon-presets.json": ("squid-arms-8x8.gif", 8, 8),
                 "fleet/overlays/glorb-links-presets.json": ("squid-arms-links-20x6.gif", 20, 6),
                 "fleet/overlays/glorb-rechts-presets.json": ("squid-arms-rechts-20x6.gif", 20, 6),
                 "fleet/overlays/exoy-presets.json": ("squid-arms-30x16.gif", 30, 16)}
    # Button 7 on the followers: the Moon and the GLORBs play their TycStation GIF there (operator, 2026-11-23: "THeme
    # of tycstation follfolws the website theme", "red blue"); the couch and the Exoys keep their own look.
    SEVEN = {"fleet/overlays/couch-presets.json": "DJ Light", "fleet/overlays/exoy-presets.json": "Edge Colorwaves"}

    @staticmethod
    def load(path):
        return json.load(open(os.path.join(HERE, "..", path)))

    def test_every_listed_source_has_looks_in_slots_1_to_7(self):
        for path in FLEET:
            presets = self.load(path)
            self.assertEqual([k for k in "1234567" if not presets.get(k)], [], path)

    def test_the_squid_slots_match_on_every_follower(self):
        curtain = self.load("curtain/presets.json")
        names = {k: curtain[k]["n"] for k in "123458"}
        self.assertTrue(all(name.startswith("Squid ") for name in names.values()), names)
        # The segment hatyc packages/squid.yaml sends: every field WLED reports for a segment.
        image = {"grp": 1, "spc": 0, "of": 0, "on": True, "frz": False, "bri": 255, "cct": 127, "set": 0,
                 "col": [[0, 0, 0], [0, 0, 0], [0, 0, 0]], "fx": 53, "sx": IMAGE_SPEED, "ix": 0, "pal": 0, "c1": 128,
                 "c2": 128,
                 "c3": 16, "sel": True, "rev": False, "mi": False, "o1": False, "o2": False, "o3": False, "si": 0,
                 "m12": 0, "bm": 0}
        for path, (gif, stop, stop_y) in self.FOLLOWERS.items():
            presets = self.load(path)
            waves = {"id": 0, "start": 0, "stop": stop, "n": gif, **image}
            if stop_y:
                waves |= {"startY": 0, "stopY": stop_y, "rY": False, "mY": False, "tp": False}
            # One TycStation file per lamp shape; the GLORBs' arm waves are one file per ball.
            tycstation = waves | {"n": f"tycstation-{stop}x{stop_y}.gif"}
            for k, name in names.items() | ({("7", "TycStation")} if path not in self.SEVEN else set()):
                self.assertEqual(presets[k]["n"], name, f"{path} preset {k}")
                self.assertEqual([s for s in presets[k]["seg"] if s.get("stop") != 0], [tycstation if k == "7" else waves],
                                 f"{path} preset {k}")
            if path in self.SEVEN:
                self.assertEqual(presets["7"]["n"], self.SEVEN[path], f"{path} preset 7")
                self.assertNotIn(53, [s.get("fx") for s in presets["7"]["seg"]], f"{path} preset 7 plays no GIF")

    def test_the_glorbs_keep_every_port_look_off_the_squid_buttons(self):
        moved = {"1": "19", "2": "20", "3": "18", "4": "15", "5": "16", "7": "17"}
        for side in ("links", "rechts"):
            fleet = self.load(f"fleet/overlays/glorb-{side}-presets.json")
            for k, look in PORT.items():
                self.assertEqual(fleet[moved.get(k, k)], {field: val for field, val in look.items() if field != "bri"}, f"{side}: port preset {k}")
            self.assertEqual(sorted(fleet, key=int),
                             sorted(set(PORT) - set(moved) | set(moved.values()) | set("12345678"), key=int), side)

    def test_the_two_glorbs_presets_differ_only_in_the_arm_wave_file(self):
        # One file per ball since 2026-11-25 (the colour turns opposite ways); every other field stays one set.
        links, rechts = (json.dumps(self.load(f"fleet/overlays/glorb-{side}-presets.json")) for side in ("links", "rechts"))
        self.assertIn("squid-arms-links-20x6.gif", links)
        self.assertEqual(links.replace("squid-arms-links-20x6.gif", "squid-arms-rechts-20x6.gif"), rechts)


class Themes(unittest.TestCase):
    """The listed non-cube sources define slots 6 and 7 for the curtain’s themes. Operator, 2026-11-30: "no living room light scenes all devices should match"."""

    @staticmethod
    def looks(path, slot):
        preset = json.load(open(os.path.join(HERE, "..", path)))[slot]
        return [(s["fx"], s["pal"], s["sx"]) for s in effect_segments(preset)]

    def test_every_listed_gif_preset_sets_the_image_speed(self):
        for path in FLEET:
            for k, p in json.load(open(os.path.join(HERE, "..", path))).items():
                self.assertEqual([s["sx"] for s in effect_segments(p) if s["fx"] == 53 and s["sx"] != IMAGE_SPEED], [],
                                 f"{path} preset {k}")

    def test_slot_6_runs_on_the_curtains_palette(self):
        (_, ocean, _), = self.looks("curtain/presets.json", "6")
        self.assertEqual(ocean, 9)  # WLED's Ocean
        for path in ("fleet/overlays/moon-presets.json", "fleet/overlays/glorb-links-presets.json",
                     "fleet/overlays/glorb-rechts-presets.json", EXOY):
            self.assertEqual({pal for _, pal, _ in self.looks(path, "6")}, {ocean}, path)

    def test_curtain_ocean_segment_opacity_balances_the_gifs(self):
        presets = json.load(open(os.path.join(HERE, "..", "curtain", "presets.json")))
        for slot, preset in presets.items():
            if not preset:
                continue
            want = 45 if slot == "6" else 255
            self.assertEqual([s["bri"] for s in effect_segments(preset)], [want], f"curtain preset {slot}")

    def test_the_exoys_slot_7_runs_on_the_tycstation_palette(self):
        # The usermod palette "TycStation 0" is ID 255 on every lamp (usermods/tycstation_fx/README.md).
        self.assertEqual({pal for _, pal, _ in self.looks(EXOY, "7")}, {255})

    def test_the_slowed_stock_looks(self):
        # 0.8 of the pace each look had: Twinklefox ticks every 22 + (100 - speed) / 2 ms (100 -> 88: 22 -> 28),
        # Colorwaves steps by 10 + speed (60 -> 46: 70 -> 56), DJ Light ticks every (256 - speed) / 2 ms
        # (128 -> 96: 64 -> 80), WLED 16.0.1 FX.cpp.
        self.assertEqual(self.looks(EXOY, "6"), [(80, 9, 88)] * 2)
        self.assertEqual(self.looks(EXOY, "7"), [(67, 255, 46)] * 2)
        for slot in "67":
            self.assertEqual(self.looks("fleet/overlays/couch-presets.json", slot), [(159, 0, 96)] * 3)

    def test_the_glorbs_hiphotic_runs_at_0_8_of_the_factory_pace_on_slot_6(self):
        # Hiphotic advances ((speed >> 6) + 1) x (custom3 + 4) / 20 a frame (glorb/usermod/glorb_fx/glorb_fx.cpp):
        # custom3 16 is the factory's pace, 12 is 0.8 of it. The factory looks keep 16.
        def pace(seg):
            return ((seg["sx"] >> 6) + 1) * (seg["c3"] + 4) / 20
        for path in ("fleet/overlays/glorb-links-presets.json", "fleet/overlays/glorb-rechts-presets.json"):
            presets = json.load(open(os.path.join(HERE, "..", path)))
            ocean, = [s for s in effect_segments(presets["6"]) if s["fx"] == 220]
            factory, = [s for s in effect_segments(presets["20"]) if s["fx"] == 220]
            self.assertEqual(factory["c3"], 16, path)
            self.assertAlmostEqual(pace(ocean) / pace(factory), 0.8, msg=path)

class Playlists(unittest.TestCase):
    """A playlist step whose preset does not exist changes nothing: the lamp keeps the look before for the step's
    time and reports error 12 (WLED 16.0.1 presets.cpp, handlePresets)."""

    def test_every_playlist_step_names_a_preset_of_the_same_file(self):
        for path in FLEET:
            presets = json.load(open(os.path.join(HERE, "..", path)))
            for k, p in presets.items():
                for step in p.get("playlist", {}).get("ps", []):
                    self.assertTrue(presets.get(str(step)), f"{path} playlist {k} step {step}")


class Effects(unittest.TestCase):
    def test_presets_only_use_effects_the_map_names(self):
        # effects.json is what install asserts against /json/eff; if a preset uses an fx that is
        # not in it, a WLED renumbering could point that preset at a stock effect unnoticed
        effects = json.load(open(os.path.join(HERE, "..", "glorb", "wled16-port", "effects.json")))
        known = {int(k) for k in effects}
        used = {s["fx"] for p in PORT.values() if isinstance(p, dict) for s in effect_segments(p)}
        self.assertEqual(used, known, "presets.json and effects.json disagree about the effect IDs")

    def test_every_preset_runs_the_effect_its_name_promises(self):
        # injectivity alone lets two effect IDs swap and stay green; the factory names every preset
        # "<Effect> - <Palette>", so the ID must resolve to that effect by name
        effects = json.load(open(os.path.join(HERE, "..", "glorb", "wled16-port", "effects.json")))
        for k, p in PORT.items():
            if not isinstance(p, dict) or not p:
                continue
            for s in effect_segments(p):
                self.assertEqual(effects[str(s["fx"])], p["n"].split(" - ")[0],
                                 f"preset {k} ({p['n']}) points fx {s['fx']} at the wrong effect")


class Translation(unittest.TestCase):
    def test_fx_translation_is_one_to_one(self):
        # each fork effect must map to exactly one port effect, and no two fork effects may collide
        fwd = {}
        for k, f in FACTORY.items():
            if not isinstance(f, dict) or not f:
                continue
            for fs, ps in zip(effect_segments(f), effect_segments(PORT[k])):
                fwd.setdefault(fs["fx"], set()).add(ps["fx"])
        for fx, ports in fwd.items():
            self.assertEqual(len(ports), 1, f"fork fx {fx} maps to several port effects {sorted(ports)}")
        port_ids = [next(iter(v)) for v in fwd.values()]
        self.assertEqual(len(port_ids), len(set(port_ids)), "two fork effects map to the same port effect")

    def test_pal_translation_follows_the_palette_plan(self):
        # factory built-in ID -> the verbatim custom slot mkpalettes ships for it
        slot_for = {pid: mk.custom_id(slot) for slot, pid in mk.PLAN.items()}
        for k, f in FACTORY.items():
            if not isinstance(f, dict) or not f:
                continue
            for fs, ps in zip(effect_segments(f), effect_segments(PORT[k])):
                self.assertEqual(ps["pal"], slot_for[fs["pal"]],
                                 f"preset {k}: factory palette {fs['pal']} should map to custom "
                                 f"{slot_for[fs['pal']]}, found {ps['pal']}")


class EmptyChecks(LampCase):
    def test_empty_effect_map_is_refused(self):
        path = os.path.join(self.dir, "effects.json")
        with open(path, "w") as stream:
            json.dump({}, stream)
        with wired(self.moon()), self.assertRaisesRegex(ValueError, "empty effect map"):
            wledlab.effect_id_mismatches("lamp", path)

    def test_empty_presets_are_refused(self):
        with self.assertRaisesRegex(SystemExit, "no testable presets"):
            self.install(self.moon(), {"0": {}})


if __name__ == "__main__":
    unittest.main()
