"""cfg_drift: which cfg changes a firmware flash may cause without counting as drift."""
import contextlib
import http.client
import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
import copy
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import wledlab  # noqa: E402
from wled16 import recall_fields, segment_fields  # noqa: E402


class FileReadback(unittest.TestCase):
    def test_flash_cannot_compare_unavailable_empty_presets(self):
        from wled16 import Wled16
        lamp = Wled16({"0": {}}, pin="", ota_lock=False)
        lamp.files["/presets.json"] = b""
        with tempfile.TemporaryDirectory() as directory:
            firmware = os.path.join(directory, "firmware.bin")
            with open(firmware, "wb") as stream:
                stream.write(flash_image(vid=2612041))
            args = SimpleNamespace(expected_vid=2612041, host="lamp", firmware=firmware, mac=None, release=None, cfg_migration=None,
                                   skip_validation=False, snapshot=directory, timeout=1)
            with contextlib.ExitStack() as stack:
                for name in ("get", "post", "readback", "wait_for_restart"):
                    stack.enter_context(patch.object(wledlab, name, getattr(lamp, name)))
                stack.enter_context(patch.object(wledlab.subprocess, "run", lamp.run))
                stack.enter_context(patch.object(wledlab.time, "sleep"))
                stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
                with self.assertRaises(ValueError):
                    wledlab._cmd_flash(args, None)
                self.assertFalse(any(row[0] == "OTA" for row in lamp.requests))

    def test_http_errors_are_not_file_bytes(self):
        for status, error in ((404, FileNotFoundError), (403, RuntimeError), (500, RuntimeError)):
            with self.subTest(status=status), patch.object(wledlab.time, "sleep"), patch.object(wledlab.subprocess, "run", return_value=
                    SimpleNamespace(returncode=0, stdout=b"body" + str(status).encode(), stderr=b"")):
                with self.assertRaises(error):
                    wledlab.readback("lamp", "/presets.json")
        with patch.object(wledlab.subprocess, "run", return_value=
                          SimpleNamespace(returncode=0, stdout=b"200", stderr=b"")):
            self.assertEqual(wledlab.readback("lamp", "/empty"), b"")

    def test_failed_or_partial_reads_are_not_file_bytes(self):
        for raw in (b"", b"partial"):
            with self.subTest(raw=raw), patch.object(wledlab.time, "sleep"), patch.object(wledlab.subprocess, "run", return_value=
                    SimpleNamespace(returncode=28, stdout=raw, stderr=b"timeout")):
                with self.assertRaisesRegex(RuntimeError, "curl exit 28"):
                    wledlab.readback("lamp", "/presets.json")

    def test_failed_empty_read_cannot_confirm_empty_upload(self):
        with patch.object(wledlab, "upload", return_value="uploaded"), \
                patch.object(wledlab.subprocess, "run", return_value=
                             SimpleNamespace(returncode=28, stdout=b"", stderr=b"timeout")), \
                patch.object(wledlab.time, "sleep"), contextlib.redirect_stdout(io.StringIO()):
            self.assertFalse(wledlab.put_file("lamp", "/empty", b"", attempts=1))

BASE = {"vid": 2606300, "id": {"mdns": "wled-moon"}, "um": {"AudioReactive": {"enabled": True}}}


def djb2(text):
    value = 5381
    for c in text.encode():
        value = (value * 33 + c) & 0xFFFFFFFF
    return value


def image(release="ESP32", at=288, hash_ok=True, version=1):
    """The head of a WLED 16.0.1 image as the firmware lays it out (wled_metadata.h wled_metadata_t, packed: magic
    "WSTS" little-endian, desc_version, wled_version[48], release_name[48], hash, safe_update_version[3]); an ESP32
    image holds it at byte 288, after the image header, the segment header and Espressif's 256-byte description."""
    desc = b"STSW" + version.to_bytes(4, "little") + b"16.0.1".ljust(48, b"\0") + release.encode().ljust(48, b"\0") \
        + (djb2(release) ^ (0 if hash_ok else 1)).to_bytes(4, "little") + bytes([0, 15, 3])
    return b"\xe9" + bytes(at - 1) + desc + bytes(64)


def flash_image(release="ESP32", vid=2611150, payload=b"", raw=None, record=True):
    """A whole ESP32 application image with the descriptor at byte 288. Without its build record (built before
    build-vid.patch) the compiled VERSION is spelled vid=<n>, which only the fake lamp reads."""
    from test_bundle import application_image
    import struct
    descriptor = image(release) if raw is None else raw
    build = struct.pack("<12sI", b"WLED-VID-v1", vid) if record else b"vid=%d" % vid
    return application_image(descriptor[32:] + build + payload + b"\0")


# The lamp's answer to a refused upload (wled_server.cpp serveMessage: PAGE_msg with head, "</h2>", text and the Back
# button), as TycDodecaRechts gave it on 2026-11-18: WLED 16.0.1 quotes the uploaded name with the stack bytes after it.
REFUSED_PAGE = (b'<!DOCTYPE html> <html lang=en> <head> <meta content="width=device-width" name=viewport> <title>WLED Message'
                b'</title> <script> function B(){window.history.back()} </script> <style> @import url("style.css"); </style>'
                b" </head> <body> <h2>Update failed!</h2>Firmware release name mismatch: current='ESP32', uploaded='ESP32"
                b"\xe9\x10'. Enable 'Ignore firmware validation' to proceed anyway.<br><br><button type=\"button\" "
                b'class="bt" onclick="B()">Back</button></body> </html>')
DENIED_PAGE = (b"<html><body> <h2>Access Denied</h2>Please unlock OTA in security settings!<br><br><button>Back</button>"
               b"</body> </html>")

# Every key and value kind of the /json/cfg a Gledopto GL-C-015WL served with its factory WLED 0.15.4
# (release ESP32) on 2026-11-17; names, network and identity values are neutral stand-ins.
FACTORY_0154 = {
    "rev": [1, 0], "vid": 2508020, "id": {"mdns": "wled-test", "name": "WLED", "inv": "Light", "sui": False},
    "nw": {"espnow": False, "linked_remote": "",
           "ins": [{"ssid": "example", "pskl": 12, "ip": [0, 0, 0, 0], "gw": [0, 0, 0, 0], "sn": [255, 255, 255, 0]}],
           "dns": [192, 0, 2, 1]},
    "ap": {"ssid": "WLED-AP", "pskl": 8, "chan": 1, "hide": 0, "behav": 0, "ip": [4, 3, 2, 1]},
    "wifi": {"sleep": False, "phy": False, "txpwr": 78},
    "hw": {"led": {"total": 60, "maxpwr": 850, "ledma": 0, "cct": False, "cr": False, "ic": False, "cb": 0, "fps": 42,
                   "rgbwm": 255, "ld": True, "prl": False,
                   "ins": [{"start": 0, "len": 30, "pin": [16], "order": 0, "rev": False, "skip": 0, "type": 22,
                            "ref": False, "rgbwm": 0, "freq": 0, "maxpwr": 850, "ledma": 55},
                           {"start": 30, "len": 30, "pin": [2], "order": 0, "rev": False, "skip": 0, "type": 22,
                            "ref": False, "rgbwm": 0, "freq": 0, "maxpwr": 850, "ledma": 55}]},
           "com": [],
           "btn": {"max": 4, "pull": True, "tt": 32, "mqtt": False,
                   "ins": [{"type": 2, "pin": [17], "macros": [0, 0, 0]}] + [{"type": 0, "pin": [-1], "macros": [0, 0, 0]}] * 3},
           "ir": {"pin": -1, "type": 0, "sel": True}, "relay": {"pin": 18, "rev": False, "odrain": False}, "baud": 1152,
           "if": {"i2c-pin": [-1, -1], "spi-pin": [-1, -1, -1]}},
    "light": {"scale-bri": 100, "pal-mode": 0, "aseg": False, "gc": {"bri": 1, "col": 2.8, "val": 2.8},
              "tr": {"mode": True, "fx": True, "dur": 7, "pal": False, "rpc": 5, "hrp": True},
              "nl": {"mode": 1, "dur": 60, "tbri": 0, "macro": 0}},
    "def": {"ps": 0, "on": True, "bri": 128},
    "if": {"sync": {"port0": 21324, "port1": 65506, "espnow": False,
                    "recv": {"bri": True, "col": True, "fx": True, "pal": True, "grp": 1, "seg": False, "sb": False},
                    "send": {"en": False, "dir": True, "btn": True, "va": False, "hue": False, "grp": 1, "ret": 0}},
           "nodes": {"list": True, "bcast": True},
           "live": {"en": True, "mso": False, "rlm": True, "port": 5568, "mc": False,
                    "dmx": {"uni": 1, "seqskip": False, "e131prio": 0, "addr": 1, "dss": 0, "mode": 4},
                    "timeout": 25, "maxbri": False, "no-gc": True, "offset": 0},
           "va": {"alexa": False, "macros": [0, 0], "p": 0},
           "mqtt": {"en": False, "broker": "", "port": 1883, "user": "", "pskl": 0, "cid": "WLED-test", "rtn": False,
                    "topics": {"device": "wled/test", "group": "wled/all"}},
           "hue": {"en": False, "id": 1, "iv": 25, "recv": {"on": True, "bri": True, "col": True}, "ip": [0, 0, 0, 0]},
           "ntp": {"en": False, "host": "ntp.example", "tz": 0, "offset": 0, "ampm": False, "ln": 0, "lt": 0}},
    "ol": {"clock": 0, "cntdwn": False, "min": 0, "max": 29, "o12pix": 0, "o5m": False, "osec": False, "osb": False},
    "timers": {"cntdwn": {"goal": [20, 1, 1, 0, 0, 0], "macro": 0}, "ins": []},
    "ota": {"lock": False, "lock-wifi": False, "pskl": 7, "aota": True},
    "um": {"AudioReactive": {"enabled": True, "add-palettes": False, "analogmic": {"pin": -1},
                             "digitalmic": {"type": 5, "pin": [32, 15, -1, -1]},
                             "config": {"squelch": 4, "gain": 60, "AGC": 2}, "frequency": {"scale": 3},
                             "dynamics": {"limiter": True, "rise": 80, "fall": 1400}, "sync": {"port": 11988, "mode": 0}}},
}


