"""Run the configured WLED Image effect (GIF) on the host with every allocation traced, and plant faults in it.

The compile database names the configured (patched) WLED tree and its GIF libraries. Their code is copied verbatim
around the fixture in fleet/image_heap/ (class Segment and its life cycle, WS2812FX::service(), the heap guard of
WLED::loop(), image_loader.cpp, GifDecoder and AnimatedGIF) and driven through Home Assistant's theme cycle (the
squid GIF look, presets 6 and 7, off) six times, a 45,580-byte and a 35,000-byte heap squeeze while the GIF plays,
a new GIF look while the heap is short of the decoder, one GIF replacing another in a tight heap, and moves of the
image segment inside WLED's vector (also under ASan/UBSan). The heap probes model a classic ESP32 (fleet/image_heap/harness.cpp).

Then the image patches are reversed on a copy, which must reproduce TycDodecaLinks' collapse of 2026-11-29 (heap
guard purge, the look left on Solid) and the abort of a failing decoder allocation, and six faults are planted in
the configured image_loader.cpp, each of which must fail a check.
"""

import argparse
import json
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "fleet" / "image_heap"
PATCHES = [ROOT / "fleet" / "patches" / name for name in ("image-file-buffer.patch", "image-heap-floor.patch")]
GIF = ROOT / "fleet" / "squid" / "squid-arms-30x16.gif"
SECOND_GIF = ROOT / "fleet" / "squid" / "tycstation-8x8.gif"
PRESETS = ROOT / "fleet" / "overlays" / "exoy-presets.json"
FX_IMAGE = 53
SCENARIOS = ("cycle", "stall", "stall35", "moves", "lowload", "swap")

FX_FCN = [
    "Segment::Segment(const Segment &orig)",
    "Segment::Segment(Segment &&orig)",
    "Segment& Segment::operator= (const Segment &orig)",
    "Segment& Segment::operator= (Segment &&orig)",
    "bool Segment::allocateData(size_t len)",
    "void Segment::deallocateData()",
    "void Segment::resetIfRequired()",
    "void Segment::startTransition(uint16_t dur, bool segmentCopy)",
    "void Segment::stopTransition()",
    "void Segment::updateTransitionProgress()",
    "uint8_t Segment::currentCCT()",
    "uint8_t Segment::currentBri()",
    "Segment &Segment::setColor(uint8_t slot, uint32_t c)",
    "Segment &Segment::setCCT(uint16_t k)",
    "Segment &Segment::setOpacity(uint8_t o)",
    "Segment &Segment::setOption(uint8_t n, bool val)",
    "Segment &Segment::setMode(uint8_t fx, bool loadDefaults)",
    "Segment &Segment::setPalette(uint8_t pal)",
    "Segment &Segment::setName(const char *newName)",
    "unsigned Segment::virtualWidth()",
    "unsigned Segment::virtualHeight()",
    "uint16_t Segment::virtualLength()",
    "void WS2812FX::service()",
    "void WS2812FX::purgeSegments()",
    "void WS2812FX::resetSegments()",
    "void WS2812FX::setTransitionMode(bool t)",
]

# name: (configured text, its replacement); each anchor must occur exactly once
FAULTS = {
    "no-release": ("      if (file) file.close();\n      decoder.dealloc();\n      imageParked = true;\n",
                   "      imageParked = true;\n"),
    "no-hysteresis": ("if (getContiguousFreeHeap() < MIN_HEAP_SIZE + IMAGE_HEAP_NEED) return IMAGE_ERROR_WAITING;",
                      "if (getContiguousFreeHeap() < MIN_HEAP_SIZE) return IMAGE_ERROR_WAITING;"),
    "no-load-gate": ("if (getContiguousFreeHeap() < sizeof(AnimatedGIF) + 64) {", "if (false) {"),
    "gate-before-release": ("    decoder.dealloc();                                             // heap floor: the previous "
                            "decoder goes first\n", ""),
    "leak-on-end": ("  if (file) file.close();\n  decoder.dealloc();\n  gifDecodeFailed = false;\n",
                    "  if (file) file.close();\n  gifDecodeFailed = false;\n"),
    "no-buffer-cut": ("  file.setBufferSize(512);\n", ""),
}


