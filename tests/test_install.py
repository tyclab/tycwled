"""install: extra files, the liveview check on animated GIFs, and the look put back afterwards."""
import copy
from contextlib import redirect_stdout
import io
import json
import os
import sys
import tempfile
import unittest
import urllib.parse
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import wledlab  # noqa: E402
from wled16 import config_after, recall_fields, segment_fields  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def segment(fx, name=""):
    return {"id": 0, "start": 0, "stop": 68, "on": True, "fx": fx, "sx": 128, "ix": 0, "pal": 0, "bri": 255, "n": name}


class Lamp:
    """A controller that stores uploads, recalls presets and plays a GIF only when it holds the file. As WLED 16.0.1
    does (json.cpp, led.cpp, presets.cpp, playlist.cpp): "ps" names the preset shown unchanged, a segment write clears
    it unless "pd" names it, and "transition" stays as the lamp's setting while "tt" applies once. A preset that holds
    a playlist starts it: the lamp reports its id as "pl" and shows the playlist's first entry. Recalling a preset or
    writing a segment with an effect ends a running playlist. A segment write sets the fields it names on the segment
    with its id; one with "stop": 0 ends that segment, and one for a segment the lamp lacks makes it only with a "stop"
    above 0 (json.cpp deserializeSegment, FX_fcn.cpp setGeometry). The editor deletes a file (wled_server.cpp /edit).

    The Image effect as WLED 16.0.1 runs it (wled.cpp, FX_fcn.cpp, image_loader.cpp, AnimatedGIF 1.4.7 on littlefs):
    the lamp draws while it is on, or once after a write that changed the state; a new effect resets the segment and
    ends the playback; a draw of the Image effect opens its file when the segment's name differs from the open one and
    otherwise reads on through the open handle. A file replaced under that handle keeps its old bytes for it, while
    the decoder's size comes from the path: at the old end it reads short, fails, and the segment stands still until
    its name changes or it is reset."""

    def __init__(self, partial_config=True):
        self.partial_config = partial_config
        self.inactive_segments = {}
        self.files, self.calls, self.frozen, self.deaf, self.stuck, self.drops, self.mute = {}, [], False, False, False, 0, 0
        self.live_stream, self.restarts, self.nameless = False, 0, False
        # The Image effect's open file: its name, the bytes its handle reads, and whether decoding has failed. Also
        # a house rule that switches the lamp off again whenever something switches it on.
        self.decoder, self.switched_off_again = None, False
        # A house rule that recalls a look of its own right after a recall: (the preset recalled, the preset it sets).
        self.intrusions = []
        self.state = {"on": True, "bri": 100, "ps": -1, "pl": -1, "transition": 7, "seg": [segment(191)]}
        # /json/cfg as tycdodeca serves it, cut to what the tests read (cfg.cpp serializeConfig).
        self.cfg = {"id": {"mdns": "tycdodeca", "name": "Exoy"}, "nw": {"espnow": True, "linked_remote": ["00005e00530a"]},
                    "ota": {"lock": True, "lock-wifi": True, "aota": False, "same-subnet": True}, "wifi": {"sleep": False},
                    "def": {"ps": 0, "on": False, "bri": 128}, "light": {"gc": {"col": 2.2, "bri": 1, "val": 2.2}},
                    "hw": {"led": {"total": 960, "maxpwr": 0, "ins": [{"start": 0, "len": 480, "pin": [16], "maxpwr": 5000, "ledma": 55},
                                                                    {"start": 480, "len": 480, "pin": [12], "maxpwr": 5500, "ledma": 55}]}}}
        # What the radio and the network run with: taken from the stored cfg only when the lamp connects (wled.cpp
        # initConnection, initInterfaces), so after a restart.
        self.running = self.connect_settings()

    def connect_settings(self):
        return {".".join(path): wledlab._connect_value(self.cfg, path) for path in wledlab.CONNECT_ONLY}

    def upload(self, host, name, path, timeout=30):
        self.calls.append(("upload", name))
        raw = open(path, "rb").read()
        if name == "/presets.json" and self.drops:
            # The connection drops part-way (curl exit 52): the lamp keeps what had arrived, a cut-off file.
            self.drops -= 1
            self.files[name] = raw[:len(raw) // 3]
            raise RuntimeError(f"upload {path} -> lamp{name}: curl exit 52")
        self.files[name] = raw
        if name == "/presets.json" and self.mute:
            # The whole file is written and the connection closes without an answer (tycdodeca, 2026-11-11).
            self.mute -= 1
            raise RuntimeError(f"upload {path} -> lamp{name}: curl exit 52")
        return "ok"

    def readback(self, host, name, timeout=10, attempts=4):
        if name not in self.files:
            raise FileNotFoundError(name)
        return self.files[name]

    def read_file(self, host, name, timeout=10):
        return self.files.get(name)

    def settings_request(self, host, path, fields=None):
        if path.startswith("/edit?"):
            # This lamp's file system takes writes without the PIN, as its uploads do.
            name = urllib.parse.parse_qs(path.split("?", 1)[1])["path"][0]
            self.calls.append(("delete", name))
            return 200 if self.files.pop(name, None) is not None else 404
        if path == "/settings/2D":
            self.calls.append(("2d", dict(fields or {})))
            if not getattr(self, "open", False):
                return 401
            if getattr(self, "refuses_2d", False):
                return 500
            if fields and fields.get("SOMP") == "0" and not getattr(self, "ignores_2d", False):
                (self.cfg.get("hw") or {}).get("led", {}).pop("matrix", None)
            return 200
        # set.cpp handleSettingsSet, security page: the PIN opens the settings; the four OTA switches are taken
        # with the OTA password, each on when its field is sent.
        self.calls.append(("sec", sorted(fields or {})))
        if fields and fields.get("PIN") == PIN and "OP" not in fields:
            self.open = True
        if not getattr(self, "open", False):
            return 401
        if fields and fields.get("OP") == OTA_PASSWORD:
            self.cfg["ota"].update({key: field in fields for key, field in wledlab.OTA_SWITCHES.items()})
        return 200

    def get(self, host, path):
        if path.startswith("/edit?"):  # the editor's listing (wled_server.cpp, func=list)
            return [{"name": name[1:], "type": "file", "size": len(raw)} for name, raw in self.files.items()]
        if path == "/json/info":
            # A file system with room for any of these files beside its old copy (json.cpp: bytes / 1000).
            info = {"ver": "16.0.1", "leds": {}, "live": self.live_stream,
                    "fs": {"u": sum(map(len, self.files.values())) // 1000, "t": 983}}
            info |= {"gamma": self.gamma} if getattr(self, "gamma", None) else {}
            return info | ({"exoy_output": self.exoy_output} if getattr(self, "exoy_output", None) else {})
        if path == "/json/cfg":
            return json.loads(json.dumps(self.cfg, ensure_ascii=False).encode("utf-8", "surrogateescape"))
        state = copy.deepcopy(self.state)
        state["seg"] = [{k: v for k, v in seg.items() if k != "n" or v} for seg in state["seg"]]
        return state

    def post(self, host, path, body):
        self.calls.append(("post", copy.deepcopy(body)))
        if path == "/json/cfg":
            self.cfg = config_after(self.cfg, body, self.partial_config)
        elif body.get("rb"):
            # A restart: the lamp connects with what its cfg holds, boots into its "def" state with no preset and
            # forgets the settings PIN's session.
            self.restarts += 1
            self.inactive_segments.clear()
            self.running, self.open = self.connect_settings(), False
            boot = self.cfg["def"]
            self.state = {"on": boot["on"], "bri": boot["bri"], "ps": -1, "pl": -1, "transition": 7, "seg": [segment(0)]}
        elif "ps" in body:
            changed = self.look()
            presets = json.loads(self.files["/presets.json"])
            preset, playlist = presets[str(body["ps"])], -1
            self.state.update(on=body.get("on", self.state["on"]), bri=body.get("bri", self.state["bri"]))
            if "playlist" in preset and not self.stuck:
                playlist, preset = body["ps"], presets[str(preset["playlist"]["ps"][0])]
            recall_fields(self.state, preset, self.inactive_segments, lambda: segment(0))
            if any(key in preset for key in ("seg", "on", "bri")):
                self.state["ps"] = body["ps"] if playlist < 0 else presets[str(playlist)]["playlist"]["ps"][0]
            self.state["pl"] = playlist
            self.drew(changed)
            if self.intrusions and self.intrusions[0][0] == body["ps"]:
                self.post(host, path, {"ps": self.intrusions.pop(0)[1]})
                del self.calls[-1]  # not a call of the tool
        elif "seg" in body and not self.deaf:
            changed = self.look()
            if any("fx" in seg for seg in body["seg"]):
                self.state["pl"] = -1
            segment_fields(self.state, body["seg"], self.inactive_segments, lambda: segment(0),
                           untaken={"n"} if self.nameless else ())
            self.state.update(on=body.get("on", self.state["on"]), bri=body.get("bri", self.state["bri"]),
                              ps=body.get("pd", -1), transition=body.get("transition", self.state["transition"]))
            self.drew(changed)

    def look(self):
        return copy.deepcopy((self.state["on"], self.state["bri"], [seg.get("fx") for seg in self.state["seg"]]))

    def drew(self, before):
        """After a write: a house rule may switch the lamp off again; the lamp draws if it is on or the write changed
        its power, brightness or an effect (stateUpdated triggers a draw)."""
        if self.switched_off_again and self.state["on"]:
            self.state["on"] = False
        if self.state["on"] or self.look() != before:
            self.draw()

    def draw(self):
        seg = self.state["seg"][0] if self.state["seg"] else {}
        if seg.get("fx") != 53:  # FX_MODE_IMAGE (FX.h)
            self.decoder = None
            return
        name = "/" + seg.get("n", "")
        if self.decoder is None or self.decoder["name"] != name:
            self.decoder = {"name": name, "bytes": self.files.get(name, b""), "failed": False}
        elif len(self.files.get(name, b"")) != len(self.decoder["bytes"]):
            self.decoder["failed"] = True

    def live(self, host, seconds):
        self.drew(self.look())
        d = self.decoder
        moving = self.state["on"] and d and not d["failed"] and not self.frozen
        frames = wledlab.gif_frames(d["bytes"]) if moving else 1
        return [(i / 10, [f"{i % max(frames, 1):06x}"]) for i in range(10)]


PIN, OTA_PASSWORD = "4872", "0123456789abcdef0123456789abcdef"


class Install(unittest.TestCase):
    def setUp(self):
        self.lamp = Lamp()
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.presets = os.path.join(directory.name, "presets.json")
        with open(self.presets, "w") as f:
            json.dump({"0": {}, "1": {"n": "Still", "seg": [segment(53, "tycstation.gif")]},
                       "4": {"n": "Loop", "seg": [segment(53, "squid-eyes.gif")]}}, f)
        self.args = SimpleNamespace(host="lamp", ledmap=None, palette=None, cfg=None, reboot=False, effects=None, remote=None, presets=self.presets,
                                    file=[os.path.join(ROOT, "curtain", "squid-eyes.gif")], restore=True)
        for name in ("upload", "readback", "read_file", "get", "post", "live", "settings_request"):
            patcher = patch.object(wledlab, name, getattr(self.lamp, name))
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = patch.object(wledlab.time, "sleep")
        patcher.start()
        self.addCleanup(patcher.stop)

    def cfg_file(self, overrides):
        path = os.path.join(os.path.dirname(self.presets), "cfg.json")
        with open(path, "w") as f:
            json.dump(overrides, f)
        self.args.presets, self.args.file, self.args.cfg = None, [], path

    def test_a_missing_empty_file_still_needs_an_upload(self):
        path = os.path.join(os.path.dirname(self.presets), "empty.txt")
        with open(path, "wb"):
            pass
        self.args.file, self.args.presets = [path], None
        def readback(host, name, timeout=10, attempts=4):
            if name not in self.lamp.files:
                raise FileNotFoundError(name)
            return self.lamp.files[name]
        with patch.object(wledlab, "readback", side_effect=readback), redirect_stdout(io.StringIO()):
            wledlab._cmd_install(self.args)
        self.assertIn(("upload", "/empty.txt"), self.lamp.calls)
        self.assertEqual(self.lamp.files["/empty.txt"], b"")

    def test_ledmap_and_palette_uploads_require_matching_readback(self):
        for kind in ("ledmap", "palette"):
            with self.subTest(kind=kind):
                path = os.path.join(os.path.dirname(self.presets), kind + ".json")
                with open(path, "w") as stream:
                    stream.write('{"map":[0]}' if kind == "ledmap" else '{"palette":[0,255,0,0]}')
                args = SimpleNamespace(**vars(self.args))
                args.presets, args.file, args.written = None, [], []
                args.ledmap = path if kind == "ledmap" else None
                args.palette = [path] if kind == "palette" else None
                get = self.lamp.get
                with patch.object(wledlab, "upload", return_value="Access Denied"), \
                        patch.object(wledlab, "get", side_effect=lambda host, route:
                                     get(host, route) | ({"cpalcount": 1} if route == "/json/info" else {})), \
                        redirect_stdout(io.StringIO()), self.assertRaises(SystemExit):
                    wledlab._cmd_install(args)
                self.assertEqual(args.written, [])

    def test_cfg_the_lamp_does_not_hold_is_written_with_its_remotes_and_read_back(self):
        outputs = [dict(o, maxpwr=6000) for o in self.lamp.cfg["hw"]["led"]["ins"]]
        self.cfg_file({"hw": {"led": {"maxpwr": 0, "ins": outputs}}})
        wledlab._cmd_install(self.args)
        self.assertEqual(self.lamp.calls, [("post", {"hw": {"led": {"maxpwr": 0, "ins": outputs}},
                                                     "nw": {"espnow": True, "linked_remote": ["00005e00530a"]}})])
        self.assertEqual(([o["maxpwr"] for o in self.lamp.cfg["hw"]["led"]["ins"]], self.lamp.cfg["nw"]["linked_remote"]),
                         ([6000, 6000], ["00005e00530a"]))

    def test_a_name_only_overlay_writes_the_name_and_leaves_the_outputs_alone(self):
        outputs = copy.deepcopy(self.lamp.cfg["hw"]["led"]["ins"])
        self.cfg_file({"id": {"name": "TycMoon"}})
        wledlab._cmd_install(self.args)
        self.assertEqual(self.lamp.calls, [("post", {"id": {"name": "TycMoon"},
                                                     "nw": {"espnow": True, "linked_remote": ["00005e00530a"]}})])
        self.assertEqual((self.lamp.cfg["id"], self.lamp.cfg["hw"]["led"]["ins"]),
                         ({"mdns": "tycdodeca", "name": "TycMoon"}, outputs))

    def test_a_source_gamma_overlay_is_refused_on_an_image_without_it(self):
        # The GLORB overrides carry the factory's gc 2.8 for an image that puts it on the source (/json/info "gamma");
        # any other image is taken for stock WLED 16, whose show() would put it on the whole frame as well: before a
        # flash, after a rollback or on stock.
        with open(os.path.join(ROOT, "glorb", "wled16-port", "cfg-overrides.json")) as f:
            overrides = json.load(f)
        self.cfg_file(overrides)
        self.lamp.cfg["ota"]["same-subnet"] = False  # a locked lamp hears it only through the security form
        with self.assertRaises(SystemExit) as stop:
            wledlab._cmd_install(self.args)
        self.assertRegex(str(stop.exception), r"^REFUSED: .*gamma None, wanted 'source-0.14.4'")
        self.assertEqual([c for c in self.lamp.calls if c[0] == "post"], [])
        self.lamp.gamma = "source-0.14.4"
        wledlab._cmd_install(self.args)
        body = self.lamp.calls[-1][1]
        self.assertNotIn("wledlab", body)
        self.assertEqual((body["light"]["gc"], body["if"]["live"]["no-gc"]), ({"bri": 1, "col": 2.8, "val": 2.8}, True))

    def test_an_exoy_overlay_waits_for_the_image_that_sends_the_originals_bytes(self):
        # um.Exoy.orig_limit true means the original firmware's limited wire bytes only on the image that reports
        # "exoy_output": "original-direct"; on today's image it would process the output twice.
        for side in ("links", "rechts"):
            with self.subTest(side=side):
                self.lamp.calls.clear()
                self.lamp.exoy_output = None
                with open(os.path.join(ROOT, "fleet", "overlays", f"exoy-{side}-domraem.json")) as f:
                    overlay = json.load(f)
                self.assertIs(overlay["um"]["Exoy"]["orig_limit"], True)
                self.cfg_file(overlay)
                with self.assertRaises(SystemExit) as stop:
                    wledlab._cmd_install(self.args)
                self.assertRegex(str(stop.exception), r"^REFUSED: .*exoy_output None, wanted 'original-direct'")
                self.assertEqual([c for c in self.lamp.calls if c[0] == "post"], [])
                self.lamp.exoy_output = "original-direct"
                needs, body = wledlab.cfg_requirements(overlay)
                self.assertEqual(needs, {"exoy_output": "original-direct"})
                self.assertNotIn("wledlab", body)
                # The mock lamp keeps only some keys: the overlay is new to it before the write and lands after it
                # (including after the connect-only restart for id.mdns).
                with patch.object(wledlab, "cfg_unapplied", side_effect=[["um.Exoy.orig_limit"], [], []]):
                    wledlab._cmd_install(self.args)
                written = [c[1] for c in self.lamp.calls if c[0] == "post" and "um" in c[1]]  # the /json/cfg body
                self.assertEqual(len(written), 1)
                self.assertEqual(written[0]["um"]["Exoy"]["orig_limit"], True)
                self.assertNotIn("wledlab", written[0])

    def test_an_overlay_without_a_condition_does_not_ask_for_the_gamma(self):
        # An overlay that sets light.gc and asks for no image, as for a lamp whose image has its table at the output.
        self.cfg_file({"light": {"gc": {"col": 2.8, "val": 2.8}}})
        wledlab._cmd_install(self.args)
        self.assertEqual(self.lamp.calls[-1][0], "post")

    def test_an_overlay_that_names_the_remotes_pairs_them_and_reads_them_back(self):
        # TycDodecaLinks, 2026-11-18: a new controller with no remote got its list from the overlay, and the install
        # ended red on the change it was asked to make.
        remotes = ["00005e00530a", "00005e00530b", "00005e00530c"]
        self.cfg_file({"nw": {"espnow": True, "linked_remote": remotes}})
        wledlab._cmd_install(self.args)
        self.assertEqual(self.lamp.calls, [("post", {"nw": {"espnow": True, "linked_remote": remotes}})])
        self.assertEqual(self.lamp.cfg["nw"]["linked_remote"], remotes)

    def test_an_overlay_that_turns_espnow_on_restarts_the_lamp_once_and_puts_its_look_back(self):
        # TycDodecaLinks and TycDodecaRechts, 2026-11-20: they came with ESP-NOW off, the install turned it on, and
        # neither heard a remote until it was restarted (WLED starts ESP-NOW only when it connects).
        remotes = ["00005e00530a", "00005e00530b", "00005e00530c"]
        self.lamp.cfg["nw"] = {"espnow": False, "linked_remote": [""]}
        self.lamp.running = self.lamp.connect_settings()
        shown = copy.deepcopy(self.lamp.state)
        self.cfg_file({"nw": {"espnow": True, "linked_remote": remotes}})
        wledlab._cmd_install(self.args)
        self.assertEqual((self.lamp.restarts, self.lamp.running["nw.espnow"], self.lamp.cfg["nw"]),
                         (1, True, {"espnow": True, "linked_remote": remotes}))
        self.assertEqual((self.lamp.state["on"], self.lamp.state["bri"], self.lamp.state["seg"][0]["fx"]),
                         (shown["on"], shown["bri"], shown["seg"][0]["fx"]))
        # A new mDNS name, which the spare overlays write, takes one more restart (a new run: the install set reboot).
        self.args.reboot = False
        self.cfg_file({"id": {"mdns": "tycledspare5"}})
        wledlab._cmd_install(self.args)
        self.assertEqual((self.lamp.restarts, self.lamp.running["id.mdns"]), (2, "tycledspare5"))

    def test_an_explicit_reboot_with_an_espnow_change_restarts_once(self):
        self.lamp.cfg["nw"] = {"espnow": False, "linked_remote": [""]}
        self.cfg_file({"nw": {"espnow": True, "linked_remote": ["00005e00530a"]}})
        self.args.reboot = True
        wledlab._cmd_install(self.args)
        self.assertEqual((self.lamp.restarts, self.lamp.running["nw.espnow"]), (1, True))

    def test_a_lamp_that_already_has_espnow_on_is_not_restarted(self):
        self.cfg_file({"id": {"name": "TycMoon"}})
        wledlab._cmd_install(self.args)
        self.assertEqual(self.lamp.restarts, 0)

    def test_a_lamp_playing_a_live_stream_gets_nothing_and_the_next_run_after_the_show_restarts_it(self):
        self.lamp.cfg["nw"] = {"espnow": False, "linked_remote": [""]}
        self.lamp.running = self.lamp.connect_settings()
        self.lamp.live_stream = True
        self.cfg_file({"nw": {"espnow": True, "linked_remote": ["00005e00530a"]}})
        with self.assertRaises(SystemExit) as stopped:
            wledlab._cmd_install(self.args)
        self.assertIn("plays a live stream: nothing written", str(stopped.exception))
        self.assertEqual((self.lamp.restarts, self.lamp.cfg["nw"]["espnow"], self.lamp.calls), (0, False, []))
        self.lamp.live_stream = False
        wledlab._cmd_install(self.args)
        self.assertEqual((self.lamp.restarts, self.lamp.running["nw.espnow"]), (1, True))

    def test_a_remote_list_the_write_dropped_fails_the_install(self):
        # Stock v16.0.1 clears omitted remotes; the read-back must catch that.
        self.lamp.partial_config = False
        self.cfg_file({"id": {"name": "TycMoon"}})
        with patch.object(wledlab, "cfg_payload", lambda overrides, lamp: copy.deepcopy(overrides)), \
                self.assertRaises(SystemExit) as stopped:
            wledlab._cmd_install(self.args)
        self.assertEqual(str(stopped.exception), "cfg overrides did not land as written")
        self.assertEqual(self.lamp.cfg["nw"]["linked_remote"], [])

    def test_an_ota_switch_of_a_locked_lamp_goes_through_the_security_form_and_keeps_the_locks(self):
        # tycdodeca, 2026-11-17: the outputs' limits landed, `ota.same-subnet` did not, and the install ended red.
        outputs = [dict(o, maxpwr=6500) for o in self.lamp.cfg["hw"]["led"]["ins"]]
        self.cfg_file({"hw": {"led": {"maxpwr": 0, "ins": outputs}}, "ota": {"same-subnet": False}})
        access = wledlab.SettingsAccess("lamp", {"pin": PIN, "ota_password": OTA_PASSWORD})
        wledlab._cmd_install(self.args, access)
        self.assertEqual(self.lamp.cfg["ota"], {"lock": True, "lock-wifi": True, "aota": False, "same-subnet": False})
        self.assertEqual([o["maxpwr"] for o in self.lamp.cfg["hw"]["led"]["ins"]], [6500, 6500])
        self.assertEqual([call for call in self.lamp.calls if call[0] == "sec"][-1], ("sec", ["NO", "OP", "OW"]))

    def test_an_ota_switch_a_locked_lamp_keeps_fails_the_install_without_credentials(self):
        self.cfg_file({"ota": {"same-subnet": False}})
        with self.assertRaises(SystemExit) as stopped:
            wledlab._cmd_install(self.args)
        self.assertEqual(str(stopped.exception), "cfg overrides did not land as written")
        self.assertTrue(self.lamp.cfg["ota"]["same-subnet"])

    def test_cfg_the_lamp_already_reads_back_is_not_written(self):
        # A write that names the outputs rebuilds them on the lamp and restarts every effect.
        self.cfg_file({"hw": {"led": {"maxpwr": 0, "ins": copy.deepcopy(self.lamp.cfg["hw"]["led"]["ins"])}}})
        wledlab._cmd_install(self.args)
        self.assertEqual(self.lamp.calls, [])

    def test_counts_the_images_of_a_gif(self):
        for name, frames in (("tycstation.gif", 1), ("squid-eyes.gif", 200), ("squid-ink.gif", 120)):
            with open(os.path.join(ROOT, "curtain", name), "rb") as f:
                self.assertEqual(wledlab.gif_frames(f.read()), frames, name)
        self.assertEqual(wledlab.gif_frames(b"not a gif"), 0)

    def test_files_go_up_before_the_presets_and_the_look_comes_back(self):
        before = copy.deepcopy(self.lamp.state)
        wledlab._cmd_install(self.args)
        self.assertEqual([c[1] for c in self.lamp.calls if c[0] == "upload"], ["/squid-eyes.gif", "/presets.json"])
        # The whole state, so also the lamp's own transition time: the look goes back with the one-shot "tt".
        self.assertEqual(self.lamp.state, before)
        self.assertEqual(self.lamp.calls[-1][1]["tt"], 0)

    def test_a_look_that_was_a_preset_comes_back_as_that_preset(self):
        # Home Assistant reads the look from the preset the lamp reports; a bare segment write would report none.
        presets = json.load(open(self.presets))
        self.lamp.files["/presets.json"] = json.dumps(presets | {"4": {"n": "Older", "seg": [segment(1)]}}).encode()
        self.lamp.state.update(ps=1, seg=copy.deepcopy(presets["1"]["seg"]))
        before = copy.deepcopy(self.lamp.state)
        wledlab._cmd_install(self.args)
        self.assertEqual(self.lamp.state, before)
        self.assertEqual(self.lamp.calls[-1][1]["pd"], 1)

    def test_reordering_presets_restores_the_look_with_its_new_number(self):
        old = json.load(open(self.presets))
        self.lamp.files["/presets.json"] = json.dumps(old).encode()
        self.lamp.state.update(ps=1, seg=copy.deepcopy(old["1"]["seg"]))
        before = copy.deepcopy(self.lamp.state)
        with open(self.presets, "w") as f:
            json.dump({"0": {}, "1": old["4"], "7": old["1"]}, f)
        wledlab._cmd_install(self.args)
        self.assertEqual(self.lamp.state, before | {"ps": 7})
        self.assertEqual(self.lamp.calls[-1][1]["pd"], 7)

    def test_removing_a_preset_keeps_its_look_without_claiming_the_reused_slot(self):
        old = {"1": {"n": "Removed", "seg": [segment(191)]}}
        self.lamp.files["/presets.json"] = json.dumps(old).encode()
        self.lamp.state["ps"] = 1
        before = copy.deepcopy(self.lamp.state)
        wledlab._cmd_install(self.args)
        self.assertEqual(self.lamp.state, before | {"ps": -1})
        self.assertNotIn("pd", self.lamp.calls[-1][1])

    def test_changing_a_running_playlist_refuses_before_any_upload(self):
        self.lamp.files["/presets.json"] = json.dumps({"20": {"playlist": {"ps": [1, 4]}}}).encode()
        self.lamp.state["pl"] = 20
        with self.assertRaisesRegex(SystemExit, "running playlist"):
            wledlab._cmd_install(self.args)
        self.assertEqual(self.lamp.calls, [])

    def test_an_upload_that_breaks_off_is_sent_again(self):
        self.lamp.drops = 2
        before = copy.deepcopy(self.lamp.state)
        wledlab._cmd_install(self.args)
        self.assertEqual([c[1] for c in self.lamp.calls if c[0] == "upload"].count("/presets.json"), 3)
        self.assertEqual(json.loads(self.lamp.files["/presets.json"]), json.load(open(self.presets)))
        self.assertEqual(self.lamp.state, before)

    def test_an_upload_the_lamp_wrote_without_answering_counts(self):
        self.lamp.mute = 1
        wledlab._cmd_install(self.args)
        self.assertEqual([c[1] for c in self.lamp.calls if c[0] == "upload"].count("/presets.json"), 1)
        self.assertIn(("post", {"on": True, "ps": 4}), self.lamp.calls)

    def test_the_same_presets_in_another_form_are_sent_compact_once_and_not_recalled(self):
        presets = json.load(open(self.presets))
        wledlab._cmd_install(self.args)
        self.lamp.files["/presets.json"] = json.dumps(presets, indent=2).encode()
        before, self.lamp.calls = copy.deepcopy(self.lamp.state), []
        wledlab._cmd_install(self.args)
        self.assertEqual([c[1] for c in self.lamp.calls if c[0] == "upload"], ["/presets.json"])
        self.assertEqual(self.lamp.files["/presets.json"], json.dumps(presets, separators=(",", ":")).encode())
        self.assertEqual(([c for c in self.lamp.calls if c[0] == "post"], self.lamp.state), ([], before))
        self.lamp.calls = []
        wledlab._cmd_install(self.args)
        self.assertEqual(self.lamp.calls, [])

    def test_presets_that_never_arrive_put_the_earlier_ones_back_and_recall_nothing(self):
        earlier = {"0": {}, "1": {"n": "Earlier", "seg": [segment(9)]}}
        self.lamp.files["/presets.json"] = json.dumps(earlier).encode()
        self.lamp.drops = 3
        with self.assertRaisesRegex(SystemExit, "did not arrive"):
            wledlab._cmd_install(self.args)
        self.assertEqual(self.lamp.files["/presets.json"], json.dumps(earlier, separators=(",", ":")).encode())
        self.assertEqual([c for c in self.lamp.calls if c[0] == "post"], [])

    def with_playlist(self):
        presets = json.load(open(self.presets)) | {"20": {"n": "Cycle", "on": True, "playlist": {"ps": [4, 1], "dur": [300, 300], "r": 0, "end": 0}}}
        with open(self.presets, "w") as f:
            json.dump(presets, f)
        return presets

    def test_a_playlist_is_checked_by_the_lamp_playing_it_and_does_not_outlive_the_install(self):
        # A playlist holds no segments (tycdodeca's presets 20 to 22); left running it would switch a lamp
        # that was off back on with its next entry.
        self.with_playlist()
        self.lamp.state["on"] = False
        before = copy.deepcopy(self.lamp.state)
        wledlab._cmd_install(self.args)
        self.assertIn(("post", {"on": True, "ps": 20}), self.lamp.calls)
        self.assertEqual(self.lamp.state, before)

    def test_a_playlist_the_lamp_does_not_start_fails_and_the_look_still_comes_back(self):
        self.with_playlist()
        before, self.lamp.stuck = copy.deepcopy(self.lamp.state), True
        with self.assertRaisesRegex(SystemExit, r"presets \['20'\]"):
            wledlab._cmd_install(self.args)
        self.assertEqual(self.lamp.state, before)

    def test_a_lamp_that_played_a_playlist_plays_it_again(self):
        presets = self.with_playlist()
        self.lamp.files["/presets.json"] = json.dumps(presets | {"9": {"n": "Older", "seg": [segment(1)]}}).encode()
        self.lamp.state.update(pl=20, ps=4, seg=copy.deepcopy(presets["4"]["seg"]))
        wledlab._cmd_install(self.args)
        self.assertEqual(self.lamp.calls[-1][1], {"on": True, "bri": 100, "tt": 0, "ps": 20, "v": True})
        self.assertEqual((self.lamp.state["pl"], self.lamp.state["on"], self.lamp.state["bri"]), (20, True, 100))

    def test_a_file_that_reads_back_differently_stops_before_the_presets(self):
        with patch.object(wledlab, "readback", lambda host, name, timeout=10, attempts=4: b"truncated"), self.assertRaises(SystemExit):
            wledlab._cmd_install(self.args)
        self.assertNotIn(("upload", "/presets.json"), self.lamp.calls)

    def test_a_loop_that_stands_still_fails_and_the_look_still_comes_back(self):
        before, self.lamp.frozen = copy.deepcopy(self.lamp.state), True
        with self.assertRaisesRegex(SystemExit, r"presets \['4'\]"):
            wledlab._cmd_install(self.args)
        self.assertEqual(self.lamp.state, before)

    def test_a_look_that_does_not_come_back_fails(self):
        self.lamp.deaf = True
        with self.assertRaisesRegex(SystemExit, "did not come back"):
            wledlab._cmd_install(self.args)

    def test_a_look_that_comes_back_with_another_gif_fails(self):
        # Two Image looks differ only in the segment's name, the GIF it plays: the check of the look put back must
        # read the name, or the last recalled preset's GIF stays on the lamp under "look restored: OK".
        self.lamp.state["seg"], self.lamp.nameless = [segment(53, "tycstation.gif")], True
        with self.assertRaisesRegex(SystemExit, "did not come back"):
            wledlab._cmd_install(self.args)
        self.assertEqual(self.lamp.state["seg"][0]["n"], "squid-eyes.gif")

    def test_a_look_without_a_name_comes_back_without_one(self):
        # WLED reports no "n" for a segment without a name (json.cpp serializeSegment); the restore writes "" for it.
        self.lamp.state["seg"] = [{k: v for k, v in segment(191).items() if k != "n"}]
        before = copy.deepcopy(self.lamp.state)
        wledlab._cmd_install(self.args)
        self.assertEqual(self.lamp.calls[-1][1]["seg"][0]["n"], "")
        self.assertEqual(wledlab.get("lamp", "/json/state")["seg"], before["seg"])

    def test_a_segment_the_last_recalled_preset_left_ends_when_the_look_comes_back(self):
        # 2026-11-30 16:20 (tycpve job 18495603080): the couch showed Home Assistant's one-segment squid look, the last
        # preset checked was its boot layout with three segments, and the look put back on segment 0 left segments 1
        # and 2 lit until 16:52. The look's write ends what it does not have.
        pair = {"n": "Pair", "seg": [segment(1), dict(segment(2), id=1, start=34)]}
        presets = json.load(open(self.presets)) | {"5": pair}
        with open(self.presets, "w") as f:
            json.dump(presets, f)
        before = copy.deepcopy(self.lamp.state)
        wledlab._cmd_install(self.args)
        self.assertEqual(self.lamp.state, before)
        self.assertEqual(self.lamp.calls[-1][1]["seg"][-1], {"id": 1, "stop": 0})

    def playing_an_older_squid_eyes(self, on):
        # The lamp plays an earlier squid-eyes.gif of another length, the first preset walked shows the same file, and
        # nothing between the upload and that preset changes the segment's name or effect (2026-11-24 21:11).
        with open(os.path.join(ROOT, "curtain", "squid-ink.gif"), "rb") as f:
            self.lamp.files["/squid-eyes.gif"] = f.read()
        self.lamp.state.update(on=on, seg=[segment(53, "squid-eyes.gif")])
        self.lamp.draw()
        presets = json.load(open(self.presets))
        with open(self.presets, "w") as f:
            json.dump({"0": {}, "4": presets["4"], "1": presets["1"]}, f)

    def assert_replaced_with_its_playback_ended(self, on):
        self.playing_an_older_squid_eyes(on)
        before = copy.deepcopy(self.lamp.state)
        wledlab._cmd_install(self.args)
        with open(os.path.join(ROOT, "curtain", "squid-eyes.gif"), "rb") as f:
            self.assertEqual(self.lamp.decoder["bytes"], f.read())
        self.assertFalse(self.lamp.decoder["failed"])
        self.assertEqual(self.lamp.state, before)
        upload = self.lamp.calls.index(("upload", "/squid-eyes.gif"))
        self.assertIn(("post", {"tt": 0, "seg": [{"id": 0, "fx": 0}]}), self.lamp.calls[:upload])

    def test_a_gif_a_lit_lamp_plays_is_not_replaced_under_its_decoder(self):
        self.assert_replaced_with_its_playback_ended(on=True)

    def test_a_gif_a_lamp_that_is_off_holds_open_is_not_replaced_under_its_decoder(self):
        self.assert_replaced_with_its_playback_ended(on=False)

    def test_a_lamp_switched_off_during_the_check_says_so(self):
        # 2026-11-24 21:11: Home Assistant's Away rule switched the GLORB off about 70 ms after each recall.
        self.lamp.switched_off_again = True
        with self.assertRaisesRegex(SystemExit, "switched off during the check"):
            wledlab._cmd_install(self.args)

    def test_a_preset_that_switches_the_lamp_off_is_not_taken_for_a_lamp_switched_off(self):
        # 2026-11-25: the couch's preset 250 "Boot layout (off)" carries "on": false and failed the check above.
        presets = json.load(open(self.presets)) | {"250": {"n": "Boot layout (off)", "on": False, "seg": [segment(191)]}}
        with open(self.presets, "w") as f:
            json.dump(presets, f)
        before = copy.deepcopy(self.lamp.state)
        wledlab._cmd_install(self.args)
        self.assertIn(("post", {"on": True, "ps": 250}), self.lamp.calls)
        self.assertEqual(self.lamp.state, before)

    def with_a_theme_look(self):
        presets = json.load(open(self.presets)) | {"7": {"n": "Theme", "seg": [segment(191)]}}
        with open(self.presets, "w") as f:
            json.dump(presets, f)

    def test_a_look_recalled_by_something_else_during_a_check_gets_the_recall_once_more(self):
        # 2026-11-25 08:29:11.8 the install recalled an Exoy lamp's preset 125, at 08:29:12.9 Home Assistant's theme
        # rule set the lamp to preset 7 and the reading at 08:29:13.3 was taken for preset 125.
        self.with_a_theme_look()
        self.lamp.intrusions = [(4, 7)]
        before = copy.deepcopy(self.lamp.state)
        wledlab._cmd_install(self.args)
        self.assertEqual(self.lamp.calls.count(("post", {"on": True, "ps": 4})), 2)
        self.assertEqual(self.lamp.calls.count(("post", {"on": True, "ps": 1})), 1)
        self.assertEqual(self.lamp.state, before)

    def test_a_look_recalled_by_something_else_twice_says_so(self):
        self.with_a_theme_look()
        self.lamp.intrusions = [(4, 7), (4, 7)]
        with self.assertRaisesRegex(SystemExit, r"another look was recalled during the check of \['4'\]"):
            wledlab._cmd_install(self.args)

    def test_files_and_presets_already_on_the_lamp_are_not_sent_or_recalled(self):
        wledlab._cmd_install(self.args)
        before, self.lamp.calls = copy.deepcopy(self.lamp.state), []
        self.args.file = self.args.file + [os.path.join(ROOT, "curtain", "squid-ink.gif")]
        wledlab._cmd_install(self.args)
        # Only the new file goes up; no preset shows it, so none is recalled and the look is not touched.
        self.assertEqual([c[1] for c in self.lamp.calls if c[0] == "upload"], ["/squid-ink.gif"])
        self.assertEqual([c for c in self.lamp.calls if c[0] == "post"], [])
        self.assertEqual(self.lamp.state, before)

    def test_a_changed_file_a_preset_shows_is_recalled_again(self):
        wledlab._cmd_install(self.args)
        self.lamp.files["/squid-eyes.gif"] = b"an older loop"
        self.lamp.calls = []
        wledlab._cmd_install(self.args)
        self.assertEqual([c[1] for c in self.lamp.calls if c[0] == "upload"], ["/squid-eyes.gif"])
        self.assertIn(("post", {"on": True, "ps": 4}), self.lamp.calls)

    def test_without_restore_the_last_preset_stays(self):
        self.args.restore = False
        wledlab._cmd_install(self.args)
        self.assertEqual(self.lamp.state["seg"][0]["n"], "squid-eyes.gif")

    def test_matrix_null_and_ota_switch_on_pin_locked_lamp_run_security_before_2d(self):
        self.lamp.cfg["hw"]["led"]["matrix"] = {"mpc": 2, "panels": [{"w": 30, "h": 16, "x": 0, "y": 0}]}
        self.lamp.state = {"on": True, "bri": 200, "ps": -1, "pl": -1, "transition": 7,
                           "seg": [segment(0) | {"startY": 0, "stopY": 16, "col": [[253, 255, 0], [0, 0, 0], [0, 0, 0]]}]}
        self.cfg_file({"id": {"mdns": "tyckitchen"}, "ota": {"same-subnet": False},
                       "hw": {"led": {"matrix": None,
                                      "ins": [{"start": 0, "len": 80, "pin": [16], "type": 28, "order": 65,
                                               "maxpwr": 0, "ledma": 50}]}}})
        access = wledlab.SettingsAccess("lamp", {"pin": PIN, "ota_password": OTA_PASSWORD})
        wledlab._cmd_install(self.args, access)
        sec_idx = max(i for i, c in enumerate(self.lamp.calls) if c[0] == "sec" and "OP" in c[1])
        two_d_idx = next(i for i, c in enumerate(self.lamp.calls) if c == ("2d", {"SOMP": "0"}))
        self.assertLess(sec_idx, two_d_idx)
        self.assertNotIn("matrix", self.lamp.cfg["hw"]["led"])
        self.assertFalse(self.lamp.cfg["ota"]["same-subnet"])
        self.assertEqual(self.lamp.restarts, 1)
        # Re-running on the now-1D lamp is a no-op and does not touch /settings/2D again.
        self.lamp.calls = []
        self.args.reboot = False
        wledlab._cmd_install(self.args, access)
        self.assertEqual(self.lamp.calls, [])

    def test_matrix_null_fails_when_settings_2d_rejects_or_matrix_persists(self):
        self.cfg_file({"hw": {"led": {"matrix": None}}})
        for flag, pattern in (("refuses_2d", r"/settings/2D rejected .*HTTP 500"), ("ignores_2d", "cfg overrides did not land")):
            with self.subTest(flag=flag):
                lamp = Lamp()
                lamp.open = True
                lamp.cfg["hw"]["led"]["matrix"] = {"mpc": 1, "panels": [{"w": 8, "h": 8, "x": 0, "y": 0}]}
                setattr(lamp, flag, True)
                with patch.object(wledlab, "get", side_effect=lamp.get), \
                        patch.object(wledlab, "post", side_effect=lamp.post), \
                        patch.object(wledlab, "read_file", side_effect=lamp.read_file), \
                        patch.object(wledlab, "settings_request", side_effect=lamp.settings_request), \
                        self.assertRaisesRegex(SystemExit, pattern):
                    wledlab._cmd_install(self.args)

    def test_matrix_null_waits_for_sec_flash_write_before_2d_and_fails_when_flash_keeps_matrix(self):
        self.lamp.cfg["hw"]["led"]["matrix"] = {"mpc": 2, "panels": [{"w": 30, "h": 16, "x": 0, "y": 0}]}
        self.cfg_file({"id": {"mdns": "tyckitchen"}, "ota": {"same-subnet": False}, "hw": {"led": {"matrix": None}}})
        access = wledlab.SettingsAccess("lamp", {"pin": PIN, "ota_password": OTA_PASSWORD})
        reads = []

        def read_file(host, name, timeout=10):
            if name != "/cfg.json":
                return self.lamp.files.get(name)
            reads.append(len(self.lamp.calls))
            # First /cfg.json poll after /settings/sec still has same-subnet: true (flash write in progress);
            # second poll reflects same-subnet: false, unblocking /settings/2D; after /settings/2D, flash stays stuck
            # with matrix (simulating the lost configNeedsWrite race).
            disk = copy.deepcopy(self.lamp.cfg)
            if len(reads) == 1:
                disk["ota"]["same-subnet"] = True
            disk["hw"]["led"]["matrix"] = {"mpc": 2, "panels": [{"w": 30, "h": 16, "x": 0, "y": 0}]}
            return json.dumps(disk).encode()

        with patch.object(wledlab, "read_file", side_effect=read_file), \
                self.assertRaisesRegex(SystemExit, "still holds hw.led.matrix"):
            wledlab._cmd_install(self.args, access)
        two_d_idx = next(i for i, c in enumerate(self.lamp.calls) if c == ("2d", {"SOMP": "0"}))
        self.assertGreaterEqual(len([r for r in reads if r <= two_d_idx]), 2)
        self.assertEqual(self.lamp.restarts, 0)

    def test_cfg_reboot_fails_when_override_reverts_after_restart(self):
        self.lamp.cfg["hw"]["led"]["matrix"] = {"mpc": 2, "panels": [{"w": 30, "h": 16, "x": 0, "y": 0}]}
        self.cfg_file({"id": {"mdns": "tyckitchen"}, "hw": {"led": {"matrix": None}}})
        access = wledlab.SettingsAccess("lamp", {"pin": PIN, "ota_password": OTA_PASSWORD})
        orig_post = self.lamp.post

        def post_revert(host, path, body):
            orig_post(host, path, body)
            if body.get("rb"):
                self.lamp.cfg["hw"]["led"]["matrix"] = {"mpc": 2, "panels": [{"w": 30, "h": 16, "x": 0, "y": 0}]}

        with patch.object(wledlab, "post", side_effect=post_revert), \
                self.assertRaisesRegex(SystemExit, "did not survive reboot"):
            wledlab._cmd_install(self.args, access)
        self.assertEqual(self.lamp.restarts, 1)


if __name__ == "__main__":
    unittest.main()
