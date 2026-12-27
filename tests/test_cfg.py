"""install --cfg: the /json/cfg body and its read-back check.

Unpatched WLED 16.0.1 clears paired ESP-NOW remotes on a /json/cfg write without an "nw" block
(cfg.cpp runs linked_remotes.clear() before the null check, since PR 4654). The payload
builder carries the lamp's own espnow flag and remote list; fleet images also carry the partial-config fix.
The read-back check reports
every override the lamp did not take.
"""
import copy
import glob
import json
import os
import re
import sys
import unittest
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "fleet"))
import check_colour_contract  # noqa: E402
import wledlab  # noqa: E402

OVERRIDES = {"light": {"gc": {"bri": 1.0, "col": 1.0, "val": 1.0}}, "hw": {"led": {"maxpwr": 2800, "fps": 42}},
             "ota": {"same-subnet": False}}
LAMP = {"nw": {"espnow": True, "linked_remote": ["00005e00530a"], "ins": [{"ssid": "example"}]},
        "light": {"gc": {"bri": 1, "col": 2.8, "val": 2.8}}, "hw": {"led": {"maxpwr": 3000, "fps": 42}}}


class CfgPayload(unittest.TestCase):
    def test_carries_the_lamps_remotes(self):
        body = wledlab.cfg_payload(OVERRIDES, LAMP)
        self.assertEqual(body["nw"], {"espnow": True, "linked_remote": ["00005e00530a"]})
        self.assertEqual(body["light"], OVERRIDES["light"])

    def test_explicit_nw_in_overrides_wins(self):
        body = wledlab.cfg_payload({**OVERRIDES, "nw": {"espnow": False}}, LAMP)
        self.assertEqual(body["nw"], {"espnow": False})

    def test_a_usermod_override_keeps_every_usermod_block_of_the_lamp(self):
        # A /json/cfg write with "um" runs every usermod's readFromConfig(); syslog_events.cpp reads a missing host,
        # port or hostname as its default. The GLORB overrides set AudioReactive's squelch only.
        lamp = json.loads(json.dumps(LAMP))
        lamp["um"] = {
            "AudioReactive": {"enabled": True, "digitalmic": {"type": 5, "pin": [11, 12, 10, -1]},
                              "config": {"squelch": 0, "gain": 60, "AGC": 1}, "dynamics": {"limiter": True}},
            "Syslog": {"enabled": True, "host": "192.0.2.41", "port": 1515, "hostname": "tycglorblinks",
                       "heartbeat-min": 60, "heap-low-kb": 20}}
        _, overrides = wledlab.cfg_requirements(json.loads((Path(ROOT) / "glorb/wled16-port/cfg-overrides.json").read_text()))
        self.assertIn("um", overrides)
        body = wledlab.cfg_payload(overrides, lamp)
        self.assertEqual(set(body["um"]), set(lamp["um"]))
        self.assertEqual(body["um"]["Syslog"], lamp["um"]["Syslog"])
        want = json.loads(json.dumps(lamp["um"]["AudioReactive"]))
        want["config"]["squelch"] = overrides["um"]["AudioReactive"]["config"]["squelch"]
        self.assertEqual(body["um"]["AudioReactive"], want)
        self.assertEqual(wledlab.cfg_unapplied(overrides, {**lamp, "um": body["um"], "light": overrides["light"],
                                                          "hw": overrides["hw"], "ota": overrides["ota"],
                                                          "if": overrides["if"]}), [])

    def test_an_overrides_conditions_name_top_level_info_keys(self):
        # The GLORB's ("gamma", from glorb-source-gamma.patch) and the Exoys' ("exoy_output", from the Exoy image) are
        # top-level /json/info keys; the condition block never goes to the lamp.
        for path, key, value in (("glorb/wled16-port/cfg-overrides.json", "gamma", "source-0.14.4"),
                                 ("fleet/overlays/exoy-links-domraem.json", "exoy_output", "original-direct"),
                                 ("fleet/overlays/exoy-rechts-domraem.json", "exoy_output", "original-direct")):
            with self.subTest(path=path):
                needs, body = wledlab.cfg_requirements(json.loads((Path(ROOT) / path).read_text()))
                self.assertEqual(needs, {key: value})
                self.assertNotIn("wledlab", body)
        self.assertEqual(wledlab.cfg_requirements({"id": {"name": "TycMoon"}}), ({}, {"id": {"name": "TycMoon"}}))

    def test_no_usermod_block_goes_out_without_a_usermod_override(self):
        self.assertNotIn("um", wledlab.cfg_payload(OVERRIDES, {**LAMP, "um": {"Syslog": {"host": "192.0.2.41"}}}))

    def test_matrix_null_is_stripped_from_json_cfg_payload(self):
        self.assertEqual(wledlab.cfg_payload({"hw": {"led": {"matrix": None}}}, LAMP), {})
        body = wledlab.cfg_payload({"hw": {"led": {"matrix": None, "total": 80}}}, LAMP)
        self.assertNotIn("matrix", body["hw"]["led"])
        self.assertEqual(body["hw"]["led"]["total"], 80)
        self.assertEqual(body["nw"], {"espnow": True, "linked_remote": ["00005e00530a"]})


