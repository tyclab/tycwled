"""File reads that fail on the way (curl's exit status, an HTTP error) on the flash and deploy paths.

The tool's own readback() runs; only subprocess.run is replaced, so a read ends as curl ends it. The lamp is the
Wled16 fake (tests/wled16.py)."""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
from types import SimpleNamespace
from unittest.mock import patch

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
import wledlab  # noqa: E402
from test_deploy import A, B, MAC, NEW, OLD, marker, write_bundle  # noqa: E402
from test_flash import flash_image  # noqa: E402
from test_look import PRESETS, SLOWER, gif  # noqa: E402
from wled16 import OTA_PASSWORD, PIN, Wled16  # noqa: E402

IO = ("get", "post", "upload", "read_file", "settings_request", "live", "wait_for_restart")  # readback stays real
ALWAYS = range(1, 99)


def curl(lamp, fail, down=None):
    """subprocess.run as the tool calls it: the OTA upload goes to the fake; a file read answers as curl does.
    `fail`: {(name, nth read of it)}: that read ends with curl exit 28 and no bytes. `down`: (name, nth read): from
    that read on the lamp answers nothing at all."""
    reads = {}

    def run(command, **kwargs):
        if any(str(part).startswith("update=@") for part in command):
            return lamp.run(command, **kwargs)
        name = "/" + command[-1].split("/", 3)[3]
        reads[name] = reads.get(name, 0) + 1
        if (name, reads[name]) == down:
            lamp.down = True
        if lamp.down or (name, reads[name]) in fail:
            lamp.requests.append(("GET-FAILED", name, int(command[command.index("-m") + 1])))
            return SimpleNamespace(returncode=28, stdout=b"", stderr=b"Operation timed out")
        lamp.arrive("GET", name)
        if name not in lamp.files:
            return SimpleNamespace(returncode=0, stdout=b"<404 page>404", stderr=b"")
        return SimpleNamespace(returncode=0, stdout=lamp.files[name] + b"200", stderr=b"")
    return run


@contextlib.contextmanager
def wired(lamp, fail, down=None):
    with contextlib.ExitStack() as stack:
        for name in IO:
            stack.enter_context(patch.object(wledlab, name, getattr(lamp, name)))
        stack.enter_context(patch.object(wledlab.subprocess, "run", curl(lamp, fail, down)))
        stack.enter_context(patch.object(wledlab.time, "sleep"))
        yield


def moon(**kwargs):
    lamp = Wled16(PRESETS, files={"/squid-eyes.gif": gif("squid-eyes.gif")}, **kwargs)
    lamp.write({"ps": 2})
    lamp.loop()
    return lamp


def ended(run):
    printed = io.StringIO()
    try:
        with contextlib.redirect_stdout(printed), contextlib.redirect_stderr(io.StringIO()):
            run()
        return None, printed.getvalue()
    except SystemExit as stop:
        return stop.code, printed.getvalue()


