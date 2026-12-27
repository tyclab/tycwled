"""A WLED 16.0.1 controller as its source answers the requests wledlab sends, for tests of whole rollouts.

Each rule names where WLED v16.0.1 has it (wled00/). Only what the tool reads or writes is modelled: /json/info,
/json/cfg, /json/state and /json/eff, the file system (upload, read, the editor's delete), the settings PIN and the
security form, the OTA upload and the restart after it. Config writes default to the fleet partial-config patch;
partial_config=False selects stock omission rules.
"""
import copy
import json
import re
import urllib.error
import urllib.parse
from types import SimpleNamespace

import wledlab

PIN, OTA_PASSWORD = "4872", "0123456789abcdef0123456789abcdef"
DENIED = "<html><body> <h2>Access Denied</h2>Please unlock OTA in security settings!</body> </html>"
BLOCK = 4096  # a littlefs block: a file takes whole blocks

# The segment fields json.cpp's differs() compares (SegmentCopy), and cct, whose setter marks a change itself
# (FX_fcn.cpp setCCT): a write that changes none of them, and no brightness, power or "nl", is no change (stateChanged
# stays false). The name, blend mode and selection are not among them.
DIFFERS = ("cct", "col", "start", "stop", "startY", "stopY", "of", "grp", "spc", "on", "frz", "rev", "mi", "rY", "mY", "tp",
           "set", "si", "m12", "fx", "pal", "bri", "sx", "ix", "c1", "c2", "c3", "o1", "o2", "o3")


def segment(**fields):
    """A segment as json.cpp serializeSegment reports it, on an 8x8 matrix; the default one a restart makes."""
    return {"start": 0, "stop": 8, "startY": 0, "stopY": 8, "grp": 1, "spc": 0, "of": 0, "on": True, "frz": False,
            "bri": 255, "cct": 127, "set": 0, "col": [[255, 160, 0], [0, 0, 0], [0, 0, 0]], "fx": 0, "sx": 128,
            "ix": 128, "pal": 0, "c1": 128, "c2": 128, "c3": 16, "sel": True, "rev": False, "mi": False, "rY": False,
            "mY": False, "tp": False, "o1": False, "o2": False, "o3": False, "si": 0, "m12": 0, "bm": 0} | fields


def merge_fields(before, fields):
    out = copy.deepcopy(before)
    for key, value in fields.items():
        if value is not None:
            out[key] = merge_fields(out.get(key, {}), value) if isinstance(value, dict) else copy.deepcopy(value)
    return out


def config_after(before, body, partial_config=True):
    """Exercised cfg fields; v16.0.1 cfg.cpp:521-534,1073-1076 and 5885-partial-config.patch:32-42."""
    allowed = {key: value for key, value in body.items() if key != "ota" or not before.get("ota", {}).get("lock")}
    out = merge_fields(before, allowed)
    for key in ("mdns", "name", "inv"):  # cfg.cpp:43-58, 33-byte C string buffers.
        value = (body.get("id") or {}).get(key)
        if isinstance(value, str):
            out.setdefault("id", {})[key] = value.encode().split(b"\0", 1)[0][:32].decode("utf-8", "surrogateescape")
        elif key in (body.get("id") or {}):
            if key in before.get("id", {}):
                out["id"][key] = before["id"][key]
            else:
                out["id"].pop(key, None)
    old = before.get("light", {}).get("gc", {"col": 2.2, "bri": 1, "val": 2.2})
    gc = (body.get("light") or {}).get("gc") or {}
    number = lambda key, default: gc[key] if type(gc.get(key)) in (int, float) else default
    value = number("val", old.get("val", 2.2))
    bri = number("bri", value if partial_config and old.get("bri", 1) != 1 else 1)
    col = number("col", value if not partial_config or old.get("col", value) != 1 else 1)
    out.setdefault("light", {})["gc"] = ({"val": value, "bri": value if bri != 1 else 1,
                                          "col": value if col != 1 else 1} if 0.1 <= value <= 3
                                         else {"val": 1, "bri": 1, "col": 1})
    remotes = (body.get("nw") or {}).get("linked_remote")
    if remotes is not None:
        out.setdefault("nw", {})["linked_remote"] = [str(item)[:12] for item in (remotes if isinstance(remotes, list) else [remotes])]
    elif not partial_config:  # cfg.cpp:65-82; the fleet patch keeps an omitted list.
        out.setdefault("nw", {})["linked_remote"] = []
    return out