class CfgUnapplied(unittest.TestCase):
    def test_all_applied(self):
        after = {"light": {"gc": {"bri": 1, "col": 1, "val": 1}, "tr": {"dur": 7}},
                 "hw": {"led": {"maxpwr": 2800, "fps": 42, "total": 120}}, "ota": {"same-subnet": False}}
        self.assertEqual(wledlab.cfg_unapplied(OVERRIDES, after), [])

    def test_matrix_null_matches_absent_and_flags_present_matrix(self):
        want = {"hw": {"led": {"matrix": None}}}
        self.assertEqual(wledlab.cfg_unapplied(want, {"hw": {"led": {"total": 80}}}), [])
        self.assertEqual(wledlab.cfg_unapplied(want, {"hw": {"led": {"matrix": {"mpc": 2}}}}),
                         ['hw.led.matrix: wanted null, lamp has {"mpc": 2}'])

    def test_changed_and_absent_paths_are_reported(self):
        after = {"light": {"gc": {"bri": 1, "col": 2.8, "val": 1}}, "hw": {"led": {"fps": 42}}, "ota": {"same-subnet": False}}
        self.assertEqual(wledlab.cfg_unapplied(OVERRIDES, after),
                         ["light.gc.col: wanted 1.0, lamp has 2.8", "hw.led.maxpwr: wanted 2800, lamp has <absent>"])


