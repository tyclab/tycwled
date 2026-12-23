#!/usr/bin/env python3
"""The GLORB ledger: one row per factory preset, one column per layer (glorb/LEDGER.md).

Usage: glorb/ledger.py            write glorb/LEDGER.md
       glorb/ledger.py --check    exit 1 if the page is stale

Inputs: factory-0.14.4-GLORB.1.3/presets.json (the rows and what each preset sets),
usermod/glorb_fx/glorb_fx.cpp (the slider labels and which effects have a sound option), deviations.json
(what the port does differently on purpose) and viewings.json (cells a dated side-by-side viewing by the
operator settled). A cell holds only a value of its column's list; anything else stops the generator.
"""
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PRESETS = HERE / "factory-0.14.4-GLORB.1.3" / "presets.json"
SOURCE = HERE / "usermod" / "glorb_fx" / "glorb_fx.cpp"
DEVIATIONS = HERE / "deviations.json"
VIEWINGS = HERE / "viewings.json"
PAGE = HERE / "LEDGER.md"

LAYERS = ("effect code", "engine and timing", "colour and output", "sound")
EYE = "operator's eye"
COLUMNS = LAYERS + (EYE,)
DATE = r"\d{4}-\d{2}-\d{2}"
DEV_ID = r"[a-z0-9][a-z0-9-]*"
KNOWN = rf"known difference: {DEV_ID}(, {DEV_ID})*"
SEEN = rf"seen side by side {DATE}"
ALLOWED = {
    "effect code": ("unchecked", KNOWN),
    "engine and timing": ("unchecked", SEEN, KNOWN),
    "colour and output": ("unchecked", SEEN, KNOWN),
    "sound": ("no sound input", "unchecked", SEEN, KNOWN),
    EYE: ("unchecked", rf"accepted {DATE} \([^|()]+\)", rf"off {DATE}: [^|]+"),
}
# what a viewing may write: never effect code, never "unchecked", never a deviation
VIEWED = {column: ALLOWED[column][1:2] if column != EYE else ALLOWED[EYE][1:] for column in COLUMNS[1:]}
VIEWED["sound"] = (SEEN,)
SETTINGS = ("sx", "ix", "c1", "c2", "c3", "o1")  # the order of the labels in a WLED effect string
SOUND_OPTION = "Sound Reactive"
DEVIATION_KEYS = ("id", "layer", "presets", "differs", "where", "since", "decision", "original")


class Invalid(Exception):
    pass


def require(condition, message):
    if not condition:
        raise Invalid(message)


def effects():
    """name -> the labels of its sliders and options, from the usermod's effect strings."""
    found = re.findall(r'_data_FX_MODE_GLORB_\w+\[\] PROGMEM = "([^@"]+)@([^;"]*);', SOURCE.read_text())
    require(found, f"{SOURCE.name}: no effect strings")
    return {name: labels.split(",") for name, labels in found}


def factory_presets(labels):
    rows = []
    for slot, preset in json.loads(PRESETS.read_text()).items():
        if not preset.get("n"):
            continue
        segment = preset["seg"][0]
        effect, _, palette = preset["n"].partition(" - ")
        require(effect in labels, f"preset {slot}: {effect!r} is no effect of {SOURCE.name}")
        sets = [f"{label} {str(segment[key]).lower()}" for key, label in zip(SETTINGS, labels[effect]) if label]
        rows.append({"slot": int(slot), "name": preset["n"], "effect": effect,
                     "palette": f"{palette} ({segment['pal']})", "sets": sets,
                     "sound_option": SOUND_OPTION in labels[effect]})
    return sorted(rows, key=lambda row: row["slot"])


def checked_deviations(entries, slots):
    seen = set()
    for entry in entries:
        name = entry.get("id") if isinstance(entry, dict) else None
        require(isinstance(entry, dict) and tuple(entry) == DEVIATION_KEYS,
                f"deviations: {name!r}: the keys are {', '.join(DEVIATION_KEYS)}")
        require(re.fullmatch(DEV_ID, entry["id"]) and entry["id"] not in seen, f"deviations: id {name!r}")
        seen.add(entry["id"])
        require(entry["layer"] in LAYERS, f"deviations: {name}: layer is none of {', '.join(LAYERS)}")
        require(entry["presets"] == "all" or (isinstance(entry["presets"], list) and entry["presets"]
                                              and set(entry["presets"]) <= slots),
                f"deviations: {name}: presets is \"all\" or a list of factory preset slots")
        require(re.fullmatch(rf"[0-9a-f]{{7,40}}, {DATE}", entry["since"]),
                f"deviations: {name}: since is \"<commit>, <YYYY-MM-DD>\"")
        for key in ("differs", "where", "decision", "original"):
            require(isinstance(entry[key], str) and entry[key].strip() and "|" not in entry[key]
                    and "\n" not in entry[key], f"deviations: {name}: {key} is one line of text without \"|\"")
    return entries


def checked_viewings(entries, rows):
    by_slot = {row["slot"]: row for row in rows}
    out = {}
    for entry in entries:
        require(isinstance(entry, dict) and tuple(entry) == ("preset", "column", "value"),
                "viewings: an entry has preset, column and value")
        slot, column, value = entry["preset"], entry["column"], entry["value"]
        require(slot in by_slot and column in VIEWED and (slot, column) not in out,
                f"viewings: preset {slot!r} / {column!r} is no cell a viewing fills, or is there twice")
        require(column != "sound" or by_slot[slot]["sound_option"],
                f"viewings: preset {slot} has no sound option; its sound cell is not a viewing's")
        require(isinstance(value, str) and any(re.fullmatch(pattern, value) for pattern in VIEWED[column]),
                f"viewings: preset {slot}, {column}: {value!r} is none of the dated values")
        out[slot, column] = value
    return out


