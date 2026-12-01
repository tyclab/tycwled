"""deploy (contract C3): one lamp onto its part of a release bundle, against a WLED 16.0.1 controller built from its
source (tests/wled16.py)."""
import contextlib
import hashlib
import io
import json
import os
import sys
import unittest
from unittest.mock import patch

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
import wledlab  # noqa: E402
from test_flash import image  # noqa: E402
from test_look import PRESETS, SLOWER, WAVES, LampCase, gif, wired  # noqa: E402
from wled16 import BLOCK, OTA_PASSWORD, PIN  # noqa: E402

MAC = "00:00:5e:00:53:01"
OLD, NEW = 2611300, 2612010
A, B = "fleet-2611300-1111111", "fleet-2612010-2222222"
C3_EXIT = {"current": 0, "deployed": 0, "pending": 0, "held": 10, "unreachable": 10, "latched": 10, "failed": 1}
EYES = (("squid-eyes.gif", gif("squid-eyes.gif")),)


def marker(tag, state):
    return json.dumps({"family": "fleet", "tag": tag, "commit": "0" * 40, "state": state}, separators=(",", ":")).encode()


def write_bundle(folder, tag, vid=OLD, presets=PRESETS, files=EYES, cfg=({"id": {"name": "TycMoon"}},), release="ESP32",
                 image_release=None, effects=None, schema=1):
    """A bundle directory as contract C1 lays it out, with the Moon as its one lamp."""
    def put(relative, data):
        path = os.path.join(folder, relative)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)
        return {"path": relative, "sha256": hashlib.sha256(data).hexdigest()}

    built = put("images/fleet_esp32.bin", image(image_release or release) + b"vid=%d" % vid)
    built |= {"release": release, "vid": vid, "usermods": ["AudioReactive", "Syslog"], "source": "0" * 64,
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
        self.credentials = os.path.join(self.dir, "credentials.json")
        with open(self.credentials, "w") as f:
            json.dump({"pin": PIN, "ota_password": OTA_PASSWORD}, f)
        self.a = write_bundle(os.path.join(self.dir, "a"), A)
        self.b = write_bundle(os.path.join(self.dir, "b"), B, vid=NEW, presets=SLOWER)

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
        self.assertEqual(set(line), {"lamp", "result", "stage", "from_vid", "to_vid", "flashed", "written", "reason"})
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
                                "flashed": True, "written": ["presets.json"], "reason": None})
        self.assertEqual((lamp.vid, json.loads(lamp.files["/presets.json"])), (NEW, SLOWER))
        self.assertEqual(lamp.state(), look)
        self.assert_locked(lamp)
        # The marker is the first write, through the settings lock, and the last.
        done = writes(lamp)
        self.assertEqual((done[0][:2], done[0][2]), (("UPLOAD", "/tyclamps.json"), marker(B, "deploying")))
        self.assertEqual((done[-1][:2], done[-1][2]), (("UPLOAD", "/tyclamps.json"), marker(B, "done")))
        self.assertLess(lamp.requests.index(unlocks(lamp)[0]), lamp.requests.index(done[0]))
        self.assertEqual(lamp.requests[-2:], [("SET", "/settings/lock", None), ("SET", "/settings/sec", None)])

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
        self.assertEqual((line["result"], line["flashed"], line["written"]), ("deployed", False, []))
        self.assertEqual([(r[0], r[1]) for r in writes(lamp)], [("UPLOAD", "/tyclamps.json")] * 2)

    def test_a_current_lamp_and_a_plan_write_and_unlock_nothing(self):
        lamp = self.moon()
        self.assertEqual(self.deploy(lamp, self.a), {"lamp": "moon", "result": "current", "stage": None, "from_vid": OLD,
                                                     "to_vid": OLD, "flashed": False, "written": [], "reason": None})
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

    def test_force_rolls_out_a_current_lamp_without_flashing_it(self):
        lamp = self.moon()
        line = self.deploy(lamp, self.a, "--force")
        self.assertEqual((line["result"], line["flashed"], line["written"]), ("deployed", False, []))
        self.assertEqual([(r[0], r[1]) for r in writes(lamp)], [("UPLOAD", "/tyclamps.json")] * 2)

    def test_each_refusal_writes_and_unlocks_nothing_also_with_force(self):
        bad = os.path.join(self.dir, "bad")
        cases = {
            "another controller": dict(mac="00:00:5e:00:53:02"),
            "another WLED version": dict(ver="16.0.0"),
            "another release": dict(release="ESP32_Ethernet"),
            "an image of another release": dict(bundle=dict(image_release="ESP32_Ethernet")),
            "an unknown schema": dict(bundle=dict(schema=2)),
            "a lamp the bundle lacks": dict(key="couch"),
            "a file that does not match its sha256": dict(tamper="lamps/moon/presets.json"),
            "a path outside the bundle": dict(outside=True),
            "credentials without a PIN": dict(credentials={"pin": "0000", "ota_password": OTA_PASSWORD}),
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
                    manifest["lamps"]["moon"]["presets"]["path"] = "../a/lamps/moon/presets.json"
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

    def test_a_rollback_after_a_broken_off_rollout_is_not_taken_for_current(self):
        # B replaces a GIF and then breaks off on a file the lamp has no room for: the lamp runs A's build and still
        # holds A's done marker's tag nowhere, so rolling back to A installs A again instead of reading current.
        lamp = self.moon()
        huge = (("squid-eyes.gif", gif("squid-ink.gif")), ("huge.gif", b"G" * (lamp.fs_total + 1)))
        broken = write_bundle(os.path.join(self.dir, "broken"), B, files=huge)
        line = self.deploy(lamp, broken)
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

    def test_exits_inside_flash_and_install_end_in_the_json_line(self):
        lamp = self.moon()
        lamp.stays_down = True
        line = self.deploy(lamp, self.b)
        self.assertEqual((line["result"], line["stage"], line["flashed"]), ("failed", "flash", None))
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

    def test_a_look_the_lamp_did_not_take_fails_at_the_look(self):
        lamp = self.moon()
        lamp.write({"tt": 0, "seg": [dict(WAVES, n="tycstation.gif")]})
        lamp.untaken = {"n"}
        line = self.deploy(lamp, write_bundle(os.path.join(self.dir, "c"), B, presets=SLOWER))
        self.assertEqual((line["result"], line["stage"]), ("failed", "look"))
        self.assert_locked(lamp)


if __name__ == "__main__":
    unittest.main()