class FakeConformance(unittest.TestCase):
    def lamps(self):
        from test_install import Lamp
        from wled16 import Wled16
        return (Lamp(), Wled16({}, pin="", ota_lock=False))

    def test_identity_strings_use_the_firmware_byte_buffer(self):
        # v16.0.1 cfg.cpp:43-44,55-58: strlcpy into 33 bytes, including the NUL terminator.
        for lamp in self.lamps():
            for key in ("mdns", "name", "inv"):
                for requested, expected in (("T" * 33, "T" * 32), ("é" * 17, "é" * 16),
                                            ("TycTest", "TycTest"), ("Tyc\0ignored", "Tyc")):
                    with self.subTest(lamp=type(lamp).__name__, key=key, requested=requested):
                        lamp.post("lamp.invalid", "/json/cfg", {"id": {key: requested}})
                        actual = lamp.get("lamp.invalid", "/json/cfg")
                        self.assertEqual(actual["id"][key], expected)
                        self.assertEqual(bool(wledlab.cfg_unapplied({"id": {key: requested}}, actual)), requested != expected)

    def test_segment_gaps_deletions_and_followup_allocations_use_internal_slots(self):
        # v16.0.1 json.cpp:72-83 appends at the next internal index; :487 and FX_fcn.cpp:1884-1895 purge in batches.
        from test_flash import BootingLamp, segment
        from test_install import Lamp
        from wled16 import Wled16
        writes = ([{"id": 2, "start": 0, "stop": 8, "fx": 0}], [{"id": 1, "stop": 0}],
                  [{"id": 4, "start": 0, "stop": 8, "fx": 2}], [{"id": 1, "start": 0, "stop": 8, "fx": 1}],
                  [{"id": 6, "start": 0, "stop": 8, "fx": 3}], [{"id": 1, "stop": 0}, {"id": 2, "stop": 0}],
                  [{"id": 9, "start": 0, "stop": 8, "fx": 4}])
        expected = ([0, 1], [0], [0, 2], [0, 1, 2], [0, 1, 2, 3], [0, 1], [0, 1, 2])
        presets = {str(n): {"seg": fields} for n, fields in enumerate(writes, 1)}
        for recalled in (False, True):
            install = Lamp()
            install.files["/presets.json"] = json.dumps(presets).encode()
            flash = BootingLamp({"on": True, "bri": 200, "ps": -1, "pl": -1, "seg": [segment(0)]}, presets)
            current = Wled16(presets, pin="", ota_lock=False)
            for lamp in (install, flash, current):
                for number, (fields, ids) in enumerate(zip(writes, expected), 1):
                    with self.subTest(lamp=type(lamp).__name__, recalled=recalled, step=number):
                        lamp.post("lamp.invalid", "/json/state", {"ps": number} if recalled else {"seg": fields})
                        state = lamp.get("lamp.invalid", "/json/state")
                        self.assertEqual([seg["id"] for seg in state["seg"]], ids)
                        if number >= 6:
                            self.assertEqual(state["seg"][1]["fx"], 3)

    def test_gamma_switches_read_back_as_the_exponent(self):
        # v16.0.1 cfg.cpp:521-534 parses switches/exponent; :1073-1076 serializes 1 or val.
        cases = (({"col": 1.7, "bri": 2.4, "val": 2.8}, {"col": 2.8, "bri": 2.8, "val": 2.8}),
                 ({"col": 1, "bri": 1, "val": 1.7}, {"col": 1, "bri": 1, "val": 1.7}),
                 ({"col": 2, "bri": 2, "val": 0.1}, {"col": 0.1, "bri": 0.1, "val": 0.1}),
                 ({"col": 2, "bri": 2, "val": 3}, {"col": 3, "bri": 3, "val": 3}),
                 ({"col": 2, "bri": 2, "val": 0.09}, {"col": 1, "bri": 1, "val": 1}),
                 ({"col": 2, "bri": 2, "val": 3.01}, {"col": 1, "bri": 1, "val": 1}))
        for lamp in self.lamps():
            for partial_config in (False, True):
                lamp.partial_config = partial_config
                for request, expected in cases:
                    with self.subTest(lamp=type(lamp).__name__, patched=partial_config, request=request):
                        lamp.cfg["light"] = {"gc": {"col": 2.8, "bri": 1, "val": 2.8}}
                        lamp.post("lamp.invalid", "/json/cfg", {"light": {"gc": request}})
                        self.assertEqual(lamp.get("lamp.invalid", "/json/cfg")["light"]["gc"], expected)

    def test_stock_and_fleet_omission_defaults_are_explicit(self):
        # cfg.cpp:65-82,521-534; 5885-partial-config.patch:5-13,32-42 preserves omitted remotes/switches.
        for lamp in self.lamps():
            for partial_config in (False, True):
                for request in ({"id": {"name": "TycTest"}}, {"light": {"gc": {"val": 1.7}}}):
                    with self.subTest(lamp=type(lamp).__name__, patched=partial_config, request=request):
                        lamp.partial_config = partial_config
                        lamp.cfg["light"] = {"gc": {"col": 1, "bri": 2.8, "val": 2.8}}
                        lamp.cfg["nw"]["linked_remote"] = ["00005e00530a"]
                        lamp.post("lamp.invalid", "/json/cfg", request)
                        after = lamp.get("lamp.invalid", "/json/cfg")
                        value = 1.7 if "light" in request else 2.8
                        self.assertEqual(after["light"]["gc"], {"col": 1 if partial_config else value,
                                                               "bri": value if partial_config else 1, "val": value})
                        self.assertEqual(after["nw"]["linked_remote"], ["00005e00530a"] if partial_config else [])

    def test_recall_updates_named_segments_and_preserves_the_others(self):
        # v16.0.1 presets.cpp:196-201 calls json.cpp:378-383,462-489; :72-85,184-191 update/delete by ID.
        from test_flash import BootingLamp, segment
        from test_install import Lamp
        from wled16 import Wled16, segment as full_segment
        presets = {"1": {"on": False, "bri": 25, "seg": [{"id": 0, "sx": 64}]},
                   "2": {"seg": [{"id": 1, "stop": 0}]}}
        initial = {"on": True, "bri": 200, "ps": -1, "pl": -1,
                   "seg": [segment(0), segment(2, id=1)]}
        install = Lamp()
        install.state = copy.deepcopy(initial)
        install.files["/presets.json"] = json.dumps(presets).encode()
        flash = BootingLamp(initial, presets)
        current = Wled16(presets, pin="", ota_lock=False)
        current.segs = [full_segment(fx=0), full_segment(fx=2)]
        for lamp in (install, flash, current):
            with self.subTest(lamp=type(lamp).__name__):
                lamp.post("lamp.invalid", "/json/state", {"ps": 1})
                state = lamp.get("lamp.invalid", "/json/state")
                self.assertEqual([seg["id"] for seg in state["seg"]], [0, 1])
                self.assertEqual((state["on"], state["bri"], state["ps"]), (False, 25, 1))
                self.assertEqual((state["seg"][0]["sx"], state["seg"][0]["fx"], state["seg"][1]["fx"]), (64, 0, 2))
                lamp.post("lamp.invalid", "/json/state", {"ps": 2})
                state = lamp.get("lamp.invalid", "/json/state")
                self.assertEqual([seg["id"] for seg in state["seg"]], [0])
                self.assertEqual((state["on"], state["bri"], state["seg"][0]["sx"]), (False, 25, 64))