class CfgDrift(unittest.TestCase):
    def test_build_stamp_and_new_usermod_pass(self):
        after = {"vid": 2609300, "id": {"mdns": "wled-moon"},
                 "um": {"AudioReactive": {"enabled": True}, "Syslog": {"enabled": True, "port": 1515}}}
        self.assertEqual(wledlab.cfg_drift(BASE, after), [])
        self.assertEqual(wledlab.usermod_settings_added(BASE, after), [])  # a whole new block is not named

    def test_a_setting_new_inside_a_block_that_stays_passes_and_is_named(self):
        after = copy.deepcopy(BASE)
        after["um"]["AudioReactive"]["add-palettes"] = False
        self.assertEqual(wledlab.cfg_drift(BASE, after), [])
        self.assertEqual(wledlab.usermod_settings_added(BASE, after), ["um.AudioReactive.add-palettes = false"])

    def test_changed_setting_is_drift(self):
        after = {"vid": 2606300, "id": {"mdns": "wled-other"}, "um": {"AudioReactive": {"enabled": True}}}
        self.assertEqual(wledlab.cfg_drift(BASE, after), ['id.mdns: "wled-moon" -> "wled-other"'])

    def test_existing_usermod_change_is_drift(self):
        after = {"vid": 2606300, "id": {"mdns": "wled-moon"}, "um": {"AudioReactive": {"enabled": False}}}
        self.assertEqual(wledlab.cfg_drift(BASE, after), ["um.AudioReactive.enabled: true -> false"])

    def test_lost_key_is_drift(self):
        after = {"vid": 2606300, "id": {"mdns": "wled-moon"}, "um": {}}
        self.assertEqual(wledlab.cfg_drift(BASE, after), ['um.AudioReactive: {"enabled": true} -> <absent>'])


class DeclaredUsermods(unittest.TestCase):
    """--usermods: the usermod settings blocks the image carries. A block from before that the image does not carry may
    go with its usermod; the blocks after the flash must be exactly the declared ones."""

    # A GL-C-618WL on an Exoy image, flashed to the fleet image (AudioReactive and Syslog, no Exoy).
    BEFORE = {"vid": 2611140, "id": {"mdns": "spare"},
              "um": {"AudioReactive": {"enabled": True}, "Exoy": {"period_us": 22500}, "Syslog": {"port": 1515}}}
    FLEET = ["AudioReactive", "Syslog"]

    def after(self, **um):
        blocks = {k: v for k, v in (self.BEFORE["um"] | um).items() if v is not None}
        return {"vid": 2611150, "id": {"mdns": "spare"}, "um": blocks}

    def test_a_block_the_image_does_not_carry_may_go_and_is_named(self):
        after = self.after(Exoy=None)
        self.assertEqual(wledlab.cfg_drift(self.BEFORE, after, self.FLEET), [])
        self.assertEqual(wledlab.usermods_gone(self.BEFORE, after, self.FLEET), ["Exoy"])

    def test_without_the_option_the_same_flash_is_drift_as_before(self):
        after = self.after(Exoy=None)
        self.assertEqual(wledlab.cfg_drift(self.BEFORE, after), ['um.Exoy: {"period_us": 22500} -> <absent>'])
        self.assertEqual(wledlab.usermods_gone(self.BEFORE, after, None), [])

    def test_an_undeclared_block_still_there_is_drift(self):
        """The image is not the declared one: it still carries the usermod the list leaves out."""
        self.assertEqual(wledlab.cfg_drift(self.BEFORE, self.after(), self.FLEET),
                         ["um.Exoy: present after the flash, though the image does not declare it"])
        self.assertEqual(wledlab.usermods_gone(self.BEFORE, self.after(), self.FLEET), [])

    def test_an_undeclared_new_block_is_drift(self):
        after = self.after(Exoy=None, Other={"enabled": True})
        self.assertEqual(wledlab.cfg_drift(self.BEFORE, after, self.FLEET),
                         ["um.Other: present after the flash, though the image does not declare it"])

    def test_a_declared_block_missing_after_the_flash_is_drift(self):
        """Also one that was missing before: the image declares it, so it must be there."""
        after = self.after(Exoy=None, Syslog=None)
        self.assertEqual(wledlab.cfg_drift(self.BEFORE, after, self.FLEET),
                         ["um.Syslog: absent after the flash, though the image declares it"])
        self.assertEqual(wledlab.usermods_gone(self.BEFORE, after, self.FLEET), ["Exoy"])
        self.assertEqual(wledlab.cfg_drift({"um": {}}, {"um": {}}, ["Syslog"]),
                         ["um.Syslog: absent after the flash, though the image declares it"])

    def test_a_new_declared_block_passes(self):
        before = {"vid": 2611140, "um": {"AudioReactive": {"enabled": True}}}
        after = {"vid": 2611150, "um": {"AudioReactive": {"enabled": True}, "Syslog": {"port": 1515}}}
        self.assertEqual(wledlab.cfg_drift(before, after, self.FLEET), [])

    def test_inside_a_block_that_stays_and_outside_um_every_value_is_compared(self):
        after = self.after(Exoy=None, Syslog={"port": 514})
        after["id"]["mdns"] = "other"
        self.assertEqual(wledlab.cfg_drift(self.BEFORE, after, self.FLEET),
                         ['id.mdns: "spare" -> "other"', "um.Syslog.port: 1515 -> 514"])

    def test_a_setting_new_in_a_declared_block_that_stays_passes_and_is_named(self):
        """The new image's usermod writes the default of a setting it gained on first boot, as a new usermod its block."""
        after = self.after(Exoy=None, Syslog={"port": 1515, "heap-low-kb": 20})
        self.assertEqual(wledlab.cfg_drift(self.BEFORE, after, self.FLEET), [])
        self.assertEqual(wledlab.usermod_settings_added(self.BEFORE, after, self.FLEET), ["um.Syslog.heap-low-kb = 20"])
        after = self.after(Exoy=None, AudioReactive={"enabled": True, "gain": 60})
        self.assertEqual(wledlab.cfg_drift(self.BEFORE, after, self.FLEET), [])
        self.assertEqual(wledlab.usermod_settings_added(self.BEFORE, after, self.FLEET), ["um.AudioReactive.gain = 60"])

    def test_a_setting_new_at_any_depth_passes(self):
        before = copy.deepcopy(self.BEFORE)
        before["um"]["AudioReactive"] = {"enabled": True, "config": {"squelch": 4}}
        after = self.after(Exoy=None, AudioReactive={"enabled": True, "config": {"squelch": 4, "gain": 60},
                                                     "dynamics": {"limiter": True}})
        self.assertEqual(wledlab.cfg_drift(before, after, self.FLEET), [])
        self.assertEqual(wledlab.usermod_settings_added(before, after, self.FLEET),
                         ["um.AudioReactive.config.gain = 60", 'um.AudioReactive.dynamics = {"limiter": true}'])

    def test_a_changed_value_beside_a_new_setting_is_still_drift(self):
        after = self.after(Exoy=None, Syslog={"port": 514, "heap-low-kb": 20})
        self.assertEqual(wledlab.cfg_drift(self.BEFORE, after, self.FLEET), ["um.Syslog.port: 1515 -> 514"])
        self.assertEqual(wledlab.cfg_drift(self.BEFORE, self.after(Syslog={"port": 514, "heap-low-kb": 20})),
                         ["um.Syslog.port: 1515 -> 514"])

    def test_a_key_lost_beside_a_new_setting_is_still_drift(self):
        """A renamed setting: the new name passes, the old one that went does not."""
        after = self.after(Exoy=None, Syslog={"udp-port": 1515})
        self.assertEqual(wledlab.cfg_drift(self.BEFORE, after, self.FLEET), ["um.Syslog.port: 1515 -> <absent>"])
        self.assertEqual(wledlab.cfg_drift(self.BEFORE, self.after(Syslog={"udp-port": 1515})),
                         ["um.Syslog.port: 1515 -> <absent>"])

    def test_a_key_new_outside_um_is_still_drift(self):
        for usermods, after in ((self.FLEET, self.after(Exoy=None)), (None, self.after())):
            with self.subTest(usermods=usermods):
                after["id"]["sui"] = False
                after["nw"] = {"espnow": False}
                self.assertEqual(wledlab.cfg_drift(self.BEFORE, after, usermods),
                                 ["id.sui: <absent> -> false", 'nw: <absent> -> {"espnow": false}'])
                self.assertEqual(wledlab.usermod_settings_added(self.BEFORE, after, usermods), [])

    def test_a_key_lost_inside_a_declared_block_that_stays_is_drift(self):
        """Only a whole block may go: a declared block that stays keeps every key it had."""
        before = copy.deepcopy(self.BEFORE)
        before["um"]["Syslog"] = {"enabled": True, "port": 1515}
        after = self.after(Exoy=None, Syslog={"enabled": True})
        self.assertEqual(wledlab.cfg_drift(before, after, self.FLEET), ["um.Syslog.port: 1515 -> <absent>"])
        self.assertEqual(wledlab.cfg_drift(self.BEFORE, self.after(Exoy=None, Syslog={}), self.FLEET),
                         ["um.Syslog.port: 1515 -> <absent>"])

    def parse(self, *options):
        with patch.object(sys, "argv", ["wledlab.py", "flash", "--host", "lamp", "--firmware", "f.bin", "--expected-vid", "2611150", *options]), \
                patch.object(wledlab, "cmd_flash") as flash:
            wledlab.main()
        return flash.call_args.args[0].usermods

    def test_the_option_is_a_comma_separated_list_and_absent_by_default(self):
        self.assertIsNone(self.parse())
        self.assertEqual(self.parse("--usermods", "AudioReactive,Syslog"), ["AudioReactive", "Syslog"])
        self.assertEqual(self.parse("--usermods", ""), [])

    def flash(self, after_um, usermods, release="ESP32_Ethernet", presets=b"{}", state_after=None, dark_playlist=None):
        """The flash CLI through a successful upload: the lamp comes back with `after_um` as its usermod blocks, `release`
        and `presets`, the rest of its cfg as before. Returns the exit message (None when it passed) and what it printed."""
        # A lamp that was dark on its boot state: the restart leaves it as it was.
        cfg0 = copy.deepcopy(self.BEFORE) | {"def": {"ps": 0, "on": False, "bri": 16}}
        cfg1 = copy.deepcopy(cfg0) | {"vid": 2611150, "um": after_um}
        state = {"on": False, "bri": 16, "seg": [{"id": 0, "fx": 0}]}
        info = {"ver": "16.0.1", "vid": 2611140, "release": "ESP32_Ethernet", "mac": "00005e005301", "uptime": 5000}
        printed = io.StringIO()
        self.flash_requests = []
        boot_reads = []
        if dark_playlist is not None:
            # Live 2026-11-29: the powered Exoy was playing the squid GIF before OTA;
            # the dark boot scene is a shuffled playlist whose first power-on chose Edge Lake.
            state = {"on": True, "bri": 120, "pl": -1, "seg": [{"id": 0, "fx": 53, "n": "squid-arms-30x16.gif"}]}
            cfg0["def"] = cfg1["def"] = {"on": False, "ps": 250}
            boot_reads = [{"on": False, "pl": 250}, {"on": False, "pl": dark_playlist}]
        # The look's write first reads what the lamp shows (the boot state, or another writer's; and it ends a segment
        # the look lacks), then reads the look back.
        shown = boot_reads[-1] | {"seg": [{"id": 0, "fx": 0}]} if boot_reads else state
        # The last read is the build the lamp reports once everything else is done (the flash's final comparison).
        answers = iter([info, cfg0, state, cfg1, *boot_reads, shown, state if state_after is None else state_after,
                        info | {"vid": 2611150, "uptime": 12, "release": release}])

        def get(host, path):
            self.flash_requests.append(("get", host, path))
            return next(answers)

        def post(host, path, body):
            self.flash_requests.append(("post", host, path, copy.deepcopy(body)))

        with tempfile.TemporaryDirectory() as snap:
            firmware = os.path.join(snap, "firmware.bin")
            with open(firmware, "wb") as f:
                f.write(flash_image("ESP32_Ethernet"))
            argv = ["wledlab", "flash", "--host", "lamp", "--firmware", firmware, "--expected-vid", "2611150", "--release", "ESP32_Ethernet",
                    "--snapshot", snap, "--timeout", "1"]
            if usermods is not None:
                argv += ["--usermods", ",".join(usermods)]
            with patch.object(sys, "argv", argv), patch.object(wledlab, "get", side_effect=get), \
                    patch.object(wledlab, "readback", side_effect=[b"{}", presets]), \
                    patch.object(wledlab, "post", side_effect=post), \
                    patch.object(wledlab.time, "sleep"), \
                    patch.object(wledlab, "wait_for_restart",
                                 return_value=info | {"vid": 2611150, "uptime": 9, "release": release}), \
                    patch.object(wledlab.subprocess, "run",
                                 return_value=SimpleNamespace(returncode=0, stdout="Update successful", stderr="")), \
                    contextlib.redirect_stdout(printed):
                try:
                    wledlab.main()
                    self.flash_exit_code = 0
                    message = None
                except SystemExit as stop:
                    self.flash_exit_code = stop.code if isinstance(stop.code, int) else 0 if stop.code is None else 1
                    message = str(stop)
        return message, printed.getvalue()

    def test_successful_flash_restores_the_saved_payload_then_reads_it_back(self):
        message, printed = self.flash({"AudioReactive": {"enabled": True}, "Syslog": {"port": 1515}}, self.FLEET)
        self.assertIsNone(message, printed)
        self.assertEqual(self.flash_exit_code, 0)
        self.assertIn("  state: restored\n", printed)
        self.assertEqual(self.flash_requests, [
            ("get", "lamp", "/json/info"), ("get", "lamp", "/json/cfg"), ("get", "lamp", "/json/state"),
            ("get", "lamp", "/json/cfg"), ("get", "lamp", "/json/state"),
            ("post", "lamp", "/json/state", {"on": False, "bri": 16, "tt": 0,
                                             "seg": [{"id": 0, "fx": 0, "n": ""}], "v": True}),
            ("get", "lamp", "/json/state"),
            ("get", "lamp", "/json/info"),  # the build the lamp reports at the end, compared with --expected-vid
        ])

    def test_flash_fails_when_the_saved_state_does_not_come_back(self):
        before = {"on": False, "bri": 16, "seg": [{"id": 0, "fx": 0}]}
        for change in ({"on": True}, {"bri": 1}, {"seg": [{"id": 0, "fx": 1}]}):
            with self.subTest(change=change):
                message, printed = self.flash({"AudioReactive": {"enabled": True}, "Syslog": {"port": 1515}},
                                              self.FLEET, state_after=before | change)
                self.assertIn("  state: DIFFERS from before the flash\n", printed)
                self.assertIn("cfg: unchanged", printed)
                self.assertIn("presets.json: byte-identical", printed)
                self.assertEqual(self.flash_exit_code, 1)
                self.assertEqual(message, "flash changed more than the firmware; restore from the snapshot")

    def test_the_flash_names_the_blocks_that_went_and_passes(self):
        message, printed = self.flash({"AudioReactive": {"enabled": True}, "Syslog": {"port": 1515}}, self.FLEET)
        self.assertIsNone(message, printed)
        self.assertIn("  usermod blocks gone with the old image, which the new one does not carry: Exoy\n", printed)
        self.assertIn("  cfg: unchanged (vid / usermod blocks as the image declares / new usermod settings)", printed)
        self.assertNotIn("new usermod settings of this image", printed)

    def test_the_flash_passes_a_setting_new_in_a_block_that_stays_and_names_it(self):
        message, printed = self.flash({"AudioReactive": {"enabled": True}, "Syslog": {"port": 1515, "heap-low-kb": 20}},
                                      self.FLEET)
        self.assertIsNone(message, printed)
        self.assertEqual(self.flash_exit_code, 0)
        self.assertNotIn("cfg drift", printed)
        self.assertIn("  new usermod settings of this image: um.Syslog.heap-low-kb = 20\n", printed)
        self.assertIn("  cfg: unchanged (vid / usermod blocks as the image declares / new usermod settings) | ", printed)
        um = copy.deepcopy(self.BEFORE["um"])
        um["AudioReactive"]["add-palettes"] = False
        um["Syslog"]["heap-low-kb"] = 20
        message, printed = self.flash(um, None)
        self.assertIsNone(message, printed)
        self.assertNotIn("cfg drift", printed)
        self.assertIn("  new usermod settings of this image: um.AudioReactive.add-palettes = false, "
                      "um.Syslog.heap-low-kb = 20\n", printed)
        self.assertIn("  cfg: unchanged (vid / new usermod blocks and settings only) | ", printed)

    def test_the_flash_fails_on_an_undeclared_block_and_without_the_option(self):
        message, printed = self.flash(copy.deepcopy(self.BEFORE["um"]), self.FLEET)
        self.assertEqual(message, "flash changed more than the firmware; restore from the snapshot")
        self.assertIn("  cfg drift: um.Exoy: present after the flash, though the image does not declare it\n", printed)
        self.assertNotIn("usermod blocks gone", printed)
        message, printed = self.flash({"AudioReactive": {"enabled": True}, "Syslog": {"port": 1515}}, None)
        self.assertEqual(message, "flash changed more than the firmware; restore from the snapshot")
        self.assertIn('  cfg drift: um.Exoy: {"period_us": 22500} -> <absent>\n', printed)
        self.assertIn("  cfg: CHANGED", printed)
        self.assertNotIn("usermod blocks gone", printed)

    def test_dark_boot_playlist_is_unloaded_before_restoring_a_powered_image(self):
        for observed in (-1, 250):
            with self.subTest(playlist_after_stop=observed):
                message, _ = self.flash(self.BEFORE["um"], None, dark_playlist=observed)
                writes = [call[3] for call in self.flash_requests if call[0] == "post"]
                self.assertEqual(writes[0], {"playlist": {"ps": []}})
                if observed == -1:
                    self.assertIsNone(message)
                    self.assertEqual((writes[1]["on"], writes[1]["bri"], writes[1]["seg"][0]["n"]),
                                     (True, 120, "squid-arms-30x16.gif"))
                else:
                    self.assertEqual(len(writes), 1)
                    self.assertIn("before switching on", message)

    def test_with_the_option_another_release_after_the_flash_still_fails(self):
        message, printed = self.flash({"AudioReactive": {"enabled": True}, "Syslog": {"port": 1515}}, self.FLEET,
                                      release="ESP32")
        self.assertEqual(message, "release is 'ESP32', expected 'ESP32_Ethernet'", printed)

    def test_with_the_option_changed_presets_still_fail_the_flash(self):
        message, printed = self.flash({"AudioReactive": {"enabled": True}, "Syslog": {"port": 1515}}, self.FLEET,
                                      presets=b'{"1": {"n": "another look"}}')
        self.assertEqual(message, "flash changed more than the firmware; restore from the snapshot", printed)
        self.assertIn("  cfg: unchanged (vid / usermod blocks as the image declares / new usermod settings) | "
                      "presets.json: CHANGED\n", printed)


