"""fleet/colour-contract.json against the code that turns a written colour value into duty.

The contract says what a written value means on each lamp family (fleet/colour-contract.md, which lists what is run
and what nothing runs). Here: the formulas the file prints, the copies of WLED's table and wledlab's inverse; the squid
usermod's own outputGamma(), put() and palette registration, taken out of tycstation_fx.cpp and compiled on the host
with each family's build flags; the GIF generator's own main() from a rendered frame to the file it writes; and the
cfg files a rollout writes. What a fleet build does with a frame runs on the configured firmware source after each
CI build (fleet/check_colour_contract.py), and here when a build is at hand.
"""
import base64
import configparser
import contextlib
import copy
import glob
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for folder in ("", "fleet", os.path.join("curtain", "squid"), "tests"):
    sys.path.insert(0, os.path.join(ROOT, folder))
import bundle  # noqa: E402
import check_colour_contract as contract  # noqa: E402
import check_glorb_engine as engine  # noqa: E402
import mkgifs  # noqa: E402
import wledlab  # noqa: E402
from test_squid_gifs import GIFS  # noqa: E402
from test_tycstation_fx import c_array, gif_decode  # noqa: E402

DOC = contract.load()
WRITTEN, FAMILIES = DOC["vectors"]["written"], DOC["families"]
KEYS = contract.KEYS
TABLE = bundle.load_table(os.path.join(ROOT, "fleet", "bundle-fleet.json"))
# A built fleet build (default: where fleet/README.md's Build leaves it) runs its families' rows here as the CI build does.
DATABASE = os.environ.get("COLOUR_CONTRACT_COMPILE_DB",
                          os.path.join(os.path.dirname(ROOT), "WLED-v16.0.1", "compile_commands.json"))
# The Exoy lamps' bundle is tyclab/tycExoyWled's; their arm waves are drawn here.
GIFS_OF_OTHER_BUNDLES = {"fleet/squid/squid-arms-30x16.gif": "exoy"}
WORKFLOW = os.path.join(ROOT, ".github", "workflows", "fleet-release.yml")
CHECK = "python fleet/check_colour_contract.py ../WLED-v16.0.1/compile_commands.json"
MISSING = object()


def read(path):
    with open(os.path.join(ROOT, path)) as f:
        return f.read()


def read_json(path):
    return json.loads(read(path))


def at(cfg, key):
    for part in key.split("."):
        cfg = cfg.get(part, MISSING) if isinstance(cfg, dict) else MISSING
    return cfg


def same(a, b):
    """Equal as JSON values: 1 and 1.0 are, true and 1 are not."""
    return isinstance(a, bool) == isinstance(b, bool) and a == b


def owners():
    """cfg file -> the family whose lamps a rollout writes it to."""
    return {path: key for key, family in FAMILIES.items() for path in family["cfg_files"]}


def cfg_sets():
    """name -> (family, cfg files in order): what a rollout writes to one lamp, which is not what the lamp holds. The
    bundle table's lamps, and for a family whose bundle another repository builds each of its cfg files here."""
    own, out = owners(), {}
    for key, lamp in TABLE["lamps"].items():
        families = {own[path] for path in lamp["cfg"] if path in own}
        assert len(families) == 1, f"{key}: its cfg files belong to {sorted(families)}"
        out[key] = (families.pop(), lamp["cfg"])
    bundled = {path for _, files in out.values() for path in files}
    out.update({path: (family, [path]) for path, family in own.items() if path not in bundled})
    return out


def merged(files):
    cfg = {}
    for path in files:
        cfg = bundle.merged(cfg, read_json(path))  # a later file's key wins, as the rollout writes them
    return cfg


def cfg_files():
    """Every cfg file of this repository: the bundle table's, the overlays, the families'."""
    files = {path for lamp in TABLE["lamps"].values() for path in lamp["cfg"]} | set(owners())
    return files | {os.path.relpath(path, ROOT) for path in glob.glob(os.path.join(ROOT, "fleet", "overlays", "*.json"))
                    if not path.endswith("-presets.json")}