# One Exoy ONE lamp per controller since 2026-11-18.
DODECA = {"fleet/overlays/exoy-links-domraem.json": "TycDodecaLinks",
          "fleet/overlays/exoy-rechts-domraem.json": "TycDodecaRechts"}
CURTAIN = "curtain/h70b5-gledopto.json"


def without(cfg, keys):
    """The cfg without these dotted keys, and without a block they leave empty."""
    out = json.loads(json.dumps(cfg))
    for key in keys:
        *blocks, leaf = key.split(".")
        nodes = [out]
        for block in blocks:
            nodes.append(nodes[-1].get(block, {}))
        nodes[-1].pop(leaf, None)
        for node, block in zip(nodes[-2::-1], blocks[::-1]):
            if node.get(block) == {}:
                del node[block]
    return out


class Overlays(unittest.TestCase):
    """Every `install --cfg` overlay: the curtain's and fleet/overlays/*.json (fleet/README.md, Flash and Spares)."""

    def load(self, path):
        with open(os.path.join(ROOT, path)) as f:
            return json.load(f)

    def overlays(self):
        # One that sets only the lamp's name and mDNS name (the GLORBs'), or those and the gamma and realtime keys of its
        # family's row in fleet/colour-contract.json (the Moon's), writes nothing a rule here reads: its syslog host is
        # the mDNS name, as the syslog usermod's empty hostname takes it.
        found = sorted(os.path.relpath(p, ROOT) for p in glob.glob(os.path.join(ROOT, "fleet", "overlays", "*.json"))
                       if not p.endswith("-presets.json"))
        self.assertTrue(found, "no overlay in fleet/overlays")
        cfgs = [(path, self.load(path)) for path in [CURTAIN, *found]]
        return [(path, cfg) for path, cfg in cfgs
                if without(cfg, check_colour_contract.KEYS)
                != {"id": {key: value for key, value in cfg.get("id", {}).items() if key in ("name", "mdns")}}]

    def test_syslog_host_is_the_mdns_name_and_ota_crosses_subnets(self):
        # An overlay that sets the lamp's identity names its mDNS name and the same syslog host.
        # tycpve's flash uploads from another subnet, and WLED refuses that upload while same-subnet is true.
        for path, cfg in self.overlays():
            if "id" in cfg:
                self.assertEqual(cfg["um"]["Syslog"]["hostname"], cfg["id"]["mdns"], path)
            self.assertIs(cfg.get("ota", {}).get("same-subnet"), False, path)

    def test_exoy_overlays_configure_a_6000_ma_or_lower_estimator_limit(self):
        # 6000 mA per lamp at 55 mA per LED is the limit of 2026-11-18 (480 LEDs on one supply, fleet/README.md). WLED
        # 16.0.1 scales its estimate by the LED current (255: its 12 mA WS2815 model), and a global limit above 0 takes
        # the place of the per-output ones. Bounds: a lower limit or a higher LED current passes; none (0), a higher
        # limit, a lower LED current and 255 do not.
        for path in DODECA:
            led = self.load(path)["hw"]["led"]
            self.assertLessEqual(led["maxpwr"], 6000, path)
            for output in led["ins"]:
                self.assertTrue(0 < output["maxpwr"] <= 6000, (path, output["maxpwr"]))
                self.assertTrue(55 <= output["ledma"] < 255, (path, output["ledma"]))

    def test_every_dodeca_hands_its_engine_the_master_brightness(self):
        # tyclab/tycExoyWled's original output stage takes WLED's output brightness, scaledBri(getBrightness()), into
        # the Exoy engine 1:1 from 60 to 255 (the original app's slider range). That is the master brightness only with
        # brightness gamma off ("gc" "bri" 1: WLED 16.0.1 cfg.cpp sets gammaCorrectBri for any other value) and the
        # brightness multiplier at 100 %; the colour gamma (col, val 2.8) stays for the stock looks.
        for path in DODECA:
            light = self.load(path)["light"]
            self.assertEqual(light.get("scale-bri"), 100, path)
            self.assertEqual(light["gc"], {"bri": 1, "col": 2.8, "val": 2.8}, path)

    def test_every_output_an_overlay_writes_limits_its_current(self):
        # WLED 16.0.1 (bus_manager.cpp): an LED current of 0 turns an output's limiter off, and a global limit above 0
        # takes the place of the per-output ones. So each output has an LED current above 0 and a limit above 0, its
        # own or the global one.
        for path, cfg in self.overlays():
            led = cfg.get("hw", {}).get("led", {})
            for output in led.get("ins", []):
                self.assertTrue(output["ledma"] > 0 and max(led["maxpwr"], output["maxpwr"]) > 0, (path, output))

    def test_examined_overlays_and_boot_presets_do_not_request_power_on(self):
        # Operator, 2026-11-19, on a lamp lit after a power cut: "if we have power outage this happens and this an
        # antipatern". These overlays request boot-off and no boot preset requests on: the couch's 250 says
        # off, the Exoys' 250 is their calm cycle without "on", which stays dark until someone switches the lamp on
        # (playlist.cpp handlePlaylist returns while bri is 0) and then shows its first look, not one plain colour.
        boot_presets = {"fleet/overlays/couch-domraem.json": "fleet/overlays/couch-presets.json",
                        **{path: "fleet/overlays/exoy-presets.json" for path in DODECA}}
        # The cube's overlay holds its boot state and its OTA switch; outputs and presets come from tyclab/tycHyperWled.
        for path, cfg in self.overlays():
            start = cfg.get("def", {})
            self.assertIs(start.get("on"), False, path)
            if start.get("ps"):
                preset = json.load(open(os.path.join(ROOT, boot_presets[path])))[str(start["ps"])]
                self.assertIsNot(preset.get("on"), True, f"{path} boot preset {start['ps']}")

    def test_every_overlay_that_writes_nw_pairs_the_same_three_remotes_with_espnow_on(self):
        # Which lamps carry the remotes in their overlay is a fact of the hardware; no pairing list lives here.
        overlays = dict(self.overlays())
        paths = [path for path in sorted(overlays) if "nw" in overlays[path]]
        self.assertEqual(paths, ["fleet/overlays/couch-domraem.json", "fleet/overlays/cube-gl015.json",
                                 "fleet/overlays/exoy-links-domraem.json", "fleet/overlays/exoy-rechts-domraem.json"])
        remotes = overlays[paths[0]]["nw"]["linked_remote"]
        self.assertEqual(len(set(remotes)), 3)
        self.assertTrue(all(re.fullmatch("[0-9a-f]{12}", remote) for remote in remotes), paths[0])
        for path in paths:
            self.assertEqual(overlays[path]["nw"], {"espnow": True, "linked_remote": remotes}, path)


if __name__ == "__main__":
    unittest.main()