def segment(fx, name="", **fields):
    seg = {"id": 0, "start": 0, "stop": 68, "on": True, "bri": 255, "fx": fx, "sx": 128, "ix": 128, "pal": 0,
           "c1": 128, "c2": 128, "c3": 16, "o1": False, "o2": False, "o3": False, "m12": 0,
           "col": [[255, 160, 0], [0, 0, 0], [0, 0, 0]]}
    return seg | {"n": name} | fields


class BootingLamp:
    """A lamp that takes the image and boots it as WLED 16.0.1 does (wled.cpp, presets.cpp, playlist.cpp, json.cpp):
    into its "def" power and brightness with the default segment, then the boot preset. A recalled preset is applied as
    a state of its own: its "on" and "bri" win over the request's, its named segments update while others remain, and the lamp
    reports it as "ps". A preset that holds a playlist starts it from its first entry: "pl" names the playlist, "ps"
    the entry. A segment write sets the fields it names on the segment with its id, clears "ps" unless "pd" names it,
    and ends a running playlist when it names an effect. /json/state leaves out the name of a segment without one.

    A write to a segment the lamp does not have makes it, up to `max_segments` (WLED's getMaxSegments), and only with a
    "stop" above 0; one with "stop": 0 ends the segment (json.cpp deserializeSegment, FX_fcn.cpp setGeometry).

    Faults: `untaken` names segment fields a write does not set (each keeps what the boot gave it); `house_rule` is a
    preset a home automation recalls right after a recall of the tool's."""

    def __init__(self, state, presets, boot=0):
        self.state, self.presets, self.vid = copy.deepcopy(state), presets, 2611140
        self.cfg = {"def": {"ps": boot, "on": True, "bri": 128}, "ota": {"lock": False}}
        self.untaken, self.house_rule, self.posts, self.max_segments = set(), None, [], 32
        self.inactive_segments = {}

    def info(self, *args):
        return {"ver": "16.0.1", "vid": self.vid, "release": "ESP32", "mac": "00005e005301",
                "uptime": 600 if self.vid == 2611140 else 5}

    def get(self, host, path):
        if path == "/json/info":
            return self.info()
        if path == "/json/cfg":
            return copy.deepcopy(self.cfg)
        state = copy.deepcopy(self.state)
        state["seg"] = [{k: v for k, v in seg.items() if k != "n" or v} for seg in state["seg"]]
        return state

    def readback(self, host, name, timeout=10, attempts=4):
        return json.dumps(self.presets).encode()

    def upload(self, cmd, **kw):
        self.vid, boot = 2611150, self.cfg["def"]
        self.inactive_segments.clear()
        self.state = {"on": boot["on"], "bri": boot["bri"], "ps": -1, "pl": -1, "seg": [segment(0)]}
        if boot["ps"]:
            self.recall(boot["ps"])
        return SimpleNamespace(returncode=0, stdout="Update successful!", stderr="")

    def post(self, host, path, body):
        self.posts.append(copy.deepcopy(body))
        self.state.update(on=body.get("on", self.state["on"]), bri=body.get("bri", self.state["bri"]))
        if "ps" in body:
            self.recall(body["ps"])
            if self.house_rule:
                self.recall(self.house_rule)
        elif "seg" in body:
            if any("fx" in write for write in body["seg"]):
                self.state["pl"] = -1
            segment_fields(self.state, body["seg"], self.inactive_segments, lambda: segment(0),
                           max_segments=self.max_segments, untaken=self.untaken)
            self.state["ps"] = body.get("pd", -1)

    def recall(self, ps):
        preset, pl = self.presets[str(ps)], -1
        if "playlist" in preset:
            pl, ps = ps, preset["playlist"]["ps"][0]
            preset = self.presets[str(ps)]
        recall_fields(self.state, preset, self.inactive_segments, lambda: segment(0), self.max_segments)
        self.state.update(ps=ps, pl=pl)


