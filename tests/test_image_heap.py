"""Heap verdict checks and host execution of extracted configured firmware source.

ConfiguredSource requires a built fleet_esp32 compile database (IMAGE_HEAP_COMPILE_DB,
default ../WLED-v16.0.1/compile_commands.json) and c++. It exercises allocation pressure,
idle release and recovery in host heap models, not on a lamp.
"""
import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "fleet"))
import check_image_heap as heap  # noqa: E402

DATABASE = Path(os.environ.get("IMAGE_HEAP_COMPILE_DB", ROOT.parent / "WLED-v16.0.1" / "compile_commands.json"))


def new_side(path):
    """Each hunk's patched lines, hunk after hunk."""
    hunks, lines = [], None
    for line in path.read_text().splitlines():
        if line.startswith("@@"):
            lines = []
            hunks.append(lines)
        elif lines is not None and line[:1] in (" ", "+"):
            lines.append(line[1:])
    return ["\n".join(hunk) + "\n" for hunk in hunks]


def stall(purges, mode, frees=1, allocs_stalled=0, allocs_after=1, frames=200, files_open=0):
    return {"rc": 0, "guard": {"purges": purges}, "phases": [{"phase": "stall_held", "files_open": files_open}], "stall": {
        "mode_after": mode, "decoder_frees_stalled": frees, "decoder_allocs_stalled": allocs_stalled,
        "decoder_allocs_after": allocs_after, "frames_changed_10s_after": frames}}


PURGE = "45,580 B squeeze: no heap guard purge, the segment keeps the Image effect"
RELEASE = "45,580 B squeeze: decoder and file given back once, reloaded once after, frames run again"


class Patches(unittest.TestCase):
    def test_each_planted_fault_hits_the_committed_patches_once(self):
        hunks = [hunk for path in heap.PATCHES for hunk in new_side(path)]
        for fault, (old, _) in heap.FAULTS.items():
            self.assertEqual(sum(hunk.count(old) for hunk in hunks), 1, fault)

    def test_only_the_image_patches_touch_the_image_loader_and_wled_loop_calls_the_idle_release(self):
        sets = ("fleet/patches", "glorb/patches", "fleet/bench")  # every image's, the GLORB's, the bench env's
        for path in sorted(p for d in sets for p in (ROOT / d).glob("*.patch")):
            files = {line[6:] for line in path.read_text().splitlines() if line.startswith("+++ b/")}
            if path.name == "image-heap-floor.patch":
                self.assertEqual(files, {"wled00/image_loader.cpp", "wled00/wled.cpp", "wled00/fcn_declare.h"})
                self.assertIn("+  releaseIdleImage();", path.read_text())
            elif path.name == "image-file-buffer.patch":
                self.assertEqual(files, {"wled00/image_loader.cpp"})
            else:
                self.assertNotIn("wled00/image_loader.cpp", files, path.name)

    def test_the_release_runs_the_check(self):
        workflow = (ROOT / ".github/workflows/fleet-release.yml").read_text()
        for path in ("fleet/check_image_heap.py", "fleet/image_heap/**"):
            # A pull request runs the workflow on these paths; every push to main runs it (no paths filter).
            self.assertEqual(workflow.count(f"      - {path}\n"), 1, path)
        self.assertNotIn("paths", workflow.split("  pull_request:", 1)[0])
        self.assertIn("python fleet/check_image_heap.py ../WLED-v16.0.1/compile_commands.json", workflow)


