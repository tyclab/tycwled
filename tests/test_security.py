"""WLED 16 security form behavior, including its global PIN unlock and OTA lock."""
import copy
import http.server
import json
import os
import sys
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import wledlab  # noqa: E402


class Lamp:
    def __init__(self):
        self.pin, self.password, self.unlocked = "", "old-password", True
        self.cfg = {"nw": {"linked_remote": ["aabbccddeeff"]}, "light": {"gc": {"col": 1}},
                    "ota": {"lock": False, "lock-wifi": False, "pskl": 12, "aota": True, "same-subnet": False}}
        self.requests = []
        self.remote = False  # the client is on another network than the lamp

    def post(self, host, path, body):
        """/json/cfg: WLED takes the OTA switches from a body that carries the OTA password (cfg.cpp)."""
        if path != "/json/cfg":
            raise AssertionError(path)
        self.requests.append((path, body))
        ota = body.get("ota", {})
        if not self.cfg["ota"]["lock"] or ota.get("psk") == self.password:
            self.cfg["ota"].update({key: value for key, value in ota.items() if key != "psk"})

    def request(self, host, path, fields=None):
        self.requests.append((path, fields))
        if path == "/settings/lock":
            self.unlocked = not self.pin
            return 200
        if path == "/update":
            return 401 if self.cfg["ota"]["lock"] or not self.unlocked else 200
        if path != "/settings/sec":
            raise AssertionError(path)
        if fields is None:
            return 200 if self.unlocked else 401
        if not self.unlocked:
            self.unlocked = fields.get("PIN") == self.pin
            return 200 if self.unlocked else 401
        if "PIN" in fields:
            self.pin = fields["PIN"]
        if not self.cfg["ota"]["lock"] or fields.get("OP") == self.password:
            if not self.cfg["ota"]["lock"]:
                self.password = fields["OP"]
                self.cfg["ota"]["pskl"] = len(self.password)
            for key, field in (("lock", "NO"), ("lock-wifi", "OW"), ("aota", "AO"), ("same-subnet", "SU")):
                # WLED 16.1.0 set.cpp: "same subnet" on from anywhere, off only from the lamp's own network
                if key != "same-subnet" or field in fields or not self.remote:
                    self.cfg["ota"][key] = field in fields
        return 200

    def get(self, host, path):
        if path == "/json/info":
            return {"ver": "16.0.1", "mac": "00005e0053ff"}
        if path == "/json/cfg":
            return copy.deepcopy(self.cfg)
        if path == "/json/state":
            return {"on": True, "bri": 100}
        raise AssertionError(path)


