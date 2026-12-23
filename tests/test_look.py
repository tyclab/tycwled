"""Rollout restoration and file-space checks against the handwritten Wled16 Python fake.

The fake in tests/wled16.py is informed by WLED source; it does not compile or boot firmware.
"""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
import wledlab  # noqa: E402
from test_flash import flash_image  # noqa: E402
from wled16 import BLOCK, Wled16, segment  # noqa: E402

ROOT = os.path.dirname(HERE)
ZEROS = [[0, 0, 0], [0, 0, 0], [0, 0, 0]]
TOOL_IO = ("get", "post", "upload", "readback", "read_file", "settings_request", "live", "wait_for_restart")


def gif(name):
    with open(os.path.join(ROOT, "curtain", name), "rb") as f:
        return f.read()


WAVES = segment(id=0, fx=53, sx=96, ix=0, col=ZEROS, n="squid-eyes.gif")
CALM = segment(id=0, fx=2, sx=0, ix=8)
PRESETS = {"0": {}, "1": {"n": "Waves", "on": True, "seg": [WAVES]}, "2": {"n": "Calm", "on": True, "seg": [CALM]}}
SLOWER = PRESETS | {"1": {"n": "Waves", "on": True, "seg": [dict(WAVES, sx=77)]}}


@contextlib.contextmanager
def wired(lamp):
    """The tool's requests go to `lamp`; nothing waits."""
    with contextlib.ExitStack() as stack:
        for name in TOOL_IO:
            stack.enter_context(patch.object(wledlab, name, getattr(lamp, name)))
        stack.enter_context(patch.object(wledlab.subprocess, "run", lamp.run))
        stack.enter_context(patch.object(wledlab.time, "sleep"))
        yield


