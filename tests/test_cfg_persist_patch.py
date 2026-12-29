"""Verify fleet/patches/cfg-persist-race.patch applies cleanly to WLED 16.0.1 and preserves its invariants."""
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PATCH = ROOT / "fleet" / "patches" / "cfg-persist-race.patch"


def _apply_fleet_patches(src, dst):
    shutil.copytree(src / "wled00", dst / "wled00")
    subprocess.run(["git", "-C", str(dst), "init", "-q"], check=True)
    for patch in sorted((ROOT / "fleet" / "patches").glob("*.patch")):
        subprocess.run(["git", "-C", str(dst), "apply", "--check", str(patch)], check=True)
        subprocess.run(["git", "-C", str(dst), "apply", str(patch)], check=True)


class CfgPersistPatch(unittest.TestCase):
    def test_patch_applies_with_all_fleet_patches_and_fixes_three_bugs(self):
        src = Path(os.environ["WLED_SOURCE_DIR"]) if "WLED_SOURCE_DIR" in os.environ else None
        if src is None or not (src / "wled00" / "cfg.cpp").is_file():
            self.skipTest("WLED_SOURCE_DIR not set to a checkout of the WLED release fleet/wled-tag names")
        with tempfile.TemporaryDirectory() as tmp:
            dst = Path(tmp)
            _apply_fleet_patches(src, dst)
            cfg = (dst / "wled00" / "cfg.cpp").read_text()
            wled = (dst / "wled00" / "wled.cpp").read_text()
            header = (dst / "wled00" / "wled.h").read_text()

        # 1. serializeConfigToFS clears configNeedsWrite BEFORE snapshotting state and retries on lock failure.
        m = re.search(r"void serializeConfigToFS\(\)\s*\{(?P<body>.*?)\n\}", cfg, re.S)
        self.assertIsNotNone(m)
        body = m.group("body")
        clear_pos = body.index("configNeedsWrite = false;")
        sec_pos = body.index("serializeConfigSec();")
        ser_pos = body.index("serializeConfig(root);")
        self.assertLess(clear_pos, sec_pos)
        self.assertLess(sec_pos, ser_pos)
        self.assertNotIn("configNeedsWrite = false;", body[ser_pos:])
        self.assertIn("configNeedsWrite = true;", body)

        # 2. deserializeConfigSec / serializeConfigSec persist ota.same-subnet and retry serializeConfigSec on lock contention.
        m_des = re.search(r"bool deserializeConfigSec\(\)\s*\{(?P<body>.*?)\n\}", cfg, re.S)
        m_ser = re.search(r"void serializeConfigSec\(\)\s*\{(?P<body>.*?)\n\}", cfg, re.S)
        self.assertIsNotNone(m_des)
        self.assertIsNotNone(m_ser)
        self.assertIn('CJSON(otaSameSubnet, ota[F("same-subnet")]);', m_des.group("body"))
        self.assertIn('ota[F("same-subnet")] = otaSameSubnet;', m_ser.group("body"))
        self.assertIn("configNeedsWrite = true;", m_ser.group("body"))

        # 3. doReboot waits for BOTH !doInitBusses AND !configNeedsWrite, and configNeedsWrite is volatile.
        self.assertIn("if (doReboot && !doInitBusses && !configNeedsWrite)", wled)
        self.assertIn("WLED_GLOBAL volatile bool configNeedsWrite", header)


if __name__ == "__main__":
    unittest.main()