class LookAfterFlash(unittest.TestCase):
    """The look a flash puts back is checked by the rule install's restore_look uses: a playlist the lamp played must
    play again, and its own entries decide brightness and segments; any other look must read back its brightness, the
    same segments, every segment field it carries with the segment's name and whether it is on, and the preset it was."""

    PRESETS = {"0": {},
               "1": {"n": "Eyes", "on": True, "bri": 120, "seg": [segment(53, "squid-eyes.gif")]},
               "2": {"n": "Ink", "on": True, "bri": 120, "seg": [segment(53, "squid-ink.gif")]},
               "3": {"n": "Edge Lake", "on": True, "bri": 200, "seg": [segment(9, sx=60, pal=11)]},
               "4": {"n": "Pair", "on": True, "bri": 120,
                     "seg": [segment(0), segment(53, "squid-ink.gif", id=1, start=34)]},
               "20": {"n": "Cycle", "on": True, "playlist": {"ps": [3, 1], "dur": [300, 300], "r": 0, "end": 0}},
               "21": {"n": "Squid", "on": True, "playlist": {"ps": [1, 2], "dur": [300, 300], "r": 0, "end": 0}}}

    def flash(self, lamp):
        """A whole flash onto `lamp`; returns the exit message (None when it passed) and what was printed."""
        printed = io.StringIO()
        with tempfile.TemporaryDirectory() as snap:
            firmware = os.path.join(snap, "firmware.bin")
            with open(firmware, "wb") as f:
                f.write(flash_image("ESP32"))
            args = SimpleNamespace(expected_vid=2611150, host="lamp", firmware=firmware, release=None, mac=None, cfg_migration=None,
                                   skip_validation=False, snapshot=snap, timeout=1, credentials_file=None)
            with patch.object(wledlab, "get", side_effect=lamp.get), \
                    patch.object(wledlab, "post", side_effect=lamp.post), \
                    patch.object(wledlab, "readback", side_effect=lamp.readback), \
                    patch.object(wledlab.subprocess, "run", side_effect=lamp.upload), \
                    patch.object(wledlab, "wait_for_restart", side_effect=lamp.info), \
                    patch.object(wledlab.time, "sleep"), contextlib.redirect_stdout(printed):
                try:
                    wledlab._cmd_flash(args, None)
                    message = None
                except SystemExit as stop:
                    message = str(stop)
        return message, printed.getvalue()

    def assert_restored(self, lamp):
        message, printed = self.flash(lamp)
        self.assertIsNone(message, printed)
        self.assertIn("  state: restored\n", printed)

    def assert_differs(self, lamp):
        message, printed = self.flash(lamp)
        self.assertIn("  state: DIFFERS from before the flash\n", printed)
        self.assertIn("cfg: unchanged", printed)
        self.assertIn("presets.json: byte-identical", printed)
        self.assertEqual(message, "flash changed more than the firmware; restore from the snapshot")

    def playing(self, playlist, entry):
        preset = self.PRESETS[str(entry)]
        return BootingLamp({"on": True, "bri": preset["bri"], "ps": entry, "pl": playlist, "seg": preset["seg"]},
                           self.PRESETS)

    def test_a_playlist_that_starts_again_on_another_entry_is_restored(self):
        # Cycle played its second entry, Eyes; started again it shows its first, Edge Lake, at another brightness.
        lamp = self.playing(20, 1)
        self.assert_restored(lamp)
        self.assertEqual(lamp.posts[-1], {"on": True, "bri": 120, "tt": 0, "ps": 20, "v": True})
        self.assertEqual((lamp.state["pl"], lamp.state["ps"], lamp.state["bri"]), (20, 3, 200))

    def test_a_playlist_that_does_not_play_again_differs(self):
        # Right after the recall a home automation shows Eyes, the entry that played, alone or in another playlist.
        for preset, playlist in ((1, -1), (21, 21)):
            with self.subTest(house_rule=preset):
                lamp = self.playing(20, 1)
                lamp.house_rule = preset
                self.assert_differs(lamp)
                self.assertEqual((lamp.state["pl"], lamp.state["ps"], lamp.state["bri"]), (playlist, 1, 120))

    def test_an_image_look_that_comes_back_with_another_gif_differs(self):
        # The lamp boots into Ink; the name does not take, so the segment plays squid-ink.gif under Eyes' settings.
        before = {"on": True, "bri": 120, "ps": 1, "pl": -1, "seg": self.PRESETS["1"]["seg"]}
        lamp = BootingLamp(before, self.PRESETS, boot=2)
        lamp.untaken = {"n"}
        self.assert_differs(lamp)
        self.assertEqual(lamp.state["seg"][0]["n"], "squid-ink.gif")

    def test_a_slider_or_option_that_comes_back_different_differs(self):
        for field, value in (("c1", 200), ("o1", True), ("m12", 2)):
            with self.subTest(field=field):
                lamp = BootingLamp({"on": True, "bri": 120, "ps": -1, "pl": -1, "seg": [segment(9, **{field: value})]},
                                   self.PRESETS)
                lamp.untaken = {field}
                self.assert_differs(lamp)

    def test_a_segment_that_comes_back_on_differs(self):
        # The segment was switched off; its "on" does not take, so it stays lit as the boot left it.
        lamp = BootingLamp({"on": True, "bri": 120, "ps": -1, "pl": -1, "seg": [segment(9, on=False)]}, self.PRESETS)
        lamp.untaken = {"on"}
        self.assert_differs(lamp)
        self.assertIs(lamp.state["seg"][0]["on"], True)

    def test_a_segment_the_boot_left_ends_and_one_the_lamp_cannot_make_differs(self):
        # The boot preset Pair leaves a second segment the look does not have: the look's write ends it. A lamp at its
        # segment limit does not make the look's second one.
        with self.subTest("more"):
            lamp = BootingLamp({"on": True, "bri": 120, "ps": -1, "pl": -1, "seg": [segment(9)]}, self.PRESETS, boot=4)
            self.assert_restored(lamp)
            self.assertEqual([seg["id"] for seg in lamp.state["seg"]], [0])
            self.assertEqual(lamp.posts[-1]["seg"][-1], {"id": 1, "stop": 0})
        with self.subTest("fewer"):
            two = [segment(9, stop=34), segment(53, "squid-eyes.gif", id=1, start=34)]
            lamp = BootingLamp({"on": True, "bri": 120, "ps": -1, "pl": -1, "seg": two}, self.PRESETS)
            lamp.max_segments = 1
            self.assert_differs(lamp)
            self.assertEqual([seg["id"] for seg in lamp.state["seg"]], [0])

    def test_an_unnamed_segment_that_reads_back_without_a_name_is_restored(self):
        # The boot preset plays a GIF; the flash writes "" over its name, and WLED then reports no "n" (json.cpp).
        unnamed = {k: v for k, v in segment(9).items() if k != "n"}
        before = {"on": True, "bri": 120, "ps": -1, "pl": -1, "seg": [unnamed]}
        lamp = BootingLamp(before, self.PRESETS, boot=2)
        self.assert_restored(lamp)
        self.assertEqual(lamp.posts[-1]["seg"][0]["n"], "")
        self.assertNotIn("n", lamp.get("lamp", "/json/state")["seg"][0])