class LampCase(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dir = directory.name

    def moon(self, files=None, **kwargs):
        """The Moon with its looks and its GIF, showing its calm look (preset 2)."""
        lamp = Wled16(PRESETS, files={"/squid-eyes.gif": gif("squid-eyes.gif")} | (files or {}), **kwargs)
        lamp.write({"ps": 2})
        lamp.loop()
        return lamp

    def install(self, lamp, presets, files=(), recall=True):
        path = os.path.join(self.dir, "presets.json")
        with open(path, "w") as f:
            json.dump(presets, f)
        args = SimpleNamespace(host="lamp", ledmap=None, palette=None, presets=path, effects=None, cfg=None, reboot=False,
                               file=list(files), restore=True, recall=recall)
        lamp.correct_pin = True  # install's own callers open the settings first (settings_access)
        with wired(lamp), contextlib.redirect_stdout(io.StringIO()) as printed:
            wledlab._cmd_install(args)
        return printed.getvalue()


class LookAfterRollout(LampCase):
    def test_the_couch_ends_the_segments_the_last_preset_checked_left(self):
        # tycpve job 18495603080: the house controller had put a one-segment look on the couch a minute before; the last
        # preset checked was the boot layout with three segments, and the look put back on segment 0 left segments 1
        # and 2 lit until the house controller's next three-segment look about 24 minutes later, "look restored:
        # MISMATCH".
        strip = {"start": 0, "stop": 300, "startY": 0, "stopY": 1}
        boot = {"n": "Boot layout (off)", "on": False, "seg": [
            segment(id=0, start=0, stop=98, startY=0, stopY=1, fx=159), segment(id=1, start=98, stop=218, startY=0, stopY=1),
            segment(id=2, start=218, stop=300, startY=0, stopY=1)]}
        old = {"0": {}, "6": {"n": "DJ Light", "on": True, "seg": [segment(id=0, fx=9, **strip)]}, "250": boot}
        lamp = Wled16(old, pin="", ota_lock=False)
        lamp.write({"ps": 250})
        lamp.loop()
        squid = segment(id=0, fx=53, sx=96, ix=0, col=ZEROS, n="squid-arms-300x1.gif", **strip)
        lamp.write({"on": True, "bri": 45, "tt": 0, "seg": [squid] + [{"id": n, "stop": 0} for n in (1, 2, 3)]})
        look = lamp.state()
        self.assertEqual([seg["id"] for seg in look["seg"]], [0])
        self.install(lamp, old | {"6": {"n": "DJ Light", "on": True, "seg": [segment(id=0, fx=9, sx=102, **strip)]}})
        self.assertEqual(lamp.state(), look)

    def test_the_curtains_cycle_is_not_ended_by_the_preset_check(self):
        # tycpve job 18496052080: the curtain ran the house controller's scene cycle, a playlist sent whole (playlist
        # 0); the first recall ended it (playlist -1), the look put back could not start it again, "look restored:
        # MISMATCH", and the curtain stood still until the cycle was started anew about five minutes later.
        def gif_look(name, sx):
            return segment(id=0, start=0, stop=68, startY=0, stopY=42, fx=53, sx=sx, ix=0, col=ZEROS, n=name)
        old = {"0": {}, "1": {"n": "Squid Breathing", "on": True, "seg": [gif_look("squid-breathing.gif", 128)]},
               "5": {"n": "Squid Water", "on": True, "seg": [gif_look("squid-skin-water.gif", 128)]}}
        lamp = Wled16(old, pin="", ota_lock=False)
        lamp.write({"on": True, "nl": {"on": False}, "playlist": {"ps": [5, 1], "dur": 2400, "transition": 0, "repeat": 0}})
        lamp.loop()
        self.assertEqual((lamp.state()["pl"], lamp.state()["ps"]), (0, 5))  # at Squid Water, as that run found it
        new = {k: {"n": v["n"], "on": True, "seg": [dict(v["seg"][0], sx=96)]} if v else v for k, v in old.items()}
        printed = self.install(lamp, new)
        self.assertEqual((lamp.state()["pl"], json.loads(lamp.files["/presets.json"])), (0, new))
        self.assertNotIn("ps", json.dumps([r[2] for r in lamp.requests if r[0] == "POST"]))
        self.assertIn("presets: not recalled: the lamp plays a playlist sent to it whole", printed)

    def test_a_changed_gif_the_cycle_shows_still_fails(self):
        # Ending the playback of a GIF that is replaced ends a playlist sent whole too; nothing can start it again.
        old = {"0": {}, "1": {"n": "Eyes", "on": True, "seg": [dict(WAVES, n="squid-eyes.gif")]}}
        lamp = Wled16(old, pin="", ota_lock=False, files={"/squid-eyes.gif": gif("squid-ink.gif")})
        lamp.write({"on": True, "playlist": {"ps": [1], "dur": 2400, "repeat": 0}})
        lamp.loop()
        path = os.path.join(self.dir, "squid-eyes.gif")
        with open(path, "wb") as f:
            f.write(gif("squid-eyes.gif"))
        with self.assertRaisesRegex(wledlab.LookFailure, "the look from before the upload did not come back"):
            self.install(lamp, old, files=[path])

    def test_the_right_glorb_is_left_as_the_house_controller_set_it_after_the_restart(self):
        # tycpve job 18496790759: for eight minutes the GLORB had shown the squid arms under preset 7 (TycStation), as
        # the house controller's squid look changed only the GIF's name, which WLED does not count as a change. The
        # flash restarted it; about three seconds after it was back the house controller's reboot rule wrote
        # {"on": false, "bri": 45} and the same squid look; the tool's look about 8 s later changed nothing, WLED took
        # no "pd" from it, the lamp reported preset -1, and the check read "state: DIFFERS". The lamp no longer shows
        # the boot state when the tool comes to its look: another writer has set it since, and its state stands.
        tycstation = segment(id=0, start=0, stop=20, startY=0, stopY=6, fx=53, sx=96, ix=0, col=ZEROS,
                             n="tycstation-20x6.gif")
        arms = dict(tycstation, n="squid-arms-rechts-20x6.gif")
        lamp = Wled16({"0": {}, "7": {"n": "TycStation", "on": True, "seg": [tycstation]}}, release="ESP32-S3_8MB_qspi",
                      pin="", ota_lock=False)
        lamp.write({"on": True, "bri": 45})
        lamp.write({"ps": 7})
        lamp.loop()
        squid = {"on": True, "tt": 0, "seg": [arms] + [{"id": n, "stop": 0} for n in (1, 2, 3)]}
        lamp.write(squid)
        before = lamp.state()
        self.assertEqual((before["ps"], before["seg"][0]["n"]), (7, "squid-arms-rechts-20x6.gif"))
        lamp.boot_writers = [lambda lamp: (lamp.write({"on": False, "bri": 45}), lamp.write(squid))]
        firmware = os.path.join(self.dir, "glorb.bin")
        with open(firmware, "wb") as f:
            f.write(flash_image("ESP32-S3_8MB_qspi", vid=2611301))
        args = SimpleNamespace(host="lamp", firmware=firmware, release=None, mac=None, cfg_migration=None,
                               expected_vid=2611301,
                               skip_validation=False, snapshot=self.dir, timeout=1, credentials_file=None, usermods=None,
                               looks=[])
        with wired(lamp), contextlib.redirect_stdout(io.StringIO()) as printed:
            wledlab._cmd_flash(args, None)
        self.assertIn("  state: not the boot state the restart leaves (expected on False, bri 255, no preset, default "
                      "segments; read on True, bri 45, preset -1, effects [53]): the restart's own fields went back where "
                      "the lamp still showed them, the rest stands\n", printed.getvalue())
        self.assertEqual(lamp.state(), dict(before, ps=-1))
        self.assertEqual(args.looks, [wledlab.CHANGED, "left"])

    def test_the_preset_marker_comes_back_also_when_the_look_is_already_there(self):
        # WLED takes "pd" only from a write that changes something (json.cpp deserializeState).
        lamp = self.moon()
        lamp.write({"ps": 1})
        lamp.loop()
        before = lamp.state()
        lamp.write({"seg": [{"id": 0, "fx": 0}]})
        lamp.write({"seg": [{"id": 0, "fx": 53}]})
        self.assertEqual(lamp.state(), dict(before, ps=-1))
        with wired(lamp):
            self.assertEqual(wledlab.put_look_back("lamp", before), ("restored", True, None))
        self.assertEqual(lamp.state(), before)

    def test_a_failed_upload_ends_the_segments_its_restart_left(self):
        # The couch: its boot preset lays out three segments, the look has one (the review's probe 13).
        strip = {"start": 0, "stop": 300, "startY": 0, "stopY": 1}
        boot = {"n": "Boot layout (off)", "on": False, "seg": [
            segment(id=0, start=0, stop=98, startY=0, stopY=1, fx=159), segment(id=1, start=98, stop=218, startY=0, stopY=1),
            segment(id=2, start=218, stop=300, startY=0, stopY=1)]}
        lamp = Wled16({"0": {}, "250": boot}, pin="", ota_lock=False)
        lamp.cfg["def"] = {"ps": 250, "on": False, "bri": 255}
        squid = segment(id=0, fx=53, sx=96, ix=0, col=ZEROS, n="squid-arms-300x1.gif", **strip)
        lamp.write({"on": True, "bri": 45, "tt": 0, "seg": [squid]})
        look = lamp.state()

        def refused(command, **kwargs):
            lamp.arrive("OTA", command[-1])
            return SimpleNamespace(returncode=0, stdout="<h2>Update failed!</h2>The upload was cut", stderr="")
        lamp.run = refused
        firmware = os.path.join(self.dir, "moon.bin")
        with open(firmware, "wb") as f:
            f.write(flash_image("ESP32", vid=2612010))
        args = SimpleNamespace(host="lamp", firmware=firmware, release=None, mac=None, cfg_migration=None,
                               expected_vid=2612010,
                               skip_validation=False, snapshot=self.dir, timeout=1, credentials_file=None, usermods=None)
        real_info = lamp.info

        def info():  # the lamp did not restart by itself: the tool restarts it, which lays out the boot preset
            answer = real_info()
            return answer | {"uptime": 9000} if lamp.uptime > 60 else answer
        lamp.info = info
        lamp.uptime = 6000
        with wired(lamp), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()), \
                self.assertRaisesRegex(SystemExit, "got its look back"):
            wledlab._cmd_flash(args, None)
        self.assertEqual(lamp.state(), look)

    def test_a_look_another_writer_sets_after_the_lamp_took_it_back_passes(self):
        lamp = self.moon()
        theme = []

        def home_assistant(lamp, body):
            if not theme and any("n" in seg for seg in body.get("seg", [])):  # the tool's look write names its segments
                theme.append(body)
                lamp.write({"tt": 0, "seg": [{"id": 0, "fx": 1, "sx": 200}]})
        lamp.writers.append(home_assistant)
        printed = self.install(lamp, SLOWER)
        self.assertIn("look restored: OK; something else changed it afterwards", printed)
        self.assertEqual((lamp.state()["seg"][0]["fx"], len(theme)), (1, 1))

    def test_a_look_another_writer_set_after_the_playback_ended_is_left(self):
        lamp = self.moon()
        lamp.write({"ps": 1})  # the arm waves play squid-eyes.gif, which the install replaces
        lamp.loop()
        theme = []

        def house(lamp, method, path, body):
            if method == "UPLOAD" and path == "/squid-eyes.gif" and not theme:
                theme.append(path)
                lamp.write({"tt": 0, "seg": [{"id": 0, "fx": 2, "sx": 40, "n": ""}]})
        lamp.watchers.append(house)
        path = os.path.join(self.dir, "squid-eyes.gif")
        with open(path, "wb") as f:
            f.write(gif("squid-ink.gif"))
        printed = self.install(lamp, PRESETS, files=[path], recall=False)  # as deploy: no preset recalled on screen
        self.assertIn("look left: the tool's own change went back where the lamp still showed it, the rest stands", printed)
        self.assertEqual((lamp.state()["seg"][0]["fx"], lamp.state()["seg"][0]["sx"]), (2, 40))

    def replace_shown_gif(self, writer):
        """The arm waves play squid-eyes.gif, which the install replaces; `writer` writes during its upload."""
        lamp = self.moon()
        lamp.write({"ps": 1})
        lamp.loop()
        done = []

        def during(lamp, method, path, body):
            if method == "UPLOAD" and path == "/squid-eyes.gif" and not done:
                done.append(path)
                lamp.write(writer)
        lamp.watchers.append(during)
        path = os.path.join(self.dir, "squid-eyes.gif")
        with open(path, "wb") as f:
            f.write(gif("squid-ink.gif"))
        return lamp, self.install(lamp, PRESETS, files=[path], recall=False)

    def test_the_tools_own_effect_change_goes_back_when_another_writer_changed_only_the_brightness(self):
        # The review's case: a remote dims the lamp while the GIF uploads. The effect the tool switched off for the
        # upload comes back; the brightness stays as the remote set it.
        lamp, printed = self.replace_shown_gif({"bri": 90})
        seg = lamp.state()["seg"][0]
        self.assertEqual((lamp.state()["on"], lamp.state()["bri"], seg["fx"], seg["n"]), (True, 90, 53, "squid-eyes.gif"))
        self.assertIn("look left: the tool's own change went back", printed)

    def test_an_effect_another_writer_set_during_the_upload_stays(self):
        lamp, printed = self.replace_shown_gif({"seg": [{"id": 0, "fx": 9}]})
        self.assertEqual(lamp.state()["seg"][0]["fx"], 9)
        self.assertIn("look left", printed)

    def test_preset_recall_checks_master_fields_and_the_marker(self):
        for field in ("on", "bri", "ps"):
            with self.subTest(field=field):
                lamp = self.moon()
                lamp.preset = 0
                preset = {"n": "Calm", "on": False if field == "on" else True,
                          "bri": 25 if field == "bri" else lamp.bri_last, "seg": [CALM]}
                lamp.apply_preset = lambda ps: setattr(lamp, "preset", 0 if field == "ps" else ps)
                with self.assertRaisesRegex(SystemExit, "do not show on the lamp as written"):
                    self.install(lamp, {"1": preset})

    def test_restore_checks_the_main_segment(self):
        before = self.moon().state()
        self.assertFalse(wledlab.look_restored(before, before | {"mainseg": 1}))

    def test_restore_checks_every_writable_segment_field(self):
        for field, value in (("frz", True), ("grp", 2), ("spc", 1), ("of", 1), ("cct", 64),
                             ("set", 1), ("si", 1), ("sel", False)):
            with self.subTest(field=field):
                lamp = self.moon(pin="", ota_lock=False)
                before = lamp.state()
                before["seg"][0][field] = value
                lamp.untaken = {field}
                with wired(lamp), contextlib.redirect_stdout(io.StringIO()) as output:
                    outcome = wledlab.restore_look("lamp", before)
                self.assertIsNone(outcome, output.getvalue())
                self.assertNotIn("look restored: OK", output.getvalue())

    def test_a_look_the_lamp_did_not_take_fails_without_another_writer(self):
        lamp = self.moon()
        lamp.write({"tt": 0, "seg": [dict(WAVES, n="tycstation.gif")]})
        lamp.untaken = {"n"}  # a build that keeps each segment's GIF
        with self.assertRaisesRegex(wledlab.LookFailure, "the look from before the install did not come back"):
            self.install(lamp, SLOWER)
        self.assertEqual(lamp.writers, [])



