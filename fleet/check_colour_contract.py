#!/usr/bin/env python3
"""Read the colour contract, and check a fleet build's rows of it on the configured firmware source.

  check_colour_contract.py <compile_commands.json>   after a fleet build (CI): fleet_glorb runs the glorb rows, any
                                                     other fleet build those of every family without its marker
  check_colour_contract.py --tables                  the tables of colour-contract.md, generated
  check_colour_contract.py --page                    write them into colour-contract.md

colour-contract.json says what a written colour value means on each lamp family. tests/test_colour_contract.py checks
the rows the rest of this repository computes. Standard library only.
"""
import ast
import json
import operator
from pathlib import Path
import re
import subprocess
import sys
import tempfile

CONTRACT = Path(__file__).with_name("colour-contract.json")
# The cfg keys of a family's row.
KEYS = ("light.gc.bri", "light.gc.col", "light.gc.val", "if.live.no-gc", "if.live.maxbri")
# What an effect, a built-in palette or a GIF puts into the frame leaves through show() alone
# (check_glorb_engine.py only_writer), so these rows are one: what show() makes of a value in the frame.
FRAME = ("effect-pixel", "builtin-palette", "gif")


def load(path=CONTRACT):
    return json.loads(Path(path).read_text())


def formula(text):
    """A contract formula as a function of its names. Only arithmetic, one comparison, `a if test else b` and int()
    are evaluated; anything else in the text is refused, so the file cannot run code."""
    operators = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
                 ast.Pow: operator.pow, ast.LtE: operator.le, ast.Lt: operator.lt, ast.GtE: operator.ge, ast.Gt: operator.gt}

    def value(node, names):
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            return node.value
        if isinstance(node, ast.Name) and node.id in names:
            return names[node.id]
        if isinstance(node, ast.BinOp) and type(node.op) in operators:
            return operators[type(node.op)](value(node.left, names), value(node.right, names))
        if isinstance(node, ast.Compare) and len(node.ops) == 1 and type(node.ops[0]) in operators:
            return operators[type(node.ops[0])](value(node.left, names), value(node.comparators[0], names))
        if isinstance(node, ast.IfExp):
            return value(node.body if value(node.test, names) else node.orelse, names)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "int" \
                and len(node.args) == 1 and not node.keywords:
            return int(value(node.args[0], names))
        raise ValueError(f"the contract's formula {text!r} holds more than arithmetic, or a name it is not given")

    tree = ast.parse(text, mode="eval").body
    return lambda names: value(tree, names)


def curve(name, doc=None):
    """What a curve of the contract makes of each written value 0 to 255: the file's own formula, evaluated."""
    curves = (doc or load())["curves"]
    entry, names = (curves["table-G"], {"G": float(name[6:])}) if name.startswith("table-") else (curves.get(name), {})
    if entry is None:
        raise ValueError(f"the contract names no curve {name!r}")
    parts, whole = {key: formula(text) for key, text in entry.get("with", {}).items()}, formula(entry["formula"])
    out = []
    for v in range(256):
        given = {"v": v, **names}
        given.update({key: part(given) for key, part in parts.items()})
        out.append(whole(given))
    return out


def duty(doc, row):
    """A row's duty for the contract's written values: the vectors row of its curve."""
    return doc["vectors"][row["curve"]]


def output_table(family):
    """The exponent of the table on the family's finished frame, or None where its output has none."""
    rows = [family["classes"][name] for name in FRAME]
    if len({(row["acts"], row["curve"]) for row in rows}) != 1:
        raise ValueError(f"{', '.join(FRAME)} leave through the same show() and differ in the contract")
    return float(rows[0]["curve"][6:]) if rows[0]["acts"] == "output" else None


