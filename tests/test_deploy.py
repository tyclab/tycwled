"""The real Python deploy command against the handwritten Wled16 fake in tests/wled16.py."""
import contextlib
import hashlib
import io
import json
import os
import signal
import sys
import unittest
import urllib.error
from types import SimpleNamespace
from unittest.mock import patch

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
import wledlab  # noqa: E402
from test_flash import flash_image, image  # noqa: E402
from test_look import PRESETS, SLOWER, LampCase, gif, wired  # noqa: E402
from wled16 import BLOCK, OTA_PASSWORD, PIN  # noqa: E402

MAC = "00:00:5e:00:53:01"
OLD, NEW = 2611300, 2612010
A, B = "fleet-2611300-1111111", "fleet-2612010-2222222"
C3_EXIT = {"current": 0, "deployed": 0, "pending": 0, "held": 10, "unreachable": 10, "latched": 10, "failed": 1}
EYES = (("squid-eyes.gif", gif("squid-eyes.gif")),)


def marker(tag, state):
    return json.dumps({"family": "fleet", "tag": tag, "commit": "0" * 40, "state": state}, separators=(",", ":")).encode()


def write_bundle(folder, tag, vid=OLD, presets=PRESETS, files=EYES, cfg=({"id": {"name": "TycMoon"}},), release="ESP32",
                 image_release=None, effects=None, schema=1, record=True, usermods=("AudioReactive", "Syslog")):
    """A bundle directory as contract C1 lays it out, with the Moon as its one lamp."""
    def put(relative, data):
        path = os.path.join(folder, relative)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)
        return {"path": relative, "sha256": hashlib.sha256(data).hexdigest()}

    built = put("images/fleet_esp32.bin", flash_image(image_release or release, vid=vid, payload=b"usermods=AudioReactive,Syslog",
                                                      record=record))
    built |= {"release": release, "vid": vid, "usermods": list(usermods), "source": "0" * 64,
              "built_by": tag, "effects": put("images/effects.json", json.dumps(effects).encode()) if effects else None}
    moon = {"image": "fleet_esp32",
            "cfg": [put(f"lamps/moon/cfg/{n}-moon.json", json.dumps(c).encode()) for n, c in enumerate(cfg)],
            "presets": put("lamps/moon/presets.json", json.dumps(presets).encode()),
            "files": [put(f"lamps/moon/files/{name}", raw) | {"name": name} for name, raw in files]}
    manifest = {"schema": schema, "family": "fleet", "tag": tag, "commit": "0" * 40, "wled": "16.0.1", "tool": None,
                "images": {"fleet_esp32": built}, "lamps": {"moon": moon}}
    with open(os.path.join(folder, "bundle.json"), "w") as f:
        json.dump(manifest, f)
    return folder


def writes(lamp):
    """What the tool changed on the lamp: state and cfg bodies, uploads, deletes, the security form and the OTA."""
    return [r for r in lamp.requests if r[0] in ("POST", "UPLOAD", "OTA")
            or (r[0] == "SET" and (r[1].startswith("/edit") or "OP" in (r[2] or {})))]


def unlocks(lamp):
    return [r for r in lamp.requests if r[0] == "SET" and r[2] and "PIN" in r[2] and "OP" not in r[2]]


class Rollout(LampCase):
    def setUp(self):
        super().setUp()
        self.credentials = self.private()
        self.a = write_bundle(os.path.join(self.dir, "a"), A)
        self.b = write_bundle(os.path.join(self.dir, "b"), B, vid=NEW, presets=SLOWER)

    def private(self, **more):
        """The lamp's private file as a rollout writes it: PIN and OTA password, and what `more` names beside them."""
        path = os.path.join(self.dir, f"credentials-{len(os.listdir(self.dir))}.json")
        with open(path, "w") as f:
            json.dump({"pin": PIN, "ota_password": OTA_PASSWORD} | more, f)
        return path

    def moon(self, tag=A, state="done", **kwargs):
        """The Moon as bundle A left it, its marker naming `tag`."""
        lamp = super().moon(**kwargs)
        if tag:
            lamp.files["/tyclamps.json"] = marker(tag, state)
        return lamp

    def deploy(self, lamp, bundle, *options, mac=MAC, key="moon", credentials=None):
        """One deploy run; returns its JSON line (the last line on standard output), checked against contract C3."""
        argv = ["wledlab.py", "deploy", "--bundle", bundle, "--lamp", key, "--host", "lamp", "--mac", mac,
                "--credentials-file", credentials or self.credentials, *options]
        printed = io.StringIO()
        with wired(lamp), patch.object(sys, "argv", argv), contextlib.redirect_stdout(printed), \
                contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as end:
            wledlab.main()
        self.printed = printed.getvalue()
        line = json.loads(self.printed.splitlines()[-1])
        self.assertEqual(set(line), {"lamp", "result", "stage", "from_vid", "to_vid", "flashed", "written", "look", "reason"})
        self.assertIn(line["look"], ("untouched", "restored", "left"))
        self.assertEqual(end.exception.code, C3_EXIT[line["result"]], line)
        self.assertEqual(line["stage"] is None, line["result"] != "failed", line)
        return line

    def assert_locked(self, lamp):
        self.assertEqual((lamp.ota_lock, lamp.cfg["ota"]["lock-wifi"], lamp.pin, lamp.correct_pin), (True, True, PIN, False))