class FileReplacement(LampCase):
    """A file the install replaces: written over where the new copy fits beside the old one (littlefs commits it whole
    at close), the old copy deleted first only where it does not; the old copy proven whole before; every failure after
    that puts it back, as presets go up, and reads it back."""

    def setUp(self):
        super().setUp()
        self.path = os.path.join(self.dir, "squid-eyes.gif")
        with open(self.path, "wb") as f:
            f.write(gif("squid-ink.gif"))

    def curtain(self):
        """A lamp with the curtain's room: 106.5 KB free beside a 216 KB GIF, which its 219 KB successor replaces."""
        lamp = self.moon(files={"/squid-skin-water.gif": gif("squid-skin.gif")})
        lamp.fs_total = lamp.used() + 26 * BLOCK
        path = os.path.join(self.dir, "squid-skin-water.gif")
        with open(path, "wb") as f:
            f.write(gif("squid-skin-water.gif"))
        return lamp, path

    def deletes(self, lamp):
        return [r[1] for r in lamp.requests if r[0] == "SET" and r[1].startswith("/edit?func=delete")]

    def cut(self, lamp, name, keep=None, times=99):
        """The lamp's uploads of `name` end in a curl error `times` times; with `keep`, it keeps that many bytes."""
        real, left = lamp.upload, [times]

        def upload(host, target, path, timeout=30):
            if target != name or not left[0]:
                return real(host, target, path, timeout)
            left[0] -= 1
            with open(path, "rb") as f:
                raw = f.read()
            lamp.arrive("UPLOAD", target, raw)
            if keep is not None:
                lamp.files[target] = raw[:keep]  # the request went away and the firmware closed what had arrived
            raise RuntimeError(f"upload {path} -> {host}{target}: curl exit 52")
        lamp.upload = upload

    def test_a_file_that_fits_beside_its_old_copy_is_written_over(self):
        lamp = self.moon()
        self.install(lamp, PRESETS, files=[self.path])
        self.assertEqual((lamp.files["/squid-eyes.gif"], self.deletes(lamp)), (gif("squid-ink.gif"), []))

    def test_a_file_that_does_not_fit_beside_its_old_copy_replaces_it_after_a_delete(self):
        lamp, path = self.curtain()
        self.install(lamp, PRESETS, files=[path])
        self.assertEqual(lamp.files["/squid-skin-water.gif"], gif("squid-skin-water.gif"))
        self.assertEqual(self.deletes(lamp), ["/edit?func=delete&path=%2Fsquid-skin-water.gif"])

    def test_an_upload_that_breaks_off_puts_the_old_copy_back(self):
        for keep in (None, 21000):
            with self.subTest(keep=keep):
                lamp = self.moon()
                self.cut(lamp, "/squid-eyes.gif", keep, times=3)
                with self.assertRaisesRegex(SystemExit, "squid-eyes.gif: .*its previous copy is back"):
                    self.install(lamp, PRESETS, files=[self.path])
                self.assertEqual(lamp.files["/squid-eyes.gif"], gif("squid-eyes.gif"))

    def test_a_new_copy_cut_off_after_a_delete_makes_room_for_the_old_one_again(self):
        # The cut copy takes the room the old one needs: put back, the cut copy goes first.
        lamp, path = self.curtain()
        self.cut(lamp, "/squid-skin-water.gif", keep=200000, times=3)
        with self.assertRaisesRegex(SystemExit, "its previous copy is back"):
            self.install(lamp, PRESETS, files=[path])
        self.assertEqual(lamp.files["/squid-skin-water.gif"], gif("squid-skin.gif"))
        self.assertEqual(len(self.deletes(lamp)), 2)

    def test_a_copy_that_fits_by_bytes_but_not_by_littlefs_blocks_replaces_after_a_delete(self):
        # 2105344 bytes are 514 blocks of 4096, 516 once littlefs keeps its CTZ pointers in them (lfs.c); 516 are free,
        # which the rounded numbers do not prove, and the old copy's block stays for the marker.
        size = 2105344
        lamp = self.moon(files={"/plain.bin": b"o" * 4096})
        lamp.fs_total = lamp.used() + 516 * BLOCK
        path = os.path.join(self.dir, "plain.bin")
        with open(path, "wb") as f:
            f.write(b"n" * size)
        self.install(lamp, PRESETS, files=[path])
        self.assertEqual((lamp.files["/plain.bin"] == b"n" * size, self.deletes(lamp)), (True, ["/edit?func=delete&path=%2Fplain.bin"]))

    def test_a_copy_the_reported_room_does_not_prove_fits_beside_the_old_one_goes_after_a_delete(self):
        # /json/info reports bytes / 1000 rounded down: 103 KB free can be one block short of 25 blocks or exactly 25.
        # The tool counts on the least the numbers allow, so a copy of exactly 25 blocks goes in after a delete.
        lamp = self.moon(files={"/plain.bin": b"o" * 4096})
        size = max(n for n in range(24 * BLOCK, 26 * BLOCK) if wledlab.littlefs_blocks(n) == 25)
        while lamp.used() % 1000 < 600:  # the used bytes' remainder decides what the rounded numbers say
            lamp.files[f"/pad{len(lamp.files)}.bin"] = b"p"
        lamp.fs_total = lamp.used() + 25 * BLOCK
        self.assertEqual(lamp.info()["fs"]["t"] - lamp.info()["fs"]["u"], 103)
        path = os.path.join(self.dir, "plain.bin")
        with open(path, "wb") as f:
            f.write(b"n" * size)
        self.install(lamp, PRESETS, files=[path])
        self.assertEqual((lamp.files["/plain.bin"] == b"n" * size, self.deletes(lamp)), (True, ["/edit?func=delete&path=%2Fplain.bin"]))

    def test_a_new_file_that_does_not_land_leaves_no_cut_copy(self):
        lamp = self.moon()
        path = os.path.join(self.dir, "squid-new.gif")
        with open(path, "wb") as f:
            f.write(gif("squid-ink.gif"))
        self.cut(lamp, "/squid-new.gif", keep=21000)
        with self.assertRaisesRegex(SystemExit, "squid-new.gif: .*holds no copy of it"):
            self.install(lamp, PRESETS, files=[path])
        self.assertNotIn("/squid-new.gif", lamp.files)

    def test_an_old_copy_still_whole_after_failed_uploads_is_neither_deleted_nor_rewritten(self):
        # The review's sizes: 216 KB on the lamp, 74 KB new, 123 KB free. The new copy fits beside the old one, so it is
        # written over; its uploads get no answer and write nothing, and the old copy is still there, whole.
        lamp = self.moon(files={"/squid-skin.gif": gif("squid-skin.gif")})
        lamp.fs_total = lamp.used() + 30 * BLOCK
        path = os.path.join(self.dir, "squid-skin.gif")
        with open(path, "wb") as f:
            f.write(gif("squid-ink.gif"))
        self.cut(lamp, "/squid-skin.gif")
        with self.assertRaisesRegex(SystemExit, "squid-skin.gif: .*its previous copy is back"):
            self.install(lamp, PRESETS, files=[path])
        self.assertEqual((lamp.files["/squid-skin.gif"], self.deletes(lamp)), (gif("squid-skin.gif"), []))
        self.assertEqual(len([r for r in lamp.requests if r[:2] == ("UPLOAD", "/squid-skin.gif")]), 3)

    def short_reads(self, lamp, name, from_read, count):
        """The lamp's reads of `name` come short (5000 bytes, as curl -s prints what arrived) from read `from_read` on,
        `count` times."""
        real, reads = lamp.readback, [0]

        def readback(host, target, timeout=10, attempts=4):
            raw = real(host, target, timeout)
            if target != name:
                return raw
            reads[0] += 1
            return raw[:5000] if from_read <= reads[0] < from_read + count else raw
        lamp.readback = readback

    def failing_replacement(self):
        """216 KB on the lamp, 74 KB new, 123 KB free: written over, and no upload of it gets an answer."""
        lamp = self.moon(files={"/squid-skin.gif": gif("squid-skin.gif")})
        lamp.fs_total = lamp.used() + 30 * BLOCK
        path = os.path.join(self.dir, "squid-skin.gif")
        with open(path, "wb") as f:
            f.write(gif("squid-ink.gif"))
        self.cut(lamp, "/squid-skin.gif")
        return lamp, path

    def test_a_short_read_before_the_put_back_is_read_again_and_the_whole_copy_kept(self):
        lamp, path = self.failing_replacement()
        self.short_reads(lamp, "/squid-skin.gif", 5, 1)  # 1: is it there, 2-4: after each try, 5: before the put-back
        with self.assertRaisesRegex(SystemExit, "its previous copy is back"):
            self.install(lamp, PRESETS, files=[path])
        self.assertEqual((lamp.files["/squid-skin.gif"], self.deletes(lamp)), (gif("squid-skin.gif"), []))

    def test_a_copy_listed_at_the_old_length_that_never_reads_whole_is_left_alone(self):
        lamp, path = self.failing_replacement()
        self.short_reads(lamp, "/squid-skin.gif", 5, 99)
        with self.assertRaisesRegex(SystemExit, "listed at its old length but never read back whole; left as it is"):
            self.install(lamp, PRESETS, files=[path])
        self.assertEqual((lamp.files["/squid-skin.gif"], self.deletes(lamp)), (gif("squid-skin.gif"), []))

    def test_a_copy_that_does_not_fit_even_without_the_old_one_is_refused_before_anything(self):
        lamp = self.moon(files={"/plain.bin": b"o" * 4096})
        lamp.fs_total = lamp.used() + 10 * BLOCK
        path = os.path.join(self.dir, "plain.bin")
        with open(path, "wb") as f:
            f.write(b"n" * (20 * BLOCK))
        with self.assertRaisesRegex(SystemExit, "^/plain.bin does not fit: it needs 21 blocks"):
            self.install(lamp, PRESETS, files=[path])
        self.assertEqual((lamp.files["/plain.bin"], self.deletes(lamp)), (b"o" * 4096, []))
        self.assertNotIn("/plain.bin", [r[1] for r in lamp.requests if r[0] == "UPLOAD"])

    def test_an_old_copy_that_reads_short_is_neither_deleted_nor_written(self):
        lamp = self.moon()
        real, first = lamp.readback, [True]

        def readback(host, name, timeout=10, attempts=4):
            raw = real(host, name, timeout)
            if name == "/squid-eyes.gif" and first[0]:
                first[0] = False
                return raw[:5000]  # curl -s prints what arrived
            return raw
        lamp.readback = readback
        with self.assertRaisesRegex(SystemExit, "read 5000 of its 35897 bytes"):
            self.install(lamp, PRESETS, files=[self.path])
        self.assertEqual((lamp.files["/squid-eyes.gif"], self.deletes(lamp)), (gif("squid-eyes.gif"), []))
        self.assertNotIn("/squid-eyes.gif", [r[1] for r in lamp.requests if r[0] == "UPLOAD"])

    def test_a_delete_the_lamp_refuses_writes_nothing(self):
        lamp, path = self.curtain()
        real = lamp.settings_request
        lamp.settings_request = lambda host, request, fields=None: 500 if request.startswith("/edit?func=delete") else \
            real(host, request, fields)
        with self.assertRaisesRegex(SystemExit, "did not delete its old copy"):
            self.install(lamp, PRESETS, files=[path])
        self.assertEqual(lamp.files["/squid-skin-water.gif"], gif("squid-skin.gif"))
        self.assertNotIn("/squid-skin-water.gif", [r[1] for r in lamp.requests if r[0] == "UPLOAD"])

    def test_a_look_that_names_a_file_the_lamp_lost_is_not_restored(self):
        lamp = self.moon()
        lamp.write({"ps": 1})  # the arm waves play squid-eyes.gif
        lamp.loop()
        self.cut(lamp, "/squid-eyes.gif", keep=21000)
        with self.assertRaisesRegex(SystemExit, "could not be put back.*did not come back"):
            self.install(lamp, PRESETS, files=[self.path])
        self.assertEqual(len(lamp.files["/squid-eyes.gif"]), 21000)


if __name__ == "__main__":
    unittest.main()