def tables(doc):
    """The tables of colour-contract.md, each as Markdown: the page states no fact about a lamp of its own."""
    def table(rows):
        return "\n".join("| " + " | ".join(row) + " |" for row in [rows[0], ["---"] * len(rows[0]), *rows[1:]])

    def show(value):
        return "–" if value is None else json.dumps(value)

    def place(row):
        if row is None:
            return "–"
        return "no curve" if row["acts"] == "nowhere" else f"{row['curve'].replace('-', ' ')} at the {row['acts']}"

    def markers(info):
        return ", ".join(f"`{field}` {'absent' if value is None else show(value)}" for field, value in info.items())

    def settings_of(cfg):
        return ", ".join(f"`{name}` {show(value)}" for name, value in cfg.items())

    vectors, families = doc["vectors"], doc["families"]
    settings = [["family", "lamps", "`light.gc` bri / col / val", "`if.live` no-gc / maxbri", "set by no cfg file here",
                 "`/json/info`", "output table"]]
    notes = [["family", "content", "note"]]
    for key, family in families.items():
        cfg = family["cfg"]
        info = [f"no `{field}`" if value is None else f"`{field}` {show(value)}" for field, value in family["info"].items()]
        for field in dict.fromkeys(field for image in family.get("images", []) for field in image["info"]):
            info.append(f"`{field}` " + " or ".join("absent" if image["info"][field] is None else show(image["info"][field])
                                                     for image in family["images"]) + " by image")
        settings.append([f"`{key}`", ", ".join(family["lamps"]), " / ".join(show(cfg[k]) for k in KEYS[:3]),
                         " / ".join(show(cfg[k]) for k in KEYS[3:]),
                         ", ".join(f"`{k}`" for k in family["unpinned"]) or "–", ", ".join(info),
                         show(output_table(family))])
        for name, row in family["classes"].items():
            notes += [[f"`{key}`", f"`{name}`", row[kind]] for kind in ("then", "but") if kind in (row or {})]
        for image in family.get("images", []):
            notes.append([f"`{key}`", "`vendor-effect`", f"image with {markers(image['info'])} "
                                                         f"({settings_of(image['cfg'])}): {image['vendor-effect']}"])
        if "observed" in family:
            seen = family["observed"]
            notes.append([f"`{key}`", "`vendor-effect`", f"read on {seen['date']} ({seen['how']}): {markers(seen['info'])}, "
                                                         f"{settings_of(seen['cfg'])}; {seen['note']}"])
    words = [*doc["values"].items(), ("drawn value", doc["drawn"]["what"]), *doc["glossary"].items()]
    origin = doc["where_2.8_comes_from"]
    return {
        "curves": table([["curve", "formula", "what it is"]] + [
            [f"`{name}`", "`" + entry["formula"].replace("|", "\\|") + "`"
             + "".join(f" with `{key} = {text}`" for key, text in entry.get("with", {}).items()), entry["is"]]
            for name, entry in doc["curves"].items()]),
        "vectors": table([["written value", *map(str, vectors["written"])]]
                         + [[f"`{name}`", *map(str, row)] for name, row in vectors.items() if name != "written"]),
        "words": table([["word", "its one meaning"]] + [[word, text] for word, text in words]),
        "not-alone": table([["not alone", "instead"]] + [[f"\"{word}\"", text] for word, text in doc["not_alone"].items()]),
        "families": table(settings),
        "classes": table([["content", "what it is", *(f"`{key}`" for key in families)]]
                         + [[f"`{name}`", text, *(place(family["classes"][name]) for family in families.values())]
                            for name, text in doc["classes"].items()]),
        "acts": table([["where", "what it means"]] + [["no curve" if where == "nowhere" else f"at the {where}", text]
                                                      for where, text in doc["acts"].items()]
                      + [["after the duty", doc["after_the_duty"]]]),
        "notes": table(notes),
        "drawn": table([["made by", "what it stores or writes"]]
                       + [[name, doc["drawn"][key]] for name, key in (("the GIF generator", "gif"), ("the usermod", "usermod"))]),
        "origin": table([["about", "where 2.8 comes from"]]
                        + [[f"`{key}`" if key in families else key, "; ".join(text) if isinstance(text, list) else text]
                           for key, text in origin.items()]),
    }