def region(text, start, end):
    if text.count(start) != 1:
        raise ValueError(f"source marker not unique ({text.count(start)}): {start!r}")
    first = text.index(start)
    return text[first:text.index(end, first)]


def function(text, start):
    if text.count(start) != 1:
        raise ValueError(f"definition not unique ({text.count(start)}): {start!r}")
    first = text.index(start)
    depth = 1
    for end in range(text.index("{", first) + 1, len(text)):
        depth += (text[end] == "{") - (text[end] == "}")
        if depth == 0:
            return text[first:end + 1]
    raise ValueError(f"definition not closed: {start!r}")


def configured(database):
    """The WLED tree and the GifDecoder and AnimatedGIF sources of the database's image_loader.cpp."""
    entry, = [row for row in json.loads(Path(database).read_text()) if Path(row["file"]).name == "image_loader.cpp"]
    command = entry.get("arguments") or shlex.split(entry["command"])
    if "-DWLED_ENABLE_GIF" not in command:
        raise ValueError("this build has no Image effect (WLED_ENABLE_GIF)")
    if any(chip in " ".join(command) for chip in ("esp32s2", "esp32s3", "esp32c3", "esp8266")):
        raise ValueError("the heap model is a classic ESP32's: run this on fleet_esp32's or fleet_gledopto's database")
    wled = Path(entry["directory"], entry["file"]).resolve().parents[1]
    includes = [Path(entry["directory"], arg[2:]) for arg in command if arg.startswith("-I")]
    gif, = {path for path in includes if (path / "GifDecoder.h").exists()}
    animated, = {path for path in includes if (path / "AnimatedGIF.h").exists()}
    return wled, gif, animated


def extract(wled, image_loader, gen):
    w = wled / "wled00"
    src = {name: (w / name).read_text() for name in ("FX.h", "FX_fcn.cpp", "FX.cpp", "const.h", "fcn_declare.h",
                                                     "colors.h", "wled.cpp")}
    const = src["const.h"]
    gen.mkdir(parents=True, exist_ok=True)
    (gen / "const_part.h").write_text("".join([
        region(const, "constexpr size_t FASTLED_PALETTE_COUNT", "#ifndef ESP8266\n  #define WLED_MAX_CUSTOM_PALETTES"),
        region(const, "#ifndef WLED_MAX_SEGNAME_LEN", "    #warning WLED UI does not support") + "  #endif\n#endif\n",
        region(const, "#define SEG_OPTION_SELECTED", "#define SEG_OPTION_TRANSPOSED") + "#define SEG_OPTION_TRANSPOSED 8\n",
        region(const, "#define ERR_NONE ", "#define ERR_LOW_WS_MEM") + "#define ERR_LOW_WS_MEM 35\n",
        region(const, "// minimum heap size required to process web requests", "// threshold for PSRAM use"),
        region(src["fcn_declare.h"], "#define BFRALLOC_NOBYTEACCESS", "#define BFRALLOC_CLEAR") + "#define BFRALLOC_CLEAR (1 << 5)\n",
        region(src["colors.h"], "#define RGBW32(r,g,b,w)", "\n") + "\n",
    ]))
    (gen / "fx_region.h").write_text(region(src["FX.h"], "#define DEFAULT_BRIGHTNESS", "class WS2812FX {"))
    (gen / "fx_fcn_part.inc").write_text("\n\n".join(function(src["FX_fcn.cpp"], name) for name in FX_FCN) + "\n")
    (gen / "mode_image.inc").write_text(function(src["FX.cpp"], "void mode_image(void)") + "\n")
    (gen / "guard.inc").write_text(region(src["wled.cpp"], "   // free memory and reconnect WiFi to clear stale allocations",
                                          "  //LED settings have been saved, re-init busses"))
    (gen / "image_loader.cpp").write_text(image_loader)