def segment_fields(state, writes, inactive, default_segment, max_segments=32, untaken=()):
    """json.cpp:72-83,184-191,487; inactive slots survive until the batch-deletion purge."""
    slots = dict(inactive) | {seg["id"]: copy.deepcopy(seg) for seg in state["seg"]}
    size, deleted = max(slots, default=-1) + 1, 0
    for index, request in enumerate(writes):
        sid = request.get("id", index)
        if sid >= max_segments:
            continue
        fields = {key: value for key, value in request.items() if key not in untaken}
        if sid >= size:
            if fields.get("stop", 0) <= 0:
                continue
            sid, size = size, size + 1
            slots[sid] = default_segment() | {"id": sid}
        seg = slots.setdefault(sid, default_segment() | {"id": sid, "stop": 0})
        if fields.get("stop") == 0:
            deleted += seg.get("stop", 0) != 0
            seg["stop"] = 0
            continue
        if "n" not in fields and "n" not in untaken and any(key in fields and fields[key] != seg.get(key) for key in ("start", "stop")):
            seg.pop("n", None)
        previous_bri = seg.get("bri", 255)
        seg.update(copy.deepcopy(fields), id=sid)
        if "bri" in fields:
            seg["bri"] = fields["bri"] or previous_bri
            seg["on"] = fields.get("on", fields["bri"] > 0)
        if "c3" in fields:
            seg["c3"] = max(0, min(31, fields["c3"]))
    if size > 3 and deleted >= size // 2:
        kept = [seg for sid, seg in sorted(slots.items()) if sid == 0 or seg.get("stop", 0) > 0]
        slots = {sid: seg | {"id": sid} for sid, seg in enumerate(kept)}
    state["seg"] = [seg for _, seg in sorted(slots.items()) if seg.get("stop", 0) > seg.get("start", 0)]
    inactive.clear()
    inactive.update({sid: seg for sid, seg in slots.items() if seg.get("stop", 0) <= seg.get("start", 0)})


def recall_fields(state, preset, inactive=None, default_segment=segment, max_segments=32):
    """presets.cpp:196-201 calls json.cpp:378-383,462-489; named segments update, unmentioned ones remain."""
    if "bri" in preset:
        state["on"] = preset["bri"] > 0
        if preset["bri"] > 0:
            state["bri"] = preset["bri"]
    if "on" in preset:
        state["on"] = preset["on"]
    segment_fields(state, preset.get("seg", []), inactive if inactive is not None else {}, default_segment, max_segments)