def families_of(doc, at_source):
    """The families whose rows a fleet build's own code can run: fleet_glorb, which has the table at the source
    (WLED_GAMMA_AT_SOURCE), those whose image reports that; any other fleet build, those whose image does not. For a
    family whose image another repository builds on this one's env, that is its settings on this build's code: the
    stock rows, realtime and the usermod, not its own effects."""
    return [key for key, family in doc["families"].items() if (family["info"].get("gamma") is not None) == at_source]


def cfg_document(family):
    """The family's settings as a cfg document, nested as /json/cfg nests them."""
    cfg = {}
    for key in KEYS:
        *blocks, leaf = key.split(".")
        node = cfg
        for name in blocks:
            node = node.setdefault(name, {})
        node[leaf] = family["cfg"][key]
    return json.dumps(cfg)


def arguments(doc, key):
    """What DRIVER gets: the family's settings as a cfg document, the written values, then per written value what a
    segment colour is in the frame, and the duty of a segment colour, of a realtime pixel, of a value in the frame and
    of a drawn value the usermod puts."""
    family, written = doc["families"][key], doc["vectors"]["written"]
    classes = family["classes"]
    output_table(family)  # refuses frame rows that differ
    colour, frame = classes["segment-colour"], duty(doc, classes["gif"])
    if colour["acts"] != "source" and duty(doc, colour) != frame:
        raise ValueError(f"{key}: a segment colour is a value in the frame like a GIF pixel, and differs in the contract")
    in_frame = duty(doc, colour) if colour["acts"] == "source" else written
    return [cfg_document(family), *(str(v) for v in (
        len(written), *written, *in_frame, *duty(doc, colour), *duty(doc, classes["realtime"]), *frame,
        *duty(doc, classes["squid-usermod"])))]


# The build's own statements of cfg.cpp deserializeConfig() that read these keys, run on the family's cfg document:
# the check sets no switch and no exponent itself. The two starts are opposite, so a key the parser leaves unread
# shows in one of them.
SETTINGS = r"""
bool gammaCorrectBri;
float gammaCorrectVal;
static void readSettings(JsonObject doc) {
%(light)s
%(live)s
}
static void settings(const char *json, bool start) {
  gammaCorrectCol = start; gammaCorrectBri = !start; gammaCorrectVal = start ? 2.2f : 1.0f;
  %(start_live)s
  DynamicJsonDocument cfg(1024);
  if (deserializeJson(cfg, json)) FAIL("the family's settings do not parse as a cfg document\n");
  readSettings(cfg.as<JsonObject>());
}
"""

# check_glorb_engine's program answers setRealtimePixelColor() itself. In its place the build's own
# WS2812FX::setRealtimePixelColor() runs, and the frame write it calls records the pixel.
ENGINE_STRIP = "struct { uint32_t last; void setRealtimePixelColor(unsigned, uint32_t c) { last = c; } } strip;"
STRIP = r"""
bool useMainSegmentOnly = false;  // if.live.mso off, WLED's default: a stream fills the strip
struct Recorded {  // the segment the usermod's put() draws on
  bool matrix = false; int x = -1, y = -1, index = -1; uint32_t colour = 0; unsigned writes = 0;
  bool is2D() const { return matrix; }
  void setPixelColorXY(int px, int py, uint32_t c) { x = px; y = py; index = -1; colour = c; writes++; }
  void setPixelColor(int i, uint32_t c) { x = y = -1; index = i; colour = c; writes++; }
};
struct WS2812FX {
  struct Segment {
    bool isActive() const { return true; }
    unsigned length() const { return 1; }
    void setPixelColorRaw(unsigned, uint32_t) const { FAIL("a stream pixel went to the main segment\n"); }
  } main;
  Recorded drawn, *_currentSegment = &drawn;
  uint32_t last = 0; unsigned frameWrites = 0;
  const Segment &getMainSegment() const { return main; }
  void setPixelColor(unsigned, uint32_t c) { last = c; frameWrites++; }  // the frame write
  void setRealtimePixelColor(unsigned i, uint32_t c);
} strip;
%(realtime)s
"""