def build(paths, image_loader, work, asan=False):
    wled, gif, animated = paths
    out = work / ("asan" if asan else "trace")
    extract(wled, image_loader, out / "gen")
    # as on the lamp: Arduino-ESP32 compiles C++ without exceptions
    flags = ["-std=gnu++17", "-O1", "-g", "-w", "-fno-exceptions", f"-I{FIXTURE / 'shim'}", f"-I{out}", f"-I{gif}",
             f"-I{animated}"]
    if asan:
        flags += ["-fsanitize=address,undefined", "-fno-omit-frame-pointer", "-DHARNESS_TRACE=0"]
    objects = []
    for source in (FIXTURE / "harness.cpp", out / "gen" / "image_loader.cpp", animated / "AnimatedGIF.cpp"):
        objects.append(out / (source.stem + ".o"))
        subprocess.run(["c++", *flags, "-c", source, "-o", objects[-1]], check=True)
    subprocess.run(["c++", *flags, "-o", out / "harness", *objects], check=True)
    return out / "harness"


def run(exe, scenario, env=None):
    done = subprocess.run([exe, GIF, PRESETS, scenario, SECOND_GIF], capture_output=True, text=True, env=env)
    try:
        result = json.loads(done.stdout)
    except ValueError:
        result = {"stderr": done.stderr[-400:]}
    result["rc"] = done.returncode
    return result


def checks(results, fixed, reference_squid=None):
    """Named verdicts. fixed: the image patches are in the source; reference_squid: the image look's bytes without them."""
    cycle, stall, stall35, low, moves, swap = (results.get(name, {}) for name in
                                                ("cycle", "stall", "stall35", "lowload", "moves", "swap"))
    phases = cycle.get("phases", [])
    squid = [p["dram_delta"] for p in phases if p["phase"] == "squid_end"]
    out = {
        "the GIF look leaves no bytes behind (preset 6 and 7 ends equal the reference)": bool(phases) and all(
            p["dram_delta"] == 0 and p["decoder_live"] == 0 for p in phases if p["phase"] in ("ps6_end", "ps7_end")),
        "the GIF look holds the same bytes in all six cycles": len(set(squid)) == 1,
        "every file opened is closed": cycle.get("file_opens", -1) == cycle.get("file_closes"),
        "the theme cycle never trips the heap guard": cycle.get("guard", {}).get("purges") == 0,
        "a moved image segment keeps one decoder and plays on": moves.get("moves", {}).get("decoder_live_max") == 1
        and moves.get("moves", {}).get("frames_after_erase", 0) > 0,
        "a GIF replacing another in a tight heap loads at once and plays": swap.get("rc") == 0
        and swap.get("swap", {}).get("decoder_allocs") == 1 and swap.get("swap", {}).get("frames_changed_10s_after", 0) > 0
        and swap.get("guard", {}).get("purges") == 0,
    }
    s, s35, lo = stall.get("stall", {}), stall35.get("stall", {}), low.get("lowload", {})
    if fixed:
        out["45,580 B squeeze: no heap guard purge, the segment keeps the Image effect"] = (
            stall.get("guard", {}).get("purges") == 0 and s.get("mode_after") == FX_IMAGE)
        out["45,580 B squeeze: decoder given back once, reloaded once after, frames run again"] = (
            s.get("decoder_frees_stalled") == 1 and s.get("decoder_allocs_stalled") == 0
            and s.get("decoder_allocs_after") == 1 and s.get("frames_changed_10s_after", 0) > 0)
        out["35,000 B squeeze: no reload while short of floor + decoder"] = (
            stall35.get("guard", {}).get("purges") == 0 and s35.get("decoder_allocs_stalled") == 0
            and s35.get("decoder_allocs_after") == 1)
        out["new GIF look short of the decoder: waits, then loads"] = (
            low.get("rc") == 0 and lo.get("decoder_allocs_while_low") == 0 and lo.get("decoder_allocs_after", 0) >= 1
            and lo.get("mode_after") == FX_IMAGE and lo.get("frames_changed_10s_after", 0) > 0)
        if reference_squid is not None:
            out["the GIF look holds 3,584 B less than without the patches"] = squid[:1] == [reference_squid - 3584]
    else:
        out["45,580 B squeeze reproduces the collapse: heap guard purge, segment left on Solid"] = (
            stall.get("guard", {}).get("purges", 0) >= 1 and s.get("mode_after") == 0)
        out["new GIF look short of the decoder: the failing new aborts"] = low.get("rc") == -6
    return out


