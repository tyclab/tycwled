"""Schema changes that would first surface in cfg_drift after the OTA upload, or cost a lamp its Wi-Fi password."""
import os
import re
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fleet"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_cfg_compat as compat  # noqa: E402
import test_cfg_persist_patch as patched  # noqa: E402

SOURCE = """
bool deserializeConfig(JsonObject doc, bool fromFS) {
  long vid = doc["vid"] | 2612290;
  if (vid < 2605010 && h == 255) { migrate(); }
  return true;
}
bool deserializeConfigSec() {
  JsonObject root = pDoc->as<JsonObject>();
  JsonArray nw_ins = root["nw"]["ins"];
  for (JsonObject wifi : nw_ins) { getStringFromJson(pw, wifi["psk"], 65); }
  getStringFromJson(settingsPIN, root[F("pin")], 5);
  return true;
}
void serializeConfigSec() {
  JsonObject root = pDoc->to<JsonObject>();
  JsonObject nw = root.createNestedObject("nw");
  JsonArray nw_ins = nw.createNestedArray("ins");
  for (size_t i = 0; i < multiWiFi.size(); i++) {
    JsonObject wifi = nw_ins.createNestedObject();
    wifi["psk"] = multiWiFi[i].clientPass;
  }
  root[((reinterpret_cast<const __FlashStringHelper *>(("pin"))))] = settingsPIN;
}
void serializeConfig(JsonObject root) {
  JsonArray rev = root.createNestedArray("rev");
  rev.add(1); rev.add(0);
  root["vid"] = 2612290;
  JsonObject nw = root.createNestedObject("nw");
  JsonArray ins = nw.createNestedArray("ins");
  {
    JsonObject wifi = ins.createNestedObject();
    wifi["ssid"] = name;
  }
  JsonObject wifi = root.createNestedObject("wifi");
  wifi["sleep"] = !noWifiSleep; wifi["phy"] = force802_3g;
}
"""
SEC = {"": "nw pin", "nw": "ins[]", "nw.ins[]": "psk"}