# What WS2812FX::show() reads and calls between its gamma decision and the end of its paint loop, and the usermod's
# own outputGamma() and put() as this build configures them.
STAGE = r"""
namespace BusManager {
  uint32_t sent;
  void setSegmentCCT(int, bool = false) {}
  void setPixelColor(unsigned, uint32_t c) { sent = c; }  // the bus
}
static uint32_t _pixels[1];
static uint8_t *_pixelCCT = nullptr;
static const size_t totalLen = 1;
static bool correctWB = false;
static unsigned getMappedPixelIndex(size_t i) { return i; }
static uint32_t shown(uint32_t colour, bool stream) {  // one pixel of the frame through show()'s decision and paint loop
  realtimeMode = stream; realtimeOverride = 0;
  _pixels[0] = colour; BusManager::sent = 0xEEEEEEEE;
  %(show)s
  return BusManager::sent;
}
namespace usermod {
%(decision)s
%(put)s
}
"""

# Runs in place of check_glorb_engine's GAMMA_DRIVER, on the same configured code. Pixel i holds the written values
# i, i + 1, i + 2 and i + 3 in R, G, B and W, so no two channels are alike, and every channel a path carries is compared.
DRIVER = r"""
int main(int argc, char **argv) {
  const int n = std::atoi(argv[2]);
  if (argc != 3 + 6 * n) FAIL("%d arguments for %d written values\n", argc, n);
  auto row = [&](int r, int i) { return unsigned(std::atoi(argv[3 + r * n + i % n])); };
  auto same = [&](const char *what, int i, uint32_t got, int r, int channels) {
    const unsigned have[4] = {R(got), G(got), B(got), W(got)};
    for (int k = 0; k < 4; k++) {
      const unsigned want = k < channels ? row(r, i + k) : 0;
      if (have[k] != want) FAIL("%s, %c: written %u gives %u, the contract's row holds %u\n", what, "RGBW"[k],
                                k < channels ? row(0, i + k) : 0, have[k], want);
    }
  };
  for (int start = 1; start >= 0; start--) {
    settings(argv[1], start);
    for (int i = 0; i < n; i++) {
      uint8_t px[4] = {uint8_t(row(0, i)), uint8_t(row(0, i + 1)), uint8_t(row(0, i + 2)), uint8_t(row(0, i + 3))};
      const uint32_t written = RGBW32(px[0], px[1], px[2], px[3]);
      Segment seg; Transition t; seg._t = &t;
      for (int k = 0; k < 3; k++) seg.colors[k] = t._colors[k] = written;
      seg.beginDraw(0xFFFF);
      CRGBPalette16 p;
      seg.loadPalette(p, 2);
      const uint32_t colour = Segment::_currentColors[0];
      same("segment colour in the frame", i, colour, 1, 4);
      same("segment colour", i, shown(colour, false), 2, 4);
      same("palette 2, built from the primary colour", i, shown(RGBW32(p.in[0].r, p.in[0].g, p.in[0].b, 0), false), 2, 3);
      same("per-LED colour", i, shown(perLed(px), false), 2, 4);
      const unsigned frameWrites = strip.frameWrites, puts = strip.drawn.writes;
      setRealtimePixel(0, px[0], px[1], px[2], px[3]);
      if (strip.frameWrites != frameWrites + 1) FAIL("a realtime pixel made %u frame writes\n", strip.frameWrites - frameWrites);
      same("realtime pixel", i, shown(strip.last, true), 3, 4);
      same("value in the frame (effect, built-in palette, GIF)", i, shown(written, false), 4, 4);
      strip.drawn.matrix = i & 1;  // a strip and a matrix in turn
      usermod::put(i, 0, {float(px[0]), float(px[1]), float(px[2])});
      if (strip.drawn.writes != puts + 1) FAIL("the usermod's put() made %u writes\n", strip.drawn.writes - puts);
      same("drawn value the usermod puts", i, shown(strip.drawn.colour, false), 5, 3);
    }
  }
}
"""