def build_defines(env):
    """The -D names this repository gives a fleet env; the WLED envs it extends are not here and set none of ours."""
    ini = configparser.ConfigParser(interpolation=None, strict=False)
    ini.read([os.path.join(ROOT, "glorb", "usermod", "glorb_fx", "platformio_override.ini"),  # as fleet/build.sh joins them
              os.path.join(ROOT, "fleet", "platformio_override.ini")])

    def names(section, seen=()):
        if section not in ini or section in seen:
            return set()
        flags = ini[section].get("build_flags", "")
        return set(re.findall(r"-D\s*(\w+)", flags)).union(
            *(names(ref, (*seen, section)) for ref in re.findall(r"\$\{([^}]+)\.build_flags\}", flags)))

    assert f"env:{env}" in ini, f"no env {env} in this repository's platformio overrides"
    return names(f"env:{env}")


class Curves(unittest.TestCase):
    def test_each_vector_row_is_what_its_curve_makes_of_the_written_values(self):
        for name, row in DOC["vectors"].items():
            if name != "written":
                self.assertEqual(row, [contract.curve(name)[v] for v in WRITTEN], name)

    def test_a_vector_row_is_the_files_own_formula_and_a_formula_runs_no_code(self):
        # The reader computes a curve from the formula the contract prints (check_colour_contract.py curve()), so the
        # rows above are held against that text: a formula changed in the file changes what its row must be.
        changed = copy.deepcopy(DOC)
        changed["curves"]["table-G"]["formula"] = changed["curves"]["table-G"]["formula"].replace(" + 0.5", "")
        self.assertNotEqual([contract.curve("table-2.8", changed)[v] for v in WRITTEN], DOC["vectors"]["table-2.8"])
        for text in ("__import__('os').getcwd()", "v.real", "[v][0]", "open('x')", "float(v)", "unknown + 1", "lambda: v"):
            with self.subTest(formula=text), self.assertRaises(ValueError):
                contract.formula(text)({"v": 1})

    def test_the_written_values_hold_where_rounding_a_table_and_cutting_it_off_differ(self):
        # WLED rounds (colors.cpp calcGammaTable: + 0.5f). A table that cuts off instead equals it at 0, 24, 64 and
        # 255 for both exponents, so the lowest and the highest value at which the two differ are vectors too.
        for name in DOC["vectors"]:
            if name.startswith("table-"):
                exact = [(v / 255) ** float(name[6:]) * 255 for v in range(256)]
                differ = [v for v in range(256) if int(exact[v] + 0.5) != int(exact[v])]
                self.assertLessEqual({differ[0], differ[-1]}, set(WRITTEN), name)

    def test_the_copies_of_table_28_in_this_repository_are_the_contracts(self):
        want = contract.curve("table-2.8")
        self.assertEqual(mkgifs.GAMMA_28, want, "curtain/squid/mkgifs.py")
        self.assertEqual(wledlab.GAMMA, want, "wledlab.py")
        self.assertEqual(c_array("kGamma28"), want, "usermods/tycstation_fx/tycstation_core.h")

    def test_wledlabs_inverse_gives_the_lowest_written_value_of_a_duty(self):
        # wledlab.py ginv(), which push-frame uses for a lamp that puts table 2.8 on per-LED colours at the source:
        # the written value to send for a wanted duty. Held on the duty the contract's vectors list.
        table = contract.curve("table-2.8")
        for wanted in DOC["vectors"]["table-2.8"]:
            self.assertEqual(wledlab.ginv(wanted), table.index(wanted), wanted)
            self.assertEqual(wledlab.GAMMA[wledlab.ginv(wanted)], wanted)


