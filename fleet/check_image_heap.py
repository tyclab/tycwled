"""Run the configured WLED Image effect (GIF) on the host with every allocation traced, and plant faults in it.

The compile database names the configured (patched) WLED tree and its GIF libraries. Their code is copied verbatim
around the fixture in fleet/image_heap/ (class Segment and its life cycle, WS2812FX::service(), the heap guard of
WLED::loop(), image_loader.cpp, GifDecoder and AnimatedGIF) and driven through Home Assistant's theme cycle six
times; heap squeezes while the GIF plays (also two in a row, and one to just under the floor), while the lamp is off,
during live data and with the segment frozen; long-lived blocks arriving while it is off with room; the logged collapse
of 2026-11-29; a GIF look short of the heap, and one with a single free block swept across what the load needs; a new
GIF while given back; a nameless segment under the floor; an effect change ending a given-back image; the squeeze
ending with WLED::loop() passing every 2 or 3 ms between frames, as it runs several passes per frame on the lamp; loads into
a second block, into a given-back decoder's block and at the curtain's heap low; another task suspending the strip for
3 s, and ending the image while the idle check frees it; and segment moves (also under ASan/UBSan). The heap is a
model of a classic ESP32's internal heap, free regions with coalescing (fleet/image_heap/harness.cpp), run with two
allocators: ESP-IDF 4.4's TLSF as the lamps run it, and best fit. A third model, TLSF with PSRAM, is an ESP32-S3 like
the GLORBs, whose malloc() puts the decoder in PSRAM: a GIF look short of internal heap for the decoder, then the
internal heap just under the floor while it plays and while it is off.

In each classic model the image patches are then reversed on a copy, which must reproduce the collapse (heap guard
purge, the look left on Solid, free several kB with the largest block under one TCP segment), the purge of a squeeze
while off and the abort of a failing decoder allocation. Twenty-seven faults are planted in the configured
image_loader.cpp, each of which must fail a check: twenty-four in both classic models, three in the PSRAM model.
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
MIN_HEAP = 15 * 1024  # wled00/const.h MIN_HEAP_SIZE on the ESP32
MODELS = {"TLSF": ["-DHEAP_TLSF"], "best fit": []}  # the lamps' allocator first
PSRAM = "TLSF with PSRAM"  # an ESP32-S3 whose malloc() puts blocks above 4 kB in PSRAM (the GLORBs)
FLAGS = {**MODELS, PSRAM: ["-DHEAP_TLSF", "-DHEAP_PSRAM"]}
SCENARIOS = ("cycle", "stall", "stall35", "moves", "lowload", "swap", "offstall", "realtime", "frozen",
             "nonamestall", "parkednew", "incident", "twoblocks", "curtain", "suspendlong", "twosqueeze", "raceend",
             "offband", "band", "nearfloor", "endwaiting", "retry@2", "retry@3")  # @<ms>: a loop pass, if not a frame
PSRAM_SCENARIOS = ("psram",)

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
    "uint8_t WS2812FX::getActiveSegmentsNum() const",
    "void WS2812FX::purgeSegments()",
    "void WS2812FX::resetSegments()",
    "void WS2812FX::setTransitionMode(bool t)",
]

# name: (configured text, its replacement); each anchor must occur exactly once
FAULTS = {
    "no-release": ("if (imageInternal && getContiguousFreeHeap() < MIN_HEAP_SIZE) { releaseImage(); imageWaiting = true; }",
                   "if (imageInternal && getContiguousFreeHeap() < MIN_HEAP_SIZE) { imageWaiting = true; }"),
    "release-keeps-file": ("static void releaseImage() {\n  if (file) file.close();\n", "static void releaseImage() {\n"),
    "probe-without-floor": ("const bool fits = decoderBlock && getContiguousFreeHeap() >= MIN_HEAP_SIZE;",
                            "const bool fits = decoderBlock;"),
    "no-gate": ("if (!imageFits()) {", "if (false) {"),
    "floor-after-name": ("if (activeSeg == &seg && !imageWaiting &&", "if (seg.name && activeSeg == &seg && !imageWaiting &&"),
    "no-idle-release": ("  if (imageInternal && getContiguousFreeHeap() < MIN_HEAP_SIZE) endImagePlayback(activeSeg);\n", ""),
    "gate-before-release": ("    releaseImage();                                                // heap floor: the previous "
                            "image goes first\n", ""),
    "waiting-forever": ("if (imageWaiting && millis() - lastHeapCheck < IMAGE_HEAP_CHECK_MS) return", "if (imageWaiting) return"),
    "check-every-12s": ("#define IMAGE_HEAP_CHECK_MS 200\n", "#define IMAGE_HEAP_CHECK_MS 12000\n"),
    "leak-on-end": ("  if (file) file.close();\n  decoder.dealloc();\n  gifDecodeFailed = false;\n",
                    "  if (file) file.close();\n  gifDecodeFailed = false;\n"),
    "no-buffer-cut": ("  file.setBufferSize(512);\n", ""),
    "reserve-5k": ("static constexpr size_t IMAGE_FILE_RESERVE = imageHeapBlock(100) + imageHeapBlock(IMAGE_PATH_MAX)\n"
                   "    + imageHeapBlock(96 + IMAGE_PATH_MAX) + 2 * imageHeapBlock(512) + imageHeapBlock(84) + 128 - "
                   "imageHeapBlock(0);", "static constexpr size_t IMAGE_FILE_RESERVE = 5*1024;"),
    "waiting-never-cleared": ("    imageWaiting = false;\n    strcpy(lastFilename, \"/\");  // filename always",
                              "    strcpy(lastFilename, \"/\");  // filename always"),
    "idle-while-suspended": ("  if (strip.isSuspended()) return;\n", ""),
    "idle-release-unconditional": ("  if (imageInternal && getContiguousFreeHeap() < MIN_HEAP_SIZE) endImagePlayback(activeSeg);\n",
                                   "  endImagePlayback(activeSeg);\n"),
    "end-unguarded": ("  if (imageEnding.exchange(true)) return;\n  if (activeSeg != seg) { imageEnding = false; return; }\n", ""),
    "probe-no-file-reserve": ("heap_caps_malloc(IMAGE_FILE_RESERVE, MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT)",
                              "heap_caps_malloc(16, MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT)"),
    "naive-largest-sum": ("static bool imageFits() {\n", "static bool imageFits() {\n  if (getContiguousFreeHeap() < "
                          "MIN_HEAP_SIZE + sizeof(AnimatedGIF) + IMAGE_FILE_RESERVE) return false;\n"),
    "end-keeps-waiting": ("  gifDecodeFailed = false;\n  imageWaiting = false;\n  activeSeg = nullptr;",
                          "  gifDecodeFailed = false;\n  activeSeg = nullptr;"),
    "no-draw-stamp": ("  lastImageDraw = millis();\n", ""),
    "idle-no-idle-time": ("millis() - lastImageDraw <= IMAGE_IDLE_MS || ", ""),
    "reserve-1392": ("+ 128 - imageHeapBlock(0);", "- 128 - imageHeapBlock(0);"),  # 256 bytes short
    "reserve-1008": ("+ 128 - imageHeapBlock(0);", "- 512 - imageHeapBlock(0);"),  # 640 bytes short
    "floor-at-guard": ("if (imageInternal && getContiguousFreeHeap() < MIN_HEAP_SIZE) { releaseImage();",
                       "if (imageInternal && getContiguousFreeHeap() < MIN_HEAP_SIZE - 1024) { releaseImage();"),
    # judged in the PSRAM model: without PSRAM each of these runs as the configured source does
    "probe-decoder-internal": ("heap_caps_malloc_prefer(sizeof(AnimatedGIF), 2,\n                                        "
                               "MALLOC_CAP_DEFAULT | MALLOC_CAP_SPIRAM, MALLOC_CAP_DEFAULT)",
                               "heap_caps_malloc(sizeof(AnimatedGIF), MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT)"),
    "release-psram-decoder": ("if (imageInternal && getContiguousFreeHeap() < MIN_HEAP_SIZE) { releaseImage();",
                              "if (getContiguousFreeHeap() < MIN_HEAP_SIZE) { releaseImage();"),
    "idle-release-psram-decoder": ("  if (imageInternal && getContiguousFreeHeap() < MIN_HEAP_SIZE) endImagePlayback(",
                                   "  if (getContiguousFreeHeap() < MIN_HEAP_SIZE) endImagePlayback("),
}
PSRAM_FAULTS = ("probe-decoder-internal", "release-psram-decoder", "idle-release-psram-decoder")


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


def build(paths, image_loader, work, asan=False, model="TLSF"):
    wled, gif, animated = paths
    out = work / ("asan" if asan else "trace")
    extract(wled, image_loader, out / "gen")
    # as on the lamp: Arduino-ESP32 compiles C++ without exceptions
    flags = ["-std=gnu++17", "-O1", "-g", "-w", "-fno-exceptions", f"-I{FIXTURE / 'shim'}", f"-I{out}", f"-I{gif}",
             f"-I{animated}", *FLAGS[model]]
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
    completed = {name: results.get(name, {}).get("rc") == (-6 if not fixed and name == "lowload" else 0)
                 for name in SCENARIOS}
    r = {name: results[name] if completed[name] else {} for name in SCENARIOS}
    get = lambda scenario, key, default=None: r[scenario].get(  # noqa: E731
        "stall" if scenario == "stall35" else scenario.split("@")[0], {}).get(key, default)
    phases = r["cycle"].get("phases", [])
    ends = {name: [p for p in phases if p["phase"] == name] for name in ("squid_end", "ps6_end", "ps7_end")}
    complete = {name: sorted(p.get("cycle", 0) for p in entries) == list(range(1, 7))
                for name, entries in ends.items()}
    squid = [p["dram_delta"] for p in ends["squid_end"]]
    held = [p for p in r["stall"].get("phases", []) if p["phase"] == "stall_held"]
    out = {
        "every classic heap scenario completed with its expected exit status": all(completed.values()),
        "the GIF look leaves no bytes behind (preset 6 and 7 ends equal the reference)": all(
            complete[name] and all(p["dram_delta"] == 0 and p["decoder_live"] == 0 for p in ends[name])
            for name in ("ps6_end", "ps7_end")),
        "the GIF look holds the same bytes in all six cycles": complete["squid_end"] and len(set(squid)) == 1,
        "every file opened is closed": r["cycle"].get("file_opens", -1) == r["cycle"].get("file_closes"),
        "the theme cycle never trips the heap guard": r["cycle"].get("guard", {}).get("purges") == 0,
        "a moved image segment keeps one decoder and plays on": get("moves", "decoder_live_max") == 1
        and get("moves", "frames_after_erase", 0) > 0,
        "a GIF replacing another in a tight heap loads and plays": r["swap"].get("rc") == 0
        and get("swap", "decoder_allocs") == 1 and get("swap", "frames_changed_10s_after", 0) > 0,
    }
    if fixed:
        out.update({
            "45,580 B squeeze: no heap guard purge, the segment keeps the Image effect":
                r["stall"].get("guard", {}).get("purges") == 0 and get("stall", "mode_after") == FX_IMAGE,
            "45,580 B squeeze: decoder and file given back once, reloaded once after, frames run again":
                get("stall", "decoder_frees_stalled") == 1 and get("stall", "decoder_allocs_stalled") == 0
                and bool(held) and held[0]["files_open"] == 0 and get("stall", "decoder_allocs_after") == 1
                and get("stall", "frames_changed_10s_after", 0) > 0,
            "35,000 B squeeze: no reload while a load would leave less than the floor":
                r["stall35"].get("guard", {}).get("purges") == 0 and get("stall35", "decoder_allocs_stalled") == 0
                and get("stall35", "decoder_allocs_after") == 1,
            "GIF look short of the heap: waits without opening the file, then loads":
                r["lowload"].get("rc") == 0 and get("lowload", "decoder_allocs_while_low") == 0
                and get("lowload", "file_opens_while_low") == 0 and get("lowload", "decoder_allocs_after", 0) >= 1
                and get("lowload", "mode_after") == FX_IMAGE and get("lowload", "frames_changed_10s_after", 0) > 0,
            "off: a 45,580 B squeeze in the dark purges nothing, plays again after on":
                get("offstall", "purges_while_off") == 0 and get("offstall", "mode_after_on") == FX_IMAGE
                and get("offstall", "frames_after_on", 0) > 0,
            "live data: a 45,580 B squeeze purges nothing, plays again after":
                get("realtime", "purges_during") == 0 and get("realtime", "mode_after") == FX_IMAGE
                and get("realtime", "frames_after", 0) > 0,
            "frozen: a 45,580 B squeeze purges nothing, pixels kept, plays again when unfrozen":
                get("frozen", "purges") == 0 and get("frozen", "pixels_kept") == 1
                and get("frozen", "mode_after") == FX_IMAGE and get("frozen", "frames_after", 0) > 0,
            "off with room, eight long-lived blocks in the dark: plays at once after on, no reload, no purge":
                get("offband", "decoder_live_on") == 1 and get("offband", "decoder_allocs_after_off") == 0
                and get("offband", "frames_after_on", 0) > 0 and get("offband", "purges") == 0,
            "no segment name under the floor: decoder still given back, no purge":
                get("nonamestall", "decoder_frees_while_held", 0) >= 1 and get("nonamestall", "purges") == 0
                and get("nonamestall", "mode_after") == FX_IMAGE,
            "a new GIF while given back: no load or file while short, loads after":
                get("parkednew", "decoder_allocs_squeezed") == 0 and get("parkednew", "file_opens_squeezed") == 0
                and get("parkednew", "files_open_squeezed") == 0 and get("parkednew", "decoder_allocs_after", 0) >= 1
                and get("parkednew", "frames_after", 0) > 0,
            "Exoy 30x16 fixture: a second block takes the decoder while the largest is under floor + load; the GIF loads":
                get("twoblocks", "decoder_allocs") == 1 and get("twoblocks", "largest_after", 0) >= 15360
                and get("twoblocks", "frames", 0) > 0 and get("twoblocks", "purges") == 0,
            "the logged collapse (45,580 B in TCP-segment blocks): no purge, the look stays":
                get("incident", "purges") == 0 and get("incident", "mode_after") == FX_IMAGE,
            "Exoy 30x16 fixture at curtain heap pressures (largest 23,540 B playing, at most 19,444 B low): a GIF step at the low loads, floor kept":
                get("curtain", "largest_playing") == 23540 and get("curtain", "largest_low", 1 << 30) <= 19444
                and get("curtain", "low_decoder_allocs") == 1 and get("curtain", "low_file_opens") == 1
                and get("curtain", "low_min_largest", 0) >= 15360 and get("curtain", "low_frames", 0) > 0
                and get("curtain", "purges") == 0,
            "two 45,580 B squeezes in a row: the decoder given back in both, no purge":
                get("twosqueeze", "decoder_frees_first") == 1 and get("twosqueeze", "decoder_live_between") == 1
                and get("twosqueeze", "decoder_frees_second") == 1 and get("twosqueeze", "purges") == 0
                and get("twosqueeze", "mode_after") == FX_IMAGE,
            "strip suspended 3 s by another task, squeezed inside: no idle release inside it, plays on after":
                get("suspendlong", "decoder_frees_suspended") == 0 and get("suspendlong", "decoder_live_after") == 1
                and get("suspendlong", "frames_after", 0) > 0,
            "off and squeezed, another task ends the image while the idle release frees it: freed once, no double free":
                get("raceend", "raced") == 1 and get("raceend", "double_frees") == 0
                and get("raceend", "decoder_frees") == 1 and get("raceend", "file_closes") == 1
                and get("raceend", "decoder_live") == 0,
            "one free block of 40,000 to 42,000 B in 8 B steps: refused below the load's need, loaded once above, no reload loop":
                get("band", "sizes") == 251 and get("band", "reloading", 1) == 0 and get("band", "crashed", 1) == 0
                and get("band", "refused", 0) > 0 and get("band", "loaded_once", 0) > 0,
            "largest block just under the floor, above the heap guard's line: given back once, no reload while held":
                MIN_HEAP - 1024 <= get("nearfloor", "largest_under", 0) < MIN_HEAP
                and get("nearfloor", "decoder_frees") == 1 and get("nearfloor", "decoder_allocs_held") == 0
                and get("nearfloor", "decoder_allocs_after") == 1 and get("nearfloor", "frames_after", 0) > 0
                and get("nearfloor", "purges") == 0,
            "given back, an effect change ends it, the GIF look right after loads at its first draw":
                get("endwaiting", "decoder_live_waiting") == 0 and get("endwaiting", "refused_load") == 1
                and get("endwaiting", "decoder_allocs_first_draw") == 1 and get("endwaiting", "frames_after", 0) > 0
                and get("endwaiting", "mode_after") == FX_IMAGE,
            "loop passes every 2 ms and every 3 ms between frames: a given-back GIF loads at its first retry":
                all(get(retry, "decoder_live_held") == 0 and 0 <= get(retry, "reload_ms", -1) <= 250
                    and get(retry, "frames_after", 0) > 0 and get(retry, "purges") == 0 for retry in ("retry@2", "retry@3")),
        })
        if reference_squid is not None:
            decoder = r["cycle"].get("sizeof_AnimatedGIF_host", 0)
            out["the file costs at most 2 kB beside the decoder, at least 3 kB less than without the patches"] = (
                bool(squid) and squid[0] - decoder <= 2048 and reference_squid - squid[0] >= 3000)
    else:
        out["45,580 B squeeze reproduces the collapse: heap guard purge, segment left on Solid"] = (
            r["stall"].get("guard", {}).get("purges", 0) >= 1 and get("stall", "mode_after") == 0)
        out["the logged collapse reached in the model: free several kB, largest under one block, purge"] = (
            get("incident", "free_at_height", 0) >= 5000 and get("incident", "largest_at_height", 1 << 30) < 1468
            and get("incident", "purges", 0) >= 1)
        out["off with the GIF look: a squeeze in the dark purges the look"] = get("offstall", "purges_while_off", 0) >= 1
        out["GIF look short of the decoder: the failing new aborts"] = r["lowload"].get("rc") == -6
    return out


def psram_checks(results):
    """Named verdicts in the PSRAM model, where new puts the decoder in PSRAM."""
    result = results.get("psram", {})
    metrics = result.get("psram", {}) if result.get("rc") == 0 else {}
    get = lambda key, default=None: metrics.get(key, default)  # noqa: E731
    return {
        "PSRAM: largest internal block 20,000 B, room for the file and the floor: the decoder loads in PSRAM, plays":
            get("largest_load", 1 << 30) <= 20000 and get("decoder_allocs_load") == 1 and get("decoder_in_psram") == 1
            and get("frames_load", 0) > 0,
        "PSRAM: internal heap just under the floor while playing and off: the decoder stays, plays on, plays after on":
            MIN_HEAP - 1024 <= get("largest_under", 0) < MIN_HEAP and get("decoder_frees_under") == 0
            and get("decoder_allocs_later") == 0 and get("frames_under", 0) > 0 and get("frames_on", 0) > 0
            and get("purges") == 0,
    }


def reverted(image_loader):
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory, "wled00", "image_loader.cpp")
        path.parent.mkdir()
        path.write_text(image_loader)
        for patch in reversed(PATCHES):
            subprocess.run(["git", "apply", "-R", "--include=wled00/image_loader.cpp", patch], cwd=directory, check=True)
        return path.read_text()


def planted(image_loader, fault):
    old, new = FAULTS[fault]
    if image_loader.count(old) != 1:
        raise ValueError(f"fault {fault}: anchor found {image_loader.count(old)} times")
    return image_loader.replace(old, new)


def variant(paths, image_loader, work, scenarios=None, model="TLSF"):
    exe = build(paths, image_loader, work, model=model)
    return {scenario: run(exe, scenario) for scenario in scenarios or (PSRAM_SCENARIOS if model == PSRAM else SCENARIOS)}


def report(name, verdicts):
    for label, ok in verdicts.items():
        print(f"{name}: {'ok  ' if ok else 'FAIL'} {label}", flush=True)
    return all(verdicts.values())


def verify(database, work):
    paths = configured(database)
    source = (paths[0] / "wled00" / "image_loader.cpp").read_text()
    if "void releaseIdleImage()" not in source or "file.setBufferSize(512);" not in source:
        raise ValueError("the configured image_loader.cpp lacks image-heap-floor.patch or image-file-buffer.patch")
    loop = function((paths[0] / "wled00" / "wled.cpp").read_text(), "void WLED::loop()")
    depth, end = 0, loop.index("{", loop.index("if (!realtimeMode || realtimeOverride"))
    for end in range(end, len(loop)):
        depth += (loop[end] == "{") - (loop[end] == "}")
        if depth == 0:
            break
    if loop.count("releaseIdleImage();") != 1 or loop.index("releaseIdleImage();") < end:
        raise ValueError("WLED::loop() must call releaseIdleImage() once, after the block live data skips")
    env = {"ASAN_OPTIONS": "detect_leaks=0:halt_on_error=1", "UBSAN_OPTIONS": "halt_on_error=1"}
    reference = {}
    for model in MODELS:
        here = work / model.replace(" ", "-")
        unpatched = variant(paths, reverted(source), here / "reverted", model=model)
        reference[model] = next(p["dram_delta"] for p in unpatched["cycle"]["phases"] if p["phase"] == "squid_end")
        if not report(f"{model}, without the patches", checks(unpatched, fixed=False)):
            raise ValueError("the unpatched source no longer reproduces the collapse: the scenarios lost their bite")
        results = variant(paths, source, here / "configured", model=model)
        asan = build(paths, source, here / "configured", asan=True, model=model)
        verdicts = checks(results, fixed=True, reference_squid=reference[model])
        verdicts["ASan/UBSan: no memory error in the cycle and the segment moves"] = all(
            run(asan, scenario, env)["rc"] == 0 for scenario in ("cycle", "moves"))
        if not report(f"{model}, configured", verdicts):
            raise ValueError(f"the configured Image effect failed a check in the {model} model")
        stall, squid = results["stall"]["stall"], unpatched["incident"]["incident"]
        patched = next(p["dram_delta"] for p in results["cycle"]["phases"] if p["phase"] == "squid_end")
        print(f"{model}, configured: GIF look {patched} B (unpatched {reference[model]} B); 45,580 B squeeze: largest "
              f"block never below {stall['min_model_largest']} B, free never below {stall['min_model_free']} B; "
              f"unpatched at the collapse's height: free {squid['free_at_height']} B, largest "
              f"{squid['largest_at_height']} B", flush=True)
    psram = variant(paths, source, work / PSRAM.replace(" ", "-") / "configured", model=PSRAM)
    if not report(f"{PSRAM}, configured", psram_checks(psram)):
        raise ValueError(f"the configured Image effect failed a check in the {PSRAM} model")

    def judged(fault, model):
        results = variant(paths, planted(source, fault), work / model.replace(" ", "-") / fault, model=model)
        return psram_checks(results) if model == PSRAM else checks(results, fixed=True, reference_squid=reference[model])
    for fault in FAULTS:
        for model in [PSRAM] if fault in PSRAM_FAULTS else MODELS:
            failed = [label for label, ok in judged(fault, model).items() if not ok]
            if not failed:
                raise ValueError(f"planted fault {fault} passed every check in the {model} model")
            print(f"planted fault {fault}, {model}: caught by {'; '.join(failed)}", flush=True)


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
