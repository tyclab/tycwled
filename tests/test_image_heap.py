"""The Image effect gives its GIF decoder back below WLED's heap floor (fleet/patches/image-heap-floor.patch).

fleet/check_image_heap.py runs the configured firmware source with every planted fault after the release build
(fleet-release.yml). Here: the faults it plants stay live against the patches as committed, its verdicts read a heap
guard purge, a lost effect and an abort as failures, and the release runs it. Given a built fleet_esp32 compile
database (IMAGE_HEAP_COMPILE_DB, default ../WLED-v16.0.1/compile_commands.json, as fleet/README.md's Build leaves it
after `pio run -e fleet_esp32 -t compiledb`) it also runs the 45,580-byte squeeze, the lamp switched off (squeezed, and
with room in both heap models), the curtain at its heap low, one free block too small for the file beside the decoder
and the floor (both heap models), a squeeze ending while WLED::loop() passes several times per frame and a PSRAM
board's GIF on that source and on planted faults.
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


def stall(purges, mode, frees=1, allocs_stalled=0, allocs_after=1, frames=200, files_open=0):
    return {"guard": {"purges": purges}, "phases": [{"phase": "stall_held", "files_open": files_open}], "stall": {
        "mode_after": mode, "decoder_frees_stalled": frees, "decoder_allocs_stalled": allocs_stalled,
        "decoder_allocs_after": allocs_after, "frames_changed_10s_after": frames}}


PURGE = "45,580 B squeeze: no heap guard purge, the segment keeps the Image effect"
RELEASE = "45,580 B squeeze: decoder and file given back once, reloaded once after, frames run again"


class Patches(unittest.TestCase):
    def test_each_planted_fault_hits_the_committed_patches_once(self):
        hunks = [hunk for patch in heap.PATCHES for hunk in new_side(patch)]
        for fault, (old, _) in heap.FAULTS.items():
            self.assertEqual(sum(hunk.count(old) for hunk in hunks), 1, fault)

    def test_only_the_image_patches_touch_the_image_loader_and_wled_loop_calls_the_idle_release(self):
        sets = ("fleet/patches", "glorb/patches", "fleet/bench")  # every image's, the GLORB's, the bench env's
        for patch in sorted(p for d in sets for p in (ROOT / d).glob("*.patch")):
            files = {line[6:] for line in patch.read_text().splitlines() if line.startswith("+++ b/")}
            if patch.name == "image-heap-floor.patch":
                self.assertEqual(files, {"wled00/image_loader.cpp", "wled00/wled.cpp", "wled00/fcn_declare.h"})
                self.assertIn("+  releaseIdleImage();", patch.read_text())
            elif patch.name == "image-file-buffer.patch":
                self.assertEqual(files, {"wled00/image_loader.cpp"})
            else:
                self.assertNotIn("wled00/image_loader.cpp", files, patch.name)

    def test_the_release_runs_the_check(self):
        workflow = (ROOT / ".github/workflows/fleet-release.yml").read_text()
        for path in ("fleet/check_image_heap.py", "fleet/image_heap/**"):
            self.assertEqual(workflow.count(f"      - {path}\n"), 2, path)  # push and pull_request
        self.assertIn("python fleet/check_image_heap.py ../WLED-v16.0.1/compile_commands.json", workflow)


class Verdicts(unittest.TestCase):
    def test_a_purge_a_lost_effect_a_reload_while_short_or_an_open_file_fails_the_patched_source(self):
        for results in (stall(1, heap.FX_IMAGE), stall(0, 0), stall(0, heap.FX_IMAGE, allocs_stalled=34),
                        stall(0, heap.FX_IMAGE, files_open=1)):
            verdicts = heap.checks({"stall": results}, fixed=True)
            self.assertFalse(verdicts[PURGE] and verdicts[RELEASE])
        self.assertTrue(heap.checks({"stall": stall(0, heap.FX_IMAGE)}, fixed=True)[RELEASE])

    def test_an_abort_fails_the_patched_source_and_marks_the_unpatched_one(self):
        aborted = {"lowload": {"rc": -6}}
        self.assertFalse(heap.checks(aborted, fixed=True)["GIF look short of the heap: waits without opening the file, then loads"])
        self.assertTrue(heap.checks(aborted, fixed=False)["GIF look short of the decoder: the failing new aborts"])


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

    def test_switched_off_a_squeeze_in_the_dark_purges_nothing(self):
        result = heap.variant(self.paths, self.source, self.work / "configured-off", ("offstall",))["offstall"]["offstall"]
        self.assertEqual((result["purges_while_off"], result["mode_after_on"]), (0, heap.FX_IMAGE))
        self.assertGreater(result["frames_after_on"], 0)
        broken = heap.planted(self.source, "no-idle-release")
        result = heap.variant(self.paths, broken, self.work / "no-idle-release", ("offstall",))["offstall"]["offstall"]
        self.assertEqual(result["purges_while_off"], 1)

    def test_off_with_room_it_plays_at_once_after_on_where_an_unconditional_release_left_it_still(self):
        for model in heap.MODELS:
            result = heap.variant(self.paths, self.source, self.work / f"offband-{model}", ("offband",), model)
            self.assertEqual((result["offband"]["offband"]["decoder_live_on"],
                              result["offband"]["offband"]["decoder_allocs_after_off"]), (1, 0), model)
            broken = heap.planted(self.source, "idle-release-unconditional")
            result = heap.variant(self.paths, broken, self.work / f"unconditional-{model}", ("offband",), model)
            self.assertEqual(result["offband"]["offband"]["decoder_live_on"], 0, model)

    def test_the_curtain_loads_a_gif_at_its_heap_low_where_a_5_kb_file_reserve_refused(self):
        result = heap.variant(self.paths, self.source, self.work / "configured-curtain", ("curtain",))["curtain"]["curtain"]
        self.assertEqual((result["largest_playing"], result["low_decoder_allocs"]), (23540, 1))
        self.assertGreaterEqual(result["low_min_largest"], 15360)
        broken = heap.planted(self.source, "reserve-5k")
        result = heap.variant(self.paths, broken, self.work / "reserve-5k", ("curtain",))["curtain"]["curtain"]
        self.assertEqual(result["low_decoder_allocs"], 0)

    def test_one_free_block_swept_across_a_loads_need_loads_at_most_once_where_a_short_reserve_reloads(self):
        for model in heap.MODELS:
            band = heap.variant(self.paths, self.source, self.work / f"band-{model}", ("band",), model)["band"]["band"]
            self.assertEqual((band["sizes"], band["reloading"], band["crashed"]), (251, 0, 0), model)
            self.assertTrue(band["refused"] and band["loaded_once"], band)  # the sweep spans the need
            broken = heap.planted(self.source, "reserve-1392")  # 256 bytes short: given back and loaded again
            band = heap.variant(self.paths, broken, self.work / f"reserve-1392-{model}", ("band",), model)["band"]["band"]
            self.assertGreater(band["reloading"], 0, model)

    def test_with_loop_passes_between_frames_a_given_back_gif_loads_at_its_first_retry(self):
        for retry in ("retry@2", "retry@3"):
            result = heap.variant(self.paths, self.source, self.work / retry, (retry,))[retry]["retry"]
            self.assertTrue(0 <= result["reload_ms"] <= 250, result)
            broken = heap.planted(self.source, "no-draw-stamp")  # the loop's check keeps moving the draw's retry
            result = heap.variant(self.paths, broken, self.work / f"no-stamp{retry}", (retry,))[retry]["retry"]
            self.assertGreater(result["reload_ms"], 1000, result)

    def test_on_psram_the_decoder_loads_short_of_internal_heap_and_is_never_given_back(self):
        verdicts = heap.psram_checks(heap.variant(self.paths, self.source, self.work / "psram", model=heap.PSRAM))
        self.assertTrue(all(verdicts.values()), verdicts)
        for fault in ("probe-decoder-internal", "release-psram-decoder"):
            broken = heap.planted(self.source, fault)
            verdicts = heap.psram_checks(heap.variant(self.paths, broken, self.work / fault, model=heap.PSRAM))
            self.assertFalse(all(verdicts.values()), fault)


if __name__ == "__main__":
    unittest.main()
