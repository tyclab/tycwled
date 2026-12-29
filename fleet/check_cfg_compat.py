#!/usr/bin/env python3
"""Check the configured serializeConfig() keys and settings revision, the keys of /wsec.json and the stored settings
versions WLED compares with, before a fleet release.

wledlab.cfg_drift compares /json/cfg across a flash. This catches schema changes in the core serializer,
not changes in values, runtime conditions or usermod code. The comparison on the lamp still matters.
/wsec.json (Wi-Fi, AP, MQTT and OTA secrets, the settings PIN) is not in /json/cfg: a key the new release writes or
reads under another name costs the lamp its Wi-Fi password at the first boot, and it does not come back to be compared.
"""
import argparse
from collections import Counter
import re

import check_glorb_engine as engine


# WLED 16.1.0, preprocessed with the fleet builds' flags. [] marks an array. A path names an object
# or an element of an array of objects. The build stamp changes on every release.
FIELDS = {
    "": "rev[] id nw ap wifi hw light def if ol timers ota um",
    "id": "mdns name inv sui",
    "nw": "espnow linked_remote[] ins[] dns[]",
    "nw.ins[]": "ssid pskl bssid ip[] gw[] sn[]",
    "ap": "ssid pskl chan hide behav ip[]",
    "wifi": "sleep phy txpwr",
    "hw": "led com[] btn ir relay baud if",
    "hw.led": "total maxpwr cct cr ic cb fps rgbwm matrix ins[]",
    "hw.led.matrix": "mpc panels[]",
    "hw.led.matrix.panels[]": "b r v s x y h w",
    "hw.led.ins[]": "start len pin[] order rev skip type ref rgbwm freq maxpwr ledma drv text",
    "hw.com[]": "start len order",
    "hw.btn": "max pull ins[] tt mqtt",
    "hw.btn.ins[]": "type pin[] macros[]",
    "hw.ir": "pin type sel",
    "hw.relay": "pin rev odrain",
    "hw.if": "i2c-pin[] spi-pin[]",
    "light": "scale-bri pal-mode aseg gc tr nl",
    "light.gc": "bri col val",
    "light.tr": "dur rpc hrp",
    "light.nl": "mode dur tbri macro",
    "def": "ps on bri",
    "if": "sync nodes live va mqtt hue ntp",
    "if.sync": "port0 port1 espnow recv send",
    "if.sync.recv": "bri col fx pal grp seg sb",
    "if.sync.send": "en dir btn va hue grp ret",
    "if.nodes": "list bcast",
    "if.live": "en mso rlm port mc dmx timeout maxbri no-gc offset",
    "if.live.dmx": "uni seqskip e131prio addr dss mode inputRxPin inputTxPin inputEnablePin dmxInputPort",
    "if.va": "alexa macros[] p",
    "if.mqtt": "en broker port user pskl cid rtn topics",
    "if.mqtt.topics": "device group",
    "if.hue": "en id iv recv ip[]",
    "if.hue.recv": "on bri col",
    "if.ntp": "en host tz offset ampm ln lt",
    "ol": "clock cntdwn min max o12pix o5m osec osb",
    "timers": "cntdwn ins[]",
    "timers.cntdwn": "goal[] macro",
    "timers.ins[]": "en hour min macro dow start end",
    "timers.ins[].start": "mon day",
    "timers.ins[].end": "mon day",
    "ota": "lock lock-wifi pskl aota same-subnet",
    "um": "",
}

# /wsec.json as serializeConfigSec() writes it, and the keys deserializeConfigSec() reads: WLED 16.1.0 with
# cfg-persist-race.patch, which keeps ota.same-subnet there too.
SEC_FIELDS = {
    "": "nw ap if pin ota",
    "nw": "ins[]",
    "nw.ins[]": "psk",
    "ap": "psk",
    "if": "mqtt hue",
    "if.mqtt": "psk",
    "if.hue": "key",
    "ota": "pwd lock lock-wifi aota same-subnet",
}
SEC_READS = "nw ins psk ap psk if mqtt psk hue key pin ota pwd lock lock-wifi aota same-subnet"
# A key written F("key"), as the fleet patches still write theirs, and what the preprocessor makes of it.
FLASH = re.compile(r'\(\s*\(\s*reinterpret_cast\s*<\s*const\s+__FlashStringHelper\s*\*\s*>\s*\(\s*\(\s*("[^"]*")\s*\)\s*\)\s*\)\s*\)'
                   r'|\bF\(\s*("[^"]*")\s*\)')

# The comparisons of the stored settings version ("vid") in cfg.cpp, WLED 16.1.0: one migration, of timers saved
# before 16.0. fleet/build.sh stamps the build day as VERSION, so a lamp's stored version is the day its image was
# built, not the age of the code that wrote its settings: a migration a later release keys on its own version is
# skipped on every lamp whose image was built after that date. A new comparison needs a look before the flash.
VID_COMPARISONS = {("<", "2605010")}
VID = re.compile(r"\bvid\s*(<=|>=|==|!=|<|>)\s*(\w+)|(\w+)\s*(<=|>=|==|!=|<|>)\s*vid\b")