class SpareMigration(unittest.TestCase):
    def setUp(self):
        self.info = {"ver": "0.15.3", "arch": "esp32", "release": "ESP32_Ethernet", "mac": "00005e005301", "ip": "192.0.2.20"}
        self.before = {
            "vid": 2508020,
            "nw": {"espnow": True, "linked_remote": "aabbccddeeff", "ins": [{"ssid": "example", "pskl": 12}]},
            "hw": {"led": {"ledma": 0, "ld": True, "prl": True, "fps": 42,
                           "ins": [{"type": 22, "pin": [16], "len": 30}]},
                   "btn": {"max": 4, "ins": [{"type": 2, "pin": [17], "macros": [1, 2, 3]},
                                   {"type": 0, "pin": [-1], "macros": [0, 0, 0]}]},
                   "relay": {"pin": 18, "rev": False}},
            "light": {"tr": {"mode": True, "fx": True, "pal": False, "dur": 7},
                      "gc": {"col": 2.8, "bri": 1, "val": 2.8}},
            "timers": {"ins": []}, "ota": {"lock": False},
            "if": {"live": {"dmx": {"mode": 4}}, "hue": {"ip": [0, 0, 0, 0], "en": False}},
            "um": {"AudioReactive": {"digitalmic": {"type": 5, "pin": [32, 15, -1, -1]}}},
        }
        self.after = {
            "vid": 2610050,
            "nw": {"espnow": True, "linked_remote": ["aabbccddeeff"],
                   "ins": [{"ssid": "example", "pskl": 12, "bssid": ""}]},
            "hw": {"led": {"fps": 42, "ins": [{"type": 22, "pin": [16], "len": 30, "drv": 0, "text": ""}]},
                   "btn": {"max": 32, "ins": [{"type": 2, "pin": [17], "macros": [1, 2, 3]}]},
                   "relay": {"pin": 18, "rev": False}},
            "light": {"tr": {"dur": 7}, "gc": {"col": 2.8, "bri": 1, "val": 2.8}},
            "timers": {"ins": []}, "ota": {"lock": False, "same-subnet": True},
            "if": {"live": {"dmx": {"mode": 4, "inputRxPin": -1, "inputTxPin": -1,
                                      "inputEnablePin": -1, "dmxInputPort": 2}},
                   "hue": {"ip": [192, 0, 2, 0], "en": False}},
            "um": {"AudioReactive": {"digitalmic": {"type": 5, "pin": [32, 15, -1, -1]}},
                   "Syslog": {"enabled": True}},
        }

    def test_reviewed_migration_preserves_hardware_and_remote(self):
        saved = copy.deepcopy(self.before)
        expected = wledlab.cfg_migrate_015_to_16(self.before, self.info)
        self.assertEqual(wledlab.cfg_drift(expected, self.after), [])
        self.assertEqual(self.before, saved)
        self.assertTrue(wledlab.cfg_drift(self.before, self.after))  # opt-in only

    def test_missing_or_changed_settings_are_still_drift(self):
        expected = wledlab.cfg_migrate_015_to_16(self.before, self.info)
        changes = [("nw", "ins", []), ("nw", "linked_remote", []), ("hw", "relay", {}),
                   ("light", "gc", {}), ("um", "AudioReactive", {})]
        for section, key, value in changes:
            with self.subTest(path=f"{section}.{key}"):
                after = copy.deepcopy(self.after)
                after[section][key] = value
                self.assertTrue(wledlab.cfg_drift(expected, after))

    def test_wrong_driver_or_lost_output_is_drift(self):
        expected = wledlab.cfg_migrate_015_to_16(self.before, self.info)
        for key, value in (("drv", 1), ("pin", [2]), ("len", 0)):
            after = copy.deepcopy(self.after)
            after["hw"]["led"]["ins"][0][key] = value
            self.assertTrue(wledlab.cfg_drift(expected, after))

    def test_both_spare_versions_supported(self):
        self.info.update(ver="0.15.1", release="ESP32")
        self.before["nw"]["linked_remote"] = ""
        expected = wledlab.cfg_migrate_015_to_16(self.before, self.info)
        self.assertEqual(expected["nw"]["linked_remote"], [""])

    def test_0154_source_supported(self):
        self.info.update(ver="0.15.4", release="ESP32")
        expected = wledlab.cfg_migrate_015_to_16(self.before, self.info)
        self.assertEqual(wledlab.cfg_drift(expected, self.after), [])

    def test_0154_factory_shape_migrates(self):
        info = {"ver": "0.15.4", "arch": "esp32", "release": "ESP32", "mac": "00005e005301", "ip": "192.0.2.20"}
        saved = copy.deepcopy(FACTORY_0154)
        expected = wledlab.cfg_migrate_015_to_16(FACTORY_0154, info)
        self.assertEqual(FACTORY_0154, saved)
        changed = sorted(d.split(":")[0] for d in wledlab.cfg_drift(FACTORY_0154, expected))
        self.assertEqual(changed, ["hw.btn.ins", "hw.btn.max", "hw.led.ins", "hw.led.ld", "hw.led.ledma", "hw.led.prl",
                                   "if.hue.ip", "if.live.dmx.dmxInputPort", "if.live.dmx.inputEnablePin",
                                   "if.live.dmx.inputRxPin", "if.live.dmx.inputTxPin", "light.tr.fx", "light.tr.mode",
                                   "light.tr.pal", "nw.ins", "nw.linked_remote", "ota.same-subnet"])
        self.assertEqual(expected["hw"]["btn"]["ins"], [{"type": 2, "pin": [17], "macros": [0, 0, 0]}])
        self.assertEqual([(o["pin"], o["drv"], o["text"]) for o in expected["hw"]["led"]["ins"]], [([16], 0, ""), ([2], 0, "")])
        self.assertEqual((expected["nw"]["linked_remote"], expected["if"]["hue"]["ip"]), ([""], [192, 0, 2, 0]))

    def test_other_versions_and_hardware_refused(self):
        for change in ({"ver": "16.0.1"}, {"ver": "0.14.4"}, {"ver": "0.15.2"}, {"ver": "0.15.5"},
                       {"arch": "esp32s3"}, {"release": "custom"}):
            with self.subTest(change=change), \
                    self.assertRaisesRegex(ValueError, "requires a 0.15.1/0.15.3/0.15.4 classic ESP32 controller"):
                wledlab.cfg_migrate_015_to_16(self.before, self.info | change)

    def test_unreviewed_timers_and_outputs_refused(self):
        self.before["timers"]["ins"] = [{"hour": 255, "macro": 1}]
        with self.assertRaisesRegex(ValueError, "timer migration has not been reviewed"):
            wledlab.cfg_migrate_015_to_16(self.before, self.info)
        self.before["timers"]["ins"] = []
        self.before["hw"]["led"]["ins"][0]["type"] = 30
        with self.assertRaisesRegex(ValueError, "only been reviewed for WS281x RGB outputs"):
            wledlab.cfg_migrate_015_to_16(self.before, self.info)

    def test_unused_button_with_macro_refused(self):
        self.before["hw"]["btn"]["ins"][1]["macros"] = [7, 0, 0]
        with self.assertRaisesRegex(ValueError, "unassigned button contains settings"):
            wledlab.cfg_migrate_015_to_16(self.before, self.info)

    def test_configured_hue_and_network_settings_preserved(self):
        self.before["if"]["hue"]["ip"] = [192, 0, 2, 40]
        self.before["nw"]["ins"][0]["ip"] = [192, 0, 2, 20]
        expected = wledlab.cfg_migrate_015_to_16(self.before, self.info)
        self.assertEqual(expected["if"]["hue"]["ip"], [192, 0, 2, 40])
        self.assertEqual(expected["nw"]["ins"][0]["ip"], [192, 0, 2, 20])

    def test_unexpected_dmx_pin_and_ota_access_change_are_drift(self):
        expected = wledlab.cfg_migrate_015_to_16(self.before, self.info)
        after = copy.deepcopy(self.after)
        after["if"]["live"]["dmx"]["inputRxPin"] = 16
        after["ota"]["same-subnet"] = False
        drift = wledlab.cfg_drift(expected, after)
        self.assertEqual(len(drift), 2)

    def preflight(self, info, cfg, **changed):
        """cmd_flash offline with every argument it reads up to the upload; returns its exit message and the upload
        mock. A refusal that lets the flash go on reaches the upload, which then stops it."""
        with tempfile.TemporaryDirectory() as snap:
            firmware = os.path.join(snap, "firmware.bin")
            with open(firmware, "wb") as f:
                f.write(flash_image(raw=changed.pop("image", image(info["release"]))))
            args = SimpleNamespace(**{"expected_vid": 2611150, "host": "lamp", "firmware": firmware, "release": None, "mac": None,
                                      "cfg_migration": None, "skip_validation": False, "snapshot": snap, "timeout": 1,
                                      "credentials_file": None} | changed)
            with patch.object(wledlab, "get", side_effect=[info | {"vid": 2508020, "uptime": 60}, cfg, {"seg": []}]), \
                    patch.object(wledlab, "readback", return_value=b"{}"), \
                    patch.object(wledlab.subprocess, "run", side_effect=SystemExit("uploaded")) as upload, \
                    self.assertRaises(SystemExit) as stop:
                wledlab.cmd_flash(args)
        return str(stop.exception), upload

    def test_preflight_refuses_wrong_mac_before_upload(self):
        message, upload = self.preflight(self.info, self.before, mac="ff:ff:ff:ff:ff:ff")
        upload.assert_not_called()
        self.assertEqual(message, "REFUSED: controller MAC does not match --mac")

    def test_preflight_refuses_unreviewed_migration_before_upload(self):
        self.before["timers"]["ins"] = [{"hour": 255}]
        message, upload = self.preflight(self.info, self.before, cfg_migration="0.15-to-16.0.1")
        upload.assert_not_called()
        self.assertRegex(message, "^REFUSED: timer migration has not been reviewed")

    def test_preflight_refuses_unreviewed_source_version_before_upload(self):
        for ver in ("0.15.2", "0.15.5"):
            with self.subTest(ver=ver):
                message, upload = self.preflight(self.info | {"ver": ver}, self.before, cfg_migration="0.15-to-16.0.1")
                upload.assert_not_called()
                self.assertRegex(message, "^REFUSED: 0.15-to-16.0.1 migration requires a 0.15.1/0.15.3/0.15.4 classic")

    def test_preflight_reaches_the_upload_for_a_0154_source(self):
        """Control for the refusals above: the same call with a reviewed 0.15.4 source gets to the upload."""
        message, upload = self.preflight(self.info | {"ver": "0.15.4", "release": "ESP32"}, FACTORY_0154,
                                         cfg_migration="0.15-to-16.0.1")
        upload.assert_called_once()
        self.assertEqual(message, "uploaded")

    def test_preflight_refuses_an_image_of_another_release_before_upload(self):
        message, upload = self.preflight(self.info | {"release": "ESP32"}, self.before, image=image("ESP32_Ethernet"))
        upload.assert_not_called()
        self.assertEqual(message, "REFUSED: the image is release 'ESP32_Ethernet', the lamp runs 'ESP32'; nothing was "
                                  "written (--skip-validation when the release changes on purpose)")

    def test_preflight_refuses_an_image_without_a_release_name_before_upload(self):
        for name, data in (("no structure", bytes(8192)), ("wrong hash", image("ESP32", hash_ok=False))):
            with self.subTest(name):
                message, upload = self.preflight(self.info | {"release": "ESP32"}, self.before, image=data)
                upload.assert_not_called()
                self.assertEqual(message, "REFUSED: firmware.bin declares no WLED release name; nothing was written")

    def test_preflight_refuses_an_image_with_a_newer_description_before_upload(self):
        """The lamp is told to skip its whole check, and from description version 2 on that check is more than the
        release name."""
        newer = image("ESP32", version=2)
        message, upload = self.preflight(self.info | {"release": "ESP32"}, self.before, image=newer)
        upload.assert_not_called()
        self.assertEqual(message, "REFUSED: the image's description has version 2, and this tool knows the check of "
                                  "version 1 only; nothing was written (--skip-validation flashes it unchecked)")
        message, upload = self.preflight(self.info | {"release": "ESP32"}, self.before, image=newer, skip_validation=True)
        upload.assert_called_once()
        self.assertEqual(message, "uploaded")

    def test_a_missing_firmware_file_is_refused_before_the_lamp_is_asked(self):
        """Also with --skip-validation, where no check opens the file: curl would fail and the tool restart the lamp."""
        with tempfile.TemporaryDirectory() as folder:
            args = SimpleNamespace(expected_vid=2611150, host="lamp", firmware=os.path.join(folder, "firmware.bin"), skip_validation=True,
                                   credentials_file="credentials.json")
            with patch.object(wledlab, "get") as get, patch.object(wledlab, "settings_access") as access, \
                    patch.object(wledlab.subprocess, "run") as upload, self.assertRaises(SystemExit) as stop:
                wledlab.cmd_flash(args)
        for mock in (get, access, upload):
            mock.assert_not_called()
        self.assertEqual(str(stop.exception), f"REFUSED: no firmware file at {args.firmware}; the lamp was not asked anything")

    def test_skip_validation_lets_another_release_reach_the_upload(self):
        message, upload = self.preflight(self.info | {"release": "ESP32"}, self.before, image=image("ESP32_Ethernet"),
                                         skip_validation=True)
        upload.assert_called_once()
        self.assertEqual(message, "uploaded")

    def test_the_upload_tells_the_lamp_to_skip_its_own_release_check(self):
        """The check is release_refusal's; the lamp's own refuses equal names on some builds and resets its segments."""
        _, upload = self.preflight(self.info | {"release": "ESP32"}, self.before)
        command = upload.call_args.args[0]
        self.assertEqual(command[:4], ["curl", "-s", "-m", "300"])
        self.assertEqual(command[-1], "http://lamp/update")
        fields = [command[i + 1] for i in range(len(command) - 1) if command[i] == "-F"]
        self.assertEqual(fields[0], "skipValidation=1")
        self.assertRegex(fields[1], r"^update=@.*firmware\.bin$")
        self.assertEqual(len(fields), 2)