def reverted(image_loader):
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory, "wled00", "image_loader.cpp")
        path.parent.mkdir()
        path.write_text(image_loader)
        for patch in reversed(PATCHES):
            subprocess.run(["git", "apply", "-R", patch], cwd=directory, check=True)
        return path.read_text()


def planted(image_loader, fault):
    old, new = FAULTS[fault]
    if image_loader.count(old) != 1:
        raise ValueError(f"fault {fault}: anchor found {image_loader.count(old)} times")
    return image_loader.replace(old, new)


def variant(paths, image_loader, work, scenarios=SCENARIOS):
    exe = build(paths, image_loader, work)
    return {scenario: run(exe, scenario) for scenario in scenarios}


def report(name, verdicts):
    for label, ok in verdicts.items():
        print(f"{name}: {'ok  ' if ok else 'FAIL'} {label}", flush=True)
    return all(verdicts.values())


def verify(database, work):
    paths = configured(database)
    source = (paths[0] / "wled00" / "image_loader.cpp").read_text()
    if "imageParked" not in source or "file.setBufferSize(512);" not in source:
        raise ValueError("the configured image_loader.cpp lacks image-heap-floor.patch or image-file-buffer.patch")
    unpatched = variant(paths, reverted(source), work / "reverted")
    reference = next(p["dram_delta"] for p in unpatched["cycle"]["phases"] if p["phase"] == "squid_end")
    if not report("without the patches", checks(unpatched, fixed=False)):
        raise ValueError("the unpatched source no longer reproduces the collapse: the scenarios lost their bite")
    results = variant(paths, source, work / "configured")
    asan = build(paths, source, work / "configured", asan=True)
    env = {"ASAN_OPTIONS": "detect_leaks=0:halt_on_error=1", "UBSAN_OPTIONS": "halt_on_error=1"}
    verdicts = checks(results, fixed=True, reference_squid=reference)
    verdicts["ASan/UBSan: no memory error in the cycle and the segment moves"] = all(
        run(asan, scenario, env)["rc"] == 0 for scenario in ("cycle", "moves"))
    if not report("configured", verdicts):
        raise ValueError("the configured Image effect failed a check")
    stall = results["stall"]["stall"]
    print(f"configured: GIF look {reference - 3584} B (unpatched {reference} B); 45,580 B squeeze: largest block "
          f"never below {stall['min_model_largest']} B, free never below {stall['min_model_free']} B", flush=True)
    for fault in FAULTS:
        verdicts = checks(variant(paths, planted(source, fault), work / fault), fixed=True, reference_squid=reference)
        failed = [label for label, ok in verdicts.items() if not ok]
        if not failed:
            raise ValueError(f"planted fault {fault} passed every check")
        print(f"planted fault {fault}: caught by {'; '.join(failed)}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compile_database", type=Path)
    parser.add_argument("--keep", type=Path, help="build here and keep the programs (default: a temporary directory)")
    args = parser.parse_args()
    if args.keep:
        args.keep.mkdir(parents=True, exist_ok=True)
        verify(args.compile_database, args.keep)
    else:
        with tempfile.TemporaryDirectory() as directory:
            verify(args.compile_database, Path(directory))
    sys.exit(0)
