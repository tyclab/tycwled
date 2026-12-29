"""Schema changes that would first surface in cfg_drift after the OTA upload."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fleet"))
import check_cfg_compat as compat  # noqa: E402

SOURCE = """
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


@patch.object(compat, "FIELDS", {"": "rev[] nw wifi", "nw": "ins[]", "nw.ins[]": "ssid", "wifi": "sleep phy"})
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