class GammaPlacement(unittest.TestCase):
    """A GLORB's factory gc 2.8 sits on the source in fleet_glorb (/json/info "gamma" "source-0.14.4", the same string in
    its image); an image without it is taken for stock WLED 16, whose show() would put that table on the whole frame
    as well. flash resets the lamp's colour gamma to 1 before such an image goes on, and leaves every other case alone."""

    GLORB = {"ver": "16.0.1", "release": "ESP32-S3_8MB_qspi", "mac": "00005e005302"}

    def preflight(self, info, gc, source_image):
        cfg = {"light": {"gc": gc}, "ota": {"lock": False}}
        reads = {"cfg": copy.deepcopy(cfg)}
        calls = []

        def get(host, path):
            calls.append(("get", path))
            return {"/json/info": info | {"vid": 2611300, "uptime": 60}, "/json/cfg": copy.deepcopy(reads["cfg"]),
                    "/json/state": {"seg": []}}[path]

        def post(host, path, body):
            calls.append(("post", path, copy.deepcopy(body)))
            if path == "/json/cfg":
                reads["cfg"] = wledlab._merged(reads["cfg"], body)

        with tempfile.TemporaryDirectory() as snap:
            firmware = os.path.join(snap, "firmware.bin")
            with open(firmware, "wb") as f:
                f.write(flash_image(info["release"], vid=2611211, payload=b"gamma\0source-0.14.4\0" if source_image else b""))
            args = SimpleNamespace(expected_vid=2611211, host="lamp", firmware=firmware, release=None, mac=None, cfg_migration=None,
                                   skip_validation=False, snapshot=snap, timeout=1, credentials_file=None)
            with patch.object(wledlab, "get", side_effect=get), patch.object(wledlab, "post", side_effect=post), \
                    patch.object(wledlab, "readback", return_value=b"{}"), \
                    patch.object(wledlab.subprocess, "run", side_effect=SystemExit("uploaded")), \
                    contextlib.redirect_stdout(io.StringIO()), self.assertRaises(SystemExit) as stop:
                wledlab.cmd_flash(args)
        self.assertEqual(str(stop.exception), "uploaded")
        return [c for c in calls if c[0] == "post"], reads["cfg"]

    def run_flash(self, upload, lock=False, access=None):
        """A whole flash of an image without source gamma onto a GLORB at gc 2.8 that runs one with it. `upload`
        decides what the lamp runs afterwards: ("source" or "output", curl's exit). Returns the exit message, the
        lamp's last gc and image, and what was printed."""
        lamp = {"image": "source", "gc": {"bri": 1, "col": 2.8, "val": 2.8}, "uptime": 600}

        def info():
            return self.GLORB | {"vid": 2611300 if lamp["image"] == "source" else 2611211, "uptime": lamp["uptime"]} | \
                ({"gamma": "source-0.14.4"} if lamp["image"] == "source" else {})

        def get(host, path):
            return {"/json/info": info(), "/json/cfg": {"light": {"gc": copy.deepcopy(lamp["gc"])}, "ota": {"lock": lock}},
                    "/json/state": {"seg": [], "on": True, "bri": 45}}[path]

        def post(host, path, body):
            if path == "/json/cfg":
                lamp["gc"] = copy.deepcopy(body["light"]["gc"])

        def run(cmd, **kw):
            lamp["image"], code = upload
            lamp["uptime"] = 5
            return SimpleNamespace(returncode=code, stdout="Update successful!" if code == 0 else "", stderr="")

        printed = io.StringIO()
        with tempfile.TemporaryDirectory() as snap:
            firmware = os.path.join(snap, "firmware.bin")
            with open(firmware, "wb") as f:
                f.write(flash_image("ESP32-S3_8MB_qspi", vid=2611211))
            args = SimpleNamespace(expected_vid=2611211, host="lamp", firmware=firmware, release=None, mac=None, cfg_migration=None,
                                   skip_validation=False, snapshot=snap, timeout=1, credentials_file=None)
            with patch.object(wledlab, "get", side_effect=get), patch.object(wledlab, "post", side_effect=post), \
                    patch.object(wledlab, "readback", return_value=b"{}"), patch.object(wledlab.subprocess, "run", side_effect=run), \
                    patch.object(wledlab.time, "sleep"), patch.object(wledlab, "wait_for_restart", side_effect=lambda *x: info()), \
                    contextlib.redirect_stdout(printed), contextlib.redirect_stderr(io.StringIO()):
                try:
                    wledlab._cmd_flash(args, access)
                    message = None
                except (SystemExit, RuntimeError) as stop:
                    message = str(stop)
        return message, lamp, printed.getvalue()

    def test_a_failed_upload_puts_the_gamma_back_only_on_the_image_that_keeps_it_on_the_source(self):
        message, lamp, _ = self.run_flash(("source", 28))  # refused: the old image runs on
        self.assertEqual((lamp["image"], lamp["gc"]["col"]), ("source", 2.8))
        self.assertIn("its colour gamma is back", message)
        message, lamp, _ = self.run_flash(("output", 28))  # curl timed out, but the lamp took the image
        self.assertEqual((lamp["image"], lamp["gc"]["col"]), ("output", 1))
        self.assertIn("runs vid 2611211 without the gamma on the source, so its colour gamma stays 1", message)

    def test_a_refusal_before_the_upload_leaves_the_gamma_as_it_was(self):
        message, lamp, _ = self.run_flash(("output", 0), lock=True)
        self.assertEqual(message, "REFUSED: OTA is locked; supply --credentials-file")
        self.assertEqual(lamp["gc"]["col"], 2.8)

    def test_a_failure_to_unlock_ota_puts_the_gamma_back(self):
        class Access:
            def unlock_ota(self, ota):
                raise RuntimeError("no answer")

        message, lamp, _ = self.run_flash(("output", 0), lock=True, access=Access())
        self.assertEqual(message, "no answer")
        self.assertEqual((lamp["image"], lamp["gc"]["col"]), ("source", 2.8))

    def test_a_lamp_back_on_the_old_image_gets_its_gamma_back_and_says_so(self):
        message, lamp, printed = self.run_flash(("source", 0))  # accepted, but the old partition booted
        self.assertIn("the lamp runs build 2611300 after the flash; expected 2611211", message)
        self.assertEqual(lamp["gc"]["col"], 2.8)
        self.assertIn("light.gc: back to", printed)
        self.assertIn("cfg: unchanged", printed)
        message, lamp, printed = self.run_flash(("output", 0))  # the image went on: gc 1 stays
        self.assertIsNone(message, printed)
        self.assertEqual(lamp["gc"]["col"], 1)
        self.assertNotIn("back to", printed)

    def test_an_image_without_source_gamma_gets_a_lamp_whose_colour_gamma_is_1(self):
        # A rollback to an older fleet_glorb or a stock image on a GLORB that runs the factory's gamma on the source
        posts, cfg = self.preflight(self.GLORB | {"gamma": "source-0.14.4"}, {"bri": 1, "col": 2.8, "val": 2.8}, False)
        self.assertEqual(posts, [("post", "/json/cfg", {"light": {"gc": {"bri": 1, "col": 1, "val": 1}}})])
        self.assertEqual(cfg["light"]["gc"], {"bri": 1, "col": 1, "val": 1})

    def test_an_image_with_source_gamma_keeps_the_lamps_gamma(self):
        posts, cfg = self.preflight(self.GLORB | {"gamma": "source-0.14.4"}, {"bri": 1, "col": 2.8, "val": 2.8}, True)
        self.assertEqual(posts, [])
        self.assertEqual(cfg["light"]["gc"]["col"], 2.8)

    def test_a_lamp_whose_gamma_sits_on_the_output_is_left_alone(self):
        # An image without the marker has its table at the output, where its light.gc belongs (the families in
        # fleet/colour-contract.md); a GLORB whose light.gc.col reads 1 needs nothing.
        for info, gc in ((self.GLORB | {"release": "ESP32"}, {"col": 2.8, "val": 2.8}),
                         (self.GLORB | {"gamma": "source-0.14.4"}, {"bri": 1, "col": 1, "val": 1})):
            with self.subTest(info=info, gc=gc):
                posts, _ = self.preflight(info, gc, False)
                self.assertEqual(posts, [])