class Verdicts(unittest.TestCase):
    def test_a_purge_a_lost_effect_a_reload_while_short_or_an_open_file_fails_the_patched_source(self):
        for results in (stall(1, heap.FX_IMAGE), stall(0, 0), stall(0, heap.FX_IMAGE, allocs_stalled=34),
                        stall(0, heap.FX_IMAGE, files_open=1)):
            verdicts = heap.checks({"stall": results}, fixed=True)
            self.assertFalse(verdicts[PURGE] and verdicts[RELEASE])
        self.assertTrue(heap.checks({"stall": stall(0, heap.FX_IMAGE)}, fixed=True)[RELEASE])

    def test_cycle_verdicts_require_every_named_end_in_all_six_cycles(self):
        labels = ("the GIF look leaves no bytes behind (preset 6 and 7 ends equal the reference)",
                  "the GIF look holds the same bytes in all six cycles")
        phases = [{"phase": name, "cycle": cycle, "dram_delta": 512 if name == "squid_end" else 0,
                   "decoder_live": int(name == "squid_end")}
                  for cycle in range(1, 7) for name in ("squid_end", "ps6_end", "ps7_end")]
        good = heap.checks({"cycle": {"rc": 0, "phases": phases}}, fixed=True)
        self.assertTrue(all(good[label] for label in labels))
        for missing in range(len(phases)):
            with self.subTest(missing=phases[missing]):
                incomplete = phases[:missing] + phases[missing + 1:]
                verdicts = heap.checks({"cycle": {"rc": 0, "phases": incomplete}}, fixed=True)
                label = labels[1 if phases[missing]["phase"] == "squid_end" else 0]
                self.assertFalse(verdicts[label])
        for incomplete in ([], [phases[0]], [phases[0]] * 6):
            with self.subTest(phases=incomplete):
                verdicts = heap.checks({"cycle": {"rc": 0, "phases": incomplete}}, fixed=True)
                self.assertFalse(any(verdicts[label] for label in labels))

    def test_failed_children_cannot_pass_with_valid_metrics(self):
        metrics = {"largest_load": 20000, "decoder_allocs_load": 1, "decoder_in_psram": 1,
                   "frames_load": 1, "largest_under": heap.MIN_HEAP - 1, "decoder_frees_under": 0,
                   "decoder_allocs_later": 0, "frames_under": 1, "frames_on": 1, "purges": 0}
        with tempfile.TemporaryDirectory() as directory:
            child = Path(directory) / "heap-child"
            child.write_text("#!/usr/bin/env python3\nimport json\nprint(json.dumps(" +
                             repr({"psram": metrics}) + "))\nraise SystemExit(9)\n")
            child.chmod(0o755)
            result = heap.run(child, "psram")
        self.assertEqual(result["rc"], 9)
        verdicts = heap.psram_checks({"psram": result})
        with contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertFalse(heap.report("host child", verdicts))
        self.assertNotIn("ok  ", output.getvalue())
        self.assertTrue(all(heap.psram_checks({"psram": result | {"rc": 0}}).values()))

    def test_failed_or_unrecorded_classic_child_cannot_pass(self):
        for status in (None, 9):
            with self.subTest(status=status):
                verdicts = heap.checks({"stall": stall(0, heap.FX_IMAGE) | {"rc": status}}, fixed=True)
                self.assertFalse(verdicts[PURGE])
                self.assertFalse(verdicts[RELEASE])

    def test_curtain_heap_pressure_result_names_the_exoy_fixture(self):
        metrics = {"largest_playing": 23540, "largest_low": 19444, "low_decoder_allocs": 1,
                   "low_file_opens": 1, "low_min_largest": 15360, "low_frames": 1, "purges": 0}
        answer = SimpleNamespace(stdout=json.dumps({"curtain": metrics}), stderr="", returncode=0)
        with patch.object(heap.subprocess, "run", return_value=answer) as child:
            result = heap.run("unused", "curtain")
        argv = child.call_args.args[0]
        raw = Path(argv[1]).read_bytes()
        self.assertEqual((int.from_bytes(raw[6:8], "little"), int.from_bytes(raw[8:10], "little")), (30, 16))
        self.assertEqual(Path(argv[2]).name, "exoy-presets.json")
        raw = Path(argv[4]).read_bytes()
        self.assertEqual((int.from_bytes(raw[6:8], "little"), int.from_bytes(raw[8:10], "little")), (8, 8))
        verdicts = heap.checks({"curtain": result}, fixed=True)
        selected = {label: ok for label, ok in verdicts.items() if "23,540" in label}
        self.assertEqual(len(selected), 1)
        with contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertTrue(heap.report("host fixture", selected))
        self.assertIn("Exoy 30x16 fixture at curtain heap pressures", output.getvalue())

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

    def test_exoy_fixture_loads_at_curtain_heap_low_where_a_5_kb_file_reserve_refused(self):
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