# palette0.json holds the written values as stops, three to a stop; palette1.json the same with a non-null "builtin"
# key, palette2.json with "builtin": null.
PALETTE_FILES = ({}, {"builtin": 0}, {"builtin": None})
PALETTE_DRIVER = r"""
int main(int argc, char **argv) {
  dir = argv[1];
  const int n = std::atoi(argv[3]);
  auto value = [&](int list, int i) { return std::atoi(argv[4 + list * n + i % n]); };  // 0 written, 1 once loaded
  for (int start = 1; start >= 0; start--) {
    settings(argv[2], start);
    loadCustomPalettes();
    if (customPalettes.size() != 3) FAIL("%zu custom palettes loaded\n", customPalettes.size());
    for (int file = 0; file < 3; file++)
      for (int i = 0; i < n; i++)
        for (int c = 0; c < 3; c++) {
          const int got = customPalettes[file].stops[4 * i + 1 + c], want = value(file != 1, i + c);
          if (got != want) FAIL("custom palette%s, %c: written %d is loaded as %d, the contract's row holds %d\n",
                                file == 1 ? " with \"builtin\"" : file ? " with \"builtin\": null" : "", "RGB"[c],
                                value(0, i + c), got, want);
        }
  }
}
"""


def palette_arguments(doc, key):
    """What PALETTE_DRIVER gets after the file system: the settings as a cfg document, the written values, and what a
    stop of each is once loaded."""
    family, written = doc["families"][key], doc["vectors"]["written"]
    palette = family["classes"]["custom-palette"]
    if palette["acts"] != "source" and duty(doc, palette) != duty(doc, family["classes"]["gif"]):
        raise ValueError(f"{key}: a custom palette's colour is a value in the frame like a GIF pixel, and differs in the contract")
    loaded = duty(doc, palette) if palette["acts"] == "source" else written
    return [cfg_document(family), *(str(v) for v in (len(written), *written, *loaded))]


def planted(doc, key):
    """(what is wrong, the contract with it) for faults the build's own code must refuse: without them a check that
    compares nothing would pass too. Only what is a fault for this family's settings is planted."""
    def fault(label, change):
        wrong = json.loads(json.dumps(doc))
        change(wrong["families"][key])
        return label, wrong

    def row(family, name, curve, acts):
        family["classes"][name].update(curve=curve, acts=acts)

    def turned(family):
        for name in (*FRAME, "segment-colour", "custom-palette"):
            row(family, name, *(("none", "nowhere") if tabled else (table, "output")))

    family = doc["families"][key]
    cfg, classes = family["cfg"], family["classes"]
    table = f"table-{cfg['light.gc.val']}"
    tabled = any(classes[name]["curve"] != "none" for name in (*FRAME, "segment-colour", "custom-palette"))
    moved = ("none", "nowhere") if classes["custom-palette"]["acts"] == "source" else (table, "source")
    other = 2.8 if cfg["light.gc.val"] == 2.2 else 2.2  # WLED's two defaults
    faults = [fault("a realtime pixel takes the table", lambda f: row(f, "realtime", table, "source")),
              fault("the frame takes no table" if tabled else "the frame takes the table", turned),
              fault("a custom palette file takes the table elsewhere", lambda f: row(f, "custom-palette", *moved)),
              fault("a drawn value of the usermod leaves as written", lambda f: row(f, "squid-usermod", "none", "nowhere")),
              fault("light.gc.col is the other way", lambda f: f["cfg"].update(
                  {"light.gc.col": cfg["light.gc.val"] if cfg["light.gc.col"] == 1 else 1}))]
    if cfg["light.gc.col"] != 1:  # with the switch off neither changes what a pixel gets
        faults += [fault("if.live.no-gc reads false", lambda f: f["cfg"].update({"if.live.no-gc": False})),
                   fault(f"light.gc.val reads {other}", lambda f: f["cfg"].update({"light.gc.val": other}))]
    return faults