@patch.object(compat, "FIELDS", {"": "rev[] nw wifi", "nw": "ins[]", "nw.ins[]": "ssid", "wifi": "sleep phy"})
@patch.object(compat, "SEC_FIELDS", SEC)
@patch.object(compat, "SEC_READS", "nw ins psk pin")
class ConfigCompat(unittest.TestCase):
    def test_build_stamp_formatting_and_key_order_do_not_matter(self):
        compat.check(SOURCE, "fleet_esp32")
        moved = SOURCE.replace("2612290", "42").replace('wifi["phy"] = force802_3g;', '')
        moved = moved.replace('wifi["sleep"]', 'wifi["phy"] = force802_3g; wifi["sleep"]')
        compat.check(moved.replace("wifi[", "wifi\n  ["), "fleet_glorb")

    def test_key_array_and_revision_changes_stop_the_release(self):
        for old, new in (('wifi["ssid"] = name;', ''), ('"ssid"', '"SSID"'), ('"sleep"', '"enabled"'),
                         ('wifi["sleep"]', 'wifi["new"] = true; wifi["sleep"]'),
                         ('wifi["sleep"]', 'wifi[key] = true; wifi["sleep"]'),
                         ('createNestedArray("ins")', 'createNestedObject("ins")'), ("rev.add(0)", "rev.add(1)")):
            with self.subTest(old=old, new=new), self.assertRaisesRegex(ValueError, "drift"):
                compat.check(SOURCE.replace(old, new), "fleet_esp32")

    def test_missing_fixed_array_entry_stops_the_release(self):
        body = SOURCE.rsplit('}', 1)[0] + '''
          JsonObject ap = root.createNestedObject("ap");
          JsonArray ip = ap.createNestedArray("ip");
          ip.add(4); ip.add(3); ip.add(2); ip.add(1);
        }'''
        with patch.dict(compat.FIELDS, {"": "rev[] nw wifi ap", "ap": "ip[]"}):
            compat.check(body, "fleet_esp32")
            with self.assertRaisesRegex(ValueError, "ap.ip"):
                compat.check(body.replace("ip.add(1);", ""), "fleet_esp32")

    def test_only_ethernet_builds_report_the_ethernet_block(self):
        ethernet = SOURCE.rsplit('}', 1)[0] + '''
          JsonObject eth = root.createNestedObject("eth");
          eth["type"] = ethernetType;
          JsonArray pins = eth.createNestedArray("pin");
        }'''
        compat.check(ethernet, "fleet_gledopto")
        with self.assertRaisesRegex(ValueError, "eth"):
            compat.check(ethernet, "fleet_glorb")
        with self.assertRaisesRegex(ValueError, "eth"):
            compat.check(SOURCE, "fleet_gledopto")

    def test_a_secrets_file_key_written_or_read_under_another_name_stops_the_release(self):
        for old, new in (('wifi["psk"] = multiWiFi', 'wifi["pass"] = multiWiFi'),             # the writer renames it
                         ('getStringFromJson(pw, wifi["psk"]', 'getStringFromJson(pw, wifi["pass"]'),  # the reader does
                         ('getStringFromJson(settingsPIN, root[F("pin")], 5);', ''),          # the reader drops one
                         ('] = settingsPIN;', '] = settingsPIN; root["pin2"] = 0;'),          # the writer adds one
                         ('(("pin"))', '(("PIN"))'),                                          # a renamed F("key")
                         ('JsonObject nw = root.createNestedObject("nw");', 'JsonObject nw = root.createNestedObject("net");')):
            with self.subTest(old=old, new=new):
                self.assertIn(old, SOURCE)
                with self.assertRaisesRegex(ValueError, "wsec.json"):
                    compat.check(SOURCE.replace(old, new), "fleet_esp32")

    def test_a_new_or_changed_settings_version_comparison_stops_the_release(self):
        migration = "if (vid < 2605010 && h == 255) { migrate(); }"
        for new in (migration + " if (vid < 2701010) { other(); }",   # a later release adds a migration
                    migration.replace("2605010", "2701010"),          # or moves the one there is
                    migration + " if (2701010 > vid) { other(); }",   # written the other way round
                    migration + " if (vid != 2612290) { firstBootAfterUpdate(); }",
                    "{ migrate(); }"):                                # or the comparison leaves this file
            with self.subTest(new=new), self.assertRaisesRegex(ValueError, "settings version comparisons"):
                compat.check(SOURCE.replace(migration, new), "fleet_esp32")


class WledRelease(unittest.TestCase):
    """The listed /wsec.json keys and version comparisons against the WLED release fleet/wled-tag names with the fleet
    patches applied. The build's check reads the same from each image's preprocessed source; this one needs no build,
    so a WLED update fails early."""

    def setUp(self):
        src = Path(os.environ["WLED_SOURCE_DIR"]) if "WLED_SOURCE_DIR" in os.environ else None
        if src is None or not (src / "wled00/cfg.cpp").is_file():
            self.skipTest("WLED_SOURCE_DIR not set to a checkout of the WLED release fleet/wled-tag names")
        with tempfile.TemporaryDirectory() as tmp:
            patched._apply_fleet_patches(src, Path(tmp))
            text = (Path(tmp) / "wled00/cfg.cpp").read_text()
        self.source = compat.plain(re.sub(r"//[^\n]*|/\*.*?\*/", "", text, flags=re.S))

    def test_the_secrets_file_keys_are_the_listed_ones(self):
        fields, _ = compat.schema(self.source, "serializeConfigSec")
        self.assertEqual(fields, {path: set(keys.split()) for path, keys in compat.SEC_FIELDS.items()})
        reads = re.findall(r'\[\s*"([^"]+)"\s*\]', compat.engine.function(self.source, "deserializeConfigSec"))
        self.assertEqual(Counter(reads), Counter(compat.SEC_READS.split()))

    def test_the_settings_version_comparisons_are_the_listed_ones(self):
        compared = {(op, value) if op else (flip, other) for op, value, other, flip in compat.VID.findall(self.source)}
        self.assertEqual(compared, compat.VID_COMPARISONS)