class Families(unittest.TestCase):
    def test_every_family_has_a_row_for_every_class_and_every_key(self):
        for key, family in FAMILIES.items():
            self.assertEqual(set(family["classes"]), set(DOC["classes"]), key)
            self.assertEqual(tuple(family["cfg"]), KEYS, key)
            self.assertLessEqual(set(family["unpinned"]), set(KEYS), key)

    def test_each_row_names_a_curve_with_vectors_and_an_output_row_the_familys_table(self):
        for key, family in FAMILIES.items():
            for name, row in family["classes"].items():
                if row is None:  # the family has no content of this class
                    continue
                with self.subTest(family=key, content=name):
                    self.assertEqual(len(contract.duty(DOC, row)), len(WRITTEN))
                    self.assertIn(row["acts"], ("output", "source", "nowhere"))
                    self.assertEqual(row["curve"] == "none", row["acts"] == "nowhere")
                    if row["acts"] == "output":
                        self.assertEqual(row["curve"], f"table-{contract.output_table(family)}")

    def test_the_output_table_follows_the_settings_and_the_image(self):
        # WLED 16.0.1 cfg.cpp:521-533: light.gc.col other than 1 switches the table on and light.gc.val is its
        # exponent; an image that reports /json/info "gamma" puts the table on the source and none on the output.
        for key, family in FAMILIES.items():
            cfg, source = family["cfg"], family["info"].get("gamma")
            self.assertIn(source, (None, wledlab.SOURCE_GAMMA), key)
            on = cfg["light.gc.col"] != 1 and source is None
            self.assertEqual(contract.output_table(family), cfg["light.gc.val"] if on else None, key)

    def test_a_switch_reads_1_or_the_exponent_in_every_row_and_every_cfg_file(self):
        # light.gc.col and light.gc.bri are switches, and WLED writes one back as 1 or as light.gc.val (cfg.cpp:
        # 1073-1075). A cfg file with another number never reads back as written: install posts it at every rollout
        # and then fails on the read-back.
        def check(where, gc, val):
            for switch in ("col", "bri"):
                if gc.get(switch, MISSING) is not MISSING:
                    self.assertTrue(same(gc[switch], 1) or same(gc[switch], val),
                                    f"{where}: light.gc.{switch} {gc[switch]!r} is neither 1 nor light.gc.val {val!r}")

        for key, family in FAMILIES.items():
            cfg = family["cfg"]
            check(key, {"col": cfg["light.gc.col"], "bri": cfg["light.gc.bri"]}, cfg["light.gc.val"])
        own = owners()
        for path in sorted(cfg_files()):
            gc = at(read_json(path), "light.gc")
            if gc is not MISSING:
                check(path, gc, gc.get("val", FAMILIES[own[path]]["cfg"]["light.gc.val"] if path in own else MISSING))

    def test_an_observed_image_is_one_the_family_names(self):
        # What a lamp ran when it was read is a dated observation; it need not be the image the cfg files ask for.
        for key, family in FAMILIES.items():
            if "observed" in family:
                seen = family["observed"]
                self.assertEqual(len([image for image in family["images"]
                                      if image["info"] == seen["info"] and image["cfg"] == seen["cfg"]]), 1, key)
                self.assertRegex(seen["date"], r"\A\d{4}-\d{2}-\d{2}\Z")