class ExoyOriginalBytes(unittest.TestCase):
    """um.Exoy.orig_limit true means the original firmware's limited wire bytes only on an Exoy image that reports
    /json/info "exoy_output" "original-direct" (and carries the string); any other image would process the output
    twice. flash turns it off just before such an image goes on, and back on only where the old image still runs."""

    EXOY = {"ver": "16.0.1", "release": "ESP32", "mac": "00005e005303"}
    UM = {"AudioReactive": {"enabled": True}, "Syslog": {"hostname": "tycdodecalinks", "port": 1515},
          "Exoy": {"period_us": 0, "orig_limit": True}}

    def run_flash(self, upload, direct_image=False, lock=False, access=None):
        """A whole flash onto an Exoy lamp at orig_limit true that runs the direct image (vid 2611301). `upload`:
        what the lamp runs afterwards, "old" or "new" (vid 2611290, no exoy_output), and curl's exit code."""
        lamp = {"image": "old", "um": copy.deepcopy(self.UM), "uptime": 600, "posts": []}

        def info():
            old = lamp["image"] == "old"
            return self.EXOY | {"vid": 2611301 if old else 2611290, "uptime": lamp["uptime"]} | \
                ({"exoy_output": "original-direct"} if old else {})

        def get(host, path):
            return {"/json/info": info(),
                    "/json/cfg": {"um": copy.deepcopy(lamp["um"]), "nw": {"espnow": True, "linked_remote": ["00005e00530a"]},
                                  "ota": {"lock": lock}},
                    "/json/state": {"seg": [], "on": True, "bri": 128}}[path]

        def post(host, path, body):
            lamp["posts"].append((path, copy.deepcopy(body)))
            if path == "/json/cfg" and "um" in body:
                lamp["um"] = wledlab._merged(lamp["um"], body["um"])

        def run(cmd, **kw):
            lamp["image"], code = upload
            lamp["uptime"] = 5
            return SimpleNamespace(returncode=code, stdout="Update successful!" if code == 0 else "", stderr="")

        printed = io.StringIO()
        with tempfile.TemporaryDirectory() as snap:
            firmware = os.path.join(snap, "firmware.bin")
            with open(firmware, "wb") as f:
                f.write(flash_image("ESP32", vid=2611301 if direct_image else 2611290,
                                    payload=b"exoy_output\0original-direct\0" if direct_image else b""))
            args = SimpleNamespace(expected_vid=2611301 if direct_image else 2611290, host="lamp", firmware=firmware, release=None, mac=None, cfg_migration=None,
                                   skip_validation=False, snapshot=snap, timeout=1, credentials_file=None)
            with patch.object(wledlab, "get", side_effect=get), patch.object(wledlab, "post", side_effect=post), \
                    patch.object(wledlab, "readback", return_value=b"{}"), patch.object(wledlab.subprocess, "run", side_effect=run), \
                    patch.object(wledlab.time, "sleep"), patch.object(wledlab, "wait_for_restart", side_effect=lambda *x: info()), \
                    contextlib.redirect_stdout(printed), contextlib.redirect_stderr(io.StringIO()):
                try:
                    wledlab._cmd_flash(args, access)
                    message = None
                except (SystemExit, RuntimeError) as stop:
                    message = str(stop)
        return message, lamp, printed.getvalue()

    def cfg_posts(self, lamp):
        return [body for path, body in lamp["posts"] if path == "/json/cfg"]

    def test_an_image_without_the_direct_output_gets_orig_limit_off_and_says_so(self):
        message, lamp, printed = self.run_flash(("new", 0))
        self.assertIsNone(message, printed)
        self.assertIs(lamp["um"]["Exoy"]["orig_limit"], False)
        self.assertIn("um.Exoy.orig_limit: true -> false", printed)
        self.assertIn("cfg: unchanged", printed)
        # one write, over the lamp's own usermod blocks and remotes (a "um" write runs every usermod's reader)
        body, = self.cfg_posts(lamp)
        self.assertEqual(body["um"]["Syslog"], self.UM["Syslog"])
        self.assertEqual(body["nw"]["linked_remote"], ["00005e00530a"])

    def test_an_image_with_the_direct_output_keeps_it(self):
        message, lamp, printed = self.run_flash(("new", 0), direct_image=True)
        self.assertEqual(self.cfg_posts(lamp), [])
        self.assertNotIn("orig_limit", printed)

    def test_a_failed_upload_turns_it_back_on_only_on_the_old_image(self):
        message, lamp, _ = self.run_flash(("old", 28))
        self.assertIs(lamp["um"]["Exoy"]["orig_limit"], True)
        self.assertIn("um.Exoy.orig_limit is back at true", message)
        message, lamp, _ = self.run_flash(("new", 28))  # curl timed out, but the lamp took the image
        self.assertIs(lamp["um"]["Exoy"]["orig_limit"], False)
        self.assertIn("it runs vid 2611290, so um.Exoy.orig_limit stays false", message)

    def test_a_lamp_back_on_the_old_partition_gets_it_back_and_says_so(self):
        message, lamp, printed = self.run_flash(("old", 0))
        self.assertIn("the lamp runs build 2611301 after the flash; expected 2611290", message)
        self.assertIs(lamp["um"]["Exoy"]["orig_limit"], True)
        self.assertIn("um.Exoy.orig_limit: back to true: the lamp still runs vid 2611301", printed)
        self.assertIn("cfg: unchanged", printed)

    def test_a_refusal_leaves_it_alone(self):
        message, lamp, _ = self.run_flash(("new", 0), lock=True)
        self.assertEqual(message, "REFUSED: OTA is locked; supply --credentials-file")
        self.assertEqual(self.cfg_posts(lamp), [])
        self.assertIs(lamp["um"]["Exoy"]["orig_limit"], True)

    def test_a_failure_to_unlock_ota_turns_it_back_on(self):
        class Access:
            def unlock_ota(self, ota):
                raise RuntimeError("no answer")

        message, lamp, _ = self.run_flash(("new", 0), lock=True, access=Access())
        self.assertEqual(message, "no answer")
        self.assertEqual((lamp["image"], lamp["um"]["Exoy"]["orig_limit"]), ("old", True))


class ImageRelease(unittest.TestCase):
    def write(self, data):
        handle, path = tempfile.mkstemp(suffix=".bin")
        self.addCleanup(os.remove, path)
        with os.fdopen(handle, "wb") as f:
            f.write(data)
        return path

    def test_reads_the_name_where_the_firmware_finds_it(self):
        self.assertEqual(wledlab.image_release(self.write(image("ESP32"))), ("ESP32", 1))
        self.assertEqual(wledlab.image_release(self.write(flash_image("ESP32-S3_8MB_qspi", vid=2611211))), ("ESP32-S3_8MB_qspi", 1))
        self.assertEqual(wledlab.image_release(self.write(image("ESP8266", at=4096))), ("ESP8266", 1))
        self.assertEqual(wledlab.image_release(self.write(image("ESP32", version=2))), ("ESP32", 2))

    def test_the_hash_is_the_one_a_real_image_carries(self):
        # exoy_domraem.bin 393bc20d... (vid 2611181): description version 1 in bytes 292..295, its release name "ESP32"
        # at 344, the hash in 392..395, the version an update may come from (0.15.3) in 396..398.
        data = image("ESP32")
        self.assertEqual(data[292:296], b"\x01\0\0\0")
        self.assertEqual(data[344:349], b"ESP32")
        self.assertEqual(int.from_bytes(data[392:396], "little"), 0x0D0E7972)
        self.assertEqual(data[396:399], bytes([0, 15, 3]))

    def test_a_structure_with_a_wrong_hash_is_passed_over(self):
        self.assertIsNone(wledlab.image_release(self.write(image("ESP32", hash_ok=False))))
        both = image("ESP32", hash_ok=False) + image("ESP32_Ethernet")[1:]
        self.assertEqual(wledlab.image_release(self.write(both)), ("ESP32_Ethernet", 1))

    def test_no_name_in_an_image_without_the_structure_or_with_an_empty_name(self):
        self.assertIsNone(wledlab.image_release(self.write(bytes(8192))))
        self.assertIsNone(wledlab.image_release(self.write(image(""))))
        self.assertIsNone(wledlab.image_release(self.write(b"\xe9" + bytes(287) + b"STSW" + bytes(20))))

    def test_the_rule_is_the_firmwares(self):
        path = self.write(image("ESP32"))
        self.assertIsNone(wledlab.release_refusal(path, "ESP32"))
        self.assertIsNone(wledlab.release_refusal(path, "ESP32_V4"))
        self.assertIsNone(wledlab.release_refusal(self.write(image("ESP32_V4")), "ESP32"))
        self.assertIn("the image is release 'ESP32', the lamp runs 'ESP32_Ethernet'", wledlab.release_refusal(path, "ESP32_Ethernet"))
        self.assertIn("the lamp runs None", wledlab.release_refusal(path, None))
        self.assertIn("description has version 2", wledlab.release_refusal(self.write(image("ESP32", version=2)), "ESP32"))