class Deploy(Rollout):
    def test_a_lamp_on_another_build_is_flashed_installed_marked_and_locked(self):
        lamp = self.moon()
        look = lamp.state()
        line = self.deploy(lamp, self.b)
        self.assertEqual(line, {"lamp": "moon", "result": "deployed", "stage": None, "from_vid": OLD, "to_vid": NEW,
                                "flashed": True, "written": ["presets.json"], "look": "restored", "reason": None})
        self.assertEqual((lamp.vid, json.loads(lamp.files["/presets.json"])), (NEW, SLOWER))
        self.assertEqual(lamp.state(), look)
        self.assert_locked(lamp)
        # The marker is the first write, through the settings lock, and the last.
        done = writes(lamp)
        self.assertEqual((done[0][:2], done[0][2]), (("UPLOAD", "/tyclamps.json"), marker(B, "deploying")))
        self.assertEqual((done[-1][:2], done[-1][2]), (("UPLOAD", "/tyclamps.json"), marker(B, "done")))
        self.assertLess(lamp.requests.index(unlocks(lamp)[0]), lamp.requests.index(done[0]))
        self.assertEqual(lamp.requests[-2:], [("SET", "/settings/lock", None), ("SET", "/settings/sec", None)])

    def test_a_lamp_on_another_release_of_the_bundles_wled_major_is_flashed(self):
        # A WLED bump rolls out like any image, and so does the way back: 16.0.0 and 16.1.0 lamps take a 16.0.1 bundle.
        for ver in ("16.0.0", "16.1.0", "16.1.0-b2"):
            with self.subTest(ver=ver):
                lamp = self.moon()
                lamp.ver = ver
                line = self.deploy(lamp, self.b)
                self.assertEqual((line["result"], line["flashed"], lamp.vid), ("deployed", True, NEW))
                self.assert_locked(lamp)

    def test_snapshots_and_temporary_files_stay_in_the_workdir_and_a_default_one_goes(self):
        workdir = os.path.join(self.dir, "work")
        self.assertEqual(self.deploy(self.moon(), self.b, "--workdir", workdir)["result"], "deployed")
        snapshot = os.path.join(workdir, "snapshot")
        self.assertEqual(sorted(os.listdir(snapshot)), ["cfg.json", "info.json", "presets.json", "state.json"])
        self.assertEqual(os.stat(os.path.join(snapshot, "cfg.json")).st_mode & 0o777, 0o600)
        made, real, tempdir = [], wledlab.tempfile.mkdtemp, wledlab.tempfile.tempdir

        def mkdtemp(*args, **kwargs):
            made.append(real(*args, **kwargs))
            return made[-1]
        with patch.object(wledlab.tempfile, "mkdtemp", side_effect=mkdtemp):
            self.assertEqual(self.deploy(self.moon(), self.b)["result"], "deployed")
        self.assertEqual(os.path.dirname(made[1]), made[0])  # the presets' upload folder lies in the run's own
        self.assertFalse(os.path.exists(made[0]))
        self.assertEqual(wledlab.tempfile.tempdir, tempdir)

    def test_a_lamp_on_the_bundles_build_gets_only_what_differs(self):
        lamp = self.moon()
        line = self.deploy(lamp, write_bundle(os.path.join(self.dir, "c"), B, vid=OLD, presets=SLOWER))
        self.assertEqual((line["result"], line["flashed"], line["written"]), ("deployed", False, ["presets.json"]))
        self.assertNotIn("OTA", [r[0] for r in lamp.requests])
        self.assertEqual(lamp.files["/tyclamps.json"], marker(B, "done"))

    def test_a_lamp_that_holds_everything_gets_the_marker_and_no_other_write(self):
        lamp = self.moon(tag=None)
        line = self.deploy(lamp, self.a)
        self.assertEqual((line["result"], line["flashed"], line["written"], line["look"]), ("deployed", False, [], "untouched"))
        self.assertEqual([(r[0], r[1]) for r in writes(lamp)], [("UPLOAD", "/tyclamps.json")] * 2)

    def test_a_look_another_writer_set_after_the_restart_is_left(self):
        # The house controller's reboot rule sets its look a few seconds after the lamp is back; the tool's look,
        # about eight seconds later, would overwrite it with the older one.
        lamp = self.moon()
        newer = {"on": True, "bri": 90, "tt": 0, "seg": [{"id": 0, "fx": 1, "sx": 200}]}
        lamp.boot_writers = [lambda lamp: lamp.write(newer)]
        line = self.deploy(lamp, self.b)
        self.assertEqual((line["result"], line["look"]), ("deployed", "left"))
        state = lamp.state()
        self.assertEqual((state["bri"], state["seg"][0]["fx"], state["seg"][0]["sx"]), (90, 1, 200))
        self.assertEqual([r for r in lamp.requests if r[0] == "POST" and (r[2] or {}).get("v")], [])

    def after_restart(self, *bodies):
        """A lit lamp flashed; after its restart another writer sends `bodies`. Returns the line, the state before and
        the state after."""
        lamp = self.moon()
        lamp.write({"ps": 1})
        lamp.loop()
        before = lamp.state()
        lamp.boot_writers = [lambda lamp: [lamp.write(body) for body in bodies]]
        line = self.deploy(lamp, self.b)
        return line, before, lamp.state()

    def test_after_a_restart_a_lamp_another_writer_keeps_dark_stays_dark(self):
        # The review's cases: a brightness rule writes {"on": false, "bri": 45}, then the room's off look {"on": false}.
        # The power reads as the boot's, but another writer's brightness shows: the power stays off, the segments of
        # the look from before go back (they do not light a dark lamp), the brightness stays.
        for bodies in (({"on": False, "bri": 45},), ({"on": False, "bri": 45}, {"on": False})):
            with self.subTest(bodies=bodies):
                line, before, state = self.after_restart(*bodies)
                self.assertEqual((line["result"], line["look"]), ("deployed", "left"))
                self.assertEqual((state["on"], state["bri"], state["seg"]), (False, 45, before["seg"]))

    def test_after_a_restart_another_writers_power_and_brightness_stay_and_the_segments_go_back(self):
        for body, on, bri in (({"on": True}, True, 200), ({"bri": 90}, True, 90)):
            with self.subTest(body=body):
                line, before, state = self.after_restart(body)
                self.assertEqual((line["look"], state["on"], state["bri"], state["seg"]), ("left", on, bri, before["seg"]))

    def test_after_a_restart_a_solid_colour_another_writer_set_stays(self):
        # Effect 0 without a name, as the boot's default segment, but not its orange (FX.h DEFAULT_COLOR 0xFFA000).
        blue = {"on": True, "bri": 120, "seg": [{"id": 0, "fx": 0, "col": [[0, 0, 255], [0, 0, 0], [0, 0, 0]]}]}
        line, before, state = self.after_restart(blue)
        self.assertEqual((line["look"], state["on"], state["bri"], state["seg"][0]["fx"], state["seg"][0]["col"][0]),
                         ("left", True, 120, 0, [0, 0, 255]))

    def test_after_a_restart_the_line_says_what_it_expected_and_read(self):
        line, before, state = self.after_restart({"on": False, "bri": 45})
        self.assertIn("  state: not the boot state the restart leaves (expected on False, bri 255, no preset, default "
                      "segments; read on False, bri 45, preset -1, effects [0])", self.printed)
        self.assertNotIn("another writer", self.printed)

    def test_a_lamp_another_writer_switched_off_after_the_restart_gets_its_brightness_back_dark(self):
        # The boot lights the lamp, another writer switches it off: its brightness goes back with the power as that
        # writer left it, as a bare brightness would switch the lamp on again (json.cpp deserializeState).
        lamp = self.moon()
        lamp.cfg["def"] = {"ps": 0, "on": True, "bri": 128}
        lamp.write({"ps": 1})
        lamp.loop()
        before = lamp.state()
        lamp.boot_writers = [lambda lamp: lamp.write({"on": False})]
        line = self.deploy(lamp, self.b)
        state = lamp.state()
        self.assertEqual((line["look"], state["on"], state["bri"], state["seg"]), ("left", False, 200, before["seg"]))

    def test_a_boot_preset_presets_json_lacks_is_not_expected_after_the_restart(self):
        # WLED applies no boot preset its presets.json lacks (presets.cpp: ERR_FS_PLOAD, no preset marker).
        lamp = self.moon()
        lamp.cfg["def"] = {"ps": 250, "on": False, "bri": 30}
        lamp.write({"ps": 1})
        lamp.loop()
        before = lamp.state()
        line = self.deploy(lamp, self.b)
        self.assertEqual((line["result"], line["look"], lamp.state()), ("deployed", "restored", before))

    def test_a_restart_the_tool_did_not_follow_with_its_look_is_reported_left(self):
        lamp = self.moon()
        lamp.first_boot_mac = "00005e0053ff"
        line = self.deploy(lamp, self.b)
        self.assertEqual((line["result"], line["flashed"], line["look"]), ("failed", True, "left"))

    def test_a_playlist_started_while_a_shown_file_uploads_is_left_running(self):
        # The lamp showed the GIF as a plain look; its playback ended for the replacement, and the house controller
        # started its cycle meanwhile: the look from before would end that cycle.
        lamp = self.moon()
        lamp.write({"ps": 1})
        lamp.loop()

        def cycle(lamp, method, path, body):
            if (method, body) == ("UPLOAD", gif("squid-ink.gif")) and lamp.playlist < 0:
                lamp.write({"on": True, "playlist": {"ps": [2, 1], "dur": 2400, "transition": 0, "repeat": 0}})
                lamp.loop()
        lamp.watchers.append(cycle)
        line = self.deploy(lamp, write_bundle(os.path.join(self.dir, "c"), B, files=(("squid-eyes.gif", gif("squid-ink.gif")),)))
        self.assertEqual((line["result"], line["look"], lamp.state()["pl"]), ("deployed", "left", 0))

    def test_current_names_only_the_marker_and_build_evidence(self):
        lamp = self.moon(pin="", ota_lock=False)
        lamp.files.pop("/presets.json")
        lamp.files.pop("/squid-eyes.gif")
        line = self.deploy(lamp, self.a)
        self.assertEqual(line["result"], "current")
        self.assertEqual(line["reason"], "build number and done marker match; installed files and locks not checked")
        self.assertEqual([r[1] for r in lamp.requests], ["/json/info", "/tyclamps.json"])
        self.assertEqual(writes(lamp), [])

    def test_a_current_lamp_and_a_plan_write_and_unlock_nothing(self):
        lamp = self.moon()
        line = self.deploy(lamp, self.a)
        self.assertEqual((writes(lamp), unlocks(lamp), [r[0] for r in lamp.requests]), ([], [], ["GET", "GET"]))
        self.assertEqual(line, {"lamp": "moon", "result": "current", "stage": None, "from_vid": OLD,
                                                     "to_vid": OLD, "flashed": False, "written": [], "look": "untouched",
                                                     "reason": "build number and done marker match; installed files and locks not checked"})
        for found in ({}, {"pin": "", "ota_lock": False}):
            with self.subTest(found=found):
                lamp = self.moon(**found)
                line = self.deploy(lamp, self.b, "--plan")
                self.assertEqual((line["result"], line["reason"]), ("pending", f"flash {OLD} to {NEW}, then install; marker {A} done"))
                self.assertEqual((writes(lamp), unlocks(lamp)), ([], []))
        self.assertEqual(self.deploy(self.moon(tag=B, state="deploying"), self.a, "--plan")["result"], "pending")

    def test_a_lamp_playing_a_live_stream_is_held_and_one_that_does_not_answer_unreachable(self):
        lamp = self.moon()
        lamp.live_stream = True
        line = self.deploy(lamp, self.b, "--force")
        self.assertEqual((line["result"], line["reason"], writes(lamp)), ("held", "the lamp plays a live stream", []))
        lamp = self.moon()
        lamp.down = True
        line = self.deploy(lamp, self.b, "--force")
        self.assertEqual((line["result"], line["from_vid"], lamp.requests), ("unreachable", None, []))

    def test_a_broken_off_rollout_latches_and_force_rolls_it_out(self):
        lamp = self.moon(tag=B, state="deploying")
        line = self.deploy(lamp, self.b)
        self.assertEqual((line["result"], writes(lamp), unlocks(lamp)), ("latched", [], []))
        self.assertIn(B, line["reason"])
        line = self.deploy(lamp, self.b, "--force")
        self.assertEqual((line["result"], lamp.vid, lamp.files["/tyclamps.json"]), ("deployed", NEW, marker(B, "done")))

    def test_a_latched_lamp_left_ota_unlocked_is_locked_again_and_says_so(self):
        # A lamp that stopped answering between the OTA unlock and the relock (the review's sweep of 2026-12-01).
        lamp = self.moon(tag=B, state="deploying", ota_lock=False)
        line = self.deploy(lamp, self.b, "--plan")
        self.assertEqual((line["result"], writes(lamp), lamp.ota_lock), ("latched", [], False))
        self.assertIn("OTA lock is off", line["reason"])
        line = self.deploy(lamp, self.b)
        self.assertEqual((line["result"], lamp.ota_lock, lamp.correct_pin), ("latched", True, False))
        self.assertIn("OTA lock was off and is on again", line["reason"])
        self.assertEqual([(r[0], r[1]) for r in writes(lamp)], [("SET", "/settings/sec")])
        self.assertEqual(self.deploy(lamp, self.b)["reason"],
                         f"a rollout of {B} broke off on this lamp; --force rolls it out again")

    def terminated(self, lamp, bundle):
        """A deploy run that gets a real SIGTERM where the lamp's fake sends one, and no kill after it: it ends the step
        it is in, then stops as on a failure, locks restored and read back, marker deploying, JSON line out. A stopper
        that signals curl too and kills after a bound (GitLab Runner, terminate) cuts what these let end."""
        handler = signal.getsignal(signal.SIGTERM)
        line = self.deploy(lamp, bundle)
        self.assertEqual(signal.getsignal(signal.SIGTERM), handler)
        self.assertEqual(line["result"], "failed")
        self.assertIn("stopped by SIGTERM", line["reason"])
        self.assertEqual((lamp.ota_lock, lamp.correct_pin, lamp.files["/tyclamps.json"]), (True, False, marker(B, "deploying")))
        return line

    def kill(self, *args):
        os.kill(os.getpid(), signal.SIGTERM)

    def test_sigterm_to_the_tool_alone_while_the_image_uploads_lets_the_flash_end(self):
        # Only the tool gets the signal; the fake's curl goes on. A stopper that signals curl too cuts the upload:
        # test_a_failed_upload_whose_curl_the_stop_signal_killed_names_it.
        lamp = self.moon()
        lamp.write({"ps": 1})
        lamp.loop()
        look = lamp.state()
        real = lamp.run
        lamp.run = lambda command, **kwargs: (self.kill(), real(command, **kwargs))[1]
        line = self.terminated(lamp, self.b)
        self.assertEqual((line["stage"], line["flashed"], line["look"], lamp.vid, lamp.state()), ("flash", True, "restored", NEW, look))

    def test_sigterm_in_the_wait_for_the_restart_lets_the_flash_end(self):
        lamp = self.moon()
        lamp.write({"ps": 1})
        lamp.loop()
        look = lamp.state()
        real = lamp.wait_for_restart
        lamp.wait_for_restart = lambda *args: (self.kill(), real(*args))[1]
        line = self.terminated(lamp, self.b)
        self.assertEqual((line["stage"], line["look"], lamp.vid, lamp.state()), ("flash", "restored", NEW, look))

    def test_sigterm_between_a_delete_and_its_upload_lets_the_file_land(self):
        lamp = self.moon(files={"/squid-skin-water.gif": gif("squid-skin.gif")})
        lamp.fs_total = lamp.used() + 26 * BLOCK
        real, sent = lamp.upload, []

        def upload(host, name, path, timeout=30):
            if name == "/squid-skin-water.gif" and not sent:
                sent.append(name)
                self.kill()
            return real(host, name, path, timeout)
        lamp.upload = upload
        files = EYES + (("squid-skin-water.gif", gif("squid-skin-water.gif")),)
        line = self.terminated(lamp, write_bundle(os.path.join(self.dir, "c"), B, presets=SLOWER, files=files))
        self.assertEqual((line["stage"], line["written"]), ("install", ["squid-skin-water.gif"]))
        self.assertEqual((lamp.files["/squid-skin-water.gif"], json.loads(lamp.files["/presets.json"])),
                         (gif("squid-skin-water.gif"), PRESETS))  # landed whole; the presets come after the stop

    def test_sigterm_in_the_poll_after_a_cfg_restart_lets_the_look_come_back(self):
        lamp = self.moon()
        look = lamp.state()
        real_post, real_get, armed = lamp.post, lamp.get, []

        def post(host, path, body):
            armed.extend([1] if path == "/json/state" and body.get("rb") else [])
            return real_post(host, path, body)

        def get(host, path):
            if armed == [1] and path == "/json/info":
                armed.append(2)
                self.kill()
            return real_get(host, path)
        lamp.post, lamp.get = post, get
        line = self.terminated(lamp, write_bundle(os.path.join(self.dir, "c"), B, cfg=({"id": {"name": "TycMoon", "mdns": "tycmond"}},)))
        self.assertEqual((line["stage"], line["written"], line["look"], lamp.state()), ("install", ["cfg"], "restored", look))

    def test_force_rolls_out_a_current_lamp_without_flashing_it(self):
        lamp = self.moon()
        line = self.deploy(lamp, self.a, "--force")
        self.assertEqual((line["result"], line["flashed"], line["written"]), ("deployed", False, []))
        self.assertEqual([(r[0], r[1]) for r in writes(lamp)], [("UPLOAD", "/tyclamps.json")] * 2)

    def test_each_refusal_writes_and_unlocks_nothing_also_with_force(self):
        bad = os.path.join(self.dir, "bad")
        cases = {
            "another controller": dict(mac="00:00:5e:00:53:02"),
            "a WLED of another major": dict(ver="0.15.3"),
            "a WLED of a later major": dict(ver="17.0.0"),
            "no WLED version": dict(ver=None),
            "another release": dict(release="ESP32_Ethernet"),
            "an image of another release": dict(bundle=dict(image_release="ESP32_Ethernet")),
            "an unknown schema": dict(bundle=dict(schema=2)),
            "a lamp the bundle lacks": dict(key="couch"),
            "a file that does not match its sha256": dict(tamper="lamps/moon/presets.json"),
            "a path outside the bundle": dict(outside=True),
            "a release in the manifest the lamp does not run": dict(bundle=dict(release="ESP32_Ethernet", image_release="ESP32")),
            "credentials without a PIN": dict(credentials={"pin": "0000", "ota_password": OTA_PASSWORD}),
            "a collector by name": dict(credentials={"pin": PIN, "ota_password": OTA_PASSWORD,
                                                     "collector": {"host": "syslog.example", "port": 1515}}),
            "a collector without a port": dict(credentials={"pin": PIN, "ota_password": OTA_PASSWORD,
                                                            "collector": {"host": "192.0.2.41"}}),
            "a collector with port 0": dict(credentials={"pin": PIN, "ota_password": OTA_PASSWORD,
                                                         "collector": {"host": "192.0.2.41", "port": 0}}),
            "a collector with a port as text": dict(credentials={"pin": PIN, "ota_password": OTA_PASSWORD,
                                                                 "collector": {"host": "192.0.2.41", "port": "1515"}}),
            "a collector that is no object": dict(credentials={"pin": PIN, "ota_password": OTA_PASSWORD,
                                                               "collector": "192.0.2.41:1515"}),
            "a collector by name for an image without the usermod": dict(
                bundle=dict(usermods=("AudioReactive",)),
                credentials={"pin": PIN, "ota_password": OTA_PASSWORD, "collector": {"host": "syslog.example", "port": 1515}}),
            "a cfg the lamp's build cannot take": dict(bundle=dict(vid=OLD, cfg=({"wledlab": {"info": {"gamma": "x"}}},))),
        }
        for name, case in cases.items():
            with self.subTest(name):
                bundle = write_bundle(os.path.join(bad, name.replace(" ", "-")), B, **({"vid": NEW} | case.get("bundle", {})))
                if "tamper" in case:
                    with open(os.path.join(bundle, case["tamper"]), "ab") as f:
                        f.write(b" ")
                if case.get("outside"):
                    with open(os.path.join(bundle, "bundle.json")) as f:
                        manifest = json.load(f)
                    manifest["lamps"]["moon"]["presets"]["path"] = "../../a/lamps/moon/presets.json"  # it exists
                    with open(os.path.join(bundle, "bundle.json"), "w") as f:
                        json.dump(manifest, f)
                credentials = None
                if "credentials" in case:
                    credentials = os.path.join(bad, "credentials.json")
                    with open(credentials, "w") as f:
                        json.dump(case["credentials"], f)
                lamp = self.moon()
                if "ver" in case:
                    lamp.ver = case["ver"]
                if "release" in case:
                    lamp.release = case["release"]
                line = self.deploy(lamp, bundle, "--force", mac=case.get("mac", MAC), key=case.get("key", "moon"),
                                   credentials=credentials)
                self.assertEqual((line["result"], line["stage"]), ("failed", "refusal"), line)
                self.assertEqual((writes(lamp), unlocks(lamp)), ([], []))
                if case.get("outside"):
                    self.assertIn("outside", line["reason"])

    def test_a_rollback_after_a_broken_off_rollout_is_not_taken_for_current(self):
        # B replaces a GIF and then breaks off on a file the lamp has no room for: the lamp runs A's build and still
        # holds A's done marker's tag nowhere, so rolling back to A installs A again instead of reading current.
        lamp = self.moon()
        huge = (("squid-eyes.gif", gif("squid-ink.gif")), ("huge.gif", b"G" * (lamp.fs_total + 1)))
        broken = write_bundle(os.path.join(self.dir, "broken"), B, files=huge)
        line = self.deploy(lamp, broken)
        # The second file is refused before anything of it is deleted or written, after the first one went up.
        self.assertEqual((line["result"], line["stage"], line["written"]), ("failed", "install", ["squid-eyes.gif"]))
        self.assertEqual(lamp.files["/tyclamps.json"], marker(B, "deploying"))
        self.assert_locked(lamp)
        self.assertEqual(self.deploy(lamp, broken)["result"], "latched")
        line = self.deploy(lamp, self.a)
        self.assertEqual((line["result"], line["written"]), ("deployed", ["squid-eyes.gif"]))
        self.assertEqual((lamp.files["/squid-eyes.gif"], lamp.files["/tyclamps.json"]), (gif("squid-eyes.gif"), marker(A, "done")))
        self.assertEqual(self.deploy(lamp, self.a)["result"], "current")

    def test_a_lamp_found_unlocked_ends_locked(self):
        lamp = self.moon(pin="", ota_lock=False)
        self.assertEqual(self.deploy(lamp, self.b)["result"], "deployed")
        self.assert_locked(lamp)
        with wired(lamp):
            self.assertEqual((wledlab.settings_request("lamp", "/settings/sec"), wledlab.settings_request("lamp", "/update")),
                             (401, 401))

    def test_a_cfg_change_that_needs_a_restart_ends_done(self):
        # The restart closes the PIN session (wled.h: correctPIN only without a PIN); the done marker needs it again.
        lamp = self.moon()
        look = lamp.state()
        line = self.deploy(lamp, write_bundle(os.path.join(self.dir, "c"), B, cfg=({"id": {"name": "TycMoon", "mdns": "tycmond"}},)))
        self.assertEqual((line["result"], line["written"]), ("deployed", ["cfg"]))
        self.assertEqual((lamp.uptime, lamp.files["/tyclamps.json"], lamp.state()), (5, marker(B, "done"), look))
        self.assert_locked(lamp)

    def test_a_lamp_with_its_pin_set_and_the_ota_lock_off_is_flashed_installed_and_done(self):
        # As a rollout broken off in the flash leaves a lamp: no OTA lock to restore, so nothing reopened the session.
        lamp = self.moon(ota_lock=False)
        bundle = write_bundle(os.path.join(self.dir, "c"), B, vid=NEW, presets=SLOWER, files=(("squid-eyes.gif", gif("squid-ink.gif")),))
        line = self.deploy(lamp, bundle)
        self.assertEqual((line["result"], line["written"]), ("deployed", ["squid-eyes.gif", "presets.json"]))
        self.assertEqual((lamp.vid, lamp.files["/squid-eyes.gif"], lamp.files["/tyclamps.json"]),
                         (NEW, gif("squid-ink.gif"), marker(B, "done")))
        self.assert_locked(lamp)

    def bundle_with_image(self, raw, vid=NEW):
        """Bundle B naming build `vid` for the image bytes `raw`."""
        bundle = write_bundle(os.path.join(self.dir, "c"), B, vid=vid, presets=SLOWER)
        with open(os.path.join(bundle, "bundle.json")) as f:
            manifest = json.load(f)
        built = manifest["images"]["fleet_esp32"]
        with open(os.path.join(bundle, built["path"]), "wb") as f:
            f.write(raw)
        built["sha256"] = hashlib.sha256(raw).hexdigest()
        with open(os.path.join(bundle, "bundle.json"), "w") as f:
            json.dump(manifest, f)
        return bundle

    def test_a_bundle_image_must_report_the_build_its_manifest_names_before_device_access(self):
        lamp = self.moon()
        line = self.deploy(lamp, self.bundle_with_image(flash_image(vid=NEW + 1)))
        self.assertEqual((line["result"], line["stage"], line["flashed"]), ("failed", "refusal", False))
        self.assertIn(f"image build record {NEW + 1} differs from the manifest vid {NEW}", line["reason"])
        self.assertEqual(lamp.requests, [])
        self.assertEqual(lamp.files["/tyclamps.json"], marker(A, "done"))

    def test_the_image_record_vouches_for_the_running_build(self):
        self.assertEqual(self.deploy(self.moon(), self.b)["result"], "deployed")
        self.assertIn(f"running build: {NEW} matches the candidate image record", self.printed)

    def test_a_release_without_build_records_deploys_on_the_manifest_vid(self):
        # A rollback to a release from before build-vid.patch: the deploy tool is newer than the bundle's image.
        lamp = self.moon()
        line = self.deploy(lamp, self.bundle_with_image(flash_image(vid=NEW, record=False)))
        self.assertEqual((line["result"], lamp.vid), ("deployed", NEW))
        self.assertIn(f"running build: {NEW} matches the manifest vid (image carries no build record)", self.printed)
        # Without a record nothing ties the manifest's number to the image before the upload; only the lamp can.
        lamp = self.moon()
        line = self.deploy(lamp, self.bundle_with_image(flash_image(vid=NEW + 1, record=False)))
        self.assertEqual((line["result"], line["stage"], line["flashed"]), ("failed", "flash", True))
        self.assertIn(f"the lamp runs build {NEW + 1} after the flash; expected {NEW}", line["reason"])
        self.assertNotIn("running build:", self.printed)

    def test_an_image_that_is_not_whole_is_refused_before_device_access(self):
        whole = flash_image(vid=NEW)
        record = whole[whole.index(b"WLED-VID-v1"):][:16]
        for name, raw in (("cut", whole[:-1]), ("two records", flash_image(vid=NEW, payload=record)),
                          ("record 0", flash_image(vid=0)),
                          ("record cut", flash_image(vid=NEW, record=False, payload=b"WLED-VID-v1"))):
            with self.subTest(name):
                lamp = self.moon()
                line = self.deploy(lamp, self.bundle_with_image(raw))
                self.assertEqual((line["result"], line["stage"]), ("failed", "refusal"))
                self.assertIn("image build cannot be verified", line["reason"])
                self.assertEqual(lamp.requests, [])

    def test_invalid_image_build_cannot_take_the_current_marker_path(self):
        bundle = write_bundle(os.path.join(self.dir, "c"), A, vid=NEW)
        with open(os.path.join(bundle, "bundle.json")) as f:
            manifest = json.load(f)
        manifest["images"]["fleet_esp32"]["vid"] = OLD
        with open(os.path.join(bundle, "bundle.json"), "w") as f:
            json.dump(manifest, f)
        lamp = self.moon()
        line = self.deploy(lamp, bundle)
        self.assertEqual((line["result"], line["stage"]), ("failed", "refusal"))
        self.assertEqual(lamp.requests, [])

    def test_the_flash_gets_the_images_usermods_and_release(self):
        lamp = self.moon()
        lamp.cfg["um"]["Exoy"] = {"orig_limit": False}  # a block the image does not carry goes with the old image
        self.assertEqual(self.deploy(lamp, self.b)["result"], "deployed")
        self.assertEqual(sorted(lamp.cfg["um"]), ["AudioReactive", "Syslog"])
        self.assertIn("usermod blocks gone with the old image, which the new one does not carry: Exoy", self.printed)
        lamp = self.moon()
        lamp.first_boot_release = "ESP32_Ethernet"
        line = self.deploy(lamp, self.b)
        self.assertEqual((line["result"], line["stage"], line["reason"]), ("failed", "flash", "release is 'ESP32_Ethernet', expected 'ESP32'"))

    def test_written_names_only_what_the_lamp_reads_back(self):
        lamp = self.moon()
        real = lamp.upload

        def upload(host, name, path, timeout=30):
            if name == "/presets.json":
                lamp.arrive("UPLOAD", name, b"")
                raise RuntimeError("curl exit 52")
            return real(host, name, path, timeout)
        lamp.upload = upload
        line = self.deploy(lamp, write_bundle(os.path.join(self.dir, "c"), B, presets=SLOWER,
                                              files=(("squid-eyes.gif", gif("squid-ink.gif")),)))
        self.assertEqual((line["result"], line["stage"], line["written"]), ("failed", "install", ["squid-eyes.gif"]))
        self.assertEqual(json.loads(lamp.files["/presets.json"]), PRESETS)

    def glorb(self):
        """A GLORB build with the colour gamma on the source, which the bundle's image does not carry: the flash sets the
        lamp's gamma to 1 before the upload and puts it back on the old image."""
        lamp = self.moon()
        lamp.cfg["light"] = {"gc": {"bri": 1, "col": 2.8, "val": 2.8}}
        lamp.gamma = "source-0.14.4"
        return lamp

    def test_the_gamma_goes_back_through_the_pin_after_the_old_image_boots_again(self):
        lamp = self.glorb()
        lamp.boots_old = True
        line = self.deploy(lamp, self.b)
        self.assertEqual((line["result"], line["stage"]), ("failed", "flash"))
        self.assertIn(f"the lamp runs build {OLD} after the flash", line["reason"])
        self.assertEqual(lamp.cfg["light"]["gc"]["col"], 2.8)
        self.assert_locked(lamp)

    def test_the_gamma_goes_back_through_the_pin_after_the_undo_restarts_the_lamp(self):
        lamp = self.glorb()
        lamp.run = lambda command, **kwargs: (lamp.arrive("OTA", command[-1]),
                                              SimpleNamespace(returncode=0, stdout="Update failed! The upload was cut", stderr=""))[1]
        line = self.deploy(lamp, self.b)
        self.assertEqual((line["result"], line["stage"]), ("failed", "flash"))
        self.assertIn("its colour gamma is back", line["reason"])
        self.assertEqual((lamp.cfg["light"]["gc"]["col"], line["look"]), (2.8, "restored"))
        self.assert_locked(lamp)

    def test_a_lamp_whose_settings_do_not_lock_fails_at_the_end(self):
        lamp = self.moon()
        lamp.stuck_open = True
        line = self.deploy(lamp, self.b)
        self.assertEqual((line["result"], line["stage"]), ("failed", "marker"))

    def test_the_ota_lock_reads_back_before_done_and_only_the_pin_session_ends_after_it(self):
        lamp = self.moon(pin="", ota_lock=False)
        self.assertEqual(self.deploy(lamp, self.b)["result"], "deployed")
        done = lamp.requests.index(("UPLOAD", "/tyclamps.json", marker(B, "done")))
        form = max(n for n, r in enumerate(lamp.requests) if r[0] == "SET" and "OP" in (r[2] or {}))
        self.assertLess(form, lamp.requests.index(("SET", "/update", None)))
        self.assertLess(lamp.requests.index(("SET", "/update", None)), done)
        # After it: the marker's read-back, the PIN session's end and its check.
        self.assertEqual(lamp.requests[done + 1:], [("GET", "/tyclamps.json", None), ("SET", "/settings/lock", None),
                                                    ("SET", "/settings/sec", None)])

    def test_a_lamp_whose_ota_lock_does_not_come_back_stays_deploying(self):
        for fault in ("update_open", "refuses_lock"):
            with self.subTest(fault):
                lamp = self.moon()
                setattr(lamp, fault, True)
                line = self.deploy(lamp, self.b)
                self.assertEqual((line["result"], line["stage"]), ("failed", "flash" if fault == "refuses_lock" else "marker"))
                self.assertEqual(lamp.files["/tyclamps.json"], marker(B, "deploying"))
                setattr(lamp, fault, False)
                self.assertEqual(self.deploy(lamp, self.b)["result"], "latched")

    def test_flashed_records_an_accepted_upload_and_restart_even_when_the_old_partition_boots(self):
        lamp = self.moon()
        lamp.boots_old = True  # same build as before, so the build check fails, but the lamp was flashed
        line = self.deploy(lamp, self.b)
        self.assertEqual((line["result"], line["stage"], line["flashed"]), ("failed", "flash", True))
        lamp = self.moon()
        lamp.run = lambda command, **kwargs: (lamp.arrive("OTA", command[-1]),
                                              SimpleNamespace(returncode=0, stdout="Update failed!", stderr=""))[1]
        line = self.deploy(lamp, self.b)
        self.assertEqual((line["result"], line["stage"], line["flashed"]), ("failed", "flash", False))

    def test_a_refusal_after_the_image_went_up_is_a_flash_failure(self):
        lamp = self.moon()
        lamp.first_boot_mac = "00005e0053ff"
        line = self.deploy(lamp, self.b)
        self.assertEqual((line["result"], line["stage"]), ("failed", "flash"))
        self.assertTrue(line["reason"].startswith("REFUSED: a different controller answered"))
        lamp = self.moon()  # an image without what the cfg needs: refused by install once the image runs
        line = self.deploy(lamp, write_bundle(os.path.join(self.dir, "c"), B, vid=NEW, cfg=({"wledlab": {"info": {"gamma": "x"}}},)))
        self.assertEqual((line["result"], line["stage"]), ("failed", "flash"))
        self.assertTrue(line["reason"].startswith("REFUSED"))

    def test_a_failed_upload_leaves_the_lamp_locked_with_one_restore_of_its_ota_lock(self):
        lamp = self.moon()
        lamp.run = lambda command, **kwargs: (lamp.arrive("OTA", command[-1]),
                                              SimpleNamespace(returncode=0, stdout="Update failed!", stderr=""))[1]
        line = self.deploy(lamp, self.b)
        self.assertEqual((line["result"], line["stage"]), ("failed", "flash"))
        self.assertEqual((lamp.ota_lock, lamp.correct_pin, lamp.files["/tyclamps.json"]), (True, False, marker(B, "deploying")))
        forms = [r[2] for r in lamp.requests if r[0] == "SET" and "OP" in (r[2] or {})]
        self.assertEqual(["NO" in form for form in forms], [False, True])  # unlocked for the upload, locked again once

    def test_a_lamp_on_a_higher_build_is_flashed_down_to_the_bundles(self):
        lamp = self.moon(vid=NEW)
        line = self.deploy(lamp, self.a)
        self.assertEqual((line["result"], line["flashed"], lamp.vid), ("deployed", True, OLD))

    def test_a_lamp_that_takes_two_minutes_to_come_back_is_waited_for(self):
        lamp = self.moon()
        lamp.restart_seconds = 120
        self.assertEqual(self.deploy(lamp, self.b)["result"], "deployed")

    def test_the_marker_needs_the_build_and_reads_garbage_as_none(self):
        lamp = self.moon(vid=NEW)  # marker A done, but the lamp runs another build
        self.assertEqual((self.deploy(lamp, self.a)["result"], lamp.vid), ("deployed", OLD))
        lamp = self.moon(tag=None)
        lamp.files["/tyclamps.json"] = b"<html>404</html>"
        self.assertEqual((self.deploy(lamp, self.a)["result"], lamp.files["/tyclamps.json"]), ("deployed", marker(A, "done")))

    def test_the_cfg_files_merge_in_order_a_later_key_winning(self):
        for cfg, name, bri in ((({"id": {"name": "First"}, "def": {"bri": 30}}, {"id": {"name": "Second"}}), "Second", 30),
                               (({"id": {"name": "First"}, "def": {"bri": 30}}, {"id": {"name": "Second"}},
                                 {"def": {"bri": 40}}), "Second", 40)):
            with self.subTest(files=len(cfg)):
                lamp = self.moon()
                self.assertEqual(self.deploy(lamp, write_bundle(os.path.join(self.dir, f"cfg{len(cfg)}"), B, cfg=cfg))["result"],
                                 "deployed")
                self.assertEqual((lamp.cfg["id"]["name"], lamp.cfg["def"]["bri"]), (name, bri))

    def test_the_rollouts_syslog_collector_replaces_the_one_the_lamp_stored(self):
        # syslog_events.cpp readFromConfig: the stored host wins over the image's, so a moved collector reached no lamp
        # (2026-12-21: eight lamps kept sending to an address nothing answered on). The images name none.
        collector, stored = {"host": "192.0.2.41", "port": 1515}, {"host": "192.0.2.9", "port": 514, "hostname": "tycmoon"}
        for label, extra, cfg, named, want in (
                ("moved", {}, ({"id": {"name": "TycMoon"}},), collector, stored | collector),
                ("a cfg file's host wins", {}, ({"um": {"Syslog": {"host": "192.0.2.77"}}},), collector,
                 stored | {"host": "192.0.2.77", "port": 1515}),
                ("no cfg file", {}, (), collector, stored | collector),
                ("an image without the usermod", {"usermods": ("AudioReactive",)}, ({"id": {"name": "TycMoon"}},), collector, stored),
                ("a rollout that names none", {}, ({"id": {"name": "TycMoon"}},), None, stored),
                ("a collector in the bundle", {"manifest": {"collector": collector}}, ({"id": {"name": "TycMoon"}},), None, stored)):
            with self.subTest(label):
                lamp = self.moon()
                lamp.cfg["um"]["Syslog"] = dict(stored)
                bundle = write_bundle(os.path.join(self.dir, label), B, cfg=cfg, **{k: v for k, v in extra.items() if k != "manifest"})
                if "manifest" in extra:
                    with open(os.path.join(bundle, "bundle.json")) as f:
                        manifest = json.load(f) | extra["manifest"]
                    with open(os.path.join(bundle, "bundle.json"), "w") as f:
                        json.dump(manifest, f)
                private = self.private(**({"collector": named} if named else {}))
                line = self.deploy(lamp, bundle, credentials=private)
                self.assertEqual((line["result"], line["flashed"]), ("deployed", False), line)
                self.assertEqual(lamp.cfg["um"], {"AudioReactive": {"enabled": True}, "Syslog": want})
                self.assertEqual("cfg" in line["written"], want != stored)
                posts = len([r for r in lamp.requests if r[:2] == ("POST", "/json/cfg")])
                self.assertEqual(self.deploy(lamp, bundle, "--force", credentials=private)["written"], [])  # what the lamp reads back is not written
                self.assertEqual(len([r for r in lamp.requests if r[:2] == ("POST", "/json/cfg")]), posts)

    def test_a_current_lamp_that_lost_the_rollouts_collector_gets_it_again(self):
        # The image names no collector, so nothing but the rollout brings back one a lamp lost or one that moved.
        collector = {"host": "192.0.2.41", "port": 1515}
        private = self.private(collector=collector)
        for label, stored, result in (("holds it", collector | {"hostname": "tycmoon"}, "current"),
                                      ("another host", {"host": "192.0.2.9", "port": 1515}, "deployed"),
                                      ("another port", {"host": "192.0.2.41", "port": 514}, "deployed"),
                                      ("none", {"host": "", "port": 514}, "deployed")):
            with self.subTest(label):
                lamp = self.moon()
                lamp.cfg["um"]["Syslog"] = dict(stored)
                plan = self.deploy(lamp, self.a, "--plan", credentials=private)
                self.assertEqual((plan["result"], writes(lamp)), ("current" if result == "current" else "pending", []), plan)
                line = self.deploy(lamp, self.a, credentials=private)
                self.assertEqual((line["result"], line["flashed"]), (result, False), line)
                self.assertEqual(lamp.cfg["um"]["Syslog"], stored | collector)
                self.assertEqual("its stored syslog collector is another" in plan["reason"], result == "deployed")
                self.assertEqual(self.deploy(lamp, self.a, credentials=private)["result"], "current")
        lamp = self.moon()
        self.assertEqual(self.deploy(lamp, self.a)["result"], "current")  # a rollout that names none reads no cfg
        self.assertEqual([r[1] for r in lamp.requests], ["/json/info", "/tyclamps.json"])

    def test_a_current_lamp_is_held_to_the_collector_its_rollout_would_write(self):
        private = self.private(collector={"host": "192.0.2.41", "port": 1515})
        # A cfg file's host wins in the rollout, so a lamp that holds that host is current, hour after hour.
        own = write_bundle(os.path.join(self.dir, "own"), A, cfg=({"um": {"Syslog": {"host": "192.0.2.77"}}},))
        lamp = self.moon()
        lamp.cfg["um"]["Syslog"] = {"host": "192.0.2.77", "port": 1515}
        self.assertEqual((self.deploy(lamp, own, credentials=private)["result"], writes(lamp)), ("current", []))
        # A lamp whose cfg lost the block, or the whole usermod part, gets the collector again.
        for label, um in (("no block", {"AudioReactive": {"enabled": True}}), ("no usermod part", None)):
            with self.subTest(label):
                lamp = self.moon()
                lamp.cfg["um"] = um
                self.assertEqual(self.deploy(lamp, self.a, "--plan", credentials=private)["result"], "pending")
        # A cfg read that does not arrive is no reason to roll out and none to fail.
        lamp = self.moon()
        real = lamp.get

        def get(host, path):
            if path == "/json/cfg":
                raise urllib.error.URLError("the answer did not arrive")
            return real(host, path)

        lamp.get = get
        line = self.deploy(lamp, self.a, credentials=private)
        self.assertEqual((line["result"], writes(lamp), unlocks(lamp)), ("unreachable", [], []), line)

    def test_a_lamp_found_unlocked_ends_locked_also_when_its_rollout_fails(self):
        lamp = self.moon(pin="", ota_lock=False)
        lamp.cfg_drops = {"id"}
        line = self.deploy(lamp, write_bundle(os.path.join(self.dir, "c"), B, cfg=({"id": {"name": "TycMond"}},)))
        self.assertEqual((line["result"], line["stage"], line["written"]), ("failed", "install", []))
        self.assertIn("cfg overrides did not land", line["reason"])
        self.assert_locked(lamp)

    def test_a_file_that_cannot_fit_fails_the_install_also_after_a_flash(self):
        # Not a refusal before the first write and not the image's fault: the lamps that share the image go on.
        for vid, flashed in ((OLD, False), (NEW, True)):
            with self.subTest(flashed=flashed):
                lamp = self.moon()
                bundle = write_bundle(os.path.join(self.dir, f"big-{vid}"), B, vid=vid, files=(("huge.gif", b"G" * (lamp.fs_total + 1)),))
                line = self.deploy(lamp, bundle)
                self.assertEqual((line["result"], line["stage"], line["flashed"]), ("failed", "install", flashed))
                self.assertIn("huge.gif does not fit", line["reason"])

    def test_a_copy_that_would_leave_no_block_for_the_marker_fails_before_a_delete(self):
        # The curtain's numbers: 26 blocks free beside a 54-block GIF. 80 blocks would fill the file system and leave the
        # done marker no room, so every later run would read latched; 79 leave it one.
        for blocks, result in ((79, "deployed"), (80, "failed")):
            with self.subTest(blocks=blocks):
                lamp = self.moon(files={"/squid-skin-water.gif": gif("squid-skin-water.gif")})
                lamp.fs_total = lamp.used() + 26 * BLOCK
                new = b"GIF89a" + b"x" * ((blocks - 1) * 4088 + 94)
                self.assertEqual(wledlab.littlefs_blocks(len(new)), blocks)
                files = EYES + (("squid-skin-water.gif", new),)
                line = self.deploy(lamp, write_bundle(os.path.join(self.dir, f"fill-{blocks}"), B, files=files))
                deletes = [r for r in lamp.requests if r[0] == "SET" and r[1].startswith("/edit?func=delete")]
                self.assertEqual(line["result"], result)
                held = lamp.files["/squid-skin-water.gif"]
                if blocks == 79:
                    self.assertEqual((held == new, lamp.files["/tyclamps.json"]), (True, marker(B, "done")))
                else:
                    self.assertEqual((line["stage"], deletes, held == gif("squid-skin-water.gif")), ("install", [], True))
                    self.assertIn("one block for the marker", line["reason"])

    def test_a_failed_upload_whose_curl_the_stop_signal_killed_names_it(self):
        lamp = self.moon()
        lamp.run = lambda command, **kwargs: (lamp.arrive("OTA", command[-1]), os.kill(os.getpid(), signal.SIGTERM),
                                              SimpleNamespace(returncode=-15, stdout="", stderr=""))[2]
        line = self.deploy(lamp, self.b)
        self.assertEqual((line["result"], line["stage"]), ("failed", "flash"))
        self.assertTrue(line["reason"].startswith("stopped by SIGTERM during the image upload"), line["reason"])
        self.assertEqual((lamp.ota_lock, lamp.files["/tyclamps.json"]), (True, marker(B, "deploying")))

    def test_a_lamp_with_a_pin_gets_its_wifi_lock_too(self):
        lamp = self.moon()
        lamp.cfg["ota"]["lock-wifi"] = False
        self.assertEqual(self.deploy(lamp, self.a, "--force")["result"], "deployed")
        self.assert_locked(lamp)

    def test_lamp_file_names_the_firmware_would_mistake_are_refused(self):
        # The firmware matches names by substring: "cfg.json" restarts the lamp (handleUpload), "sec" is never served
        # (handleFileRead), "index." is the start page.
        for name, refused in (("../x.gif", True), ("a/b.gif", True), (".hidden", True), ("presets.json", True),
                              ("cfg.json", True), ("old-cfg.json", True), ("tyclamps.json", True), ("wsec.json", True),
                              ("second.gif", True), ("index.htm", True), ("ledmap.json", False), ("squid-arms.gif", False)):
            with self.subTest(name=name):
                self.assertEqual(wledlab.lamp_file_refusal(name) is not None, refused)
        bundle = write_bundle(os.path.join(self.dir, "names"), B, files=(("second.gif", b"GIF89a"),))
        line = self.deploy(self.moon(), bundle, "--plan")
        self.assertEqual((line["result"], line["stage"]), ("failed", "refusal"))

    def test_exits_inside_flash_and_install_end_in_the_json_line(self):
        lamp = self.moon()
        lamp.stays_down = True
        line = self.deploy(lamp, self.b)
        self.assertEqual((line["result"], line["stage"], line["flashed"], line["look"]), ("failed", "flash", False, "left"))
        self.assertIn("did not come back", line["reason"])
        lamp = self.moon()
        lamp.first_boot_cfg = {"id": {"name": "Other"}}
        line = self.deploy(lamp, self.b)
        self.assertEqual((line["result"], line["stage"], line["flashed"]), ("failed", "flash", True))
        self.assertEqual(lamp.files["/tyclamps.json"], marker(B, "deploying"))
        lamp = self.moon()
        line = self.deploy(lamp, self.b, credentials=self.wrong_pin())
        self.assertEqual((line["result"], line["stage"], writes(lamp)), ("failed", "marker", []))

    def wrong_pin(self):
        path = os.path.join(self.dir, "wrong.json")
        with open(path, "w") as f:
            json.dump({"pin": "1234", "ota_password": OTA_PASSWORD}, f)
        return path

    def test_effect_ids_that_differ_from_the_images_map_fail_at_the_flash(self):
        lamp = self.moon()
        good = write_bundle(os.path.join(self.dir, "good"), B, vid=NEW, effects={"2": "Breathe"})
        self.assertEqual(self.deploy(lamp, good)["result"], "deployed")
        lamp = self.moon()
        line = self.deploy(lamp, write_bundle(os.path.join(self.dir, "bad"), B, vid=NEW, effects={"2": "Squid Arms"}))
        self.assertEqual((line["result"], line["stage"]), ("failed", "flash"))
        self.assertIn("fx 2: expected 'Squid Arms', lamp has 'Breathe'", line["reason"])

    def test_a_file_that_does_not_fit_beside_its_old_copy_replaces_it(self):
        # The curtain, 2026-12-01: 107 KB free of 983 KB, GIFs of 136 to 219 KB.
        lamp = self.moon(files={"/squid-skin-water.gif": gif("squid-skin.gif")})
        lamp.fs_total = lamp.used() + 26 * BLOCK  # 106.5 KB free
        self.assertLess(lamp.fs_total - lamp.used(), len(gif("squid-skin-water.gif")))
        files = EYES + (("squid-skin-water.gif", gif("squid-skin-water.gif")),)
        line = self.deploy(lamp, write_bundle(os.path.join(self.dir, "water"), B, files=files))
        self.assertEqual((line["result"], line["written"]), ("deployed", ["squid-skin-water.gif"]))
        self.assertEqual(lamp.files["/squid-skin-water.gif"], gif("squid-skin-water.gif"))
        order = [(r[0], r[1]) for r in writes(lamp)]
        self.assertLess(order.index(("SET", "/edit?func=delete&path=%2Fsquid-skin-water.gif")),
                        order.index(("UPLOAD", "/squid-skin-water.gif")))

    def test_a_look_the_lamp_did_not_take_after_its_restart_fails_at_the_look(self):
        lamp = self.moon()
        lamp.write({"ps": 1})  # the arm waves: the look names its GIF
        lamp.untaken = {"n"}
        line = self.deploy(lamp, self.b)
        self.assertEqual((line["result"], line["stage"]), ("failed", "look"))
        self.assertEqual(lamp.files["/tyclamps.json"], marker(B, "deploying"))
        self.assert_locked(lamp)

    def test_a_lit_lamp_with_changed_presets_gets_no_state_write(self):
        # Operator, 2026-12-01: "Stay on look". The presets are written and read back; none is recalled on screen.
        lamp = self.moon()
        look = lamp.state()
        line = self.deploy(lamp, write_bundle(os.path.join(self.dir, "c"), B, presets=SLOWER))
        self.assertEqual((line["result"], line["written"]), ("deployed", ["presets.json"]))
        self.assertEqual([r for r in lamp.requests if r[0] == "POST"], [])
        self.assertEqual((lamp.state(), json.loads(lamp.files["/presets.json"])), (look, SLOWER))


