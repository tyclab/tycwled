#!/usr/bin/env python3
"""Check the configured serializeConfig() keys and settings revision before a fleet release.

wledlab.cfg_drift compares /json/cfg across a flash. This catches schema changes in the core serializer,
not changes in values, runtime conditions or usermod code. The comparison on the lamp still matters.
"""
import argparse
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

WRITE = re.compile(
    r'(\w+)\s*=\s*(\w+)\s*\.\s*createNested(Object|Array)\s*\(\s*(?:"([^"]+)")?\s*\)'
    r'|(\w+)\s*\[\s*"([^"]+)"\s*\]'
    r'|(\w+)\s*\.\s*add\s*\(([^;]+)\)\s*;'
)


def schema(source):
    body = engine.function(source, "serializeConfig")
    names = {re.search(r"JsonObject\s+(\w+)", body)[1]: ""}
    fields, revision = {"": set()}, []
    writes = WRITE.findall(body)
    if sum(bool(var) for var, *_ in writes) != len(re.findall(r"\.\s*createNested(?:Array|Object)\s*\(", body)):
        raise ValueError("Unrecognised nested /json/cfg field")
    for var, parent, kind, key, obj, prop, array, value in writes:
        if array:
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
            if kind == "Object":
                fields[path] = set()
    fields[""].discard("vid")
    return fields, revision


def check(source, env):
    actual, revision = schema(source)
    expected = {path: set(keys.split()) for path, keys in FIELDS.items()}
    if env == "fleet_gledopto":
        expected[""].add("eth")
        expected["eth"] = {"type", "pin[]"}
    errors = [] if revision == [1, 0] else [f"rev changed to {revision}"]
    for path in sorted(actual.keys() | expected.keys()):
        if actual.get(path) != expected.get(path):
            old = sorted(expected[path]) if path in expected else "<absent>"
            new = sorted(actual[path]) if path in actual else "<absent>"
            errors.append(f"{path or '<root>'}: expected {old}, got {new}")
    if errors:
        raise ValueError("Review /json/cfg drift before flashing:\n" + "\n".join(errors))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database")
    parser.add_argument("env", choices=("fleet_esp32", "fleet_glorb", "fleet_gledopto"))
    args = parser.parse_args()
    check(engine.preprocess(args.database, "cfg.cpp"), args.env)
    print(f"{args.env}: serializeConfig fields and revision match")