class CfgFiles(unittest.TestCase):
    def test_every_cfg_file_is_one_familys_or_named_as_outside_the_contract(self):
        own, outside = owners(), DOC["cfg_files_outside"]
        self.assertEqual(sum(len(family["cfg_files"]) for family in FAMILIES.values()), len(own), "a file in two families")
        self.assertEqual(cfg_files(), set(own) | set(outside))
        self.assertFalse(set(own) & set(outside))
        for path in outside:
            # No family's row covers this file, so it must leave the keys alone.
            self.assertEqual([key for key in KEYS if at(read_json(path), key) is not MISSING], [], path)

    def test_what_a_rollout_writes_to_a_lamp_pins_its_familys_row(self):
        for name, (key, files) in cfg_sets().items():
            cfg, family = merged(files), FAMILIES[key]
            for setting in KEYS:
                with self.subTest(cfg=name, key=setting):
                    got = at(cfg, setting)
                    if setting in family["unpinned"]:
                        self.assertIs(got, MISSING, "a cfg file sets it now: take it off the family's unpinned list")
                    else:
                        self.assertTrue(same(got, family["cfg"][setting]),
                                        f"{'no value' if got is MISSING else got!r}; the family's row holds "
                                        f"{family['cfg'][setting]!r}")

    def test_the_image_a_cfg_asks_for_is_one_the_family_names(self):
        # "wledlab": {"info": ...} in a cfg file is the /json/info value its lamp's image must report (wledlab.py
        # cfg_requirements). The family names it, and for an image it names by such a value the settings that go
        # with it are the ones the cfg sets.
        for name, (key, files) in cfg_sets().items():
            cfg, family = merged(files), FAMILIES[key]
            for field, want in ((cfg.get("wledlab") or {}).get("info") or {}).items():
                with self.subTest(cfg=name, field=field):
                    if family["info"].get(field, MISSING) == want:
                        continue
                    image, = [i for i in family.get("images", []) if i["info"].get(field, MISSING) == want]
                    for setting, value in image["cfg"].items():
                        self.assertTrue(same(at(cfg, setting), value), setting)


class GifGenerator(unittest.TestCase):
    def test_a_drawn_value_reaches_the_bus_as_table_28_of_it_on_every_family(self):
        # mkgifs.py stores the drawn value, or table 2.8 of it where the family's GIF pixels pass no table; the
        # family's gif row then makes duty of what the file holds.
        drawn = DOC["vectors"][DOC["drawn"]["curve"]]
        for key, family in FAMILIES.items():
            row = family["classes"]["gif"]
            with self.subTest(family=key):
                stored = mkgifs.stored([(v, v, v) for v in WRITTEN], contract.output_table(family) or 1)
                self.assertEqual([contract.curve(row["curve"])[v] for v, _, _ in stored], drawn)

    def test_main_writes_files_whose_values_reach_the_bus_as_table_28_of_the_rendered_frame(self):
        # main() itself, from a rendered frame to the bytes of the file it writes: only Chromium's rendering is
        # replaced, by frames of the contract's written values. One channel of each pixel is dark, so none is pale
        # and the writer keeps them; over a frame every channel holds every written value, green beside another
        # value than red and blue. The file is read back, and the family's gif row makes duty of what it holds.
        n, drawn = len(WRITTEN), DOC["vectors"][DOC["drawn"]["curve"]]
        pixels = [tuple(0 if channel == dark else WRITTEN[(i + 4 * (channel == 1)) % n] for channel in range(3))
                  for dark in range(3) for i in range(n)]
        frames = [pixels, pixels[::-1]]

        def rendered(lamp_gamma, frame_tables):
            raw = bytes(v for frame in frames for pixel in frame for v in pixel)
            return {"n": len(frames), "delay": .1, "L": .2, "w": len(pixels), "h": 1, "lampGamma": lamp_gamma,
                    "frameTables": frame_tables, "rgb": base64.b64encode(raw).decode()}

        want = [[drawn[WRITTEN.index(v)] for pixel in frame for v in pixel] for frame in frames]
        for key, family in FAMILIES.items():
            row = family["classes"]["gif"]
            for frame_tables in (False, True):  # one colour table for the loop, or one per frame
                with self.subTest(family=key, frame_tables=frame_tables), tempfile.TemporaryDirectory() as out:
                    look = rendered(contract.output_table(family) or 1, frame_tables)
                    with mock.patch.object(mkgifs, "render", lambda chrome, workdir: {"contract": look}), \
                            mock.patch.object(sys, "argv", ["mkgifs.py", "--chrome", "none", "--out", out, "--rows-out", out]), \
                            contextlib.redirect_stdout(io.StringIO()), self.assertRaises(SystemExit) as end:
                        mkgifs.main()
                    self.assertEqual(end.exception.code, 0)
                    with open(os.path.join(out, "contract.gif"), "rb") as f:
                        held = gif_decode(f.read())
                    self.assertEqual([[contract.curve(row["curve"])[v] for v in frame] for frame in held], want)

    def test_the_black_cut_off_drops_only_what_the_curve_leaves_dark(self):
        # A drawn pixel whose channels all stay below BLACK_BELOW is stored black. The contract's vector 24 is the
        # first value kept.
        dark = contract.curve(DOC["drawn"]["curve"])
        self.assertEqual({dark[v] for v in range(mkgifs.BLACK_BELOW)}, {0})
        self.assertIn(mkgifs.BLACK_BELOW, WRITTEN)

    def test_the_gif_record_holds_each_files_table_as_its_family_has_it(self):
        # tests/test_squid_gifs.py GIFS, last column: the exponent of the output table the file's values pass on their
        # lamp, 1 where they pass none and the file holds duty.
        family_of = {path: key for lamp, (key, _) in cfg_sets().items() if lamp in TABLE["lamps"]
                     for path in TABLE["lamps"][lamp]["files"] if path.endswith(".gif")}
        family_of.update(GIFS_OF_OTHER_BUNDLES)
        self.assertEqual(set(family_of), set(GIFS))
        for path, key in family_of.items():
            self.assertEqual(GIFS[path][3], contract.output_table(FAMILIES[key]) or 1, path)