# (what the build would then do, the part of its source, old, new): faults in the build's own text. This check
# passed with each of them once, comparing nothing there, so every run plants them and at least one family must fail.
SOURCE_FAULTS = (
    ("show() paints without its table", "show", "c = NeoGammaWLEDMethod::Correct32(c);", ";"),
    ("the table is cut off where WLED rounds it", "colors",
     "gammaT[i] = (int)(powf((float)i / 255.0f, gamma) * 255.0f + 0.5f);", "gammaT[i] = (int)(powf((float)i / 255.0f, gamma) * 255.0f);"),
    ("the table leaves the red channel as it is", "fx", "r = gammaT[r];", "r = r;"),
    ("the parser switches the table off where light.gc.col is not 1", "light", "gammaCorrectCol = true;", "gammaCorrectCol = false;"),
    ("the parser leaves if.live.no-gc unread", "live", "arlsDisableGammaCorrection = if_live", "bool unread = if_live"),
    ("the frame write of a stream pixel takes the table", "realtime",
     "void WS2812FX::setRealtimePixelColor(unsigned i, uint32_t c) {",
     "void WS2812FX::setRealtimePixelColor(unsigned i, uint32_t c) { c = NeoGammaWLEDMethod::Correct32(c);"),
    ("the usermod takes the output table for on where it is off", "decision", "return ", "return !"),
    ("the usermod's put() does not ask whether the output table is on", "put", "outputGamma()", "true"),
)


def swap(program, old, new):
    if not program.endswith(old):
        raise ValueError("check_glorb_engine.py no longer ends its program with the driver this check replaces")
    return program[:-len(old)] + new


def show_loop(engine, fx):
    """WS2812FX::show() from its gamma decision to the end of its paint loop, as configured."""
    show = engine.function(fx, "WS2812FX::show")
    start = show.index("bool useGammaCorrection")
    brace = show.index("{", show.index("for (size_t i = 0; i < totalLen", start))
    depth = 1
    for end in range(brace + 1, len(show)):
        depth += (show[end] == "{") - (show[end] == "}")
        if depth == 0:
            return show[start:end + 1]
    raise ValueError("show()'s paint loop does not close")


def statement(text, begins):
    """The one statement of the build's text that holds `begins`, without the flash-string cast around a key."""
    found = re.findall(r"[^\n;{}]*" + re.escape(begins) + r"[^\n;]*;", text)
    if len(found) != 1:
        raise ValueError(f"deserializeConfig() holds {len(found)} statements with '{begins}'")
    return found[0].replace("reinterpret_cast<const __FlashStringHelper *>", "")


def parts_of(engine, database):
    """The build's own code this check runs, as configured (preprocessed with the build's flags)."""
    fx, colors, js, udp, cfg, usermod = [engine.preprocess(database, name) for name in (
        "FX_fcn.cpp", "colors.cpp", "json.cpp", "udp.cpp", "cfg.cpp", "tycstation_fx.cpp")]
    config = engine.function(cfg, "deserializeConfig")
    first, last = 'gammaCorrectVal = light["gc"]["val"]', "NeoGammaWLEDMethod::calcGammaTable(gammaCorrectVal);"
    gc = config[config.index(first):config.index(last, config.index(first)) + len(last)]
    return {"fx": fx, "colors": colors, "js": js, "udp": udp, "show": show_loop(engine, fx),
            "realtime": engine.function(fx, "WS2812FX::setRealtimePixelColor"),
            "decision": engine.function(usermod, "outputGamma"), "put": engine.function(usermod, "put"),
            "light": statement(config, "JsonObject light = ") + "\n  " + gc,
            "live": "\n".join(statement(config, begins) for begins in (
                "JsonObject interfaces = ", "JsonObject if_live = ", "arlsDisableGammaCorrection = "))}


def frame_program(engine, parts, core):
    program = engine.gamma_program(parts["fx"], parts["colors"], parts["js"], parts["udp"])
    if program.count(ENGINE_STRIP) != 1:
        raise ValueError("check_glorb_engine.py no longer holds the strip this check replaces")
    settings = SETTINGS % {**parts, "start_live": "arlsDisableGammaCorrection = start;"}
    return f'#include "ArduinoJson-v6.h"\nusing namespace ArduinoJson;\n#include "{core}"\n' + \
        swap(program.replace(ENGINE_STRIP, STRIP % parts), engine.GAMMA_DRIVER, settings + STAGE % parts + DRIVER)