class PlaylistSentWhole(Rollout):
    """A lamp that plays a playlist sent to it whole (playlist 0, which only its sender can start again, as Home
    Assistant's curtain cycle) is held, nothing written, wherever the rollout would end that playlist: a flash, a cfg
    change that needs a restart, a file it shows that must be replaced. Otherwise it rolls out and the playlist runs on."""

    def cycling(self, first, **kwargs):
        """The Moon playing presets 1 and 2 as a playlist sent whole, showing preset `first`."""
        lamp = self.moon(**kwargs)
        lamp.write({"on": True, "playlist": {"ps": [first, 3 - first], "dur": 2400, "transition": 0, "repeat": 0}})
        lamp.loop()
        self.assertEqual((lamp.state()["pl"], lamp.state()["ps"]), (0, first))
        return lamp

    def assert_held(self, bundle, first, reason):
        for options in ((), ("--plan",), ("--force",)):
            with self.subTest(reason=reason, options=options):
                lamp = self.cycling(first)
                line = self.deploy(lamp, bundle, *options)
                self.assertEqual((line["result"], line["stage"], line["written"]), ("held", None, []))
                self.assertIn(reason, line["reason"])
                self.assertEqual((writes(lamp), unlocks(lamp)), ([], []))
                self.assertEqual((lamp.files["/tyclamps.json"], lamp.state()["pl"]), (marker(A, "done"), 0))

    def assert_rolled_out(self, bundle, first, written):
        lamp = self.cycling(first)
        line = self.deploy(lamp, bundle)
        self.assertEqual((line["result"], line["written"]), ("deployed", written))
        self.assertEqual((lamp.state()["pl"], lamp.files["/tyclamps.json"]), (0, marker(B, "done")))
        self.assertEqual([r for r in lamp.requests if r[0] == "POST" and r[1] == "/json/state"], [])
        return lamp

    def changed_gif(self):
        return write_bundle(os.path.join(self.dir, "gif"), B, files=(("squid-eyes.gif", gif("squid-ink.gif")),))

    def test_a_flash_is_held(self):
        self.assert_held(self.b, 2, "flash")

    def test_a_changed_file_the_lamp_shows_is_held(self):
        self.assert_held(self.changed_gif(), 1, "squid-eyes.gif")

    def test_a_changed_file_the_lamp_does_not_show_rolls_out(self):
        lamp = self.assert_rolled_out(self.changed_gif(), 2, ["squid-eyes.gif"])
        self.assertEqual(lamp.files["/squid-eyes.gif"], gif("squid-ink.gif"))

    def test_changed_presets_roll_out(self):
        lamp = self.assert_rolled_out(write_bundle(os.path.join(self.dir, "c"), B, presets=SLOWER), 1, ["presets.json"])
        self.assertEqual(json.loads(lamp.files["/presets.json"]), SLOWER)

    def test_a_cfg_change_without_a_restart_rolls_out(self):
        lamp = self.assert_rolled_out(write_bundle(os.path.join(self.dir, "c"), B, cfg=({"id": {"name": "TycMond"}},)),
                                      1, ["cfg"])
        self.assertEqual(lamp.cfg["id"]["name"], "TycMond")

    def test_a_cfg_change_that_needs_a_restart_is_held(self):
        self.assert_held(write_bundle(os.path.join(self.dir, "c"), B, cfg=({"id": {"name": "TycMoon", "mdns": "tycmond"}},)),
                         1, "id.mdns")

    def test_a_step_onto_a_changed_file_before_its_turn_pauses_the_rollout_and_the_next_run_finishes_it(self):
        # The curtain's GIFs take 12 to 20 s each to upload and its cycle steps every 4 minutes: the plan reads the
        # lamp on another look, and by the time the tool comes to a file the cycle may show it.
        files = (("tycstation.gif", gif("tycstation.gif")), ("squid-eyes.gif", gif("squid-ink.gif")))
        bundle = write_bundle(os.path.join(self.dir, "c"), B, presets=SLOWER, files=files)
        lamp = self.cycling(2)
        lamp.watchers.append(lambda lamp, method, path, body: lamp.step() if (method, body) == (
            "UPLOAD", gif("tycstation.gif")) else None)
        line = self.deploy(lamp, bundle)
        self.assertEqual((line["result"], line["stage"], line["written"]), ("held", None, ["tycstation.gif"]))
        self.assertIn("squid-eyes.gif", line["reason"])
        self.assertIn("tycstation.gif", line["reason"])
        state = lamp.state()
        self.assertEqual((state["pl"], state["seg"][0]["n"]), (0, "squid-eyes.gif"))
        self.assertEqual((lamp.files["/squid-eyes.gif"], json.loads(lamp.files["/presets.json"])),
                         (gif("squid-eyes.gif"), PRESETS))  # untouched, and no preset names a file not there yet
        self.assertEqual(lamp.files["/tyclamps.json"], marker(B, "paused"))
        self.assertEqual([r for r in lamp.requests if r[0] == "POST"], [])
        self.assert_locked(lamp)
        lamp.watchers.clear()
        self.assertEqual(self.deploy(lamp, bundle)["result"], "held")  # still on it: the plan holds, nothing written
        self.assertEqual(lamp.files["/tyclamps.json"], marker(B, "paused"))
        lamp.step()
        self.assertEqual(self.deploy(lamp, bundle, "--plan")["result"], "pending")
        line = self.deploy(lamp, bundle)
        self.assertEqual((line["result"], line["written"]), ("deployed", ["squid-eyes.gif", "presets.json"]))
        self.assertEqual((lamp.state()["pl"], lamp.files["/tyclamps.json"]), (0, marker(B, "done")))
        self.assertEqual((lamp.files["/squid-eyes.gif"], json.loads(lamp.files["/presets.json"])), (gif("squid-ink.gif"), SLOWER))

    def test_nothing_but_the_marker_rolls_out(self):
        lamp = self.assert_rolled_out(write_bundle(os.path.join(self.dir, "c"), B), 1, [])
        self.assertEqual([(r[0], r[1]) for r in writes(lamp)], [("UPLOAD", "/tyclamps.json")] * 2)