# tycstation_fx.cpp's own outputGamma(), put() and TycStationFx, around stand-ins that record what they write.
USERMOD_HOST = r"""
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <vector>
#include "%(core)s"
#define PROGMEM
#define BLACK 0u
#define WLED_MAX_USERMOD_PALETTES 8
#define RGBW32(r, g, b, w) (uint32_t((uint8_t(w) << 24) | (uint8_t(r) << 16) | (uint8_t(g) << 8) | uint8_t(b)))
bool gammaCorrectCol;  // WLED's: light.gc.col other than 1 (cfg.cpp)
struct {  // the segment an effect draws on
  bool matrix; int x, y, index; uint32_t colour; unsigned writes;
  bool is2D() const { return matrix; }
  void setPixelColorXY(int px, int py, uint32_t c) { x = px; y = py; index = -1; colour = c; writes++; }
  void setPixelColor(int i, uint32_t c) { x = y = -1; index = i; colour = c; writes++; }
} SEGMENT;
struct CRGB { CRGB(uint32_t = 0) {} };
struct CRGBPalette16 {  // keeps the stops it is loaded from: position, R, G, B up to position 255, as FastLED reads them
  std::vector<uint8_t> stops;
  CRGBPalette16() {}
  CRGBPalette16(CRGB) {}
  CRGBPalette16 &loadDynamicGradientPalette(const uint8_t *s) {
    stops.clear();
    do stops.insert(stops.end(), s, s + 4); while ((s += 4)[-4] != 255);
    return *this;
  }
};
struct UsermodPalette { CRGBPalette16 palette; const char *name; uint8_t palIndex; const char *palName; };  // colors.h
std::vector<UsermodPalette> usermodPalettes;
struct Usermod { virtual void setup() {} virtual void loop() {} virtual ~Usermod() {} };
struct { unsigned effects = 0; void addEffect(uint8_t, void (*)(), const char *) { effects++; } } strip;
namespace {
%(effects)s
%(name)s
%(decision)s
%(put)s
}
%(usermod)s
int main(int argc, char **argv) {  // put colOn (matrix x y r g b)... | palette colOn
  gammaCorrectCol = atoi(argv[2]) != 0;
  for (int i = 3; i + 5 < argc && !strcmp(argv[1], "put"); i += 6) {
    SEGMENT.matrix = atoi(argv[i]) != 0;
    const unsigned before = SEGMENT.writes;
    put(atoi(argv[i + 1]), atoi(argv[i + 2]), {float(atof(argv[i + 3])), float(atof(argv[i + 4])), float(atof(argv[i + 5]))});
    printf("%%u %%d %%d %%d %%u %%u %%u %%u\n", SEGMENT.writes - before, SEGMENT.index, SEGMENT.x, SEGMENT.y,
           SEGMENT.colour >> 16 & 255, SEGMENT.colour >> 8 & 255, SEGMENT.colour & 255, SEGMENT.colour >> 24);
  }
  if (!strcmp(argv[1], "palette")) {  // as setup() registers it, then after the switch has turned and loop() has run
    TycStationFx usermod;
    usermod.setup();
    for (int pass = 0; pass < 2; pass++) {
      printf("%%zu %%u %%s", usermodPalettes.size(), strip.effects, usermodPalettes[0].name);
      for (uint8_t v : usermodPalettes[0].palette.stops) printf(" %%u", v);
      putchar('\n');
      gammaCorrectCol = !gammaCorrectCol;
      usermod.loop();
    }
  }
  printf("%%d\n", outputGamma());
}
"""