def build(deviations=None, viewings=None):
    rows = factory_presets(effects())
    slots = {row["slot"] for row in rows}
    deviations = checked_deviations(json.loads(DEVIATIONS.read_text()) if deviations is None else deviations, slots)
    viewed = checked_viewings(json.loads(VIEWINGS.read_text()) if viewings is None else viewings, rows)
    for row in rows:
        row["cells"] = {}
        for column in COLUMNS:
            known = [d["id"] for d in deviations
                     if d["layer"] == column and (d["presets"] == "all" or row["slot"] in d["presets"])]
            if (row["slot"], column) in viewed:
                cell = viewed[row["slot"], column]
            elif known:
                cell = "known difference: " + ", ".join(known)
            else:
                cell = "no sound input" if column == "sound" and not row["sound_option"] else "unchecked"
            require(any(re.fullmatch(pattern, cell) for pattern in ALLOWED[column]),
                    f"preset {row['slot']}, {column}: {cell!r} is none of the allowed values")
            row["cells"][column] = cell
    return {"rows": rows, "deviations": deviations}


def table(head, body):
    """A table as the repository's Markdown formatter writes it: every column padded to its widest cell."""
    widths = [max(3, *(len(line[i]) for line in [head] + body)) for i in range(len(head))]
    lines = [head, ["-" * width for width in widths]] + body
    return ["| " + " | ".join(cell.ljust(width) for cell, width in zip(line, widths)) + " |" for line in lines]


def render(data):
    rows, deviations = data["rows"], data["deviations"]
    eye = [row["cells"][EYE] for row in rows]
    unchecked = eye.count("unchecked")
    off = sum(not re.fullmatch(ALLOWED[EYE][1], cell) for cell in eye) - unchecked
    unruled = [d["id"] for d in deviations if not d["decision"].startswith("operator")]
    done = "yes" if not unchecked and not off and not unruled else "no: " + "; ".join(filter(None, [
        f"{unchecked} presets are `unchecked` in the operator's eye" if unchecked else "",
        f"{off} presets are `off` in the operator's eye" if off else "",
        f"{len(unruled)} deviations have no ruling of his ({', '.join(unruled)})" if unruled else ""]))
    out = [
        "# GLORB ledger",
        "",
        "Generated by `glorb/ledger.py`; `make test` fails when this page is stale, a factory preset has no row or a cell",
        "holds another value. One row per factory preset of GLORB.1.3 (`factory-0.14.4-GLORB.1.3/presets.json`), one",
        "column per layer. A result for one layer says nothing about another layer or about the lamp.",
        "",
        f"**Done: {done}.** The port is done when every cell of the last column is `accepted` and every `known difference`",
        "is a deviation the operator has ruled on.",
        "",
    ]
    out += table(["Column", "Reference", "Values"], [
        ["effect code", "the factory's machine code", "`unchecked`, `known difference: <id>`"],
        ["engine and timing", "a GLORB on the factory firmware, side by side",
         "`unchecked`, `seen side by side <date>`, `known difference: <id>`"],
        ["colour and output", "the same", "the same three"],
        ["sound", "the same", "`no sound input`, or the same three"],
        [EYE, "the operator, in front of both lamps",
         "`unchecked`, `accepted <date> (<clip>)`, `off <date>: <his words>`"],
    ])
    out += [
        "",
        "No result of a comparison with the factory's effect routines is stored in this repository, so no effect code",
        "cell reads a match. `no sound input`: the effect has no Sound Reactive option. Every factory preset has the",
        "option off; for the two effects that have it a viewing with the option switched on fills the cell.",
        "",
        "## Ledger",
        "",
    ]
    out += table(["slot", "preset"] + list(COLUMNS),
                 [[str(row["slot"]), row["name"]] + [row["cells"][column] for column in COLUMNS] for row in rows])
    out += ["", "## Deliberate differences from the original", "",
            "From `deviations.json`. A difference with no recorded word of the operator's says so.", ""]
    out += table(["id", "layer", "presets", "what differs", "where", "since", "whose decision",
                  "how to get the original behaviour"],
                 [[d["id"], d["layer"], "all" if d["presets"] == "all" else ", ".join(map(str, d["presets"])),
                   d["differs"], d["where"], d["since"], d["decision"], d["original"]] for d in deviations])
    out += ["", "## What each factory preset sets", "",
            "For the viewer in front of the lamps: the effect, its palette and its settings under the usermod's slider",
            "names. No public footage that names a GLORB effect was found.", ""]
    out += table(["slot", "effect", "palette", "settings"],
                 [[str(row["slot"]), row["effect"], row["palette"], ", ".join(row["sets"])] for row in rows])
    return "\n".join(out) + "\n"


def main(argv):
    try:
        text = render(build())
    except (Invalid, OSError, ValueError, KeyError, TypeError) as error:
        print(f"ledger: {error}", file=sys.stderr)
        return 1
    if argv == ["--check"]:
        if not PAGE.is_file() or PAGE.read_text() != text:
            print("ledger: glorb/LEDGER.md is not what glorb/ledger.py writes", file=sys.stderr)
            return 1
        return 0
    if argv:
        print(__doc__, file=sys.stderr)
        return 2
    PAGE.write_text(text)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
