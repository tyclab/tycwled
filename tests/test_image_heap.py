"""The Image effect gives its GIF decoder back below WLED's heap floor (fleet/patches/image-heap-floor.patch).

fleet/check_image_heap.py runs the configured firmware source with every planted fault after the release build
(fleet-release.yml). Here: the faults it plants stay live against the patches as committed, its verdicts read a heap
guard purge, a lost effect and an abort as failures, and the release runs it. Given a built fleet_esp32 compile
database (IMAGE_HEAP_COMPILE_DB, default ../WLED-v16.0.1/compile_commands.json, as fleet/README.md's Build leaves it
after `pio run -e fleet_esp32 -t compiledb`) it also runs the 45,580-byte squeeze on that source and on a planted fault.
"""
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "fleet"))
import check_image_heap as heap  # noqa: E402

DATABASE = Path(os.environ.get("IMAGE_HEAP_COMPILE_DB", ROOT.parent / "WLED-v16.0.1" / "compile_commands.json"))


def new_side(patch):
    """Each hunk's patched lines, hunk after hunk."""
    hunks, lines = [], None
    for line in patch.read_text().splitlines():
        if line.startswith("@@"):
            lines = []
            hunks.append(lines)
        elif lines is not None and line[:1] in (" ", "+"):
            lines.append(line[1:])
    return ["\n".join(hunk) + "\n" for hunk in hunks]


def stall(purges, mode, frees=1, allocs_stalled=0, allocs_after=1, frames=200):
    return {"guard": {"purges": purges}, "stall": {
        "mode_after": mode, "decoder_frees_stalled": frees, "decoder_allocs_stalled": allocs_stalled,
        "decoder_allocs_after": allocs_after, "frames_changed_10s_after": frames}}


class Patches(unittest.TestCase):
    def test_each_planted_fault_hits_the_committed_patches_once(self):
        hunks = [hunk for patch in heap.PATCHES for hunk in new_side(patch)]
        for fault, (old, _) in heap.FAULTS.items():
            self.assertEqual(sum(hunk.count(old) for hunk in hunks), 1, fault)

    def test_the_image_patches_touch_only_the_image_loader_and_no_other_patch_does(self):
        for patch in sorted((ROOT / "fleet" / "patches").glob("*.patch")):
            files = {line[6:] for line in patch.read_text().splitlines() if line.startswith("+++ b/")}
            if patch in heap.PATCHES:
                self.assertEqual(files, {"wled00/image_loader.cpp"}, patch.name)
            else:
                self.assertNotIn("wled00/image_loader.cpp", files, patch.name)

    def test_the_release_runs_the_check(self):
        workflow = (ROOT / ".github/workflows/fleet-release.yml").read_text()
        for path in ("fleet/check_image_heap.py", "fleet/image_heap/**"):
            self.assertEqual(workflow.count(f"      - {path}\n"), 2, path)  # push and pull_request
        self.assertIn("python fleet/check_image_heap.py ../WLED-v16.0.1/compile_commands.json", workflow)


class Verdicts(unittest.TestCase):
    def test_a_purge_a_lost_effect_or_a_reload_while_short_fails_the_patched_source(self):
        for results in (stall(1, heap.FX_IMAGE), stall(0, 0), stall(0, heap.FX_IMAGE, allocs_stalled=34)):
            verdicts = heap.checks({"stall": results}, fixed=True)
            self.assertFalse(verdicts["45,580 B squeeze: no heap guard purge, the segment keeps the Image effect"]
                             and verdicts["45,580 B squeeze: decoder given back once, reloaded once after, frames run again"])
        self.assertTrue(heap.checks({"stall": stall(0, heap.FX_IMAGE)}, fixed=True)[
            "45,580 B squeeze: decoder given back once, reloaded once after, frames run again"])

    def test_an_abort_fails_the_patched_source_and_marks_the_unpatched_one(self):
        aborted = {"lowload": {"rc": -6}}
        self.assertFalse(heap.checks(aborted, fixed=True)["new GIF look short of the decoder: waits, then loads"])
        self.assertTrue(heap.checks(aborted, fixed=False)["new GIF look short of the decoder: the failing new aborts"])


@unittest.skipUnless(DATABASE.exists() and shutil.which("c++"), "needs a built fleet_esp32 compile database and c++")
class ConfiguredSource(unittest.TestCase):
    def setUp(self):
        self.paths = heap.configured(DATABASE)
        self.source = (self.paths[0] / "wled00" / "image_loader.cpp").read_text()
        self.work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.work)

    def test_the_configured_effect_survives_the_squeeze(self):
        result = heap.variant(self.paths, self.source, self.work / "configured", ("stall",))["stall"]
        self.assertEqual(result["guard"]["purges"], 0)
        self.assertEqual(result["stall"]["mode_after"], heap.FX_IMAGE)
        self.assertEqual((result["stall"]["decoder_frees_stalled"], result["stall"]["decoder_allocs_after"]), (1, 1))

    def test_without_the_release_the_squeeze_purges_the_look(self):
        broken = heap.planted(self.source, "no-release")
        result = heap.variant(self.paths, broken, self.work / "no-release", ("stall",))["stall"]
        self.assertEqual(result["guard"]["purges"], 1)
        self.assertEqual(result["stall"]["mode_after"], 0)


if __name__ == "__main__":
    unittest.main()