def block(source, start):
    """The definition that begins with `start`, through its closing brace and a semicolon after it."""
    at = source.index(start)
    depth, end = 1, source.index("{", at) + 1
    while depth:
        depth += (source[end] == "{") - (source[end] == "}")
        end += 1
    return source[at:end] + ";" * source.startswith(";", end)


@unittest.skipUnless(shutil.which("c++"), "no C++ compiler on PATH")
class SquidUsermod(unittest.TestCase):
    """What the usermod writes on each family. Its own outputGamma(), put() and class TycStationFx are taken out of
    tycstation_fx.cpp and compiled with the flags of the family's build; stand-ins for the segment and the palette
    list record what they write. What the lamp's output then does with it is the family's rows, not run here."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.addClassCleanup(shutil.rmtree, cls.tmp)
        cls.source = read("usermods/tycstation_fx/tycstation_fx.cpp")
        usermod = block(cls.source, "class TycStationFx")
        # The effects the class registers are not run here: each gets an empty stand-in under its own name.
        effects = re.findall(r"addEffect\(255, &(\w+), (\w+)\)", usermod)
        cls.pieces = {
            "core": os.path.join(ROOT, "usermods", "tycstation_fx", "tycstation_core.h"),
            "effects": "\n".join(f"void {mode}() {{}}\nconst char {data}[] = \"\";" for mode, data in effects),
            "name": re.search(r"(?m)^const char kName\[\] PROGMEM = \"[^\"\n]*\";$", cls.source).group(0),
            "decision": engine.function(cls.source, "outputGamma"), "put": engine.function(cls.source, "put"),
            "usermod": usermod}
        cls.built = {}

    def host(self, env, *args):
        """The usermod's pieces as fleet env `env` builds them, run; its lines, the last its outputGamma()."""
        text = "".join(self.pieces[piece] for piece in ("decision", "put", "usermod"))
        flags = tuple(sorted(name for name in build_defines(env) if re.search(rf"\b{name}\b", text)))
        if flags not in self.built:
            source = os.path.join(self.tmp, f"usermod{len(self.built)}.cpp")
            with open(source, "w") as f:
                f.write(USERMOD_HOST % self.pieces)
            self.built[flags] = source[:-4]
            subprocess.run(["c++", "-std=c++17", "-O1", "-Wall", "-Werror", "-fsanitize=address,undefined",
                            "-fno-sanitize-recover=all", *(f"-D{name}" for name in flags), "-o", self.built[flags], source],
                           check=True)
        out = subprocess.run([self.built[flags], *map(str, args)], capture_output=True, check=True, text=True).stdout
        return [line.split() for line in out.splitlines()]

    def cases(self):
        for key, family in FAMILIES.items():
            table = contract.output_table(family)
            lamp = contract.curve("none" if table is None else f"table-{table}")  # what the lamp's output makes of a frame
            for env in family["fleet_envs"]:
                yield key, family, env, int(family["cfg"]["light.gc.col"] != 1), table, lamp

    def test_put_is_the_usermods_only_pixel_writer(self):
        # The effects are not run here, so nothing else in the file may write a pixel past put().
        self.assertEqual(re.findall(r"setPixelColor\w*", self.source.replace(self.pieces["put"], "")), [])
        self.assertEqual(len(re.findall(r"setPixelColor\w*", self.pieces["put"])), 2)

    def test_the_usermod_takes_the_output_table_for_on_where_the_family_has_one(self):
        for key, family, env, col_on, table, _ in self.cases():
            with self.subTest(family=key, env=env):
                self.assertEqual(self.host(env, "put", col_on)[-1], [str(int(table is not None))])

    def test_a_drawn_value_put_reaches_the_bus_as_the_familys_row_says(self):
        # put() on a strip, called as (i, 0) and as (0, i), and on a matrix; unequal channels.
        n = len(WRITTEN)
        drawn = [[WRITTEN[(i + shift) % n] for shift in range(3)] for i in range(n)]
        calls = [(matrix, x, y) for matrix, x, y in ((0, 5, 0), (0, 0, 7), (1, 3, 2))]
        for key, family, env, col_on, table, lamp in self.cases():
            row = contract.duty(DOC, family["classes"]["squid-usermod"])
            with self.subTest(family=key, env=env):
                lines = self.host(env, "put", col_on, *(v for call in calls for rgb in drawn for v in (*call, *rgb)))[:-1]
                self.assertEqual(len(lines), len(calls) * n)
                for (matrix, x, y), rgb, line in zip((call for call in calls for _ in drawn), drawn * len(calls), lines):
                    writes, index, at_x, at_y, *colour = map(int, line)
                    self.assertEqual((writes, index, at_x, at_y), (1, -1, x, y) if matrix else (1, x + y, -1, -1))
                    self.assertEqual([lamp[v] for v in colour[:3]] + colour[3:], [row[WRITTEN.index(v)] for v in rgb] + [0])

    def test_the_registered_palette_reaches_the_bus_as_the_familys_row_says(self):
        # setup() registers the palette; loop() loads it again when the lamp's switch has turned.
        stops = c_array("kStops")
        for key, family, env, col_on, table, lamp in self.cases():
            row = family["classes"]["squid-usermod"]
            with self.subTest(family=key, env=env):
                first, turned, _ = self.host(env, "palette", col_on)
                self.assertEqual(first[:3], ["1", str(len(self.pieces["effects"].splitlines()) // 2), "TycStation"])
                got = list(map(int, first[3:]))
                self.assertEqual([v if i % 4 == 0 else lamp[v] for i, v in enumerate(got)],
                                 [v if i % 4 == 0 else contract.curve(row["curve"])[v] for i, v in enumerate(stops)])
                self.assertEqual(turned, self.host(env, "palette", 1 - col_on)[0], "loop() follows the switch")


class FleetBuilds(unittest.TestCase):
    def steps(self):
        """The workflow's steps that run the check, each as its lines."""
        blocks = re.split(r"(?m)^      - ", read(os.path.relpath(WORKFLOW, ROOT)).split("\n  build:\n", 1)[1].split("\n  publish:\n")[0])
        return [block.splitlines() for block in blocks if any(line.strip() == CHECK for line in block.splitlines())]

    def test_the_workflows_text_names_the_check_on_both_legs_under_no_switch_and_no_soft_failure(self):
        # A reading of the workflow's text, not a run of it. It holds that the two steps exist, fleet_glorb's (the
        # table at the source) and one classic leg's (fleet_esp32; fleet_gledopto compiles the same show() and has no
        # run of its own), each under its leg's condition and no other, and that neither the steps nor the job carry
        # continue-on-error or `|| true`. It cannot show that the command is reached: a line `exit 0` before it
        # passes here, and so does a tag whose images are all carried, which skips the build job. Only a run shows that.
        steps = self.steps()
        conditions = sorted(line.strip() for step in steps for line in step if line.strip().startswith("if:"))
        self.assertEqual(conditions, ["if: matrix.env == 'fleet_esp32'", "if: matrix.env == 'fleet_glorb'"])
        for step in steps:
            self.assertEqual(sum(line.strip().startswith("if:") for line in step), 1)
            self.assertFalse([line for line in step if "continue-on-error" in line or "|| true" in line])
        build = read(os.path.relpath(WORKFLOW, ROOT)).split("\n  build:\n", 1)[1].split("    steps:\n")[0]
        self.assertEqual(re.findall(r"(?m)^    if: (.*)$", build), ["needs.plan.outputs.images != '[]'"])
        self.assertNotIn("continue-on-error", build)

    def test_the_workflows_paths_name_the_contract_and_its_check(self):
        # Text again: a pull request that changes either file is among the workflow's triggers, as is every main push.
        workflow = read(os.path.relpath(WORKFLOW, ROOT))
        for path in ("fleet/check_colour_contract.py", "fleet/colour-contract.json"):
            # A pull request runs the workflow on these paths; every push to main runs it (no paths filter).
            self.assertEqual(workflow.count(f"      - {path}\n"), 1, path)
        self.assertNotIn("paths", workflow.split("  pull_request:", 1)[0])

    def test_a_setting_or_row_changed_in_the_contract_changes_what_the_configured_source_must_give(self):
        # The driver gets the settings and the rows as arguments; a fault in the contract is caught only if it reaches them.
        other = {"none": ("table-2.8", "source"), "table-2.8": ("none", "nowhere")}
        for key in FAMILIES:
            was = contract.arguments(DOC, key)
            for setting in ("light.gc.col", "light.gc.val", "if.live.no-gc"):
                changed = copy.deepcopy(DOC)
                cfg = changed["families"][key]["cfg"]
                cfg[setting] = not cfg[setting] if isinstance(cfg[setting], bool) else cfg[setting] + 1
                self.assertNotEqual(contract.arguments(changed, key), was, (key, setting))
            for name in ("segment-colour", "realtime", "squid-usermod", *contract.FRAME):
                changed = copy.deepcopy(DOC)
                row = changed["families"][key]["classes"][name]
                row["curve"], row["acts"] = other[row["curve"]]
                try:
                    now = contract.arguments(changed, key)
                except ValueError:  # refused before the driver runs: rows that leave through one show() and differ
                    continue
                self.assertNotEqual(now, was, (key, name))

    def test_every_family_is_run_on_one_kind_of_build(self):
        both = [contract.families_of(DOC, at_source) for at_source in (True, False)]
        self.assertEqual(sorted(both[0] + both[1]), sorted(FAMILIES))
        self.assertTrue(all(both))

@unittest.skipUnless(os.path.exists(DATABASE) and shutil.which("c++"), "needs a built fleet compile database and c++")
class ConfiguredSource(unittest.TestCase):
    def test_the_build_gives_its_families_rows_and_refuses_the_planted_faults(self):
        contract.verify(DATABASE)


class Page(unittest.TestCase):
    def test_the_pages_tables_are_the_contracts(self):
        # The page states no value of its own: its tables are generated (check_colour_contract.py --page).
        page = read("fleet/colour-contract.md")

        def cells(text):
            rows = [[cell.strip() for cell in line.strip().strip("|").split("|")] for line in text.strip().splitlines()]
            return [row for row in rows if not all(set(cell) <= set(":-") for cell in row)]  # without the rule line

        for name, table in contract.tables(DOC).items():
            with self.subTest(table=name):
                start, end = f"<!-- {name}: generated -->", f"<!-- {name}: end -->"
                self.assertEqual(page.count(start), 1)
                self.assertEqual(cells(page.split(start)[1].split(end)[0]), cells(table))


if __name__ == "__main__":
    unittest.main()