# These arrays are serialized with one explicit add per slot. Other lengths depend on runtime data.
FIXED_SLOTS = {
    "ap.ip[]": 4, "hw.btn.ins[].pin[]": 1, "hw.btn.ins[].macros[]": 3,
    "hw.if.i2c-pin[]": 2, "hw.if.spi-pin[]": 3, "if.va.macros[]": 2, "timers.cntdwn.goal[]": 6,
}

WRITE = re.compile(
    r'(\w+)\s*=\s*(\w+)\s*\.\s*createNested(Object|Array)\s*\(\s*(?:"([^"]+)")?\s*\)'
    r'|(\w+)\s*\[\s*"([^"]+)"\s*\]'
    r'|(\w+)\s*\.\s*add\s*\(([^;]+)\)\s*;'
)


def schema(source, writer="serializeConfig"):
    body = engine.function(source, writer)
    names = {re.search(r"JsonObject\s+(\w+)", body)[1]: ""}
    objects = set(re.findall(r"JsonObject\s+(\w+)", body))
    for obj, key in re.findall(r'(\w+)\s*\[\s*([^\]]+)\]\s*=(?!=)', body):
        if obj in objects and not re.fullmatch(r'"[^"]+"', key.strip()):
            raise ValueError(f"Review /json/cfg drift: dynamic key {obj}[{key}]")
    slots = Counter()
    fields, revision = {"": set()}, []
    writes = WRITE.findall(body)
    if sum(bool(var) for var, *_ in writes) != len(re.findall(r"\.\s*createNested(?:Array|Object)\s*\(", body)):
        raise ValueError("Unrecognised nested /json/cfg field")
    for var, parent, kind, key, obj, prop, array, value in writes:
        if array:
            slots[names[array]] += 1
            if names[array] == "rev[]":
                revision.append(int(value))
        elif obj:
            fields[names[obj]].add(prop)
        else:
            path = names[parent]
            if key:
                key += "[]" if kind == "Array" else ""
                fields[path].add(key)
                path = f"{path}.{key}" if path else key
            names[var] = path
            if path in FIXED_SLOTS:
                slots[path] = 0
            if kind == "Object":
                fields[path] = set()
    fields[""].discard("vid")
    for path, count in slots.items():
        if path in FIXED_SLOTS and count != FIXED_SLOTS[path]:
            raise ValueError(f"Review /json/cfg drift: {path} has {count} writes, expected {FIXED_SLOTS[path]}")
    return fields, revision


def plain(source):
    """The source with every F("key") as the key itself."""
    return FLASH.sub(lambda match: match[1] or match[2], source)


def check(source, env):
    source = plain(source)
    actual, revision = schema(source)
    expected = {path: set(keys.split()) for path, keys in FIELDS.items()}
    if env == "fleet_gledopto":
        expected[""].add("eth")
        expected["eth"] = {"type", "pin[]"}
    errors = [] if revision == [1, 0] else [f"rev changed to {revision}"]
    errors += differences(actual, expected)
    secrets, _ = schema(source, "serializeConfigSec")
    errors += differences(secrets, {path: set(keys.split()) for path, keys in SEC_FIELDS.items()}, "wsec.json ")
    reads = Counter(re.findall(r'\[\s*"([^"]+)"\s*\]', engine.function(source, "deserializeConfigSec")))
    if reads != Counter(SEC_READS.split()):
        errors.append(f"wsec.json reads: expected {sorted(SEC_READS.split())}, got {sorted(reads.elements())}")
    compared = {(op, value) if op else (flip, other) for op, value, other, flip in VID.findall(source)}
    if compared != VID_COMPARISONS:
        errors.append(f"settings version comparisons: expected {sorted(VID_COMPARISONS)}, got {sorted(compared)}")
    if errors:
        raise ValueError("Review /json/cfg and /wsec.json drift before flashing:\n" + "\n".join(errors))


def differences(actual, expected, label=""):
    errors = []
    for path in sorted(actual.keys() | expected.keys()):
        if actual.get(path) != expected.get(path):
            old = sorted(expected[path]) if path in expected else "<absent>"
            new = sorted(actual[path]) if path in actual else "<absent>"
            errors.append(f"{label}{path or '<root>'}: expected {old}, got {new}")
    return errors


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database")
    parser.add_argument("env", choices=("fleet_esp32", "fleet_glorb", "fleet_gledopto"))
    args = parser.parse_args()
    check(engine.preprocess(args.database, "cfg.cpp"), args.env)
    print(f"{args.env}: serializeConfig fields and revision, wsec.json keys and settings version comparisons match")