class StandaloneFlash(Rollout):
    def standalone_args(self, expected):
        return SimpleNamespace(host="lamp", firmware=os.path.join(self.b, "images/fleet_esp32.bin"),
                               mac=None, release=None, cfg_migration=None, skip_validation=False,
                               snapshot=os.path.join(self.dir, "snapshot"), timeout=1, expected_vid=expected)

    def checked_candidate(self):
        from test_bundle import firmware
        args = self.standalone_args(NEW)
        with open(args.firmware, "wb") as stream:
            stream.write(firmware(NEW, image() + b"vid=%d" % NEW))
        return args

    def test_candidate_record_supplies_the_expected_build(self):
        lamp = self.moon(pin="", ota_lock=False)
        args = self.checked_candidate()
        args.expected_vid = None
        with wired(lamp), contextlib.redirect_stdout(io.StringIO()):
            wledlab._cmd_flash(args, None)
        self.assertEqual((lamp.vid, args.expected_vid), (NEW, NEW))

    def test_explicit_expectation_cannot_hide_a_different_candidate_build(self):
        lamp = self.moon(pin="", ota_lock=False)
        lamp.boots_old = True
        args = self.checked_candidate()
        args.expected_vid = OLD
        with wired(lamp), contextlib.redirect_stdout(io.StringIO()), \
                self.assertRaisesRegex(SystemExit, "image build"):
            wledlab._cmd_flash(args, None)
        self.assertEqual(lamp.requests, [])

    def test_a_candidate_that_is_no_whole_image_is_refused_before_device_access(self):
        lamp = self.moon(pin="", ota_lock=False)
        args = self.standalone_args(NEW)
        with open(args.firmware, "wb") as stream:
            stream.write(image() + b"vid=%d" % NEW)
        with wired(lamp), contextlib.redirect_stdout(io.StringIO()), \
                self.assertRaisesRegex(SystemExit, "image build"):
            wledlab._cmd_flash(args, None)
        self.assertEqual(lamp.requests, [])

    def test_a_candidate_without_a_build_record_is_held_to_the_expected_vid(self):
        for expected, ends in ((NEW, None), (NEW + 1, f"the lamp runs build {NEW} after the flash; expected {NEW + 1}")):
            with self.subTest(expected=expected):
                lamp = self.moon(pin="", ota_lock=False)
                args = self.standalone_args(expected)
                with open(args.firmware, "wb") as stream:
                    stream.write(flash_image(vid=NEW, record=False))
                printed = io.StringIO()
                with wired(lamp), contextlib.redirect_stdout(printed), contextlib.ExitStack() as stack:
                    if ends:
                        stack.enter_context(self.assertRaisesRegex(SystemExit, ends))
                    wledlab._cmd_flash(args, None)
                self.assertEqual(lamp.vid, NEW)
                self.assertEqual(f"running build: {NEW} matches --expected-vid (image carries no build record)" in
                                 printed.getvalue(), ends is None)

    def test_a_candidate_without_a_build_record_needs_an_expected_vid_before_device_access(self):
        lamp = self.moon(pin="", ota_lock=False)
        args = self.standalone_args(None)
        with open(args.firmware, "wb") as stream:
            stream.write(flash_image(vid=NEW, record=False))
        with wired(lamp), contextlib.redirect_stdout(io.StringIO()), \
                self.assertRaisesRegex(SystemExit, "no build record, so --expected-vid must name"):
            wledlab.cmd_flash(args)
        self.assertEqual(lamp.requests, [])

    def test_returning_to_the_old_build_fails_standalone_flash(self):
        lamp = self.moon(pin="", ota_lock=False)
        lamp.boots_old = True
        args = SimpleNamespace(host="lamp", firmware=os.path.join(self.b, "images/fleet_esp32.bin"),
                               mac=None, release=None, cfg_migration=None, skip_validation=False,
                               snapshot=os.path.join(self.dir, "snapshot"), timeout=1, expected_vid=NEW)
        with wired(lamp), contextlib.redirect_stdout(io.StringIO()), \
                self.assertRaisesRegex(SystemExit, "the lamp runs build .*expected"):
            wledlab._cmd_flash(args, None)


if __name__ == "__main__":
    unittest.main()