class FailedUpload(unittest.TestCase):
    """An upload that ends without the new firmware: what the tool says and how it leaves the lamp."""

    INFO = {"ver": "16.0.1", "vid": 2611180, "release": "ESP32", "mac": "00005e005301", "uptime": 5000}
    STATE = {"on": False, "bri": 129, "ps": -1, "pl": -1, "mainseg": 0, "seg": [{"id": 0, "fx": 251, "sx": 0}]}
    REFUSAL = ("OTA refused or failed (curl 0): Update failed! Firmware release name mismatch: current='ESP32', "
               "uploaded='ESP32??'. Enable 'Ignore firmware validation' to proceed anyway. Back\n")
    RESTART = ("lamp", "/json/state", {"rb": True})
    LOOK = ("lamp", "/json/state", {"on": False, "bri": 129, "mainseg": 0, "tt": 0,
                                    "seg": [{"id": 0, "fx": 251, "sx": 0, "n": ""}], "v": True})
    # The boot state the restart leaves (cfg "def"), which the undo reads before it writes the look.
    BOOT = {"def": {"ps": 0, "on": False, "bri": 129}}
    BOOTED = {"on": False, "bri": 129, "ps": -1, "pl": -1, "mainseg": 0, "seg": [{"id": 0, "fx": 0}]}

    def flash(self, page, info_after, restarted=None, run=None, info=None, state_after=None):
        """cmd_flash with the lamp answering the upload with `page`, the undo's /json/info with `info_after` (an
        exception is raised) and the state read after the look with `state_after` (the state from before). The clock
        stands at 1000 and moves in the tool's sleeps and by two seconds in every state post (a post that had to be
        tried again). Returns the exit message, stderr (`said`), the state posts and the wait_for_restart mock."""
        answers = [info or self.INFO, {"ota": {}}, self.STATE, info_after, self.BOOT, self.BOOTED, state_after or self.STATE]
        clock, said = [1000.0], io.StringIO()

        def get(*args, **kwargs):
            answer = answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer

        def sleep(seconds):
            clock[0] += seconds
        with tempfile.TemporaryDirectory() as snap:
            firmware = os.path.join(snap, "firmware.bin")
            with open(firmware, "wb") as f:
                f.write(flash_image("ESP32", vid=2611181))
            args = SimpleNamespace(expected_vid=2611181, host="lamp", firmware=firmware, release="ESP32", mac=None, cfg_migration=None,
                                   skip_validation=False, snapshot=snap, timeout=1, credentials_file=None)
            answer = SimpleNamespace(returncode=0, stdout=page.decode("utf-8", "replace"), stderr="")
            with patch.object(wledlab, "get", side_effect=get), \
                    patch.object(wledlab, "readback", return_value=b"{}"), \
                    patch.object(wledlab, "post", side_effect=lambda *args: sleep(2)) as post, \
                    patch.object(wledlab.time, "sleep", side_effect=sleep), \
                    patch.object(wledlab.time, "time", side_effect=lambda: clock[0]), \
                    patch.object(wledlab, "wait_for_restart", return_value=restarted) as wait, \
                    patch.object(wledlab.subprocess, "run", **({"side_effect": run} if run else {"return_value": answer})), \
                    contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(said), \
                    self.assertRaises(SystemExit) as stop:
                wledlab.cmd_flash(args)
        return SimpleNamespace(message=str(stop.exception), said=said.getvalue(),
                               posts=[call.args for call in post.call_args_list], wait=wait)

    def test_a_refusal_after_the_upload_began_restarts_the_lamp_and_puts_its_look_back(self):
        result = self.flash(REFUSED_PAGE, self.INFO | {"uptime": 5004}, restarted={"uptime": 9, "vid": 2611180})
        self.assertEqual(result.posts, [self.RESTART, self.LOOK])
        # the restart is asked three seconds after the lamp's answer, and awaited from the moment before it was asked
        # (the post takes two seconds here), for --timeout
        result.wait.assert_called_once_with("lamp", 1003.0, 1)
        self.assertEqual(result.said, self.REFUSAL)
        self.assertEqual(result.message, "The lamp was restarted to undo the segment reset of the upload, runs vid 2611180 "
                                         "and got its look back")

    def test_whatever_the_undo_meets_the_lamps_answer_and_a_sentence_about_the_lamp_remain(self):
        """An answer cut short is no URLError (http.client.IncompleteRead, BadStatusLine); neither is an OSError from
        reading the answer. The tool once ended in a traceback there and the lamp's answer was lost. The sentence
        stays one line, also when the error quotes a line of the lamp's with its line end."""
        for error in (http.client.IncompleteRead(b"{"), http.client.BadStatusLine("garbage\r\n"), OSError("reset"),
                      urllib.error.URLError("refused"), KeyError("uptime"), RuntimeError("anything")):
            with self.subTest(type(error).__name__):
                result = self.flash(REFUSED_PAGE, error)
                self.assertEqual(result.said, self.REFUSAL)
                self.assertRegex(result.message, rf"^The lamp could not be put back as it was \({type(error).__name__}: .*\): "
                                                 "check it$")
                self.assertEqual(result.posts, [])

    def test_a_look_that_does_not_take_after_the_undo_is_named(self):
        for change in ({"bri": 1}, {"seg": [{"id": 0, "fx": 0, "sx": 0}]}):
            with self.subTest(change=change):
                result = self.flash(REFUSED_PAGE, self.INFO | {"uptime": 4}, state_after=self.STATE | change)
                self.assertEqual(result.posts, [self.LOOK])
                self.assertEqual(result.message, "The lamp restarted by itself, runs vid 2611180 and its look does not "
                                                 "read back as before the upload: check it")

    def test_a_lamp_that_does_not_come_back_from_that_restart_is_named(self):
        result = self.flash(REFUSED_PAGE, self.INFO | {"uptime": 5004}, restarted=None)
        self.assertEqual(result.posts, [self.RESTART])
        self.assertEqual(result.message, "The lamp did not come back from the restart that undoes the upload's segment "
                                         "reset: check it")

    def test_a_lamp_that_restarted_by_itself_only_gets_its_look_back(self):
        """Read from the uptime alone: into the new firmware, or back into the old one after a crash (same vid)."""
        for vid in (2611181, 2611180):
            with self.subTest(vid=vid):
                result = self.flash(REFUSED_PAGE, self.INFO | {"uptime": 4, "vid": vid})
                self.assertEqual(result.posts, [self.LOOK])
                result.wait.assert_not_called()
                self.assertEqual(result.message, f"The lamp restarted by itself, runs vid {vid} and got its look back")

    def test_a_lamp_flashed_right_after_its_boot_is_restarted_when_its_uptime_went_on(self):
        result = self.flash(REFUSED_PAGE, self.INFO | {"uptime": 9}, restarted={"uptime": 5, "vid": 2611180},
                            info=self.INFO | {"uptime": 6})
        self.assertEqual(result.posts, [self.RESTART, self.LOOK])

    def test_a_refusal_for_access_leaves_the_lamp_alone(self):
        result = self.flash(DENIED_PAGE, self.INFO)
        self.assertEqual(result.posts, [])
        result.wait.assert_not_called()
        self.assertEqual(result.said, "OTA refused or failed (curl 0): Access Denied Please unlock OTA in security settings! "
                                      "Back\n")
        self.assertEqual(result.message, "The lamp refused access before the upload began and is as it was")

    def test_an_answer_with_bytes_that_are_no_text_is_read(self):
        """The lamp's page through a real process, decoded as cmd_flash asks for it: TycDodecaRechts's refusal held
        0xe9 after the name, and the tool ended in a UnicodeDecodeError instead of the lamp's words."""
        real_run = wledlab.subprocess.run

        def run(command, **kwargs):
            return real_run([sys.executable, "-c", f"import sys; sys.stdout.buffer.write({REFUSED_PAGE!r})"], **kwargs)
        result = self.flash(REFUSED_PAGE, self.INFO | {"uptime": 5004}, restarted={"uptime": 9, "vid": 2611180}, run=run)
        self.assertEqual(result.said, self.REFUSAL)


class WaitForRestart(unittest.TestCase):
    """The wait itself: a lamp has restarted once its uptime is shorter than the time since the restart was asked."""

    def wait(self, answers, timeout):
        """wait_for_restart, asked at clock 1000, with /json/info answering in turn (an exception is raised, bytes are
        the body, a dict is served as JSON; the last answer repeats). The clock moves in the tool's sleeps only.
        Returns the result and the clock at the end."""
        clock = [1000.0]

        def urlopen(url, timeout=None):
            self.assertEqual(url, "http://lamp/json/info")
            answer = answers.pop(0) if len(answers) > 1 else answers[0]
            if isinstance(answer, Exception):
                raise answer
            return io.BytesIO(answer if isinstance(answer, bytes) else json.dumps(answer).encode())

        def sleep(seconds):
            clock[0] += seconds
        with patch.object(wledlab.urllib.request, "urlopen", side_effect=urlopen), \
                patch.object(wledlab.time, "sleep", side_effect=sleep), \
                patch.object(wledlab.time, "time", side_effect=lambda: clock[0]):
            return wledlab.wait_for_restart("lamp", 1000.0, timeout), clock[0]

    def test_it_waits_through_every_answer_that_is_no_restart(self):
        info, clock = self.wait([
            {"uptime": 8},                         # 1000: booted eight seconds before the restart was asked
            urllib.error.URLError("refused"),      # 1003: down
            http.client.IncompleteRead(b"{"),      # 1006: an answer cut short
            b"<html>",                             # 1009: no JSON
            {"ver": "16.0.1"},                     # 1012: no uptime
            {"uptime": 5015},                      # 1015: still the old run
            {"uptime": 12, "vid": 2611180},        # 1018: started twelve seconds ago, after the restart was asked
        ], timeout=60)
        self.assertEqual(info, {"uptime": 12, "vid": 2611180})
        self.assertEqual(clock, 1018.0)

    def test_a_lamp_that_never_restarts_gives_none_once_the_time_is_up(self):
        info, clock = self.wait([{"uptime": 5000}], timeout=10)
        self.assertIsNone(info)
        self.assertEqual(clock, 1012.0)


class Retry(unittest.TestCase):
    def test_a_lost_request_is_tried_again_also_when_its_answer_was_cut_short(self):
        for error in (http.client.IncompleteRead(b"{"), http.client.BadStatusLine("\x00"), urllib.error.URLError("refused"),
                      TimeoutError(), ConnectionResetError(), OSError("reset")):
            with self.subTest(type(error).__name__):
                answers = [error, "answer"]

                def request():
                    answer = answers.pop(0)
                    if isinstance(answer, Exception):
                        raise answer
                    return answer
                with patch.object(wledlab.time, "sleep"):
                    self.assertEqual(wledlab._retry(request), "answer")

    def test_an_answer_that_is_wrong_is_not_asked_for_again(self):
        calls = []

        def request():
            calls.append(1)
            raise ValueError("no JSON")
        with patch.object(wledlab.time, "sleep"), self.assertRaises(ValueError):
            wledlab._retry(request)
        self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main()