class ReadFaults(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = folder.name

    def flash(self, fail, vid=NEW, refused=False, boots_old=False):
        """Standalone flash of an unlocked Moon on build OLD with an image named `vid`."""
        lamp = moon(pin="", ota_lock=False)
        lamp.boots_old = boots_old
        look = lamp.state()
        if refused:
            def run(command, **kwargs):
                lamp.arrive("OTA", command[-1])
                return SimpleNamespace(returncode=0, stdout="<h2>Update failed!</h2>The upload was cut", stderr="")
            lamp.run = run
        firmware = os.path.join(self.dir, "moon.bin")
        with open(firmware, "wb") as f:
            f.write(flash_image("ESP32", vid=vid, payload=b";other-bytes"))
        args = SimpleNamespace(host="lamp", firmware=firmware, release=None, mac=None, cfg_migration=None,
                               expected_vid=vid, skip_validation=False, snapshot=os.path.join(self.dir, "snap"),
                               timeout=1, credentials_file=None, usermods=None, looks=[])
        with wired(lamp, fail):
            code, printed = ended(lambda: wledlab._cmd_flash(args, None))
        return lamp, look, code, printed

    def deploy(self, fail, bundle=None, lamp_cfg=None, edit=None, setup=None, down=None):
        """Deploy of bundle B onto a locked Moon that bundle A left; returns the lamp, its look before and the result."""
        lamp = moon()
        if setup:
            setup(lamp)
        lamp.files["/tyclamps.json"] = marker(A, "done")
        if lamp_cfg:
            lamp.cfg = wledlab._merged(lamp.cfg, lamp_cfg)
        look = lamp.state()
        credentials = os.path.join(self.dir, "credentials.json")
        with open(credentials, "w") as f:
            json.dump({"pin": PIN, "ota_password": OTA_PASSWORD}, f)
        folder = write_bundle(os.path.join(self.dir, "b"), B, **({"vid": NEW, "presets": SLOWER} | (bundle or {})))
        if edit:
            path = os.path.join(folder, "bundle.json")
            with open(path) as f:
                doc = json.load(f)
            edit(doc)
            with open(path, "w") as f:
                json.dump(doc, f)
        argv = ["wledlab.py", "deploy", "--bundle", folder, "--lamp", "moon", "--host", "lamp", "--mac", MAC,
                "--credentials-file", credentials]
        with wired(lamp, fail, down), patch.object(sys, "argv", argv):
            _, printed = ended(wledlab.main)
        return lamp, look, json.loads(printed.splitlines()[-1])

    def test_a_dropped_read_is_read_again(self):
        lamp = moon()
        with wired(lamp, {("/presets.json", 1), ("/presets.json", 2)}):
            self.assertEqual(wledlab.readback("lamp", "/presets.json"), lamp.files["/presets.json"])
        with wired(lamp, {("/presets.json", n) for n in ALWAYS}), self.assertRaisesRegex(RuntimeError, "curl exit 28"):
            wledlab.readback("lamp", "/presets.json")

    def test_a_missing_file_is_not_read_again(self):
        lamp = moon()
        del lamp.files["/squid-eyes.gif"]
        with wired(lamp, set()), self.assertRaises(FileNotFoundError):
            wledlab.readback("lamp", "/squid-eyes.gif")
        self.assertEqual([r[:2] for r in lamp.requests if r[1] == "/squid-eyes.gif"], [("GET", "/squid-eyes.gif")])

    def test_presets_that_cannot_be_read_after_the_flash_fail_it_after_the_look_is_back(self):
        lamp, look, code, printed = self.flash({("/presets.json", n) for n in ALWAYS if n >= 2})
        self.assertEqual((lamp.vid, lamp.state()), (NEW, look))
        self.assertIn("presets.json could not be read after the flash", str(code))
        self.assertNotIn("byte-identical", printed)

    def test_a_refused_upload_puts_the_look_back_without_reading_the_presets(self):
        lamp, look, code, printed = self.flash({("/presets.json", n) for n in ALWAYS if n >= 2}, refused=True)
        self.assertEqual((lamp.vid, lamp.state()), (OLD, look))
        self.assertIn("got its look back", str(code) + printed)

    def test_presets_that_cannot_be_read_after_a_cfg_restart_do_not_keep_the_look_from_coming_back(self):
        # No flash (the bundle's build is the lamp's); its cfg changes id.mdns, which WLED takes only on a restart.
        lamp, look, result = self.deploy(
            {("/presets.json", n) for n in ALWAYS if n >= 2},
            bundle={"vid": OLD, "presets": PRESETS, "cfg": ({"id": {"name": "TycMoon", "mdns": "moon-new"}},)},
            lamp_cfg={"id": {"mdns": "moon-old"}})
        self.assertEqual(lamp.state(), look)
        self.assertEqual((result["result"], result["look"]), ("deployed", "restored"))

    def test_a_look_that_does_not_come_back_after_the_tools_own_restart_is_not_called_untouched(self):
        # No flash; the cfg change restarts the lamp, and the lamp does not take the effect of the look written back.
        lamp, look, result = self.deploy(
            set(), bundle={"vid": OLD, "presets": PRESETS, "cfg": ({"id": {"name": "TycMoon", "mdns": "moon-new"}},)},
            lamp_cfg={"id": {"mdns": "moon-old"}}, setup=lambda lamp: lamp.untaken.add("fx"))
        self.assertNotEqual(lamp.state(), look)
        self.assertEqual((result["result"], result["stage"], result["look"]), ("failed", "look", "left"))

    def test_a_file_that_fails_with_a_look_that_does_not_come_back_is_not_called_untouched_or_restored(self):
        # The lamp plays the GIF the bundle replaces and no read of it after the first completes: the lamp no longer
        # holds that GIF whole, so the look that plays it does not come back.
        for vid in (OLD, NEW):  # without a flash, and after a flash whose own restore took
            with self.subTest(flash=vid == NEW):
                _, _, result = self.deploy(
                    {("/squid-eyes.gif", n) for n in ALWAYS if n >= 2},
                    bundle={"vid": vid, "presets": PRESETS, "files": (("squid-eyes.gif", gif("squid-ink.gif")),)},
                    setup=lambda lamp: lamp.write({"seg": [{"id": 0, "fx": 53, "n": "squid-eyes.gif"}]}))
                self.assertEqual((result["result"], result["flashed"], result["look"]), ("failed", vid == NEW, "left"))
                self.assertIn("the look from before the upload did not come back", result["reason"])

    def test_a_shown_file_replaced_with_its_look_back_is_reported_restored(self):
        for vid in (OLD, NEW):  # without a flash, and after one
            with self.subTest(flash=vid == NEW):
                lamp, look, result = self.deploy(
                    set(), bundle={"vid": vid, "presets": PRESETS, "files": (("squid-eyes.gif", gif("squid-ink.gif")),)},
                    setup=lambda lamp: lamp.write({"seg": [{"id": 0, "fx": 53, "n": "squid-eyes.gif"}]}))
                self.assertEqual(lamp.state(), look)
                self.assertEqual((result["result"], result["look"]), ("deployed", "restored"))

    def answer_lost(self, lamp, request):
        """The lamp applies the first write `request(body)` picks and its answer does not arrive."""
        real, lost = lamp.post, []

        def post(host, path, body, *args, **kwargs):
            answer = real(host, path, body, *args, **kwargs)
            if not lost and path == "/json/state" and request(body):
                lost.append(body)
                raise urllib.error.URLError("the answer did not arrive")
            return answer
        lamp.post = post

    def test_a_playback_end_the_lamp_applied_without_answering_is_not_called_untouched(self):
        def setup(lamp):
            lamp.write({"seg": [{"id": 0, "fx": 53, "n": "squid-eyes.gif"}]})
            self.answer_lost(lamp, lambda body: [seg.get("fx") for seg in body.get("seg", [])] == [0])
        lamp, look, result = self.deploy(
            set(), bundle={"vid": OLD, "presets": PRESETS, "files": (("squid-eyes.gif", gif("squid-ink.gif")),)},
            setup=setup)
        self.assertEqual((look["seg"][0]["fx"], lamp.state()["seg"][0]["fx"]), (53, 0))
        self.assertEqual((result["result"], result["look"]), ("failed", "left"))

    def test_a_restart_the_lamp_took_without_answering_is_not_called_untouched(self):
        lamp, look, result = self.deploy(
            set(), bundle={"vid": OLD, "presets": PRESETS, "cfg": ({"id": {"name": "TycMoon", "mdns": "moon-new"}},)},
            lamp_cfg={"id": {"mdns": "moon-old"}}, setup=lambda lamp: self.answer_lost(lamp, lambda body: "rb" in body))
        self.assertNotEqual(lamp.state(), look)
        self.assertEqual((result["result"], result["written"], result["look"]), ("failed", ["cfg"], "left"))

    def refusing(self, lamp, answer, then=None):
        """The lamp answers the image upload with `answer`; `then(lamp)` runs after it."""
        def run(command, **kwargs):
            lamp.arrive("OTA", command[-1])
            if then:
                then(lamp)
            return SimpleNamespace(returncode=0, stdout=answer, stderr="")
        lamp.run = run

    def test_an_upload_refused_for_access_leaves_the_look_untouched(self):
        lamp, look, result = self.deploy(
            set(), setup=lambda lamp: self.refusing(lamp, "<h2>Access Denied</h2>Please unlock OTA"))
        self.assertEqual(lamp.state(), look)
        self.assertEqual((result["result"], result["stage"], result["look"]), ("failed", "flash", "untouched"))
        self.assertIn("refused access before the upload began", result["reason"])

    def test_a_refused_upload_after_which_the_lamp_stops_answering_is_not_called_untouched(self):
        lamp, _, result = self.deploy(set(), setup=lambda lamp: self.refusing(
            lamp, "<h2>Update failed!</h2>The upload was cut", then=lambda lamp: setattr(lamp, "down", True)))
        self.assertEqual((result["result"], result["stage"], result["look"]), ("failed", "flash", "left"))
        self.assertIn("could not be put back", result["reason"])

    def test_a_refused_upload_whose_undo_does_not_bring_the_look_back_is_not_called_untouched(self):
        # The lamp refuses the image once the upload has begun (WLED has reset the segments by then) and does not take
        # the effect of the look written back after the restart that undoes that reset.
        def setup(lamp):
            self.refusing(lamp, "<h2>Update failed!</h2>The upload was cut")
            lamp.untaken.add("fx")
        lamp, look, result = self.deploy(set(), setup=setup)
        self.assertNotEqual(lamp.state(), look)
        self.assertEqual((result["result"], result["stage"], result["flashed"], result["look"]),
                         ("failed", "flash", False, "left"))
        self.assertIn("its look does not read back as before the upload", result["reason"])

    def test_a_lamp_that_stops_answering_after_the_tools_restart_is_not_called_untouched(self):
        lamp, look, result = self.deploy(
            set(), bundle={"vid": OLD, "presets": PRESETS, "cfg": ({"id": {"name": "TycMoon", "mdns": "moon-new"}},)},
            lamp_cfg={"id": {"mdns": "moon-old"}}, down=("/presets.json", 2))
        self.assertEqual((result["result"], result["written"], result["look"]), ("failed", ["cfg"], "left"))

    def test_a_lamp_that_stops_answering_costs_two_long_reads_not_four(self):
        lamp, _, result = self.deploy({("/presets.json", n) for n in ALWAYS if n >= 3})
        self.assertEqual(result["result"], "failed")
        self.assertEqual([r[2] for r in lamp.requests if r[:2] == ("GET-FAILED", "/presets.json")], [60, 60])

    def test_a_lamp_that_stops_answering_at_a_file_read_costs_two_long_reads_not_four(self):
        lamp, _, result = self.deploy(set(), bundle={"vid": OLD, "files": (("squid-eyes.gif", gif("squid-ink.gif")),)},
                                      down=("/squid-eyes.gif", 1))
        self.assertEqual(result["result"], "failed")
        self.assertEqual([r[2] for r in lamp.requests if r[:2] == ("GET-FAILED", "/squid-eyes.gif")], [60, 60])

    def test_one_dropped_read_at_the_start_of_install_does_not_fail_the_rollout(self):
        lamp, _, result = self.deploy({("/presets.json", 3)})
        self.assertEqual((result["result"], json.loads(lamp.files["/tyclamps.json"])["state"]), ("deployed", "done"))

    def test_the_same_build_number_before_and_after_does_not_confirm_the_image(self):
        for boots_old in (False, True):
            with self.subTest(boots_old=boots_old):
                _, _, code, printed = self.flash(set(), vid=OLD, boots_old=boots_old)
                self.assertIsNone(code)
                self.assertNotIn("matches the candidate image record", printed)
                self.assertIn(f"running build: {OLD}, as before the upload: the number cannot show which image booted",
                              printed)
        _, _, code, printed = self.flash(set())
        self.assertIn(f"running build: {NEW} matches the candidate image record", printed)

    def test_a_bundle_without_a_positive_build_number_is_refused_before_anything_is_written(self):
        for vid in (None, str(NEW), 0, True):
            with self.subTest(vid=vid):
                lamp, look, result = self.deploy(set(), edit=lambda doc: doc["images"]["fleet_esp32"].update(vid=vid))
                self.assertEqual((result["result"], result["stage"]), ("failed", "refusal"))
                self.assertIn("build number", result["reason"])
                self.assertEqual(json.loads(lamp.files["/tyclamps.json"])["state"], "done")
                self.assertEqual([r for r in lamp.requests if r[0] in ("UPLOAD", "OTA")], [])

    def test_a_lamp_without_presets_is_refused_before_the_upload_with_its_reason(self):
        lamp = moon(pin="", ota_lock=False)
        del lamp.files["/presets.json"]
        firmware = os.path.join(self.dir, "moon.bin")
        with open(firmware, "wb") as f:
            f.write(flash_image("ESP32", vid=NEW))
        args = SimpleNamespace(host="lamp", firmware=firmware, release=None, mac=None, cfg_migration=None,
                               expected_vid=NEW, skip_validation=False, snapshot=os.path.join(self.dir, "snap"),
                               timeout=1, credentials_file=None, usermods=None, looks=[])
        with wired(lamp, set()):
            code, _ = ended(lambda: wledlab._cmd_flash(args, None))
        self.assertIn("REFUSED: the lamp has no /presets.json", str(code))
        self.assertEqual([r for r in lamp.requests if r[0] == "OTA"], [])


if __name__ == "__main__":
    unittest.main()