class Wled16:
    """One controller. `requests` lists what the tool sent, in order: ("GET" | "POST" | "UPLOAD" | "SET" | "OTA", path,
    body). `writers` are other writers (the house controller's rules): each is called with the lamp and the tool's body after
    every /json/state write of the tool's has been answered. `boot_writers` run once on the first request after a
    restart. Faults: `untaken` (segment fields a request's write does not set, while a recalled preset does; "power" for
    the lamp's on/off), `down`, `stays_down` (no return from a restart),
    `stuck_open` (the settings lock does not lock), `refuses_lock` (the security form does not set the OTA lock),
    `update_open` (the OTA page answers whatever the lock reads), `first_boot_cfg` (cfg values a new image writes on
    its first boot), `first_boot_release` and `first_boot_mac` (what the lamp reports after the
    OTA), `boots_old` (the old image boots again), `restart_seconds` (how long it takes to come back), `cfg_drops`
    (top-level cfg keys a /json/cfg body does not set)."""

    def __init__(self, presets, vid=2611300, release="ESP32", mac="00005e005301", pin=PIN, ota_lock=True,
                 fs_total=240 * BLOCK, files=None, effects=None, partial_config=True):
        self.partial_config = partial_config
        self.ver, self.vid, self.release, self.mac, self.uptime = "16.0.1", vid, release, mac, 5000
        self.pin, self.ota_lock, self.ota_password = pin, ota_lock, OTA_PASSWORD
        self.correct_pin = not pin  # wled.h: correctPIN is true when no PIN is set
        self.fs_total = fs_total
        self.files = {"/presets.json": json.dumps(presets, separators=(",", ":")).encode()} | (files or {})
        self.cfg = {"vid": vid, "id": {"name": "TycMoon"}, "nw": {"espnow": True, "linked_remote": []},
                    "def": {"ps": 0, "on": False, "bri": 255}, "light": {"gc": {"col": 2.2, "bri": 1, "val": 2.2}},
                    "ota": {"lock": ota_lock, "lock-wifi": ota_lock, "aota": False, "same-subnet": True},
                    "um": {"AudioReactive": {"enabled": True}, "Syslog": {"port": 1515}}}
        self.eff = effects or ["Solid", "Blink", "Breathe"]
        self.bri, self.bri_last, self.transition = 200, 200, 7
        self.segs = [segment()]
        self.preset, self.playlist, self.entries, self.entry, self.queued = 0, -1, [], -1, 0
        self.live_stream, self.down, self.stays_down, self.stuck_open = False, False, False, False
        self.untaken, self.first_boot_cfg, self.refuses_lock, self.update_open = set(), {}, False, False
        self.first_boot_release = self.first_boot_mac = None
        self.boots_old, self.restart_seconds, self.cfg_drops = False, 0, set()
        self.gamma = None  # /json/info "gamma": "source-0.14.4" on a GLORB build with the colour gamma on the source
        self.requests, self.writers, self.boot_writers, self.pending_boot = [], [], [], False
        self.watchers = []  # called with each request of the tool's as it arrives: a clock that moves with them

    # ------------------------------------------------------------------ what the tool calls
    def get(self, host, path):
        self.arrive("GET", path)
        if path == "/json/info":
            return self.info()
        if path == "/json/cfg":
            return json.loads(json.dumps(self.cfg, ensure_ascii=False).encode("utf-8", "surrogateescape"))
        if path == "/json/eff":
            return list(self.eff)
        if path.startswith("/edit?"):  # wled_server.cpp createEditHandler, func=list: behind the PIN, wsec.json left out
            if self.pin and not self.correct_pin:
                raise urllib.error.HTTPError(f"http://{host}{path}", 401, "Unauthorized", {}, None)
            return [{"name": name[1:], "type": "file", "size": len(raw)} for name, raw in self.files.items()
                    if "wsec" not in name]
        return self.state()

    def post(self, host, path, body):
        self.arrive("POST", path, body)
        if path == "/json/cfg":
            if self.pin and not self.correct_pin:  # wled_server.cpp: a cfg body needs the PIN
                raise urllib.error.HTTPError(f"http://{host}{path}", 401, "Unauthorized", {}, None)
            self.cfg = config_after(self.cfg, {k: v for k, v in body.items() if k not in self.cfg_drops}, self.partial_config)
            self.ota_lock = self.cfg["ota"]["lock"]
            return b'{"success":true}'
        self.deserialize_state(copy.deepcopy(body))
        answer = json.dumps(self.state()).encode() if body.get("v") else b'{"success":true}'
        for writer in list(self.writers):
            writer(self, body)
        return answer

    def upload(self, host, name, path, timeout=30):
        with open(path, "rb") as f:
            raw = f.read()
        self.arrive("UPLOAD", name, raw)
        if self.pin and not self.correct_pin:  # wled_server.cpp handleUpload writes nothing without the PIN
            return "Access Denied"
        # handleUpload opens the name with "w": littlefs keeps the old copy's blocks until the new copy is committed at
        # close, and a write that ran out of blocks is never committed (lfs_file_sync of an errored file), so the
        # new bytes need their own room beside the old ones, or the old copy stays.
        if self.blocks(raw) > self.fs_total - self.used():
            return "File Uploaded!"
        self.files[name] = raw
        return "File Uploaded!"

    def readback(self, host, name, timeout=10, attempts=4):
        self.arrive("GET", name)
        if name not in self.files:
            raise FileNotFoundError(name)  # wled_server.cpp onNotFound: HTTP 404, rejected by readback
        return self.files[name]

    def read_file(self, host, name, timeout=10):
        self.arrive("GET", name)
        return self.files.get(name)

    def settings_request(self, host, path, fields=None):
        self.arrive("SET", path, fields)
        if path == "/settings/lock":  # wled_server.cpp SUBPAGE_LOCK
            self.correct_pin = not self.pin or self.stuck_open
            return 200
        if path == "/update":  # wled_server.cpp: 401 while OTA is locked, else the PIN decides
            return 401 if not self.update_open and (self.ota_lock or (self.pin and not self.correct_pin)) else 200
        if path.startswith("/edit?"):  # wled_server.cpp createEditHandler, func=delete
            if self.pin and not self.correct_pin:
                return 401
            name = urllib.parse.parse_qs(path.split("?", 1)[1])["path"][0]
            if name not in self.files:
                return 404
            # The Image effect keeps the GIF it plays open (image_loader.cpp); esp_littlefs refuses to unlink an open
            # file (vfs_littlefs_unlink: EBUSY), and the editor answers "Delete failed".
            if any(seg.get("fx") == wledlab.IMAGE_FX and "/" + seg.get("n", "") == name for seg in self.active()):
                return 500
            del self.files[name]
            return 200
        if path == "/settings/2D":  # set.cpp handleSettingsSet, SUBPAGE_2D
            if self.pin and not self.correct_pin:
                return 401
            if getattr(self, "refuses_2d", False):
                return 500
            if fields is not None and fields.get("SOMP") == "0" and not getattr(self, "ignores_2d", False):
                (self.cfg.get("hw") or {}).get("led", {}).pop("matrix", None)
            return 200
        assert path == "/settings/sec", path
        if fields is None:
            return 401 if self.pin and not self.correct_pin else 200
        if self.pin and not self.correct_pin:  # the PIN page (SUBPAGE_PINREQ, util.cpp checkSettingsPIN)
            self.correct_pin = fields.get("PIN") == self.pin
            return 200 if self.correct_pin else 401
        # set.cpp handleSettingsSet, SUBPAGE_SEC
        pin = fields.get("PIN")
        if pin is not None and (len(pin) == 4 and pin != "0000" or pin == ""):
            self.pin = pin
        allowed = not self.ota_lock
        if "OP" in fields:
            allowed |= self.ota_lock and fields["OP"] == self.ota_password
            if not self.ota_lock and fields["OP"]:
                self.ota_password = fields["OP"]
        if allowed and not ("NO" in fields and self.refuses_lock):
            self.ota_lock = "NO" in fields
            self.cfg["ota"] |= {key: field in fields for key, field in wledlab.OTA_SWITCHES.items()}
        return 200

    def run(self, command, **kwargs):
        """curl's OTA upload (wled_server.cpp /update POST, ota_update.cpp): the image, then a restart into it."""
        self.arrive("OTA", command[-1])
        if self.ota_lock:
            return SimpleNamespace(returncode=0, stdout=DENIED, stderr="")
        path = next(field for field in command if field.startswith("update=@"))[len("update=@"):]
        with open(path, "rb") as f:
            data = f.read()
        if not self.boots_old and b"WLED-VID-v1\0" in data:  # boots_old: the bootloader rejects it, the old one boots
            # build-vid.patch: json.cpp reads the uint32 immediately after the record's 12-byte magic.
            offset = data.index(b"WLED-VID-v1\0") + 12
            self.vid = int.from_bytes(data[offset:offset + 4], "little")
        elif not self.boots_old:  # built before the patch: the compiled VERSION, which these images spell vid=<n>
            self.vid = int(re.search(rb"vid=(\d+)", data).group(1))
        self.release = self.first_boot_release or self.release
        self.mac = self.first_boot_mac or self.mac
        self.cfg = merge_fields(self.cfg, {"vid": self.vid} | self.first_boot_cfg)
        carried = re.search(rb"usermods=([A-Za-z,]*)", data)
        if carried:  # the first boot writes cfg.json anew: a block for each usermod the image carries, no other
            self.cfg["um"] = {name: self.cfg["um"].get(name, {"enabled": True}) for name in carried.group(1).decode().split(",")}
        self.restart()
        return SimpleNamespace(returncode=0, stdout="Update successful!", stderr="")

    def wait_for_restart(self, host, started, timeout):
        return None if self.stays_down or timeout < self.restart_seconds else self.info()

    def live(self, host, seconds):
        seg = self.active()[0] if self.active() else {}
        raw = self.files.get("/" + seg.get("n", ""), b"")
        moving = self.bri and seg.get("fx") == wledlab.IMAGE_FX and wledlab.gif_frames(raw) > 1
        return [(i / 10, [f"{i if moving else 0:06x}"]) for i in range(10)]

    # ------------------------------------------------------------------ the controller
    def arrive(self, method, path, body=None):
        if self.down or (self.stays_down and self.uptime < 60):
            raise urllib.error.URLError("no route to host")
        self.requests.append((method, path, copy.deepcopy(body)))
        for watcher in list(self.watchers):
            watcher(self, method, path, body)
        if self.pending_boot:
            self.pending_boot = False
            for writer in self.boot_writers:
                writer(self)
        self.loop()

    def info(self):
        return {"ver": self.ver, "vid": self.vid, "release": self.release, "mac": self.mac, "uptime": self.uptime,
                "live": self.live_stream, "leds": {"count": 64}, "cpalcount": 0, **({"gamma": self.gamma} if self.gamma else {}),
                "fs": {"u": self.used() // 1000, "t": self.fs_total // 1000}}

    def blocks(self, raw):
        """The bytes of the blocks a file takes: littlefs's CTZ skip-list keeps ctz(i) + 1 pointers in block i
        (lfs.c lfs_ctz_index, for the file's last byte)."""
        if not raw:
            return 0
        off, room = len(raw) - 1, BLOCK - 8
        i = off // room
        if i:
            i = (off - 4 * (bin(i - 1).count("1") + 2)) // room
        return (i + 1) * BLOCK

    def used(self):
        return sum(self.blocks(raw) for raw in self.files.values())

    def active(self):
        return [seg | {"id": n} for n, seg in enumerate(self.segs) if seg["stop"] > seg["start"]]

    def state(self):
        """json.cpp serializeState: "on" is bri > 0, "bri" the last brightness; a segment without a name has no "n"."""
        segs = [{"id": seg["id"]} | {k: v for k, v in seg.items() if k != "id" and (k != "n" or v)}
                for seg in self.active()]
        return copy.deepcopy({"on": self.bri > 0, "bri": self.bri_last, "transition": self.transition,
                              "ps": self.preset if self.preset > 0 else -1, "pl": self.playlist, "ledmap": 0,
                              "nl": {"on": False, "dur": 60, "mode": 1, "tbri": 0, "rem": -1}, "mainseg": 0,
                              "seg": segs})

    def write(self, body):
        """Another writer's /json/state request (not the tool's)."""
        self.deserialize_state(copy.deepcopy(body))

    def toggle(self):  # led.cpp toggleOnOff
        if self.bri == 0:
            self.bri = self.bri_last
        else:
            self.bri_last, self.bri = self.bri, 0

    def deserialize_state(self, body, preset_id=0):
        """json.cpp deserializeState."""
        bri = self.bri
        if isinstance(body.get("bri"), int) and body["bri"] >= 0:
            self.bri = body["bri"]
        changed = self.bri != bri
        if (not body.get("on", self.bri > 0)) != (not self.bri) and ("power" not in self.untaken or preset_id):
            self.toggle()
            changed = True
        if "transition" in body and (not preset_id or self.playlist < 0):
            self.transition = body["transition"]
        changed |= "nl" in body
        deleted = 0
        for it, elem in enumerate(body.get("seg", [])):
            updated = self.deserialize_segment(elem, it, preset_id)
            changed |= updated
            deleted += updated and elem.get("stop") == 0
        if len(self.segs) > 3 and deleted >= len(self.segs) // 2:
            self.segs = self.segs[:1] + [seg for seg in self.segs[1:] if seg["stop"] > 0]
        if body.get("rb"):
            self.restart()
            return
        keep = 0
        if body.get("pd") is not None and changed:
            self.preset = keep = body["pd"]
        elif "ps" in body:
            ps = body["ps"]
            if isinstance(ps, int) and 0 < ps < 251 and ps != self.preset:
                self.unload_playlist()  # presets.cpp applyPreset: loaded later, in the loop
                self.queued = ps
                return
        if "playlist" in body:
            self.load_playlist(body["playlist"], preset_id)
        if changed:  # led.cpp stateUpdated
            self.preset = 0
            if self.bri:
                self.bri_last = self.bri
        if keep:
            self.preset = keep

    def deserialize_segment(self, elem, it, preset_id):
        """json.cpp deserializeSegment; returns whether the segment differs afterwards (or ended)."""
        sid, stop = elem.get("id", it), elem.get("stop", -1)
        if sid >= 32:
            return False
        if sid >= len(self.segs):
            if stop <= 0:
                return False
            self.segs.append(segment())
            sid = len(self.segs) - 1
        seg, untaken = self.segs[sid], set() if preset_id else self.untaken
        before = {key: copy.deepcopy(seg.get(key)) for key in DIFFERS}
        start = elem.get("start", seg["start"])
        if stop < 0:
            stop = start + elem["len"] if elem.get("len", 0) > 0 else seg["stop"]
        if "n" in elem and "n" not in untaken:
            seg["n"] = elem["n"]
        elif (start, stop) != (seg["start"], seg["stop"]):
            seg.pop("n", None)
        bounds = (start, stop, elem.get("startY", seg["startY"]), elem.get("stopY", seg["stopY"]))
        if bounds != (seg["start"], seg["stop"], seg["startY"], seg["stopY"]):
            if stop <= start:  # FX_fcn.cpp setGeometry disables the segment; GET lists it no more
                seg["stop"] = 0
                return True
            seg.update(start=bounds[0], stop=bounds[1], startY=bounds[2], stopY=bounds[3])
        for key in ("grp", "spc", "of", "si", "m12", "set", "cct", "bm", "sx", "ix", "pal", "c1", "c2",
                    "sel", "rev", "mi", "rY", "mY", "tp", "o1", "o2", "o3", "frz", "on", "col"):
            if key in elem and key not in untaken:
                seg[key] = copy.deepcopy(elem[key])
        if "c3" in elem:
            seg["c3"] = max(0, min(31, elem["c3"]))
        if "bri" in elem and "bri" not in untaken:
            if elem["bri"] > 0:
                seg["bri"] = elem["bri"]
            if "on" not in elem:
                seg["on"] = elem["bri"] > 0
        if "fx" in elem and "fx" not in untaken:
            if not preset_id and self.playlist >= 0:
                self.unload_playlist()
            seg["fx"] = elem["fx"]
        return any(seg.get(key) != before[key] for key in DIFFERS)

    def apply_preset(self, ps):
        """presets.cpp handlePresets: the preset applied as a state body of its own, then reported as current."""
        preset = json.loads(self.files["/presets.json"]).get(str(ps))
        if preset is None:
            return
        preset = copy.deepcopy(preset)
        counts = any(key in preset for key in ("seg", "on", "bri", "nl", "ps", "playlist"))
        preset.pop("ps", None)
        self.deserialize_state(preset, preset_id=ps)
        if counts:
            self.preset = ps

    def load_playlist(self, playlist, preset_id):  # playlist.cpp loadPlaylist: a playlist sent whole is playlist 0
        self.unload_playlist()
        if playlist.get("ps"):
            self.playlist, self.entries, self.entry = preset_id, list(playlist["ps"]), -1

    def step(self):
        """The playlist's next entry, as its duration runs out (playlist.cpp handlePlaylist: applyPresetFromPlaylist,
        which does not unload it)."""
        self.entry = (self.entry + 1) % len(self.entries)
        self.apply_preset(self.entries[self.entry])

    def unload_playlist(self):
        self.playlist, self.entries, self.entry = -1, [], -1

    def loop(self):
        """wled.cpp loop: a queued preset is applied, and a playlist starts its first entry while the lamp is lit."""
        while True:
            if self.queued:
                ps, self.queued = self.queued, 0
                self.apply_preset(ps)
            elif self.playlist >= 0 and self.entry < 0 and self.bri:
                self.entry = 0
                self.apply_preset(self.entries[0])  # playlist.cpp handlePlaylist: an entry does not end the playlist
            else:
                return

    def restart(self):
        """wled.cpp: the boot state from cfg "def", the default segment, no preset, the PIN asked again."""
        boot = self.cfg["def"]
        self.uptime, self.correct_pin = 5, not self.pin
        self.bri, self.bri_last = (boot["bri"], boot["bri"]) if boot["on"] else (0, boot["bri"])
        self.segs, self.preset = [segment()], 0
        self.unload_playlist()
        self.queued = boot["ps"]
        self.pending_boot = True