def verify(database, doc=None):
    import check_glorb_engine as engine
    doc = doc or load()
    code, flags, include, _ = engine.palette_program(database)
    at_source = bool(flags)
    parts = parts_of(engine, database)
    # As check_glorb_engine.run_palettes: the host's ArduinoJson slots are twice the ESP32's.
    if code.count("StaticJsonDocument<1536> pDoc;") != 1:
        raise ValueError("loadCustomPalettes() changed its document size")
    code = swap(code.replace("StaticJsonDocument<1536> pDoc;", "StaticJsonDocument<3072> pDoc;"), engine.PALETTE_DRIVER,
                SETTINGS % {"light": parts["light"], "live": "", "start_live": ""} + PALETTE_DRIVER)
    core, = [Path(row["directory"], row["file"]).resolve().with_name("tycstation_core.h")
             for row in json.loads(Path(database).read_text()) if Path(row["file"]).name == "tycstation_fx.cpp"]
    written = doc["vectors"]["written"]
    stops = [x for i in range(len(written))
             for x in (round(255 * i / (len(written) - 1)), *(written[(i + c) % len(written)] for c in range(3)))]
    keys = families_of(doc, at_source)
    with tempfile.TemporaryDirectory() as directory:
        lamp = Path(directory, "fs")
        lamp.mkdir()
        for number, extra in enumerate(PALETTE_FILES):
            (lamp / f"palette{number}.json").write_text(json.dumps({"palette": stops, **extra}))

        def build(name, program, *options):
            cpp = Path(directory, name + ".cpp")
            cpp.write_text(program)
            subprocess.run(["c++", "-std=gnu++17", "-ffp-contract=off", *options, f"-I{include}", cpp, "-o", cpp.with_suffix("")],
                           check=True)
            return cpp.with_suffix("")

        frame = build("frame", frame_program(engine, parts, core), "-O2")
        palettes = build("palettes", code, "-O2", *flags)

        def run(contract, key, **quiet):
            subprocess.run([frame, *arguments(contract, key)], check=True, **quiet)
            subprocess.run([palettes, f"{lamp}/", *palette_arguments(contract, key)], check=True, **quiet)

        for key in keys:
            run(doc, key)
            faults = planted(doc, key)
            for label, wrong in faults:
                try:
                    run(wrong, key, capture_output=True)
                except (subprocess.CalledProcessError, ValueError):
                    continue
                raise ValueError(f"{key}: the build passes a contract in which {label}: this check compares nothing there")
            print(f"colour contract: with the settings of {key}, read by the build's own parser, this build gives its rows "
                  f"in every channel (a segment colour, palette 2, a per-LED colour, a realtime pixel, a value in the "
                  f"frame, a custom palette file, a drawn value the usermod puts) and refuses {len(faults)} faults "
                  f"planted in the contract", flush=True)
        for label, part, old, new in SOURCE_FAULTS:
            if part == "show" and at_source:  # a build without an output table paints without one as it is
                continue
            if parts[part].count(old) != 1:
                raise ValueError(f"the planted source fault '{label}' no longer fits this build's source")
            faulty = build("faulty", frame_program(engine, {**parts, part: parts[part].replace(old, new)}, core), "-O0")
            if not [key for key in keys if subprocess.run([faulty, *arguments(doc, key)], capture_output=True).returncode]:
                raise ValueError(f"this check passes a build in which {label}: it compares nothing there")
            print(f"colour contract: refuses this build's source with the fault planted that {label}", flush=True)


if __name__ == "__main__":
    if sys.argv[1:] in (["--tables"], ["--page"]):
        page = CONTRACT.with_suffix(".md")
        text = page.read_text()
        for name, table in tables(load()).items():
            start, end = f"<!-- {name}: generated -->", f"<!-- {name}: end -->"
            text = text[:text.index(start) + len(start)] + f"\n\n{table}\n\n" + text[text.index(end):]
            if sys.argv[1] == "--tables":
                print(f"{start}\n\n{table}\n\n{end}\n")
        if sys.argv[1] == "--page":
            page.write_text(text)
    elif len(sys.argv) == 2:
        verify(Path(sys.argv[1]))
    else:
        sys.exit(__doc__)