class Security(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.file = os.path.join(self.directory.name, "credentials.json")
        with open(self.file, "w") as stream:
            json.dump({"pin": "4872", "ota_password": "example-private-password-32chars"}, stream)
        self.args = SimpleNamespace(host="lamp", mac="00:00:5e:00:53:ff", credentials_file=self.file)
        self.lamp = Lamp()
        for name, replacement in (("settings_request", self.lamp.request), ("get", self.lamp.get),
                                  ("post", self.lamp.post),
                                  ("readback", lambda *_: b'{"1":{"n":"preserved"}}')):
            mocked = patch.object(wledlab, name, side_effect=replacement)
            mocked.start()
            self.addCleanup(mocked.stop)
        sleep = patch.object(wledlab.time, "sleep")
        sleep.start()
        self.addCleanup(sleep.stop)

    def test_security_preserves_remotes_light_presets_and_network_flags(self):
        before = copy.deepcopy(self.lamp.cfg)
        wledlab.cmd_secure(self.args)
        self.assertEqual(self.lamp.pin, "4872")
        self.assertFalse(self.lamp.unlocked)
        self.assertEqual(self.lamp.cfg["nw"], before["nw"])
        self.assertEqual(self.lamp.cfg["light"], before["light"])
        self.assertEqual(self.lamp.cfg["ota"], before["ota"] | {
            "lock": True, "lock-wifi": True, "pskl": len(self.lamp.password)})
        self.assertFalse(any(fields and "RS" in fields for _, fields in self.lamp.requests))
        wledlab.cmd_secure(self.args)
        self.assertFalse(self.lamp.unlocked)
        self.assertTrue(self.lamp.cfg["ota"]["lock"])

    def test_same_subnet_goes_off_from_another_network_through_the_configuration(self):
        # A new controller starts with "same subnet" on; its overlay says off; the rollout runs on another network.
        self.lamp.remote = True
        self.lamp.password = "example-private-password-32chars"
        self.lamp.cfg["ota"] |= {"lock": True, "lock-wifi": True, "same-subnet": True, "pskl": 32}
        want = self.lamp.cfg["ota"] | {"same-subnet": False}
        with wledlab.settings_access("lamp", self.file) as access:
            access.write_security(want)
        self.assertEqual(self.lamp.cfg["ota"], want)
        self.assertIn(("/json/cfg", {"ota": {"psk": self.lamp.password, "same-subnet": False}}), self.lamp.requests)
        # on the lamp's own network the form is enough, and nothing goes through the configuration
        self.lamp.remote, self.lamp.requests = False, []
        self.lamp.cfg["ota"]["same-subnet"] = True
        with wledlab.settings_access("lamp", self.file) as access:
            access.write_security(want)
        self.assertEqual(self.lamp.cfg["ota"], want)
        self.assertFalse([r for r in self.lamp.requests if r[0] == "/json/cfg"])

    def test_same_subnet_left_on_by_a_lamp_that_takes_neither_way_is_reported(self):
        self.lamp.remote = True
        self.lamp.password = "another-password"
        self.lamp.cfg["ota"] |= {"lock": True, "same-subnet": True}
        with self.assertRaisesRegex(RuntimeError, "did not apply"), wledlab.settings_access("lamp", self.file) as access:
            access.write_security(self.lamp.cfg["ota"] | {"same-subnet": False})
        self.assertTrue(self.lamp.cfg["ota"]["same-subnet"])

    def test_unknown_existing_pin_refused_without_changing_settings(self):
        self.lamp.pin = "1111"
        before = copy.deepcopy(self.lamp.cfg)
        with self.assertRaisesRegex(RuntimeError, "PIN was rejected"):
            wledlab.cmd_secure(self.args)
        self.assertEqual(before, self.lamp.cfg)
        self.assertEqual(self.lamp.pin, "1111")
        self.assertFalse(self.lamp.unlocked)

    def test_security_refuses_changed_presets_read_back_after_setup(self):
        with patch.object(wledlab, "readback", side_effect=[b'{"1":{"n":"preserved"}}', b'{}']), \
                self.assertRaisesRegex(RuntimeError, "unexpected configuration or preset change"):
            wledlab.cmd_secure(self.args)
        self.assertFalse(self.lamp.unlocked)

    def test_security_refuses_changed_configuration_read_back_after_setup(self):
        changed = []

        def get(host, path):
            value = self.lamp.get(host, path)
            if path == "/json/cfg" and self.lamp.pin == "4872" and not self.lamp.unlocked:
                value["light"]["gc"]["col"] = 2.8
                changed.append(value)
            return value

        with patch.object(wledlab, "get", side_effect=get), \
                self.assertRaisesRegex(RuntimeError, "unexpected configuration or preset change"):
            wledlab.cmd_secure(self.args)
        self.assertEqual(len(changed), 1)
        self.assertFalse(self.lamp.unlocked)

    def test_a_later_wled_16_is_secured_and_another_major_refused_before_any_request(self):
        info = {"ver": "16.1.0", "mac": "00005e0053ff"}
        real = self.lamp.get
        with patch.object(wledlab, "get", side_effect=lambda host, path: info if path == "/json/info" else real(host, path)):
            wledlab.cmd_secure(self.args)
            self.assertEqual((self.lamp.pin, self.lamp.cfg["ota"]["lock"]), ("4872", True))
            for ver in ("0.15.3", "17.0.0", "160.0.1", None):
                with self.subTest(ver=ver):
                    info["ver"], self.lamp.requests = ver, []
                    with self.assertRaisesRegex(RuntimeError, "reviewed only for WLED 16"):
                        wledlab.cmd_secure(self.args)
                    self.assertEqual(self.lamp.requests, [])

    def test_wrong_controller_refused_before_any_security_request(self):
        self.args.mac = "000000000000"
        with self.assertRaisesRegex(RuntimeError, "specified MAC"):
            wledlab.cmd_secure(self.args)
        self.assertEqual(self.lamp.requests, [])

    def test_ota_failure_restores_lock_and_relocks_pin(self):
        wledlab.cmd_secure(self.args)
        before = copy.deepcopy(self.lamp.cfg)
        with self.assertRaisesRegex(RuntimeError, "upload failed"):
            with wledlab.settings_access("lamp", self.file) as access:
                access.unlock_ota(before["ota"])
                self.assertFalse(self.lamp.cfg["ota"]["lock"])
                raise RuntimeError("upload failed")
        self.assertEqual(before, self.lamp.cfg)
        self.assertFalse(self.lamp.unlocked)

    def test_ota_restore_authenticates_after_reboot_before_drift_read(self):
        wledlab.cmd_secure(self.args)
        before = copy.deepcopy(self.lamp.cfg)
        with wledlab.settings_access("lamp", self.file) as access:
            access.unlock_ota(before["ota"])
            self.lamp.unlocked = False
            access.restore_ota()
            self.assertEqual(before, self.lamp.cfg)
        self.assertFalse(self.lamp.unlocked)

    def test_wrong_ota_password_never_opens_update(self):
        self.lamp.pin, self.lamp.unlocked = "4872", False
        self.lamp.cfg["ota"]["lock"] = True
        with self.assertRaisesRegex(RuntimeError, "OTA credential"):
            with wledlab.settings_access("lamp", self.file) as access:
                access.unlock_ota(self.lamp.cfg["ota"])
        self.assertTrue(self.lamp.cfg["ota"]["lock"])
        self.assertFalse(self.lamp.unlocked)

    def test_install_relocks_after_failure(self):
        wledlab.cmd_secure(self.args)
        with patch.object(wledlab, "_cmd_install", side_effect=SystemExit("bad config")), self.assertRaises(SystemExit):
            wledlab.cmd_install(self.args)
        self.assertFalse(self.lamp.unlocked)
        self.assertTrue(self.lamp.cfg["ota"]["lock"])



class EditorDelete(unittest.TestCase):
    def test_delete_carries_the_same_origin_evidence_wled_16_1_requires(self):
        # WLED 16.1 answers /edit?func=delete with 403 unless Sec-Fetch-Site, Origin or Referer shows the lamp's own
        # pages (wled_server.cpp isTrustedSource(request, true)); a bare GET is refused.
        seen = []

        class Editor(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append((self.path, self.headers.get("Sec-Fetch-Site")))
                trusted = self.headers.get("Sec-Fetch-Site") in ("same-origin", "same-site", "none")
                self.send_response(200 if trusted else 403)
                self.end_headers()

            def log_message(self, *args):
                pass

        server = http.server.HTTPServer(("127.0.0.1", 0), Editor)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.assertEqual(wledlab.delete_file(f"127.0.0.1:{server.server_port}", "/old.gif"), 200)
        self.assertEqual(seen, [("/edit?func=delete&path=%2Fold.gif", "same-origin")])


if __name__ == "__main__":
    unittest.main()
