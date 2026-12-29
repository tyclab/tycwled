#!/usr/bin/env python3
"""wledlab — capture WLED liveview, compare software estimates and manage lamp content.

Stdlib only. Captures the binary liveview over /ws on both WLED 0.14 and 16
(HTTP /json/live is the fallback for builds without it). All metrics operate on the *logical* frame
(raster cells as the effect engine sees them). `check-ledmap` compares ABL estimates
and checks a file byte marker; it does not observe the physical mapping.

Subcommands
  capture          record liveview frames from one lamp to a JSON file
  analyse          fingerprint a capture (raster structure, wavelength,
                   drift, hue range/cycle, brightness statistics)
  compare          capture two lamps simultaneously and print metrics side by side
  calibrate-speed  iteratively set the target's `sx` until its stripe drift
                   matches the reference (rate ∝ 10+sx on frame-bound effects)
  check-ledmap     compare target/reference white-fill ABL estimates and check
                   that the target file contains the byte marker `"map":[`
                   (a GLORB that fills all 120 bus positions instead of its 80
                   mapped cells gives an estimate ratio near 1.5)
  push-frame       push one identical frame to both lamps (per-LED JSON API,
                   inverse gamma for a lamp that gamma-corrects that input:
                   0.14, or fleet_glorb while its gc.col is not 1)
  install          upload ledmap / presets / palettes byte-exact, reload, verify
  flash            OTA a firmware image, wait for the reboot, prove cfg and
                   presets came through unchanged and the saved state returned
  secure           set and verify the WLED 16.0.1 settings PIN and OTA locks
  deploy           roll one lamp onto its part of a release bundle (flash when
                   its build differs, install, look put back, locks), marked on
                   the lamp in /tyclamps.json; one JSON line ends every run
  remotes          report the paired ESP-NOW remotes and the last one heard;
                   --link replaces the paired list
  verify           acceptance check: every preset on both lamps, current ratio
                   plus structural criteria from a same-window capture
  rescore          re-run the check's criteria offline over saved captures

Metrics printed by analyse/compare: bri_* from all lit cells (0-255, liveview
is pre-brightness), sat/hue from cells above 20 % brightness (black has no
hue), hue_spread = mean angular deviation across the raster per frame,
raster_r2 = variance explained by the best sinusoid per cell ordering (1.0 =
pure wave; may exceed 1 on sparse rows), wavelength = that sinusoid's period
in cells (snaps to whole stripes per ring on short rows — trust
stripe_period, the autocorrelation peak along the full middle rows, when
they disagree), drift in cells/s (sign = direction), hue_cycle_autocorr =
(lag s, correlation) peaks of the mean hue as a unit vector, i.e. candidate
colour-cycle periods, activity = mean brightness change per lit cell per
second (speed of any effect, including plasma and sparkle; compare ratios),
activity_rel = the same divided by mean brightness (activity scales with bri).

Recorded knowledge (GLORB, WLED 16.0.1):
  * WLED 16 validates ledmap.json as JSON, then scans the raw bytes for
    `"map":[` to read the array. A space after the colon silently yields an
    identity mapping. `install` refuses such files.
  * uploads take effect without reboot: /palette*.json reload on upload,
    presets are read from the file on every apply, {"ledmap":0} reloads the map.
    Custom palette IDs count down from 200 (palette0 = 200).
  * {"rmcpal":N} deletes /paletteN.json and reloads the custom palettes; a
    delete through /edit leaves the palette list as it was until a reboot.
  * 16's built-in palettes are stored for an output table of 2.2; use custom
    palettes with the 0.14 stop values instead ("builtin" keeps fleet_glorb's
    table off their stops).
  * Stock Colorwaves' hue triangle sweeps palette index 0-127 only. The GLORB
    fork's does NOT -- it spans the whole palette and advances per row, so the
    port reimplements it rather than compressing a palette to compensate.
  * stock 16 puts its table on every pixel of the finished frame (on a realtime
    stream only while if.live.no-gc is false), 0.14 on colours as they enter:
    fleet_glorb does as 0.14 and takes the factory's light.gc. On a stock 16
    build light.gc = {bri:1,col:1,val:1} gives 0.14's values only where 0.14
    puts no table: what an effect computes from the port's palettes (measured
    on presets 4, 2 and 9: current ratios 1.047, 1.104 and 0.979 against the
    factory lamp; glorb/experiments/2026-08-31-reversing/NOTES.md, section 11). A segment colour, palettes 2-5, a
    user's palette file and a per-LED colour then leave as written, where
    0.14 puts its table on them (written 128: 128 against 37). What each lamp
    family does: fleet/colour-contract.json.
  * liveview load slows frame-bound effects; use long simultaneous windows.
"""
import argparse
import base64
import colorsys
import contextlib
import hashlib
import http.client
import ipaddress
import json
import math
import os
import re
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

W, H = 20, 6  # GLORB raster; overridable via --width/--height


# ----------------------------------------------------------------------------- http
def _retry(fn, attempts=4):
    # an ESP32 drops the odd request; one timeout must not kill a 15-minute gate run
    for i in range(attempts):
        try:
            return fn()
        except (OSError, http.client.HTTPException):  # no connection, a timeout, an answer cut short
            if i == attempts - 1:
                raise
            time.sleep(2)


def get(ip, path, timeout=6):
    return _retry(lambda: json.load(urllib.request.urlopen(f"http://{ip}{path}", timeout=timeout)))


def post(ip, path, obj, timeout=8):
    req = urllib.request.Request(
        f"http://{ip}{path}", data=json.dumps(obj).encode(), headers={"Content-Type": "application/json"}
    )
    return _retry(lambda: urllib.request.urlopen(req, timeout=timeout).read())


def upload(ip, name, path, timeout=30):
    r = subprocess.run(
        ["curl", "-s", "-m", str(timeout), "-F", f"data=@{path};filename={name}", f"http://{ip}/upload"],
        capture_output=True, text=True,
    )
    if r.returncode != 0:
        raise RuntimeError(f"upload {path} -> {ip}{name}: curl exit {r.returncode} {r.stderr.strip()}")
    return r.stdout.strip()


def compact_presets(presets):
    """presets.json as it goes onto a lamp: compact, as WLED itself writes it. The repository's copies are formatted for
    reading and up to 2.4 times as large, and a lamp serves about 11 KB a second (69 KB took 6.3 s on 2026-11-11)."""
    return json.dumps(presets, separators=(",", ":")).encode()


def put_file(host, name, data, attempts=3, timeout=120):
    """Put `data` on the lamp as `name`; True once the lamp reads back exactly those bytes.

    What the lamp reads back decides, not the upload's answer: on 2026-11-11 tycdodeca dropped one 69 KB
    upload after 21 KB and kept the cut-off file, and wrote the next one completely without answering (curl exit 52
    both times). So the upload is repeated until the file is there."""
    folder = tempfile.mkdtemp(prefix="wledlab-file-")
    path = os.path.join(folder, "data")
    try:
        with open(path, "wb") as f:
            f.write(data)
        for attempt in range(attempts):
            try:
                upload(host, name, path, timeout=timeout)
            except RuntimeError as error:
                print(f"{name}: upload {attempt + 1} of {attempts} got no answer: {error}")
            try:
                if readback(host, name, timeout=60, attempts=1) == data:
                    return True
            except (OSError, RuntimeError) as error:
                print(f"{name}: readback {attempt + 1} of {attempts} failed: {error}")
            time.sleep(5)
        return False
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def upload_presets(host, presets, attempts=3):
    """Put `presets` on the lamp as its presets.json, compact (put_file); True once it reads back."""
    return put_file(host, "/presets.json", compact_presets(presets), attempts, timeout=60)


def readback(ip, name, timeout=10, attempts=4):
    """The file's bytes. A read that did not complete is read again as get() does (an ESP32 drops the odd request)
    and raises RuntimeError when none completes; a file the lamp does not hold raises FileNotFoundError at once."""
    for attempt in range(attempts):
        result = subprocess.run(["curl", "-s", "-m", str(timeout), "-w", "%{http_code}", f"http://{ip}{name}"],
                                capture_output=True)
        status = result.stdout[-3:]
        if result.returncode:
            problem = f"curl exit {result.returncode} {result.stderr.decode(errors='replace').strip()}"
        elif status == b"404":
            raise FileNotFoundError(name)
        elif len(status) != 3 or not status.isdigit() or not 200 <= int(status) < 300:
            problem = f"HTTP status {status!r}"
        else:
            return result.stdout[:-3]
        if attempt < attempts - 1:
            time.sleep(2)
    raise RuntimeError(f"read {name}: {problem}")


def presets_now(host):
    """The lamp's presets where they only inform how a look is put back: None when they cannot be read, so the look
    goes back without them instead of not at all."""
    try:
        return presets_of(readback(host, "/presets.json"))
    except (OSError, RuntimeError) as error:
        print(f"presets.json could not be read ({type(error).__name__}: {error}); what a boot preset left is not known "
              f"for putting the look back")
        return None


def read_file(host, name, timeout=10):
    """A file of the lamp's file system as WLED 16.0.1 serves it without the PIN (file.cpp handleFileRead), or None when
    the lamp holds none (404)."""
    def fetch():
        try:
            with urllib.request.urlopen(f"http://{host}{name}", timeout=timeout) as answer:
                return answer.read()
        except urllib.error.HTTPError as error:
            if error.code == 404:
                return None
            raise
    return _retry(fetch)


def delete_file(host, name):
    """Deletes a file through the editor (wled_server.cpp /edit func=delete, behind the PIN): 200 deleted, 404 none."""
    return settings_request(host, "/edit?" + urllib.parse.urlencode({"func": "delete", "path": name}))


def settings_request(host, path, fields=None):
    data = None if fields is None else urllib.parse.urlencode(fields).encode()
    # Sent as the lamp's own settings pages send them. From WLED 16.1 the editor's delete (a GET) is refused with 403
    # unless a header shows it comes from the lamp's own pages (wled_server.cpp isTrustedSource, requireEvidence);
    # 16.0.1 ignores the header.
    request = urllib.request.Request(f"http://{host}{path}", data=data, headers={"Sec-Fetch-Site": "same-origin"})
    try:
        with urllib.request.urlopen(request, timeout=8) as response:
            response.read()
            return response.status
    except urllib.error.HTTPError as error:
        return error.code


def load_credentials(path):
    with open(path) as stream:
        credentials = json.load(stream)
    pin, password = credentials.get("pin"), credentials.get("ota_password")
    if not isinstance(pin, str) or len(pin) != 4 or not pin.isascii() or not pin.isdigit() or pin == "0000":
        raise ValueError("credentials need a four-digit PIN other than 0000")
    if not isinstance(password, str) or not 16 <= len(password) <= 32 or not password.isascii():
        raise ValueError("credentials need a 16–32 character ASCII OTA password")
    return credentials


def syslog_collector(credentials):
    """The syslog collector a rollout names beside the lamp's PIN and OTA password, as um.Syslog holds it, or None. The
    usermod sends to an IPv4 address alone (syslog_events.cpp: a lookup would stall the LEDs)."""
    collector = credentials.get("collector")
    if collector is None:
        return None
    host, port = (collector.get("host"), collector.get("port")) if isinstance(collector, dict) else (None, None)
    try:
        ipaddress.IPv4Address(host if isinstance(host, str) else "")
    except ValueError:
        raise ValueError("the collector needs host as an IPv4 address") from None
    if type(port) is not int or not 0 < port < 65536:
        raise ValueError("the collector needs a port from 1 to 65535")
    return {"host": host, "port": port}


# The OTA switches and their fields in the security form. With OTA locked WLED 16.0.1 takes them from that form
# alone, with the OTA password (set.cpp); a /json/cfg body is heard only with the lock off (cfg.cpp).
OTA_SWITCHES = {"lock": "NO", "lock-wifi": "OW", "aota": "AO", "same-subnet": "SU"}


def wled_major(version):
    """The first number of a WLED version string (16 for "16.1.0"), or None."""
    found = re.match(r"(\d+)\.", version) if isinstance(version, str) else None
    return int(found[1]) if found else None


class SettingsAccess:
    """WLED 16's PIN unlock is global; keep maintenance short and always relock."""

    def __init__(self, host, credentials):
        self.host, self.credentials = host, credentials
        self.restore = None

    def unlock(self):
        if settings_request(self.host, "/settings/sec") == 200:
            return
        if not self.credentials:
            raise RuntimeError("settings are locked; supply --credentials-file")
        time.sleep(3.1)  # firmware PIN retry cooldown, also after reboot
        if settings_request(self.host, "/settings/sec", {"PIN": self.credentials["pin"]}) != 200:
            raise RuntimeError("settings PIN was rejected")

    def write_security(self, ota, pin=None):
        if not self.credentials:
            raise RuntimeError("OTA is locked; supply --credentials-file")
        self.unlock()
        time.sleep(3.1)  # OTA password checks share the PIN cooldown
        fields = {"OP": self.credentials["ota_password"]}
        if pin is not None:
            fields["PIN"] = pin
        for key, field in OTA_SWITCHES.items():
            if ota.get(key, False):
                fields[field] = "on"
        if settings_request(self.host, "/settings/sec", fields) != 200:
            raise RuntimeError("security settings request was rejected")
        actual = get(self.host, "/json/cfg")["ota"]
        if actual.get("same-subnet", False) and not ota.get("same-subnet", False):
            # Since WLED 16.1.0 the form switches "same subnet" off only for a client on the lamp's own network
            # (set.cpp); the configuration takes it from anywhere with the OTA password (cfg.cpp deserializeConfig).
            post(self.host, "/json/cfg", {"ota": {"psk": self.credentials["ota_password"], "same-subnet": False}})
            time.sleep(1)
            actual = get(self.host, "/json/cfg")["ota"]
        if any(actual.get(key, False) != ota.get(key, False) for key in OTA_SWITCHES):
            raise RuntimeError("security settings did not apply; check the OTA credential")

    def unlock_ota(self, ota):
        if ota.get("lock"):
            self.restore = dict(ota)
            self.write_security(ota | {"lock": False})

    def restore_ota(self):
        if self.restore is not None:
            self.write_security(self.restore)
            self.restore = None


@contextlib.contextmanager
def settings_access(host, credentials_path=None):
    access = SettingsAccess(host, load_credentials(credentials_path) if credentials_path else None)
    try:
        if credentials_path and settings_request(host, "/settings/lock") != 200:
            raise RuntimeError("could not establish the settings lock before authentication")
        access.unlock()
        yield access
    finally:
        try:
            access.restore_ota()
        finally:
            if settings_request(host, "/settings/lock") != 200:
                raise RuntimeError("could not relock settings; check this lamp before continuing")


def cmd_secure(a):
    credentials = load_credentials(a.credentials_file)
    info, before = get(a.host, "/json/info"), get(a.host, "/json/cfg")
    if wled_major(info.get("ver")) != 16 or info.get("mac", "").lower() != a.mac.replace(":", "").lower():
        raise RuntimeError("REFUSED: security form reviewed only for WLED 16 and the specified MAC")
    presets = readback(a.host, "/presets.json")
    json.loads(presets)  # refuse a failed/HTML read before changing the lamp
    if settings_request(a.host, "/settings/lock") != 200:
        raise RuntimeError("could not establish the current settings lock")
    with settings_access(a.host, a.credentials_file) as access:
        desired = before["ota"] | {"lock": True, "lock-wifi": True, "pskl": len(credentials["ota_password"])}
        access.unlock_ota(before["ota"])
        access.restore = desired
        access.write_security(desired, pin=credentials["pin"])
        access.restore = None
    if settings_request(a.host, "/settings/sec") != 401 or settings_request(a.host, "/update") != 401:
        raise RuntimeError("settings or OTA remains accessible without authentication")
    after = get(a.host, "/json/cfg")
    expected = json.loads(json.dumps(before))
    expected["ota"] = desired
    if cfg_drift(expected, after) or readback(a.host, "/presets.json") != presets:
        raise RuntimeError("unexpected configuration or preset change during security setup")
    get(a.host, "/json/state")
    print(f"{a.host}: settings PIN and OTA/Wi-Fi locks verified; config/presets preserved; state API available")


def settings_text(host, path):
    with urllib.request.urlopen(f"http://{host}{path}", timeout=8) as response:
        return response.read().decode("utf-8", "replace")


def last_heard_remote(script):
    """The sender of the last ESP-NOW packet: WLED 16 records it before it drops an unlinked one."""
    found = re.search(r'getElementsByClassName\("rlid"\)\[0\]\.innerHTML="([0-9a-f]{12})"', script)
    return found.group(1) if found else None


def cmd_remotes(a):
    info, before = get(a.host, "/json/info"), get(a.host, "/json/cfg")
    if wled_major(info.get("ver")) != 16 or info.get("mac", "").lower() != a.mac.replace(":", "").lower():
        raise RuntimeError("REFUSED: remotes reviewed only for WLED 16 and the specified MAC")
    linked = before.get("nw", {}).get("linked_remote")
    linked = [linked] if isinstance(linked, str) else list(linked or [])
    wanted = None if a.link is None else [mac.replace(":", "").lower() for mac in a.link]
    if wanted is not None and any(not re.fullmatch(r"[0-9a-f]{12}", mac) for mac in wanted):
        raise ValueError("--link takes 12-digit hexadecimal remote addresses")
    with settings_access(a.host, a.credentials_file):
        heard = last_heard_remote(settings_text(a.host, "/settings/s.js?p=1"))
        if wanted is not None and wanted != linked:
            post(a.host, "/json/cfg", {"nw": {"espnow": before["nw"].get("espnow", False), "linked_remote": wanted}})
    after = get(a.host, "/json/cfg")
    if wanted is not None:
        expected = json.loads(json.dumps(before))
        expected["nw"]["linked_remote"] = wanted
        drift = cfg_drift(expected, after)
        if drift:
            raise RuntimeError("remote list did not apply, or something else changed: " + "; ".join(drift))
    now = after.get("nw", {}).get("linked_remote")
    print(json.dumps({"host": a.host, "espnow": after.get("nw", {}).get("espnow"), "linked": now,
                      "last_heard": heard, "last_heard_linked": heard in (now or []),
                      "changed": wanted is not None and wanted != linked}))


# ----------------------------------------------------------------------------- liveview
class CaptureError(RuntimeError):
    def __init__(self, frames, errors):
        super().__init__(f"incomplete HTTP capture: {len(errors)} requests failed")
        self.frames, self.errors = frames, errors


def live_http(ip, seconds):
    """WLED 0.14: /json/live returns logical cells (through the ledmap)."""
    frames, errors, t0 = [], [], time.time()
    while time.time() - t0 < seconds:
        try:
            frames.append((round(time.time() - t0, 3), get(ip, "/json/live", 4)["leds"]))
        except Exception as error:
            errors.append(f"{type(error).__name__}: {error}")
        time.sleep(0.05)
    if errors:
        raise CaptureError(frames, errors)
    return frames


def live_ws(ip, seconds):
    """WLED 0.15+/16: binary liveview over WebSocket ('L', ver, [w, h,] RGB...)."""
    s = socket.create_connection((ip, 80), timeout=5)
    key = base64.b64encode(os.urandom(16)).decode()
    s.sendall(
        f"GET /ws HTTP/1.1\r\nHost: {ip}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
        f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n".encode()
    )
    buf = b""
    t_hs = time.time()
    while b"\r\n\r\n" not in buf:
        d = s.recv(4096)
        if not d:  # a truncated handshake used to spin here forever, hanging the whole gate run
            raise RuntimeError("websocket handshake closed early")
        if time.time() - t_hs > 10:
            raise RuntimeError("websocket handshake timed out")
        buf += d
    hdr, buf = buf.split(b"\r\n\r\n", 1)
    if b" 101 " not in hdr.split(b"\r\n")[0]:
        raise RuntimeError(hdr[:80])

    def send_text(t):
        p = t.encode(); m = os.urandom(4); n = len(p)
        h = bytes([0x81]) + (bytes([0x80 | n]) if n < 126 else bytes([0x80 | 126]) + struct.pack(">H", n))
        s.sendall(h + m + bytes(b ^ m[i % 4] for i, b in enumerate(p)))

    send_text('{"lv":true}')
    frames, t0 = [], time.time()
    s.settimeout(3)
    msg, msg_op = b"", None  # a liveview message may arrive in several fragments
    while time.time() - t0 < seconds:
        while len(buf) >= 2:
            fin, op, ln, o = buf[0] & 0x80, buf[0] & 0x0F, buf[1] & 0x7F, 2
            if ln == 126:
                if len(buf) < 4:
                    break
                ln, o = struct.unpack(">H", buf[2:4])[0], 4
            elif ln == 127:
                if len(buf) < 10:
                    break
                ln, o = struct.unpack(">Q", buf[2:10])[0], 10
            if len(buf) < o + ln:
                break
            pay, buf = buf[o:o + ln], buf[o + ln:]
            if op >= 8:  # control frames are never fragmented and may interleave
                if op == 9:
                    s.sendall(bytes([0x8A, 0x80]) + os.urandom(4) )
                elif op == 8:
                    buf = b""
                    break
                continue
            if op == 0:
                msg += pay            # continuation of the message in flight
            else:
                msg, msg_op = pay, op  # first fragment
            if not fin:
                continue              # wait for the rest before reading it as a frame
            pay, op, msg = msg, msg_op, b""
            if op == 2 and pay[:1] == b"L":
                ver = pay[1]
                pos = 4 if ver == 2 else 2  # ver 2 carries w,h at [2],[3]
                body = len(pay) - pos
                if body <= 0 or body % 3:
                    continue  # not a whole number of pixels: a partial frame would silently
                              # rescope every statistic to whichever cells survived
                leds = [pay[pos + 3 * i:pos + 3 * i + 3].hex() for i in range(body // 3)]
                frames.append((round(time.time() - t0, 3), leds))
        try:
            d = s.recv(4096)
        except socket.timeout:
            d = b""
        if not d:
            break
        buf += d
    # the capture is already collected; a peer that closed on us must not discard it and send
    # the caller off to re-measure a second, non-overlapping window
    try:
        send_text('{"lv":false}')
    except OSError:
        pass
    try:
        s.close()
    except OSError:
        pass
    return frames


def live(ip, seconds, *, role=None):
    """WS liveview on both firmwares (0.14 serves the same 'L' v2 stream); HTTP polling as fallback."""
    try:
        frames = live_ws(ip, seconds)
        if frames:
            return frames
    except (OSError, RuntimeError) as e:
        reason = f"failed ({e})"
    else:
        reason = "yielded no frames"
    if role:
        print(f"WARN {role}: WS liveview unavailable; HTTP polling fallback", flush=True)
    print(f"WARN {ip}: WS liveview {reason}; HTTP polling fallback -- different instrument, lower rate",
          file=sys.stderr if role else sys.stdout, flush=True)
    return live_http(ip, seconds)


# ----------------------------------------------------------------------------- analysis
def hsv(c):
    return colorsys.rgb_to_hsv(int(c[0:2], 16) / 255, int(c[2:4], 16) / 255, int(c[4:6], 16) / 255)


def orderings(w, h):
    return {
        "rowmajor": lambda x, y: x + w * y,
        "rowmajor_flipY": lambda x, y: x + w * (h - 1 - y),
        "serpentine": lambda x, y: (x if y % 2 == 0 else w - 1 - x) + w * y,
        "colmajor": lambda x, y: y + h * x,
    }


def r2_1d(bri, idx, lmin=4.0, lmax=40.0):
    m = sum(bri) / len(bri); v = [b - m for b in bri]; tot = sum(a * a for a in v)
    best = (0.0, 0.0)
    for L in [l / 10 for l in range(int(lmin * 10), int(lmax * 10))]:
        re = sum(b * math.cos(2 * math.pi * i / L) for b, i in zip(v, idx))
        im = sum(b * math.sin(2 * math.pi * i / L) for b, i in zip(v, idx))
        a2 = re * re + im * im
        if a2 > best[0]:
            best = (a2, L)
    return (2 * best[0] / len(v) / tot if tot else 0.0), best[1]


def drift_cells_per_s(frames, row, w):
    """Track the brightness peaks of one fully populated row across frames."""
    def peaks(b):
        return [x for x in range(w) if b[x] >= b[(x - 1) % w] and b[x] >= b[(x + 1) % w] and b[x] > sum(b) / w]
    base = row * w
    b = [hsv(c)[2] for c in frames[0][1][base:base + w]]
    p0 = peaks(b); pk: int = p0[0] if p0 else 0; pos = 0
    for _, leds in frames[1:]:
        b = [hsv(c)[2] for c in leds[base:base + w]]; ps = peaks(b)
        if not ps:
            continue
        q = min(ps, key=lambda x: min(abs(x - pk), w - abs(x - pk)))
        d = (q - pk + w // 2) % w - w // 2
        if abs(d) > w // 5:
            continue
        pos += d; pk = q
    dt = frames[-1][0] - frames[0][0]
    return pos / dt if dt else 0.0


def stripe_period(frames, w, h):
    """Median first autocorrelation peak of brightness along the full middle rows (cells)."""
    rows = [y for y in range(h) if h // 2 - 1 <= y <= h // 2]
    seq_idx = [x + w * y for y in rows for x in range(w)]
    ps = []
    for _, leds in frames[::max(1, len(frames) // 20)]:
        s = [hsv(leds[i])[2] for i in seq_idx]
        m = sum(s) / len(s); d = [x - m for x in s]; den = sum(x * x for x in d) or 1
        ac = [sum(d[i] * d[i + l] for i in range(len(d) - l)) / den for l in range(0, len(d) // 2)]
        pk = [l for l in range(3, len(ac) - 1) if ac[l] > ac[l - 1] and ac[l] >= ac[l + 1] and ac[l] > 0.1]
        if pk:
            ps.append(pk[0])
    ps.sort()
    return ps[len(ps) // 2] if ps else None


def activity(frames, dt=1.0):
    """Mean |Δbrightness| per lit cell over dt seconds (0..1): how fast the pattern moves, any effect."""
    vals, j = [], 0
    for t, leds in frames:
        while j < len(frames) and frames[j][0] < t + dt:
            j += 1
        if j >= len(frames):
            break
        a = [hsv(c)[2] for c in leds]; b = [hsv(c)[2] for c in frames[j][1]]
        lit = [k for k in range(len(a)) if a[k] > 0.02 or b[k] > 0.02]
        elapsed = frames[j][0] - t  # dt plus up to one frame period, and that period differs per lamp
        if lit and elapsed > 0:
            vals.append(sum(abs(a[k] - b[k]) for k in lit) / len(lit) * dt / elapsed)
    return sum(vals) / len(vals) if vals else 0.0


def hue_cycle_peaks(ts, hues_deg, dt=0.5, maxlag_s=90):
    """Autocorrelation of the mean hue as a unit vector (no wrap artefacts); (lag s, correlation) peaks."""
    n = int(ts[-1] / dt); cs, ss, j = [], [], 0
    for k in range(n):
        while j + 1 < len(ts) and ts[j + 1] <= k * dt:
            j += 1
        a = hues_deg[j] * math.pi / 180; cs.append(math.cos(a)); ss.append(math.sin(a))
    mc, ms = sum(cs) / n, sum(ss) / n; dc = [c - mc for c in cs]; ds = [x - ms for x in ss]
    den = sum(a * a + b * b for a, b in zip(dc, ds)) or 1
    L = min(int(maxlag_s / dt), n // 2)
    ac = [sum(dc[i] * dc[i + l] + ds[i] * ds[i + l] for i in range(n - l)) / den for l in range(L)]
    return [(round(l * dt, 1), round(ac[l], 2)) for l in range(4, len(ac) - 1)
            if ac[l] > ac[l - 1] and ac[l] >= ac[l + 1] and ac[l] > 0.15][:4]


def hue_census(frames, bins=12):
    """Share of lit cell-samples per 30-degree hue bin (%), and their mean brightness (0..255).
    Catches a palette used over the wrong range or dwelling in the wrong colours (Black Hole - Sunset:
    fork 100 % red/orange, a whole-palette port 36 %)."""
    n = [0] * bins; v = [0] * bins
    for _, leds in frames[::3]:
        for c in leds:
            h, s_, val = hsv(c)
            if val > 0.05:
                k = int(h * bins) % bins; n[k] += 1; v[k] += val * 255
    tot = sum(n) or 1
    return [round(x * 100 / tot) for x in n], [round(v[k] / n[k]) if n[k] else None for k in range(bins)]


def fast_share(frames, fs=10, split_hz=1.0):
    """Share of per-cell brightness variance faster than split_hz (0..1): sub-second shimmer that activity()
    averages away (fork Hiphotic ~0.01, 16 Hiphotic at c3 12 ~0.06 — visibly 'too fast')."""
    t0 = frames[0][0]; n = int((frames[-1][0] - t0) * fs)
    if n < 4 * fs:
        return None
    cells = sorted({i for _, leds in frames for i, c in enumerate(leds) if hsv(c)[2] > 0.05})
    series = {c: [] for c in cells}; j = 0
    for k in range(n):
        t = t0 + k / fs
        while j + 1 < len(frames) and frames[j + 1][0] <= t:
            j += 1
        for c in cells:
            series[c].append(hsv(frames[j][1][c])[2])
    cs = [[math.cos(2 * math.pi * k * i / n) for i in range(n)] for k in range(1, n // 2)]
    sn = [[math.sin(2 * math.pi * k * i / n) for i in range(n)] for k in range(1, n // 2)]
    slow = fast = 0.0
    for s in series.values():
        m = sum(s) / n; d = [x - m for x in s]
        for k in range(1, n // 2):
            re = sum(a * b for a, b in zip(d, cs[k - 1])); im = sum(a * b for a, b in zip(d, sn[k - 1]))
            if k * fs / n < split_hz:
                slow += re * re + im * im
            else:
                fast += re * re + im * im
    return fast / (slow + fast) if slow + fast else None


def metrics(frames, w=W, h=H, row=None):
    # cells that light up in any frame (a single frame misses cells at a brightness trough)
    lit = sorted({i for _, leds in frames for i, c in enumerate(leds) if hsv(c)[2] > 0.02})
    X = [i % w for i in lit]; Y = [i // w for i in lit]
    if row is None:  # first fully populated row
        row = next((y for y in range(h) if all(x + w * y in lit for x in range(w))), h // 2)
    m = {"frames": len(frames), "seconds": round(frames[-1][0] - frames[0][0], 1), "lit_cells": len(lit)}
    vals, sats, hmean, spread, contr = [], [], [], [], []
    for _, leds in frames:
        hs = [hsv(leds[i]) for i in lit]
        v = [x[2] * 255 for x in hs]
        vals += v; contr.append(max(v) - min(v))
        bright = [x for x in hs if x[2] > 0.2] or hs  # black cells have no hue
        sats += [x[1] for x in bright]
        cx = sum(math.cos(x[0] * 2 * math.pi) for x in bright); cy = sum(math.sin(x[0] * 2 * math.pi) for x in bright)
        mh = math.atan2(cy, cx); hmean.append((mh / (2 * math.pi)) % 1 * 360)
        spread.append(sum(abs(math.atan2(math.sin(x[0] * 2 * math.pi - mh), math.cos(x[0] * 2 * math.pi - mh))) for x in bright) / len(bright) * 180 / math.pi)
    sv = sorted(vals)
    m.update(bri_mean=sum(vals) / len(vals), bri_p10=sv[len(sv) // 10], bri_p90=sv[len(sv) * 9 // 10],
             contrast_mean=sum(contr) / len(contr), sat_mean=sum(sats) / len(sats),
             hue_spread_mean=sum(spread) / len(spread), hue_min=min(hmean), hue_max=max(hmean))
    step = max(1, len(frames) // 30)
    acc = {k: [] for k in orderings(w, h)}; Ls = []
    for _, leds in frames[::step]:
        bri = [hsv(leds[i])[2] * 255 for i in lit]
        if max(bri) - min(bri) < 30:
            continue
        for k, fn in orderings(w, h).items():
            r, L = r2_1d(bri, [fn(x, y) for x, y in zip(X, Y)]); acc[k].append(r)
            if k == "rowmajor":
                Ls.append(L)
    m["raster_r2"] = {k: round(sum(a) / len(a), 2) if a else None for k, a in acc.items()}
    if Ls:
        m.update(wavelength_min=min(Ls), wavelength_max=max(Ls), stripes_per_turn=round(w / (sum(Ls) / len(Ls)), 2))
    m["stripe_period"] = stripe_period(frames, w, h)  # robust where the sinusoid fit snaps to whole stripes per ring
    m["activity"] = activity(frames)  # speed measure that also works for plasma/sparkle effects
    m["activity_rel"] = m["activity"] / max(1e-6, m["bri_mean"] / 255)  # brightness-normalised: compare lamps at different bri
    m["fast_share"] = fast_share(frames)
    m["hue_share"], m["hue_v"] = hue_census(frames)
    m["drift_cells_per_s"] = drift_cells_per_s(frames, row, w)
    m["turn_seconds"] = (w / abs(m["drift_cells_per_s"])) if m["drift_cells_per_s"] else None
    ts = [f[0] for f in frames]
    if ts[-1] > 20:
        m["hue_cycle_autocorr"] = hue_cycle_peaks(ts, hmean, 0.5, min(90, ts[-1] / 2))
    return m


def print_metrics(*named):
    keys = ["frames", "seconds", "lit_cells", "bri_mean", "bri_p10", "bri_p90", "contrast_mean", "sat_mean",
            "hue_spread_mean", "hue_min", "hue_max", "wavelength_min", "wavelength_max", "stripe_period", "stripes_per_turn",
            "drift_cells_per_s", "turn_seconds", "activity", "activity_rel", "fast_share"]
    names = [n for n, _ in named]
    print(f"{'metric':<20}" + "".join(f"{n:>16}" for n in names))
    for k in keys:
        row = f"{k:<20}"
        for _, m in named:
            v = m.get(k)
            row += f"{v:>16.2f}" if isinstance(v, float) else f"{str(v):>16}"
        print(row)
    for n, m in named:
        print(f"raster_r2 {n}: {m['raster_r2']}   hue_cycle {m.get('hue_cycle_autocorr')}")
    for n, m in named:
        print(f"hue_share {n}: {m['hue_share']}  hue_v {m['hue_v']}")


# ----------------------------------------------------------------------------- structural gate
def structural_stats(frames, step=3):
    """Per-cell statistics for the acceptance gate: V-histogram (10 bins, share of lit-cell
    samples), temporal std of the frame mean, mean spatial std, median frame peak, mean lit count,
    plus mean saturation and mean (R+G+B)/765 over lit samples.
    Lit = cells that ever exceed 0.05 (excludes ledmap holes without needing the map).

    sat and rgbsum are the axes V alone cannot see: two colours with equal V can differ wildly in
    saturation and in channel sum (white 255,255,255 vs blue 0,0,255 both have V=1). rgbsum is the
    mean normalized RGB-channel sum over the selected liveview samples, not current or emitted light."""
    sub = frames[::step]
    hsvs = [[hsv(c) for c in f[1]] for f in sub]
    n = len(hsvs[0]); lit = [i for i in range(n) if max(fr[i][2] for fr in hsvs) > 0.05]
    if not lit:  # all-dark capture: a mis-installed preset must FAIL, not crash the run
        return dict(vhist=[0.0] * 10, mean=0.0, tstd=0.0, sstd=0.0, peak=0.0, lit=0.0, sat=0.0, rgbsum=0.0)
    hist = [0] * 10; means = []; sstds = []; peaks = []; litn = []; sats = []; sums = []
    for fr, (_t, leds) in zip(hsvs, sub):
        vals = [fr[i][2] for i in lit]
        m = sum(vals) / len(vals); means.append(m)
        sstds.append((sum((x - m) ** 2 for x in vals) / len(vals)) ** 0.5)
        peaks.append(max(vals)); litn.append(sum(1 for x in vals if x > 0.05))
        for i in lit:
            hist[min(9, int(fr[i][2] * 10))] += 1
            if fr[i][2] > 0.05:  # colour axes are meaningless on an unlit cell
                sats.append(fr[i][1])
                sums.append(sum(int(leds[i][j:j + 2], 16) for j in (0, 2, 4)) / 765)
    ht = sum(hist) or 1; mm = sum(means) / len(means)
    tstd = (sum((x - mm) ** 2 for x in means) / len(means)) ** 0.5
    return dict(vhist=[h / ht for h in hist], mean=mm, tstd=tstd, sstd=sum(sstds) / len(sstds),
                peak=sorted(peaks)[len(peaks) // 2], lit=sum(litn) / len(litn),
                sat=sum(sats) / len(sats) if sats else 0.0, rgbsum=sum(sums) / len(sums) if sums else 0.0)


def hue_shares(frames, bins=12, step=3):
    """Unrounded hue census shares (fractions summing to 1) for the gate's EMD.
    Same semantics as hue_census (lit = V > 0.05) but without integer-percent rounding."""
    cnt = [0.0] * bins; tot = 0
    for _, leds in frames[::step]:
        for c in leds:
            h, s, v = hsv(c)
            if v > 0.05:
                cnt[int(h * bins) % bins] += 1; tot += 1
    return [x / tot for x in cnt] if tot else cnt


def circ_emd(p, q):
    """Earth-mover distance between two circular 12-bin distributions (shares summing to 1):
    L1 of the median-shifted prefix sums. Robust to a sub-bin hue shift splitting one colour
    across the 0/11 bin edge, which plain per-bin L1 is not."""
    assert len(p) == len(q), "circ_emd: length mismatch"
    d = [x - y for x, y in zip(p, q)]
    pre = []; acc = 0.0
    for x in d:
        acc += x; pre.append(acc)
    med = sorted(pre)[len(pre) // 2]
    return sum(abs(x - med) for x in pre)


def gate_scores(fr, ft):
    """Structural comparison for the gate: distances/ratios of target vs ref."""
    if fr and ft and len(fr[0][1]) != len(ft[0][1]):
        raise ValueError(f"raster mismatch: ref has {len(fr[0][1])} cells, target {len(ft[0][1])} -- "
                         "the two scores would describe different pictures")
    a, b = structural_stats(fr), structural_stats(ft)
    vd = sum(abs(x - y) for x, y in zip(a["vhist"], b["vhist"])) / 2
    hd = circ_emd(hue_shares(fr), hue_shares(ft))

    def rat(x, y):
        return (y / x) if x else None

    return dict(vhist_d=vd, hue_d=hd, sstd_r=rat(a["sstd"], b["sstd"]), act_r=rat(activity(fr), activity(ft)),
                peak_r=rat(a["peak"], b["peak"]), lit_r=rat(a["lit"], b["lit"]), mean_r=rat(a["mean"], b["mean"]),
                sat_d=abs(a["sat"] - b["sat"]), rgbsum_r=rat(a["rgbsum"], b["rgbsum"]))


def capture_health(frames, seconds=None):
    """Instrument self-check: achieved rate, window coverage, frame-interval gaps, and payload
    shape. A capture with low coverage or a multi-second gap measured a different window than
    its partner and must not be scored silently -- and neither must one whose frames are the
    wrong size: a short frame does not raise, it silently rescopes every structural statistic
    to whichever cells survived."""
    ts = [t for t, _ in frames]
    cells = sorted({len(leds) for _, leds in frames})
    shape = dict(cells=cells[-1] if cells else 0, cells_consistent=len(cells) <= 1)
    if len(ts) < 2:
        return dict(frames=len(ts), hz=0.0, coverage=0.0, max_gap=None, p95_gap=None, **shape)
    span = ts[-1] - ts[0]
    gaps = sorted(b - a for a, b in zip(ts, ts[1:]))
    return dict(frames=len(ts), hz=round((len(ts) - 1) / span, 1) if span else 0.0,
                coverage=round(span / seconds, 3) if seconds else None,
                max_gap=round(gaps[-1], 3), p95_gap=round(gaps[int(len(gaps) * 0.95)], 3), **shape)


def capture_is_healthy(h, seconds=None, expect_cells=None):
    """Reasons a capture must not be scored. Shared by verify and rescore so an offline rescore
    cannot bless a capture the live gate would have rejected."""
    bad = []
    if h["frames"] < 10:
        bad.append("too few frames")
    if not h["cells_consistent"]:
        bad.append("frame size changes mid-capture")
    if expect_cells and h["cells"] != expect_cells:
        bad.append(f"{h['cells']} cells, expected {expect_cells}")
    if seconds is None or not math.isfinite(seconds) or seconds <= 0:
        bad.append("window unavailable")
    else:
        if h["coverage"] is None or h["coverage"] < 0.9:
            bad.append("window coverage")
    if h["max_gap"] is None or h["max_gap"] > 2.0:
        bad.append("gap > 2 s")
    return bad


def lamp_meta(ip):
    """Provenance stamp for a capture: firmware, fps, ABL config and the full segment state.
    It names neither the lamp's address nor its Wi-Fi: scoring reads none of it."""
    info = get(ip, "/json/info"); st = get(ip, "/json/state")
    leds = info.get("leds", {})
    return {"ver": info.get("ver"), "fps": leds.get("fps"), "maxpwr": leds.get("maxpwr"),
            "cpalcount": info.get("cpalcount"), "state": st}



# ----------------------------------------------------------------------------- commands
def cmd_capture(a):
    meta = lamp_meta(a.host)
    failures = 0
    try:
        fr = live(a.host, a.seconds)
    except CaptureError as error:
        fr, failures = error.frames, len(error.errors)
        meta["capture"] = {"complete": False, "failures": failures}
        print("\n".join(error.errors), file=sys.stderr)
    if not fr and not failures:
        sys.exit(f"no frames from {a.host} — lamp busy or liveview refused; retry")
    meta["window"] = a.seconds
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    json.dump({"meta": meta, "frames": fr}, open(a.out, "w"))
    print(f"{len(fr)} frames ({len(fr) / a.seconds:.1f} Hz) -> {a.out}")
    if failures:
        print(f"capture INCOMPLETE: {failures} HTTP requests failed")
        sys.exit(1)


def load_capture(path):
    """All capture formats: bare frame list, {'meta','frames'}, {'ref','tgt'[,'meta']}; .gz transparently."""
    import gzip
    op = gzip.open if str(path).endswith(".gz") else open
    with op(path, "rt") as f:
        d = json.load(f)
    if isinstance(d, list):
        return {"": d}
    if "frames" in d:
        return {"": d["frames"]}
    out = {k: d[k] for k in ("ref", "tgt", "meta") if k in d}
    if not ("ref" in out or "tgt" in out):
        raise ValueError(f"{path}: unrecognised capture format")
    return out


def cmd_analyse(a):
    named = []
    for f in a.file:
        for tag, fr in load_capture(f).items():
            if tag == "meta":
                continue
            fr = [(x[0], x[-1]) for x in fr]
            named.append((os.path.basename(f) + (f":{tag}" if tag else ""), metrics(fr, a.width, a.height)))
    print_metrics(*named)


def add_tolerances(s):
    """The gate's tolerances, shared by verify and rescore so the two always judge alike."""
    s.add_argument("--vhist-tol", type=float, default=0.25, help="max V-histogram L1/2 distance (accepted presets measure <= 0.18)")
    s.add_argument("--hue-tol", type=float, default=0.70, help="max circular EMD between hue censuses (run-to-run spread on accepted presets reaches 0.56 -- window phase vs the 30-50 s colour cycle)")
    s.add_argument("--sstd-tol", type=float, default=1.6, help="max spatial-std ratio either way (accepted <= 1.13)")
    s.add_argument("--act-tol", type=float, default=1.4, help="max activity ratio either way (accepted presets measure <= 1.12)")
    s.add_argument("--peak-tol", type=float, default=1.5, help="max median-frame-peak ratio either way (sparkle/swell brightness)")
    s.add_argument("--lit-tol", type=float, default=1.6, help="max mean lit-cell-count ratio either way")
    s.add_argument("--sat-tol", type=float, default=0.06, help="max mean-saturation difference (matching presets measure <= 0.05; a washed-out port reads 0.12)")
    s.add_argument("--mean-tol", type=float, default=1.2, help="max mean-V ratio either way -- the brightness criterion (rgbsum_r is reported but not gated: it moves with hue, which the hue axis already judges)")


def gate_checks(g, a):
    """The structural pass/fail criteria, shared by verify (live) and rescore (offline) so a
    tolerance can never mean two different things depending on which one you ran."""
    rng = lambda x, tol: x is not None and 1 / tol <= x <= tol
    return [("vhist", g["vhist_d"] <= a.vhist_tol),
            ("hue", g["hue_d"] <= a.hue_tol),
            ("sstd", rng(g["sstd_r"], a.sstd_tol)),
            ("act", rng(g["act_r"], a.act_tol)),
            ("peak", rng(g["peak_r"], a.peak_tol)),
            ("lit", rng(g["lit_r"], a.lit_tol)),
            ("sat", g["sat_d"] <= a.sat_tol),
            ("mean", rng(g["mean_r"], a.mean_tol))]


def gate_line(g):
    fmt = lambda x: "n/a" if x is None else f"{x:.2f}"
    # rgbsum_r is reported, never gated: at equal V and saturation a secondary hue sums twice a
    # primary (255,255,0 vs 255,0,0), so it moves with hue drift the hue axis already judges.
    # It is here because it is the honest analogue of current draw, which the lamps' own mA
    # figures stop being once the two firmwares estimate them differently.
    return (f"vhist {g['vhist_d']:.2f} hue {g['hue_d']:.2f} sstd_r {fmt(g['sstd_r'])}"
            f" act_r {fmt(g['act_r'])} peak_r {fmt(g['peak_r'])} lit_r {fmt(g['lit_r'])}"
            f" sat_d {g['sat_d']:.3f} mean_r {fmt(g['mean_r'])} rgbsum_r {fmt(g['rgbsum_r'])}")


def cmd_rescore(a):
    """Re-run the gate's structural scoring and verdict over captures verify already saved.
    Lets a tolerance change or a new criterion be judged against past runs without
    re-occupying both lamps for 24 minutes. Same criteria and tolerances as verify."""
    failed = not a.file
    for f in sorted(a.file):
        caps = load_capture(f)
        fr, ft = caps.get("ref") or [], caps.get("tgt") or []
        if not fr or not ft:
            failed = True
            print(f"{os.path.basename(f):<16} no paired frames"); continue
        fr = [(x[0], x[-1]) for x in fr]; ft = [(x[0], x[-1]) for x in ft]
        secs = (caps.get("meta") or {}).get("window")  # captures before fee96fb did not record it
        hr, ht = capture_health(fr, secs), capture_health(ft, secs)
        expect = max(hr["cells"], ht["cells"], a.width * a.height)
        unhealthy = [f"{t}: {', '.join(r)}" for t, h in (("ref", hr), ("tgt", ht))
                     for r in [capture_is_healthy(h, secs, expect)] if r]
        g = gate_scores(fr, ft)
        bad = [c for c, ok in gate_checks(g, a) if not ok]
        failed = failed or bool(bad or unhealthy)
        note = f"  capture UNHEALTHY ({','.join(unhealthy)})" if unhealthy else ""
        print(f"{os.path.basename(f):<16} {gate_line(g)}{note}  {'PASS' if not bad and not unhealthy else 'FAIL ' + ','.join(bad)}")

    sys.exit(1 if failed else 0)


def simultaneous(ref, target, seconds, preset=None):
    for ip in (ref, target):
        st = {"on": True, "bri": 255, "seg": [{"id": 0, "frz": False}]}
        if preset:
            st["ps"] = preset
        post(ip, "/json/state", st)
    time.sleep(1.5)
    res = {}
    t1 = threading.Thread(target=lambda: res.__setitem__("ref", live(ref, seconds)))
    t2 = threading.Thread(target=lambda: res.__setitem__("tgt", live(target, seconds)))
    t1.start(); t2.start(); t1.join(); t2.join()
    return res["ref"], res["tgt"]


def cmd_compare(a):
    fr, ft = simultaneous(a.ref, a.target, a.seconds, a.preset)
    print_metrics((f"ref {a.ref}", metrics(fr, a.width, a.height)), (f"target {a.target}", metrics(ft, a.width, a.height)))


def cmd_calibrate_speed(a):
    if a.iterations <= 0:
        sys.exit("REFUSED: --iterations must be positive; no calibration measured")
    sx = a.start
    for ip in (a.ref, a.target):
        post(ip, "/json/state", {"on": True, "bri": 255, "ps": a.preset} if a.preset else {"on": True, "bri": 255})
    time.sleep(1.5)
    if a.ref_speed is not None:
        post(a.ref, "/json/state", {"seg": [{"id": a.seg, "sx": a.ref_speed}]})
    for it in range(a.iterations):
        post(a.target, "/json/state", {"seg": [{"id": a.seg, "sx": sx}]}); time.sleep(1.5)
        fr, ft = simultaneous(a.ref, a.target, a.seconds)
        dr = drift_cells_per_s(fr, a.row, a.width); dt = drift_cells_per_s(ft, a.row, a.width)
        ratio = abs(dt / dr) if dr else float("inf")
        print(f"iter {it + 1}: ref {dr:+.2f} cells/s | target sx {sx}: {dt:+.2f} cells/s | ratio {ratio:.2f}")
        if 0.95 < ratio < 1.05:
            break
        sx = max(0, min(255, round((10 + sx) / ratio - 10)))  # frame-bound effects: rate ∝ 10+sx
    print(f"result: target sx = {sx}")
    if a.presets_file and a.preset:
        p = json.load(open(a.presets_file)); p[str(a.preset)]["seg"][0]["sx"] = sx
        json.dump(p, open(a.presets_file, "w"), separators=(",", ":"))
        print(f"written sx={sx} into preset {a.preset} of {a.presets_file} (upload + reboot with `install`)")


def white_estimate(ip, bri):
    # drop every segment but 0 first: a leftover blend layer (composite presets) darkens the fill
    extra = [{"id": x["id"], "stop": 0} for x in get(ip, "/json/state")["seg"] if x["id"] != 0]
    post(ip, "/json/state", {"on": True, "bri": bri, "seg": [{"id": 0, "fx": 0, "pal": 0,
                                                                "col": [[255, 255, 255], [0, 0, 0], [0, 0, 0]], "frz": False}] + extra})
    time.sleep(2.5)
    return sum(get(ip, "/json/info")["leds"]["pwr"] for _ in range(3)) // 3


def cmd_check_ledmap(a):
    try:
        pr, pt = white_estimate(a.ref, a.bri), white_estimate(a.target, a.bri)
        ratio = pt / pr if pr else float("inf")
        count_ok = 0.9 < ratio < 1.1
        print(f"white@{a.bri}: ref {pr} mA, target {pt} mA, ratio {ratio:.2f}")
        print("OK: ABL estimate ratio is between 0.9 and 1.1" if count_ok else
              "SUSPECT: ABL estimate ratio is outside the open interval (0.9, 1.1)")
        map_ok = b'"map":[' in readback(a.target, "/ledmap.json")
        print("ledmap.json on target contains exact `\"map\":[`:", map_ok)
        if not (count_ok and map_ok):
            sys.exit(1)
    finally:
        try:
            post(a.ref, "/json/state", {"on": True, "bri": 255, "ps": a.restore_preset})
        finally:
            post(a.target, "/json/state", {"on": True, "bri": 255, "ps": a.restore_preset})


def cmd_verify(a):
    """Acceptance gate. Per preset: one shared window in which both lamps are captured over
    liveview (structural criteria) while their ABL current estimates are sampled alternately
    while both lamps stream. These are software current estimates, not electrical measurements.
    --current-only omits the structural criteria. A per-preset exception records FAIL and continues;
    the finalizer attempts to restore both lamps."""
    import hashlib
    with open(a.presets_file, "rb") as f:
        raw = f.read()
    want = json.loads(raw); fails = []; tested = 0
    try:
        presets = [int(key) for key, value in want.items() if value]
    except ValueError:
        sys.exit("REFUSED: preset IDs must be integers")
    n = len(presets)
    if n == 0:
        sys.exit(f"REFUSED: {a.presets_file} has no testable preset -- a gate that checks nothing must not pass")
    if a.samples <= 0 or a.interval <= 0:
        sys.exit("REFUSED: --samples and --interval must be positive")
    if a.ref.lower().rstrip(".") == a.target.lower().rstrip("."):
        sys.exit("REFUSED: reference and target must be different controllers")
    identities = [str(get(host, "/json/info").get("mac") or "").replace(":", "").lower()
                  for host in (a.ref, a.target)]
    if any(not re.fullmatch(r"[0-9a-f]{12}", mac) or mac == "0" * 12 for mac in identities):
        sys.exit("REFUSED: controller identity unavailable; reference and target were not sampled")
    if identities[0] == identities[1]:
        sys.exit("REFUSED: reference and target must be different controllers")
    window = a.samples * a.interval
    print(f"verify: presets.json sha256 {hashlib.sha256(raw).hexdigest()}")
    print(f"verify: current tolerance {a.tolerance:g}, samples {a.samples}, interval {a.interval:g} s")
    if not a.current_only:
        limits = ("vhist", "hue", "sstd", "act", "peak", "lit", "sat", "mean")
        print("verify: structural tolerances " + ", ".join(f"{metric} {getattr(a, metric + '_tol'):g}" for metric in limits))
    for tag, ip in (("ref", a.ref), ("target", a.target)):
        try:
            m = lamp_meta(ip)
        except Exception:
            print(f"verify: FAIL ({tag} metadata unavailable; 0/{n} presets measured)")
            raise
        version = re.match(r"^(\d+\.\d+\.\d+)(?:$|[-+])", str(m["ver"]))
        metrics = " ".join(f"{key} {m[key]}" for key in ("fps", "maxpwr", "cpalcount") if isinstance(m.get(key), (int, float)))
        print(f"  {tag}: version {version[1] if version else 'unknown'} {metrics}")
    # Current stays a criterion across firmwares. Both estimate it from what they write to the bus,
    # so it is the only view of the output stage -- liveview is pre-gamma on both and cannot see it.
    # A current ratio far off 1.0 while the frame metrics match means the two lamps disagree about
    # output gamma, which is exactly how the port's light.gc was found to be wrong.
    print(f"verify: {n} presets, {window:.0f} s each (~{n * (window + 20) / 60:.0f} min); both lamps end on preset {a.restore_preset}", flush=True)
    try:
        for k in presets:
            t1 = t2 = None
            try:
                for ip in (a.ref, a.target):
                    post(ip, "/json/state", {"on": True, "bri": 255, "ps": k})
                time.sleep(2)
                bad = [role for role, ip in (("ref", a.ref), ("target", a.target)) if get(ip, "/json/state").get("ps") != k]
                if bad:
                    print(f"  preset {k:>2} FAIL (preset did not apply on {', '.join(bad)})", flush=True)
                    fails.append(k); continue
                # a capture with stream gaps is a broken instrument, not a verdict: it is never
                # scored, so re-measure the window (twice at most) instead of burning the preset.
                # Only capture health triggers a retry -- a scored FAIL is final; re-rolling
                # scored windows would be fishing for a friendlier measurement.
                for attempt in range(3):
                    meta = {"preset": k, "window": window, "ref": lamp_meta(a.ref), "tgt": lamp_meta(a.target)} if a.save_captures else None
                    res = {}
                    t1 = threading.Thread(target=lambda: res.__setitem__("ref", live(a.ref, window, role="ref")))
                    t2 = threading.Thread(target=lambda: res.__setitem__("tgt", live(a.target, window, role="target")))
                    if not a.current_only:
                        t1.start(); t2.start()
                    pr, pt = [], []
                    t0 = time.time()
                    while time.time() - t0 < window:  # wall clock: GET latency must not stretch past the capture
                        pr.append(get(a.ref, "/json/info")["leds"]["pwr"]); pt.append(get(a.target, "/json/info")["leds"]["pwr"])
                        time.sleep(a.interval)
                    mr, mt = sum(pr) / len(pr), sum(pt) / len(pt)
                    checks = []; line = f"ref {mr:5.0f} mA  target {mt:5.0f} mA"
                    if mr < 50 or mt < 50:  # ABL off reports ~0 -- a ratio against the floor guard is noise, not a verdict
                        line += "  current n/a (ABL off or dark)"
                    else:
                        r = mt / mr
                        checks.append(("current", 1 - a.tolerance <= r <= 1 + a.tolerance))
                        line += f"  ratio {r:.3f}"
                    if not a.current_only:
                        t1.join(); t2.join()
                        fr, ft = res.get("ref") or [], res.get("tgt") or []
                        if a.save_captures and fr and ft:
                            os.makedirs(a.save_captures, exist_ok=True)
                            with open(os.path.join(a.save_captures, f"verify-p{k}.json"), "w") as f:
                                json.dump({"meta": meta, "ref": fr, "tgt": ft}, f)
                        hr, ht = capture_health(fr, window), capture_health(ft, window)
                        # both lamps must deliver the same raster, or the two scores describe
                        # different pictures: a short frame rescopes the statistics, it does not raise
                        expect = max(hr["cells"], ht["cells"], a.width * a.height)
                        unhealthy = [f"{t}: {', '.join(r)}" for t, h in (("ref", hr), ("tgt", ht))
                                     for r in [capture_is_healthy(h, window, expect)] if r]
                        line += f"  hz {hr['hz']}/{ht['hz']} cov {hr['coverage']}/{ht['coverage']} gap {hr['max_gap']}/{ht['max_gap']} cells {hr['cells']}/{ht['cells']}"
                        if unhealthy:
                            if attempt < 2:
                                print(f"  preset {k:>2} capture unhealthy ({','.join(unhealthy)}) -- re-measuring ({attempt + 1}/2)", flush=True)
                                continue
                            checks.append(("capture", False)); line += f"  capture UNHEALTHY ({','.join(unhealthy)})"
                        else:
                            g = gate_scores(fr, ft)
                            checks += gate_checks(g, a)
                            line += "  " + gate_line(g)
                    break
                # an empty checks list is not a pass: it means every criterion was skipped
                # (ABL reporting under the floor, or --current-only with the structural ones off)
                bad = [c for c, ok in checks if not ok] or ([] if checks else ["no-criteria"])
                tested += 1
                print(f"  preset {k:>2} {line}  {'PASS' if not bad else 'FAIL ' + ','.join(bad)}", flush=True)
                fails += [] if not bad else [k]
            except Exception as e:  # a broken preset must not cost the remaining ~20 min of run
                # the capture threads run the full window regardless; leaving them streaming would
                # put the next preset's capture in competition with an orphan for the liveview
                for t in (t1, t2):
                    if t is not None and t.is_alive():
                        t.join()
                print(f"  preset {k:>2} FAIL (measurement error)", flush=True)
                print(f"preset {k} measurement error: {e}", file=sys.stderr)
                fails.append(k)
    finally:
        try:
            for ip in (a.ref, a.target):
                post(ip, "/json/state", {"on": True, "bri": 255, "ps": a.restore_preset})
        except Exception:
            print(f"verify: FAIL (could not restore preset; {tested}/{n} presets measured)")
            raise
    print(f"verify: {n - len(fails)}/{n} presets passed, {tested}/{n} measured")
    if tested != n:  # a preset that never reached a verdict must not vanish into a PASS
        print(f"verify: FAIL (only {tested} of {n} presets reached a verdict)")
    else:
        print("verify:", "PASS" if not fails else f"FAIL {fails}")
    sys.exit(0 if not fails else 1)


# WLED's table 2.8 (fleet/colour-contract.json), for a lamp that puts it on per-LED colours at the source.
GAMMA = [round((x / 255) ** 2.8 * 255) for x in range(256)]


def ginv(v):
    return min(range(256), key=lambda x: (abs(GAMMA[x] - v), x))


def cmd_push_frame(a):
    if a.frame:
        ref = json.load(open(a.frame))
    else:
        post(a.ref, "/json/state", {"seg": [{"id": 0, "frz": True}]}); time.sleep(0.5)
        ref = get(a.ref, "/json/live")["leds"]
        json.dump(ref, open("pushed_frame.json", "w"))
    def arr(inv):
        out = []
        for k, c in enumerate(ref):
            r, g, b = int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)
            if inv:
                r, g, b = ginv(r), ginv(g), ginv(b)
            out += [k, f"{r:02x}{g:02x}{b:02x}"]
        return out
    for ip, inv in ((a.target, a.target_input_gamma), (a.ref, a.ref_input_gamma)):
        if ip:
            post(ip, "/json/state", {"on": True, "bri": 255, "seg": [{"id": 0, "i": arr(inv)}]})
    print(f"frame ({len(ref)} cells) pushed; lamps are frozen — unfreeze with a preset or {{\"seg\":[{{\"frz\":false}}]}}")


def cmd_install(a):
    session = settings_access(a.host, a.credentials_file) if getattr(a, "credentials_file", None) else contextlib.nullcontext()
    with session as access:
        _cmd_install(a, access)


# Segment fields a recalled preset or a restored look must read back as written.
SEGMENT_KEYS = ("fx", "sx", "ix", "pal", "c1", "c2", "c3", "o1", "o2", "o3", "m12", "tp", "rY", "rev", "mi", "mY",
                "bm", "bri", "col", "start", "stop", "startY", "stopY", "on", "frz", "grp", "spc", "of", "cct",
                "set", "si", "sel")


def gif_frames(raw):
    """Number of images in a GIF, by walking its blocks."""
    if raw[:3] != b"GIF":
        return 0
    pos = 13 + (3 * (2 << (raw[10] & 7)) if raw[10] & 0x80 else 0)
    frames = 0

    def skip_sub_blocks(at):
        while raw[at]:
            at += raw[at] + 1
        return at + 1

    while pos < len(raw) and raw[pos] != 0x3B:
        if raw[pos] == 0x21:
            pos = skip_sub_blocks(pos + 2)
        elif raw[pos] == 0x2C:
            flags = raw[pos + 9]
            pos = skip_sub_blocks(pos + 11 + (3 * (2 << (flags & 7)) if flags & 0x80 else 0))
            frames += 1
        else:
            break
    return frames


class PlaylistInTheWay(Exception):
    """A playlist sent whole now shows a file the install was about to replace; nothing of that file was touched."""

    def __init__(self, name):
        super().__init__(name)
        self.name = name


STOP = []  # the signal deploy's handler noted (terminate)


def stop_point():
    """Between two steps of a rollout: a noted SIGTERM ends it here, on the failure path."""
    if STOP:
        raise Terminated(f"stopped by {STOP[0]}")


class LookFailure(SystemExit):
    """The look from before did not come back: an exit like the tool's others, told apart from them by its type."""


def look_request(before, shown=None):
    """The state request that puts a lamp back as `before` read it. "tt" is the one-shot transition ("transition" would
    stay as the lamp's setting). A lamp that showed an unchanged preset reports its id as "ps"; a segment write clears
    that, so "pd" names the preset the segments are, and what reads the preset (Home Assistant's select) still sees it.
    A segment write that names an effect also ends a running playlist (json.cpp), so a playlist recalled during the
    install does not outlive it.

    `shown` is the state the lamp reads now: a segment it has that `before` had not ends ({"id": n, "stop": 0}; json.cpp
    deserializeSegment, FX_fcn.cpp setGeometry). WLED takes "pd" only from a write that changes something (json.cpp
    deserializeState: `!root["pd"].isNull() && stateChanged`), and a look already on the lamp changes nothing; an empty
    "nl" object changes nothing either but counts as a change there, so the preset marker comes back also then."""
    request = {k: before[k] for k in ("on", "bri", "mainseg") if k in before}
    if before.get("pl", -1) > 0:
        # The lamp was playing a playlist: recalling it starts it again, and its entries set the segments.
        return request | {"tt": 0, "ps": before["pl"]}
    ids = {seg.get("id") for seg in before.get("seg", [])}
    ends = [{"id": seg["id"], "stop": 0} for seg in (shown or {}).get("seg", []) if seg.get("id") not in ids]
    request |= {"tt": 0, "seg": [dict(seg, n=seg.get("n", "")) for seg in before.get("seg", [])] + ends}
    if before.get("ps", -1) > 0:
        request |= {"pd": before["ps"], "nl": {}}
    return request


def remap_restored_look(before, old, new):
    """Keep the displayed look's identity when an install moves or removes its preset slot."""
    restored = dict(before)
    for field in ("ps", "pl"):
        slot = str(before.get(field, -1))
        if int(slot) <= 0:
            continue
        preset = (old or {}).get(slot)
        matches = [int(k) for k, value in new.items() if preset and value == preset]
        if field == "pl" and not matches:
            sys.exit("REFUSED: the running playlist changes or disappears; stop it before installing")
        restored[field] = int(slot) if int(slot) in matches else min(matches, default=-1)
    return restored


# WLED 16.0.1's Image effect keeps the GIF it plays open and reads on through that handle (image_loader.cpp). A file
# replaced under it keeps its old blocks for that handle (littlefs), while File::size() asks the path and reports the
# new length; at the old end the decoder reads short, fails, and the segment stands on its last frame until its name
# changes or it is reset. A new effect resets it and ends the playback (FX_fcn.cpp resetIfRequired); with "tt": 0 the
# write triggers a draw even on a lamp that is off (json.cpp stateUpdated, led.cpp applyFinalBri, wled.cpp).
IMAGE_FX = 53


def end_image_playback(host, state, names, looks=None):
    """Switch off the Image effect on every segment of `state` that plays one of `names`; returns those segments."""
    held = [seg for seg in state.get("seg", []) if seg.get("fx") == IMAGE_FX and seg.get("n") in names]
    if held:
        look_changed(looks)
        # A frozen segment is not reset until it thaws (FX_fcn.cpp service): it thaws for the upload too.
        post(host, "/json/state", {"tt": 0, "seg": [{"id": seg.get("id", 0), "fx": 0} | ({"frz": False} if seg.get("frz") else {})
                                                   for seg in held]})
        time.sleep(1)  # the reset runs on the next draw (23 ms at 42 fps); a second leaves room for a busy loop
    return held


# esp_littlefs's block (CONFIG_LITTLEFS_BLOCK_SIZE, the ESP32 flash sector): a file takes whole blocks.
LFS_BLOCK = 4096


def littlefs_blocks(size):
    """The blocks littlefs gives a file of `size` bytes: its CTZ skip-list stores ctz(i) + 1 pointers of 4 bytes in
    block i (lfs.c lfs_ctz_index, which this follows for the file's last byte)."""
    if size <= 0:
        return 0
    off, room = size - 1, LFS_BLOCK - 2 * 4
    i = off // room
    if i:
        i = (off - 4 * (bin(i - 1).count("1") + 2)) // room
    return i + 1


def free_bytes(host, most=False):
    """The room the lamp's file system has at least (or with `most`, at most): /json/info "fs" gives used and total
    bytes / 1000, rounded down (json.cpp)."""
    fs = get(host, "/json/info").get("fs", {})
    return (fs.get("t", 0) - fs.get("u", 0)) * 1000 + (999 if most else -999)


def file_sizes(host):
    """The lamp's own listing of its files (wled_server.cpp /edit func=list, behind the PIN): path -> size."""
    return {"/" + entry["name"].lstrip("/"): entry["size"] for entry in get(host, "/edit?func=list")}


def still_whole(host, name, previous, attempts=3):
    """Whether the lamp still holds `previous` as `name`: True when listed at its length and read back whole, False
    when listed otherwise or read whole as other bytes, None when listed at its length but every read failed or came
    short: then nothing is sure, and the copy is left as it is."""
    if file_sizes(host).get(name) != len(previous):
        return False
    for attempt in range(attempts):
        try:
            raw = readback(host, name, timeout=60, attempts=1)
        except (OSError, RuntimeError):
            raw = None
        if raw == previous:
            return True
        if raw is not None and len(raw) == len(previous):
            return False
        time.sleep(5)
    return None


class FileFailure(SystemExit):
    """A file that did not land. `whole` says whether the lamp holds a whole copy (the old one) under its name."""

    def __init__(self, name, message, whole):
        super().__init__(message)
        self.name, self.whole = name, whole


def make_room(host, name, size, sizes):
    """Deletes the lamp's copy of `name` when `size` bytes do not fit beside it; False when the lamp refuses."""
    if name not in sizes or littlefs_blocks(size) * LFS_BLOCK <= free_bytes(host):
        return True
    return delete_file(host, name) == 200


def replace_file(host, name, raw, previous):
    """Puts `raw` on the lamp as `name` and reads it back; exits (FileFailure) when it does not land.

    WLED 16.0.1 opens an upload under its name for writing (wled_server.cpp handleUpload, "w"); littlefs commits the
    new copy whole at close and keeps the old copy's blocks until then, and a write that runs out of room is never
    committed. So a copy that fits beside the old one is written over it; where it does not (the curtain's 107 KB free
    beside its 136 to 219 KB GIFs), the old copy is deleted first. Before that the old copy as read (`previous`) must be
    whole by the lamp's own listing, and after it every failure puts that copy back and reads it back."""
    sizes = file_sizes(host)
    if name in sizes and len(previous) != sizes[name]:
        raise FileFailure(name, f"{name}: the lamp's copy read {len(previous)} of its {sizes[name]} bytes; nothing of it "
                                "was deleted or written", True)
    # Refused where it cannot fit even with the old copy gone: before the delete, not after three tries and a put-back.
    # One block stays for the marker deploy writes last: a lamp filled to the last block would latch on every run.
    room = free_bytes(host, most=True) + (littlefs_blocks(sizes[name]) * LFS_BLOCK if name in sizes else 0)
    if (littlefs_blocks(len(raw)) + 1) * LFS_BLOCK > room:
        raise FileFailure(name, f"{name} does not fit: it needs {littlefs_blocks(len(raw))} blocks and one block for the "
                                f"marker, the lamp has room for {max(room, 0) // LFS_BLOCK} even without its old copy; "
                                "nothing of it was deleted or written", True)
    if not make_room(host, name, len(raw), sizes):
        raise FileFailure(name, f"{name}: the lamp did not delete its old copy; nothing of the new one was written", True)
    if put_file(host, name, raw):
        print(f"file {name}: written | readback ok: True")
        return
    if name not in sizes:
        delete_file(host, name)  # no cut-off copy stays under a name a preset may show
        raise FileFailure(name, f"{name}: the lamp does not read back the uploaded bytes; it holds no copy of it", False)
    # A copy that is still whole (no upload got through) is left as it is: putting it back would delete it first.
    whole = still_whole(host, name, previous)
    if whole is None:
        raise FileFailure(name, f"{name}: the lamp does not read back the uploaded bytes; its copy is listed at its old "
                                "length but never read back whole; left as it is", True)
    back = whole or (make_room(host, name, len(previous), file_sizes(host)) and put_file(host, name, previous))
    print(f"previous {name} put back:", "OK" if back else "FAILED")
    raise FileFailure(name, f"{name}: the lamp does not read back the uploaded bytes; " + (
        "its previous copy is back" if back else "its previous copy could not be put back"), back)


def look_restored(before, after):
    """Whether the state `after` read, once look_request(before) was written, shows the look `before` read."""
    request = look_request(before)
    now = {seg.get("id"): seg for seg in after.get("seg", [])}
    # Which playlist plays, if any, must be as before; a playlist's own entries then decide brightness and segments.
    same = after.get("on") == before.get("on") and after.get("pl", -1) == before.get("pl", -1)
    if "seg" in request:
        # A restored look also needs the same set of active segments.
        same = same and set(now) == {seg.get("id") for seg in request["seg"]}
        same = same and all(after.get(key) == before[key] for key in ("bri", "mainseg") if key in before) and all(
            now.get(seg.get("id"), {}).get(key) == seg.get(key)
            for seg in request["seg"] for key in SEGMENT_KEYS if key in seg)
        # The name is the GIF an Image look plays, the only field two such looks differ in; WLED reports no "n" for a
        # segment without a name (json.cpp serializeSegment), and look_request writes "" for it.
        same = same and all(now.get(seg.get("id"), {}).get("n", "") == seg["n"] for seg in request["seg"])
        same = same and (before.get("ps", -1) <= 0 or after.get("ps") == before["ps"])
    return same


BOOT_COLOURS = [[255, 160, 0], [0, 0, 0], [0, 0, 0]]


class Change:
    """What the tool's own change of the lamp (a restart, the end of a file's playback) left, field by field: `whole`
    says whether a state is still all of it and nothing else, `undo` gives the request that puts back, from the state
    before, each field the change left that the lamp still shows as it left it (fields another writer has set since
    stay as that writer set them), and `told` says how a state differs from it."""

    def __init__(self, whole, undo, told):
        self.whole, self.undo, self.told = whole, undo, told


def presets_of(raw):
    """A presets.json read from the lamp, or None when it does not read as one."""
    try:
        presets = json.loads(raw)
    except (TypeError, ValueError):
        return None
    return presets if isinstance(presets, dict) else None


def boot_change(before, boot, presets=None, stopped=False):
    """What a restart leaves, from cfg "def" `boot` (wled.cpp beginStrip, presets.cpp): its power and brightness and
    default segments, or with a boot preset that preset (its power, brightness and segments) or its playlist. A boot
    preset `presets` lacks is not applied (presets.cpp: ERR_FS_PLOAD), so that lamp boots plain. After the flash
    stopped a boot playlist on a dark lamp (`stopped`), it is that lamp dark without a playlist. A lamp another writer
    switched off during the upload reads the same as a restart into a dark boot state and cannot be told from it: its
    look is written back."""
    ps = boot.get("ps", 0)
    preset = (presets or {}).get(str(ps)) if ps else None
    if ps and presets is not None and not isinstance(preset, dict):
        ps = 0
    plain = not ps
    known = plain or (isinstance(preset, dict) and "playlist" not in preset)
    on = boot.get("on") if plain or not known else preset.get("on", boot.get("on"))
    bri = boot.get("bri") if plain or not known else preset.get("bri", boot.get("bri"))
    if known and not plain:
        segs = {seg.get("id", n): (seg.get("fx", 0), seg.get("n", "")) for n, seg in enumerate(preset.get("seg", []))
                if seg.get("stop") != 0}

    def booted_segments(state):
        if plain:  # a default segment: effect 0, no name, WLED's orange and black (FX.h DEFAULT_COLOR 0xFFA000)
            return all(seg.get("fx", 0) == 0 and not seg.get("n") and
                       [list(c[:3]) for c in seg.get("col", BOOT_COLOURS)] == BOOT_COLOURS for seg in state.get("seg", []))
        return known and {seg.get("id"): (seg.get("fx"), seg.get("n", "")) for seg in state.get("seg", [])} == segs

    def whole(state):
        if ps:
            return state.get("ps") == ps or state.get("pl") == ps or \
                (stopped and not state.get("on") and state.get("pl", -1) < 0)
        return (bool(state.get("on")) == bool(on) and state.get("bri") == bri and state.get("ps", -1) <= 0
                and state.get("pl", -1) < 0 and booted_segments(state))

    def undo(state):
        request = {}
        # The power goes back where it reads as the boot's, but never lights a lamp that reads dark while another
        # writer's fields show: that writer may keep it dark. A whole boot state takes the whole look (put_look_back).
        if known and bool(state.get("on")) == bool(on) and (state.get("on") or not before.get("on")):
            request["on"] = before.get("on")
        if known and state.get("bri") == bri:
            request |= {"bri": before.get("bri"), "on": request.get("on", state.get("on"))}  # a bare bri switches on
        if known and booted_segments(state) and "seg" in look_request(before, state):
            request["seg"] = look_request(before, state)["seg"]
        return request

    def told(state):
        boots = "no preset, default segments" if plain else f"preset {ps}" if known else f"preset or playlist {ps}"
        return (f"not the boot state the restart leaves (expected on {bool(on)}, bri {bri}, {boots}; read on "
                f"{bool(state.get('on'))}, bri {state.get('bri')}, preset {state.get('ps', -1)}, effects "
                f"{[seg.get('fx') for seg in state.get('seg', [])]})")
    return Change(whole, undo, told)


def playback_change(shown, held):
    """What end_image_playback leaves: `shown` with the segments `held` on effect 0 (thawed), the preset marker cleared
    and no playlist (json.cpp). Undone per segment: an effect still 0 gets its own back."""
    ids = {seg.get("id") for seg in held}
    left = dict(shown, ps=-1, pl=-1, seg=[dict(seg, fx=0) if seg.get("id") in ids else seg for seg in shown.get("seg", [])])

    def undo(state):
        now = {seg.get("id"): seg for seg in state.get("seg", [])}
        writes = [{"id": seg.get("id"), "fx": seg.get("fx")} | ({"frz": True} if seg.get("frz") else {})
                  for seg in held if now.get(seg.get("id"), {}).get("fx") == 0]
        return {"seg": writes} if writes else {}

    def told(state):
        return (f"not the state the end of a file's playback leaves (expected effect 0 on segments {sorted(ids)}; read "
                f"on {bool(state.get('on'))}, bri {state.get('bri')}, effects {[seg.get('fx') for seg in state.get('seg', [])]})")
    return Change(lambda state: look_restored(left, state), undo, told)


def took_fields(request, state):
    """Whether `state` shows every field `request` wrote: power, brightness and each segment's fields, an ended one
    gone."""
    if any(key in request and bool(state.get(key)) != bool(request[key]) if key == "on" else
           key in request and state.get(key) != request[key] for key in ("on", "bri")):
        return False
    now = {seg.get("id"): seg for seg in state.get("seg", [])}
    for write in request.get("seg", []):
        if write.get("stop") == 0:
            if write.get("id") in now:
                return False
        elif any(now.get(write.get("id"), {}).get(key, "" if key == "n" else None) != value
                 for key, value in write.items() if key in SEGMENT_KEYS + ("on", "n", "frz")):
            return False
    return True


def put_look_back(host, before, missing=(), change=None):
    """Writes the look `before` read back onto the lamp, after the tool's own `change` (a Change). A lamp that still
    shows all of that change and nothing else gets the whole look back: "restored" when it took it, read from its answer
    to the write ("v": WLED serves the state as the write left it, before another writer's request is handled;
    wled_server.cpp), None when it did not, and whether it still shows it 1.5 s later; a saved playlist is recalled
    asynchronously (presets.cpp applyPreset), so for one the later read decides both. A lamp another writer has set
    since gets back only the change's fields it still shows as the change left them, and its other fields stand: "left"
    when it took those (or none were left), None when not. A look that plays a file in `missing` (one the lamp no longer
    holds whole) is not taken, whatever the lamp answers. Returns the outcome, whether it was kept, and how the state
    differed from the change (None when it did not)."""
    shown = get(host, "/json/state")
    lost = any(seg.get("fx") == IMAGE_FX and seg.get("n") in missing for seg in before.get("seg", []))
    if change is not None and not change.whole(shown):
        request = change.undo(shown)
        if not request:
            return "left", True, change.told(shown)
        answer = post(host, "/json/state", {"tt": 0} | request | {"v": True})
        try:
            reply = json.loads(answer)
        except (TypeError, ValueError):
            reply = None
        took = reply if isinstance(reply, dict) and "seg" in reply else get(host, "/json/state")
        named = {write.get("n", seg.get("n")) for write in request.get("seg", [])
                 for seg in before.get("seg", []) if seg.get("id") == write.get("id")}
        return ("left" if took_fields(request, took) and not named & set(missing) else None), True, change.told(shown)
    request = look_request(before, shown)
    answer = post(host, "/json/state", request | {"v": True})
    time.sleep(1.5)  # outlast a preset's own transition and a recalled playlist's first entry
    later = get(host, "/json/state")
    try:
        reply = json.loads(answer)
    except (TypeError, ValueError):
        reply = None
    took = reply if "seg" in request and isinstance(reply, dict) and "seg" in reply else later
    return ("restored" if look_restored(before, took) and not lost else None), look_restored(before, later), None


CHANGED = "changed"


def look_changed(looks):
    """The tool is about to change the lamp's look (power, brightness, segments and preset marker as /json/state reports
    them): a restart, the end of a playback, an upload that resets the segments. A restart's or a playback end's mark
    comes before its write, so a write the lamp applied whose answer was lost counts too; an upload's comes once curl
    has returned, whatever the lamp answered. Until a restore that took is recorded after this mark, the look counts
    as not back."""
    if looks is not None:
        looks.append(CHANGED)


def look_label(looks):
    """deploy's "look", whatever ended the run: "left" when the tool changed the lamp's look (or sent a change that may
    have reached it) and no restore took after its last change, or when another writer's look stands; "restored" when
    the tool put it back; "untouched" when the tool changed none of it."""
    if looks[-1:] == [CHANGED] or "left" in looks:
        return "left"
    return "restored" if "restored" in looks else "untouched"


def restore_look(host, before, missing=(), change=None, looks=None):
    """Put back power, brightness, segments with their names and the preset marker as read before the tool's change
    (put_look_back); None when the lamp did not take them, "left" when another writer had set it since and only the
    change's own fields went back. A look another writer sets after the lamp took this one passes. The outcome is added
    to `looks`."""
    outcome, kept, note = put_look_back(host, before, missing, change)
    if outcome == "left":
        print(f"look left: the tool's own change went back where the lamp still showed it, the rest stands ({note})")
    elif note:
        print(f"look MISMATCH: the tool's own change did not go back ({note})")
    else:
        print("look restored:", ("OK" + ("" if kept else "; something else changed it afterwards")) if outcome else
              "MISMATCH" + ("; it plays a file the lamp does not hold whole" if missing else ""))
    if outcome and looks is not None:
        looks.append(outcome)
    return outcome


def _cmd_install(a, access=None):
    # Presets the lamp already holds, with no file a preset shows changed, are not recalled: a recall shows on the lamp
    # (and on everything that follows it), so an install that only adds a file leaves the look alone.
    held = held_raw = None
    if a.presets:
        try:
            held_raw = readback(a.host, "/presets.json", timeout=60, attempts=2)  # 60 s each: one more try, not three
        except FileNotFoundError:
            held_raw = b""
        try:
            held = json.loads(held_raw)
        except ValueError:
            held = None
    # deploy recalls nothing on screen (operator, 2026-12-01: "Stay on look"); a hand-run install checks every preset.
    walk = getattr(a, "recall", True)
    if a.presets and walk:
        with open(a.presets) as stream:
            if not any(json.load(stream).values()):
                sys.exit("REFUSED: no testable presets")
    recall = walk and a.presets and held != json.load(open(a.presets))
    playing = get(a.host, "/json/state") if a.presets else None
    look = playing if getattr(a, "restore", False) else None
    if look and recall:
        look = remap_restored_look(look, held, json.load(open(a.presets)))
    animated, changed, restart_look, whole, booted = {}, set(), None, False, {}
    looks = getattr(a, "looks", None)
    written = getattr(a, "written", None)
    wrote = written.append if written is not None else (lambda name: None)
    if a.ledmap:
        raw = open(a.ledmap, "rb").read()
        if b'"map":[' not in raw:
            sys.exit("REFUSED: ledmap must contain the exact bytes \"map\":[ (WLED 16 scans the raw file for them)")
        matched = put_file(a.host, "/ledmap.json", raw)
        print("ledmap: readback ok:", matched)
        if not matched:
            sys.exit("ledmap.json did not read back as written")
        wrote("ledmap.json")
        if not a.reboot:
            post(a.host, "/json/state", {"ledmap": 0})
    for n, f in enumerate(a.palette or []):
        with open(f, "rb") as stream:
            matched = put_file(a.host, f"/palette{n}.json", stream.read())
        print(f"palette{n}: readback ok:", matched)
        if not matched:
            sys.exit(f"palette{n}.json did not read back as written")
        wrote(f"palette{n}.json")
    pending = []
    for path in getattr(a, "file", None) or []:
        name, raw = "/" + os.path.basename(path), open(path, "rb").read()
        try:
            previous = readback(a.host, name, timeout=60, attempts=2)
        except FileNotFoundError:
            previous = None
        if previous == raw:
            print(f"file {name}: already on the lamp")
            continue
        pending.append((path, name, raw, previous if previous is not None else b""))
    # A file the Image effect plays must not change under it: its playback ends first and starts again afterwards.
    # deploy keeps a playlist sent whole running instead: it looks before each file and stops where one is shown.
    shown = get(a.host, "/json/state") if pending else {}
    keep = getattr(a, "keep_playlist", False) and shown.get("pl") == 0
    stopped = [] if keep else end_image_playback(a.host, shown, {name[1:] for _, name, _, _ in pending}, looks)
    failure = None
    try:
        for path, name, raw, previous in pending:
            stop_point()
            if keep and any(seg.get("fx") == IMAGE_FX and seg.get("n") == name[1:]
                            for seg in get(a.host, "/json/state").get("seg", [])):
                raise PlaylistInTheWay(name[1:])
            changed.add(name[1:])
            replace_file(a.host, name, raw, previous)
            wrote(name[1:])
            if gif_frames(raw) > 1:
                animated[name[1:]] = gif_frames(raw)
    except FileFailure as error:
        failure = error
        raise
    finally:
        missing = {failure.name[1:]} if failure is not None and not failure.whole else set()
        if stopped and not restore_look(a.host, shown, missing, playback_change(shown, stopped), looks):
            if failure is not None:
                raise SystemExit(f"{failure}; the look from before the upload did not come back")
            raise LookFailure("the look from before the upload did not come back")
    if a.presets:
        names = {ws.get("n") for v in json.load(open(a.presets)).values() if v for ws in v.get("seg", [])}
        recall = walk and (recall or bool(changed & names))
        if recall and playing.get("pl") == 0:
            # A playlist sent whole (Home Assistant's curtain cycle) runs as playlist 0 (playlist.cpp loadPlaylist); a
            # recall ends it (presets.cpp applyPreset) and its entries are nowhere to start it again from. It reads each
            # preset from the file when it comes to it, so the new presets show without a recall.
            print("presets: not recalled: the lamp plays a playlist sent to it whole, which a recall would end for good")
            recall, whole = False, True
    stop_point()
    if a.presets and held_raw == compact_presets(json.load(open(a.presets))):
        print("presets: already on the lamp" + ("" if recall or whole or not walk else "; no file they show changed, not recalled"))
    elif a.presets:
        # The same presets in another form (the repository's readable one, from before 2026-11-11) are sent once
        # more, compact, and not recalled: nothing a preset shows has changed.
        sent = upload_presets(a.host, json.load(open(a.presets)))
        if sent:
            wrote("presets.json")
        print("presets:", "written compact" if sent else "NOT WRITTEN", "| readback ok:", sent,
              "" if recall or whole or not walk else "| same presets as before, not recalled")
        if not sent:
            # The lamp may hold a cut-off file now: what it held before goes back, and nothing is recalled.
            if held is not None:
                print("previous presets put back:", "OK" if upload_presets(a.host, held) else "FAILED")
            sys.exit("presets.json did not arrive on the lamp as written")
    stop_point()
    applied_overrides = None
    if a.cfg:
        needs, overrides = cfg_requirements(json.load(open(a.cfg)))
        if needs:
            info = get(a.host, "/json/info")
            unmet = [f"{k} {info.get(k)!r}, wanted {v!r}" for k, v in needs.items() if info.get(k) != v]
            if unmet:
                sys.exit(f"REFUSED: {a.cfg} needs a lamp whose /json/info reads {needs}; it reads {'; '.join(unmet)}. "
                         "Nothing written: flash an image that carries it first")
        before = get(a.host, "/json/cfg")
        if not cfg_unapplied(overrides, before):
            # A body that names the outputs makes the lamp build them again (cfg.cpp sets doInitBusses, wled.cpp
            # runs finalizeInit), and every effect starts over: what the lamp already reads back is not written.
            print("cfg: already as written")
        else:
            applied_overrides = overrides
            payload = cfg_payload(overrides, before)
            planned = connect_only_planned(before, payload)
            # Refused before anything is written, so a run after the show still sees the change and restarts.
            if planned and not a.reboot and get(a.host, "/json/info").get("live"):
                sys.exit(f"cfg: {', '.join(planned)} would change and take effect only when the lamp connects, but it "
                         "plays a live stream: nothing written, run again when the show is over")
            shown = get(a.host, "/json/state") if planned and not a.reboot else None
            if payload:
                post(a.host, "/json/cfg", payload); time.sleep(1)
            after = get(a.host, "/json/cfg")
            # A locked lamp does not hear its OTA switches in that body: they go through the security form.
            switches = {k: v for k, v in overrides.get("ota", {}).items()
                        if k in OTA_SWITCHES and after.get("ota", {}).get(k, False) != v}
            if switches and access is not None:
                access.write_security(after.get("ota", {}) | switches)
                if matrix_cleared(overrides) and (after.get("hw") or {}).get("led", {}).get("matrix"):
                    # Wait for /settings/sec's flash write to settle before /settings/2D on unpatched 16.0.1
                    # (cfg.cpp:839 clears configNeedsWrite after writing flash, dropping a concurrent /settings/2D).
                    if wait_cfg_persisted(a.host, lambda d: all(
                            d.get("ota", {}).get(k, False) == v for k, v in switches.items())) is None:
                        time.sleep(1)
                after = get(a.host, "/json/cfg")
            # WLED 16.0.1 cfg.cpp ignores a null/absent hw.led.matrix; only POST /settings/2D SOMP=0 leaves 2D mode.
            # Run after write_security because /settings/2D updates lastEditTime, which resets OP's 3 s cooldown.
            if matrix_cleared(overrides) and (after.get("hw") or {}).get("led", {}).get("matrix"):
                if access is not None:
                    access.unlock()
                status = settings_request(a.host, "/settings/2D", {"SOMP": "0"})
                if status != 200:
                    sys.exit(f"cfg: /settings/2D rejected 1D strip switch (SOMP=0, HTTP {status})")
                disk = wait_cfg_persisted(a.host, lambda d: not (d.get("hw") or {}).get("led", {}).get("matrix"))
                if disk is None:
                    time.sleep(1)
                elif (disk.get("hw") or {}).get("led", {}).get("matrix"):
                    sys.exit("cfg: /settings/2D cleared matrix in RAM, but /cfg.json on flash still holds hw.led.matrix")
                after = get(a.host, "/json/cfg")
            bad = cfg_unapplied(overrides, after)
            # The body carries the lamp's own remotes (cfg_payload), so a list that changed was dropped by the write;
            # an overlay that names the list is checked against it by cfg_unapplied instead.
            remotes0, remotes1 = (c.get("nw", {}).get("linked_remote") for c in (before, after))
            if remotes0 != remotes1 and "linked_remote" not in overrides.get("nw", {}):
                bad.append(f"nw.linked_remote: {json.dumps(remotes0)} -> {json.dumps(remotes1)}")
            print("cfg:", "applied" if not bad else "MISMATCH")
            for b in bad:
                print("  ", b)
            if bad:
                sys.exit("cfg overrides did not land as written")
            wrote("cfg")
            connect = connect_only_changes(before, after)
            if connect and not a.reboot:
                print("cfg:", ", ".join(connect), "changed and take effect only when the lamp connects: rebooting")
                a.reboot = True
                if not geometry_changed(before, after):
                    booted = after.get("def", {})
                    restart_look = shown or get(a.host, "/json/state")
    if a.reboot:
        look_changed(looks)
        post(a.host, "/json/state", {"rb": True})
        for _ in range(30):
            time.sleep(4)
            try:
                get(a.host, "/json/info"); break
            except Exception:
                pass
        if access is not None:
            access.unlock()  # the restart closed the PIN session (wled.h correctPIN); what follows may need it
        if applied_overrides is not None:
            after_reboot = cfg_unapplied(applied_overrides, get(a.host, "/json/cfg"))
            if after_reboot:
                print("cfg after reboot: MISMATCH")
                for b in after_reboot:
                    print("  ", b)
                sys.exit("cfg overrides did not survive reboot")
    # A restart lands on the boot state; a recall puts the look back itself (--restore), otherwise this does.
    if restart_look is not None and not recall and not restore_look(
            a.host, restart_look, change=boot_change(restart_look, booted, presets_now(a.host)), looks=looks):
        raise LookFailure("the look from before the restart did not come back")
    stop_point()
    info = get(a.host, "/json/info")
    print("rebooted:" if a.reboot else "live:", info["ver"], "matrix", info["leds"].get("matrix"),
          "ledmap", get(a.host, "/json/state").get("ledmap"), "custom palettes", info.get("cpalcount"))
    if a.effects:
        wrong = effect_id_mismatches(a.host, a.effects)
        print("effect IDs:", "all OK" if not wrong else "MISMATCH")
        for w in wrong:
            print("  ", w)
        if wrong:
            sys.exit("effect IDs on the lamp do not match glorb/wled16-port/effects.json -- "
                     "reread /json/eff and remap presets.json before installing")
    if a.palette and info.get("cpalcount", 0) < len(a.palette):
        sys.exit(f"custom palettes: lamp reports {info.get('cpalcount')}, uploaded {len(a.palette)}")
    if recall:
        want = json.load(open(a.presets)); bad, off, taken = [], [], []
        keys = SEGMENT_KEYS
        shown = get(a.host, "/json/state").get("ps", -1)
        for k, v in want.items():
            if not v:
                continue
            # A lamp that names another preset than the one recalled gets the recall once more: something else may
            # have recalled a look of its own in between, which says nothing about this preset (2026-11-25: Home
            # Assistant's theme rule set an Exoy lamp to its theme look one second after the recall of preset 125).
            before = shown
            for _ in range(2):
                post(a.host, "/json/state", {"on": True, "ps": int(k)}); time.sleep(1.5)  # outlast the preset's own transition
                state = get(a.host, "/json/state"); shown = state.get("ps", -1)
                if shown == int(k) or state.get("pl") == int(k):
                    break
            segs = state["seg"]
            ok, note = not state.get("error"), f" error {state['error']}" if state.get("error") else ""
            if shown != int(k) and state.get("pl") != int(k):
                ok = False
                if shown not in (-1, before):
                    note += f" preset {shown} was recalled by something else during the check"
                    taken.append(k)
                else:
                    note += " requested preset did not apply"
            for field in ("on", "bri"):
                if field in v and state.get(field) != v[field]:
                    ok, note = False, note + f" {field}: wanted {v[field]!r}, lamp has {state.get(field)!r}"
            if not state.get("on") and v.get("on") is not False:
                # The recall switched the lamp on and something else switched it off again: nothing moves on a lamp
                # that is off, so the check below would measure that, not the preset. A preset that switches the lamp
                # off itself ("on": false, the couch's boot layout) leaves it off as written.
                ok, note = False, note + " switched off by something else during the check"
                off.append(k)
            if "playlist" in v:
                # A playlist holds no segments of its own (its entries are presets checked above or below): the lamp
                # must report it as the playlist it plays.
                ok &= state.get("pl") == int(k)
                print(f"  preset {k:>2} {v.get('n', ''):<26} {'OK' if ok else 'MISMATCH'}{note} playlist")
                bad += [] if ok else [k]
                continue
            # An animated GIF that this run uploaded must move on the lamp: liveview shows what the Image effect draws.
            moving = next((ws["n"] for ws in v["seg"] if ws.get("n") in animated), None)
            if moving and state.get("on"):
                distinct = len({"".join(leds) for _, leds in live(a.host, 3)})
                ok &= distinct >= 3
                note += f" {distinct} different liveview frames in 3 s"
            for n, ws in enumerate(v["seg"]):
                sid = ws.get("id", n)  # trailing {"stop":0} deletion stubs carry no id
                s = next((x for x in segs if x.get("id") == sid), {})
                if ws.get("stop") == 0:
                    ok &= s.get("stop", 0) == 0
                else:
                    ok &= all(s.get(x) == ws.get(x) for x in keys if x in ws)
                    if "n" in ws:
                        ok &= s.get("n", "") == ws["n"]
                    if 180 < ws.get("pal", 0) <= 200 and ws["pal"] < 201 - info.get("cpalcount", 0):
                        ok = False  # custom palette id with no uploaded file behind it
            print(f"  preset {k:>2} {v.get('n', ''):<26} {'OK' if ok else 'MISMATCH'}{note}")
            bad += [] if ok else [k]
        print("preset verification:", "all OK" if not bad else f"MISMATCH {bad}")
        restored = restore_look(a.host, look) if look else True
        if bad:
            sys.exit(f"presets {bad} do not show on the lamp as written" + (
                f"; the lamp was switched off during the check of {off} (a home automation or a remote): run "
                "again when nothing switches it off" if off else "") + (
                f"; another look was recalled during the check of {taken} (a home automation or a remote): run "
                "again when nothing changes the look" if taken else ""))
        if not restored:
            raise LookFailure("the look from before the install did not come back")


def effect_id_mismatches(host, effects):
    """The effect IDs whose names on the lamp differ from the map in the file `effects` ({id: name}). The usermod
    registers with addEffect(255, ...), so WLED assigns the IDs at boot and a WLED update that shifts its mode table
    would silently point every preset at a stock effect of the same number: the names behind the IDs are checked."""
    want, eff = json.load(open(effects)), get(host, "/json/eff")
    if not want:
        raise ValueError("empty effect map: no effect IDs checked")
    wrong = []
    for fx, name in sorted(want.items(), key=lambda kv: int(kv[0])):
        got = eff[int(fx)] if int(fx) < len(eff) else "<out of range>"
        if got != name:
            wrong.append(f"fx {fx}: expected {name!r}, lamp has {got!r}")
    return wrong


def _merged(base, over):
    out = json.loads(json.dumps(base))
    for k, v in over.items():
        out[k] = _merged(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else json.loads(json.dumps(v))
    return out


def wait_cfg_persisted(host, predicate, attempts=10, interval=0.5):
    """Poll /cfg.json on flash until `predicate(cfg)` holds; returns the last parsed dict or None if 404/unreadable."""
    last = None
    for attempt in range(attempts):
        try:
            raw = read_file(host, "/cfg.json")
        except (OSError, http.client.HTTPException):
            raw = b""
        else:
            if raw is None:
                return None
        try:
            parsed = json.loads(raw)
        except ValueError:
            parsed = None
        if isinstance(parsed, dict):
            last = parsed
            if predicate(last):
                return last
        if attempt < attempts - 1:
            time.sleep(interval)
    return last


def matrix_cleared(overrides):
    """Whether `overrides` explicitly requests 1D strip mode via hw.led.matrix: null."""
    led = (overrides.get("hw") or {}).get("led") if isinstance(overrides, dict) else None
    return isinstance(led, dict) and "matrix" in led and led["matrix"] is None


def geometry_changed(before, after):
    """Whether LED 2D/1D mode or bus output layout/types changed, making pre-cfg segments incompatible."""
    def shape(cfg):
        led = (cfg.get("hw") or {}).get("led") if isinstance(cfg, dict) else None
        led = led if isinstance(led, dict) else {}
        ins = tuple((b.get("start"), b.get("len"), b.get("type"))
                    for b in (led.get("ins") or ()) if isinstance(b, dict))
        return bool(led.get("matrix")), ins
    return shape(before) != shape(after)


def cfg_payload(overrides, current):
    """The /json/cfg body for `overrides` on a lamp whose cfg reads `current`.

    WLED 16 clears the paired ESP-NOW remotes on every /json/cfg write that carries no
    "nw" block: cfg.cpp runs linked_remotes.clear() before it looks for nw.linked_remote
    (since PR 4654, 16.0.0 through main). So the lamp's own espnow flag and remote list
    ride along, unless the overrides set "nw" themselves.

    A write with a "um" block runs every usermod's readFromConfig() on it (cfg.cpp), and one
    that reads a missing key as its default (syslog_events.cpp: host, port, hostname) resets
    it. So an override's "um" goes out over the lamp's own usermod blocks."""
    payload = json.loads(json.dumps(overrides))
    if matrix_cleared(payload):
        del payload["hw"]["led"]["matrix"]
        if not payload["hw"]["led"]:
            del payload["hw"]["led"]
        if not payload["hw"]:
            del payload["hw"]
    if not payload:
        return payload
    nw = current.get("nw") if isinstance(current, dict) else None
    if "nw" not in payload and isinstance(nw, dict):
        carry = {k: nw[k] for k in ("espnow", "linked_remote") if k in nw}
        if carry:
            payload["nw"] = carry
    um = current.get("um") if isinstance(current, dict) else None
    if isinstance(payload.get("um"), dict) and isinstance(um, dict):
        payload["um"] = _merged(um, payload["um"])
    return payload


# Settings WLED 16.0.1 uses only when it connects (wled.cpp initConnection, initInterfaces): ESP-NOW starts, the
# Wi-Fi sleep mode and transmit power are set, the hostname and mDNS name are taken and Alexa is set up there. A
# /json/cfg write stores them (cfg.cpp) without a reconnect, so a lamp that boots with ESP-NOW off and gets it from
# an install hears no remote until it restarts (TycDodecaLinks and TycDodecaRechts, 2026-11-20: paired, last remote
# heard none, deaf to every press). Left out because no overlay writes them: nw.ins, nw.dns, ap.*, the sync and
# E1.31 ports, ota.aota.
CONNECT_ONLY = (("nw", "espnow"), ("wifi", "sleep"), ("wifi", "txpwr"), ("id", "mdns"), ("id", "inv"))


def _connect_value(cfg, path):
    part = cfg.get(path[0]) if isinstance(cfg, dict) else None
    return part.get(path[1]) if isinstance(part, dict) else None


def connect_only_changes(before, after):
    """The connect-only settings (CONNECT_ONLY) whose value differs between two /json/cfg reads."""
    return [".".join(path) for path in CONNECT_ONLY if _connect_value(before, path) != _connect_value(after, path)]


def connect_only_planned(before, payload):
    """The connect-only settings a /json/cfg body would change on a lamp whose cfg reads `before`."""
    return [".".join(path) for path in CONNECT_ONLY
            if _connect_value(payload, path) is not None and _connect_value(payload, path) != _connect_value(before, path)]


def cfg_unapplied(overrides, after):
    """Override paths the lamp does not read back as written."""
    out, missing = [], object()

    def walk(path, want, got):
        if isinstance(want, dict):
            for k, v in want.items():
                walk(path + [k], v, got.get(k, missing) if isinstance(got, dict) else missing)
        elif path == ["hw", "led", "matrix"] and want is None:
            if got is not missing and got is not None:
                out.append(f"hw.led.matrix: wanted null, lamp has {json.dumps(got)}")
        elif want != got:
            out.append(f"{'.'.join(path)}: wanted {json.dumps(want)}, lamp has "
                       f"{'<absent>' if got is missing else json.dumps(got)}")

    walk([], overrides, after)
    return out


def usermod_blocks(cfg):
    """The names of the usermod settings blocks in a /json/cfg."""
    um = cfg.get("um") if isinstance(cfg, dict) else None
    return set(um) if isinstance(um, dict) else set()


def usermods_gone(before, after, usermods):
    """The usermod blocks that went in a flash to an image that declares `usermods` and does not carry them."""
    return [] if usermods is None else sorted(usermod_blocks(before) - usermod_blocks(after) - set(usermods))


def _cfg_compare(before, after, usermods):
    """cfg_drift's walk: (the drift, the settings new inside a usermod block that stays as "path = value")."""
    out, added, missing = [], [], object()
    declared = None if usermods is None else set(usermods)

    def walk(path, x, y):
        if declared is not None and len(path) == 2 and path[0] == "um" and (path[1] not in declared or y is missing):
            return  # whether the block may be there is decided by its name below
        if isinstance(x, dict) and isinstance(y, dict):
            for k in sorted(set(x) | set(y)):
                walk(path + [k], x.get(k, missing), y.get(k, missing))
        elif x != y:
            if len(path) >= 2 and path[0] == "um" and x is missing:
                if len(path) > 2:
                    added.append(f"{'.'.join(path)} = {json.dumps(y)}")
                return
            if path == ["vid"]:
                return
            out.append(f"{'.'.join(path)}: {'<absent>' if x is missing else json.dumps(x)} -> "
                       f"{'<absent>' if y is missing else json.dumps(y)}")

    walk([], before, after)
    if declared is not None:
        blocks = usermod_blocks(after)
        out += [f"um.{k}: absent after the flash, though the image declares it" for k in sorted(declared - blocks)]
        out += [f"um.{k}: present after the flash, though the image does not declare it" for k in sorted(blocks - declared)]
    return out, added


def usermod_settings_added(before, after, usermods=None):
    """The settings new inside a usermod block that stays, which cfg_drift lets pass, as "path = value"."""
    return _cfg_compare(before, after, usermods)[1]


def cfg_drift(before, after, usermods=None):
    """cfg paths that changed across a flash. What the flash itself writes passes: the top-level "vid"
    build stamp, a usermod block that did not exist before (a new usermod writes its defaults on first
    boot), and below `um.<block>` any path that did not exist before (a usermod that gained a setting
    writes its default the same way; usermod_settings_added names them). A value that changed and a key
    that went are drift, inside `um` as everywhere else.
    With `usermods`, the usermod blocks the image carries, the blocks after the flash must be
    exactly these: a block from before that is not among them may go with its usermod
    (usermods_gone names it). Inside a block that stays the rule is the same as without."""
    return _cfg_compare(before, after, usermods)[0]


def cfg_migrate_015_to_16(before, info):
    """Expected v16.0.1 serialization of a classic ESP32 controller on WLED 0.15.1/0.15.3/0.15.4.

    Source: WLED v0.15.3/v16.0.1 cfg.cpp, const.h, network.cpp and wled.cpp. v0.15.3..v0.15.4
    changes no cfg.cpp, json.cpp or set.cpp; its const.h/network.cpp hunks add Ethernet
    type 13, whose board entry is the same in v16.0.1.
    This is an opt-in, version-bound migration, not a list of ignored drift paths.
    Unsupported hardware/timers fail before upload; all other settings stay exact.
    """
    if info.get("ver") not in ("0.15.1", "0.15.3", "0.15.4") or info.get("arch") != "esp32" or \
            info.get("release") not in ("ESP32", "ESP32_Ethernet"):
        raise ValueError("0.15-to-16.0.1 migration requires a 0.15.1/0.15.3/0.15.4 classic ESP32 controller")
    out = json.loads(json.dumps(before))
    if out.get("timers", {}).get("ins") != []:
        raise ValueError("timer migration has not been reviewed; expected no configured timers")
    led = out["hw"]["led"]
    if not led.get("ins") or any(bus.get("type") != 22 for bus in led["ins"]):
        raise ValueError("migration has only been reviewed for WS281x RGB outputs")
    for key in ("ledma", "ld", "prl"):
        led.pop(key, None)  # obsolete global current/buffer/parallel flags
    for bus in led["ins"]:
        bus.setdefault("drv", 0)  # v16 defaults old outputs to RMT, even when prl was true
        bus.setdefault("text", "")
    for wifi in out["nw"]["ins"]:
        wifi.setdefault("bssid", "")  # fillMAC2Str serializes an all-zero MAC as empty
    remote = out["nw"].get("linked_remote")
    if isinstance(remote, str):
        out["nw"]["linked_remote"] = [remote]  # includes the legacy empty string
    buttons = out["hw"]["btn"]["ins"]
    unused = {"type": 0, "pin": [-1], "macros": [0, 0, 0]}
    if any(button.get("pin", [-1])[0] < 0 and button != unused for button in buttons):
        raise ValueError("unassigned button contains settings; review before migration")
    out["hw"]["btn"]["ins"] = [b for b in buttons if b != unused]
    out["hw"]["btn"]["max"] = 32  # compiled capacity (const.h), not a user setting
    for key in ("mode", "fx", "pal"):
        out["light"]["tr"].pop(key, None)  # v16 no longer serializes global transition switches
    out["ota"].setdefault("same-subnet", True)
    # These fleet environments enable DMX input; no pins are assigned by default.
    dmx = out["if"]["live"]["dmx"]
    for key, value in (("inputRxPin", -1), ("inputTxPin", -1), ("inputEnablePin", -1), ("dmxInputPort", 2)):
        dmx.setdefault(key, value)
    # initInterfaces() fills an unset Hue IP prefix from the connected interface.
    # v16's /json/cfg reflects runtime state; 0.15 served the stored cfg instead.
    hue = out["if"]["hue"]
    if hue["ip"][0] == 0:
        prefix = [int(x) for x in info["ip"].split(".")]
        if len(prefix) != 4 or any(x < 0 or x > 255 for x in prefix):
            raise ValueError("expected a valid source IPv4 address for Hue IP normalization")
        hue["ip"][:3] = prefix[:3]
    return out


WLED_DESC_MAGIC = b"STSW"  # WLED_CUSTOM_DESC_MAGIC 0x57535453 as it lies in an image (wled_metadata.cpp)


# A build that puts the colour gamma on the source and none on the output (fleet_glorb, WLED_GAMMA_AT_SOURCE) reports
# this as /json/info "gamma" and carries the string in its image. An image without it is taken for stock WLED 16,
# whose show() puts gc.col's table on the whole frame (not on a realtime stream while if.live.no-gc is set), so the
# factory's 2.8, meant for the source, acts on every effect pixel as well (fleet/colour-contract.md).
SOURCE_GAMMA = "source-0.14.4"
OUTPUT_GAMMA_OFF = {"bri": 1, "col": 1, "val": 1}
# An Exoy image that sends the original firmware's limited wire bytes reports /json/info "exoy_output" with this value
# and carries the string; on any other Exoy image um.Exoy.orig_limit true processes the output twice.
EXOY_DIRECT = "original-direct"


def exoy_orig_limit(cfg):
    return (((cfg or {}).get("um") or {}).get("Exoy") or {}).get("orig_limit") is True


def image_has_exoy_direct(path):
    with open(path, "rb") as f:
        return EXOY_DIRECT.encode() in f.read()


def colour_gamma(cfg):
    gc = ((cfg or {}).get("light") or {}).get("gc") or {}
    return float(gc.get("col", 1))


def image_has_source_gamma(path):
    with open(path, "rb") as f:
        return SOURCE_GAMMA.encode() in f.read()


def cfg_requirements(overrides):
    """An override file's own conditions ("wledlab": {"info": {key: value}}: the lamp's /json/info must read them),
    and the body that goes to the lamp without them."""
    body = json.loads(json.dumps(overrides))
    needs = body.pop("wledlab", {})
    return needs.get("info", {}), body


def image_vid(data):
    """The build number in the loaded record that build-vid.patch makes /json/info read; None for a sound image that
    carries no record (built before the patch)."""
    if len(data) < 24 or data[0] != 0xE9 or not data[1]:
        raise ValueError("image has no ESP32 application segments")
    offset, checksum, vids = 24, 0xEF, []
    marker = b"WLED-VID-v1\0"
    for _ in range(data[1]):
        if offset + 8 > len(data):
            raise ValueError("image ends inside a segment header")
        _, length = struct.unpack_from("<II", data, offset)
        segment = data[offset + 8:offset + 8 + length]
        if len(segment) != length:
            raise ValueError("image ends inside a segment")
        for byte in segment:
            checksum ^= byte
        at = segment.find(marker)
        while at >= 0:
            if at + len(marker) + 4 > len(segment):
                raise ValueError("image has a truncated build-number record")
            vids.append(struct.unpack_from("<I", segment, at + len(marker))[0])
            at = segment.find(marker, at + 1)
        offset += 8 + length
    end = (offset + 16) & ~15
    if len(data) != end + 32 or data[end - 1] != checksum or data[23] != 1 or \
            hashlib.sha256(data[:end]).digest() != data[end:]:
        raise ValueError("image checksum, SHA-256 or length does not match its segments")
    if not vids:
        return None
    if len(vids) != 1 or vids[0] <= 0:
        raise ValueError(f"image needs one positive build-number record; found {vids}")
    return vids[0]


def image_release(path):
    """(release name, description version) a WLED 16 image declares, found as the firmware finds it (wled_metadata.cpp
    findWledMetadata): the first wled_metadata_t (packed: magic, desc_version, wled_version[48], release_name[48], hash,
    ...) whose hash is the DJB2 hash of its release name. An ESP32 image holds it at byte 288, an ESP8266 image at 4096.
    None when the first 8 KiB hold none (the firmware's own search ends earlier)."""
    with open(path, "rb") as f:
        head = f.read(8192)
    at = head.find(WLED_DESC_MAGIC)
    while at >= 0:
        name = head[at + 56:at + 104].split(b"\0")[0]
        if len(head) >= at + 108:
            want = 5381
            for c in name:
                want = (want * 33 + c) & 0xFFFFFFFF
            if name and int.from_bytes(head[at + 104:at + 108], "little") == want:
                return name.decode("ascii", "replace"), int.from_bytes(head[at + 4:at + 8], "little")
        at = head.find(WLED_DESC_MAGIC, at + 1)
    return None


def release_refusal(image, lamp_release):
    """Why this image must not go onto a lamp of that release, or None: the firmware's rule (wled_metadata.cpp
    shouldAllowOTA: equal release names, a trailing "_V4" ignored), applied here to the image file. WLED 16.0.1's own
    check compares the uploaded name with the bytes that follow it on the stack (bufToString ends the copy at the
    buffer's end, not the name's), so it refuses equal names on some builds, and a refused upload has already reset
    the lamp's segments. cmd_flash therefore checks here, before anything is written, and tells the lamp to skip.
    The lamp then skips all of its check, so an image whose description is newer than version 1 is refused here: from
    version 2 on the firmware also checks which version an update may come from, and no image to read that from
    exists yet (16.0.1 writes version 1)."""
    def norm(name):
        return name[:-3] if name.endswith("_V4") else name
    found = image_release(image)
    if found is None:
        return f"{os.path.basename(image)} declares no WLED release name; nothing was written"
    name, version = found
    if version > 1:
        return (f"the image's description has version {version}, and this tool knows the check of version 1 only; "
                "nothing was written (--skip-validation flashes it unchecked)")
    if lamp_release is None or norm(name) != norm(lamp_release):
        return (f"the image is release {name!r}, the lamp runs {lamp_release!r}; nothing was written "
                "(--skip-validation when the release changes on purpose)")
    return None


def page_text(html):
    """The words of a WLED message page (wled_server.cpp serveMessage), printable ASCII only: a refusal can quote bytes
    that are no text."""
    body = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", html.split("<h2>", 1)[-1])
    words = re.sub(r"<[^>]*>", " ", body).split()
    return "".join(c if " " <= c <= "~" else "?" for c in " ".join(words))[:300]


def wait_for_restart(host, started, timeout):
    """The lamp's /json/info once its uptime began after `started` (time.time()); None when that does not happen
    within `timeout` seconds of it."""
    while time.time() - started < timeout:
        try:
            info = json.load(urllib.request.urlopen(f"http://{host}/json/info", timeout=4))
            if info["uptime"] < time.time() - started + 5:
                return info
        except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError):
            pass  # down, starting, or an answer cut short: not back yet
        time.sleep(3)
    return None


def undo_failed_upload(a, info0, state0, answer):
    """Puts a lamp back after an upload that did not end in the new firmware, and returns the sentence for the report.
    WLED resets the segments when an upload begins (ota_update.cpp beginOTA), and a segment made that way has no light
    capabilities, so no colours and no palette, until the lamp restarts or the segment's bounds change (FX_fcn.cpp
    resetSegments, setGeometry). A refusal for access comes before that and leaves the lamp as it was."""
    if "access denied" in answer.lower():
        return "The lamp refused access before the upload began and is as it was"
    look_changed(getattr(a, "looks", None))  # the upload reset the segments, and a restart follows
    try:
        time.sleep(3)
        info = get(a.host, "/json/info")
        alone = info["uptime"] < info0["uptime"]
        if not alone:
            started = time.time()
            post(a.host, "/json/state", {"rb": True})
            time.sleep(8)
            info = wait_for_restart(a.host, started, a.timeout)
            if info is None:
                return "The lamp did not come back from the restart that undoes the upload's segment reset: check it"
        time.sleep(5)
        outcome, _, _ = put_look_back(a.host, state0, change=boot_change(
            state0, get(a.host, "/json/cfg").get("def", {}), presets_now(a.host)))
        if outcome and getattr(a, "looks", None) is not None:
            a.looks.append(outcome)
        return (f"The lamp {'restarted by itself' if alone else 'was restarted to undo the segment reset of the upload'}, "
                f"runs vid {info.get('vid')} and " + {
                    "restored": "got its look back", "left": "got back the fields its restart had set, the rest stands",
                    None: "its look does not read back as before the upload: check it"}[outcome])
    except Exception as e:  # whatever the lamp answers on the way, the report ends in a sentence about the lamp
        return f"The lamp could not be put back as it was ({type(e).__name__}: {' '.join(str(e).split())}): check it"


def gamma_reset(a, expected_cfg, gamma_before):
    """Sets the lamp's colour gamma to 1 for an image that puts it on the output; returns the cfg the flash expects."""
    post(a.host, "/json/cfg", {"light": {"gc": OUTPUT_GAMMA_OFF}})
    now = get(a.host, "/json/cfg")
    if colour_gamma(now) != 1:
        sys.exit("REFUSED: the lamp keeps its colour gamma, which this image would put on the output; nothing flashed")
    print(f"light.gc: {json.dumps(gamma_before)} -> {json.dumps(OUTPUT_GAMMA_OFF)}: this image puts no gamma on the source")
    return _merged(expected_cfg, {"light": {"gc": now["light"]["gc"]}})


def old_image(info0, info):
    """The lamp still runs the image it ran before the flash."""
    return info.get("vid") == info0.get("vid") and info.get("exoy_output") == info0.get("exoy_output")


def exoy_set(a, cfg0, expected_cfg, on):
    """Writes um.Exoy.orig_limit over the lamp's own usermod blocks and remotes (cfg_payload); returns the expected cfg."""
    post(a.host, "/json/cfg", cfg_payload({"um": {"Exoy": {"orig_limit": on}}}, cfg0))
    if not on:
        if exoy_orig_limit(get(a.host, "/json/cfg")):
            sys.exit("REFUSED: the lamp keeps um.Exoy.orig_limit true, which this image would apply twice; nothing flashed")
        print(f"um.Exoy.orig_limit: true -> false: this image does not report exoy_output {EXOY_DIRECT!r}")
    return _merged(expected_cfg, {"um": {"Exoy": {"orig_limit": on}}})


def exoy_restore(a, info0, cfg0, expected_cfg):
    """After a failed upload: orig_limit goes back on only on the old image."""
    try:
        info = get(a.host, "/json/info")
        if old_image(info0, info):
            exoy_set(a, cfg0, expected_cfg, True)
            return "; um.Exoy.orig_limit is back at true"
        return f"; it runs vid {info.get('vid')}, so um.Exoy.orig_limit stays false"
    except Exception as e:
        return f"; um.Exoy.orig_limit stays false ({type(e).__name__}): check it"


def gamma_restore(a, info0, gamma_before):
    """After a failed upload: the old colour gamma goes back only to the old image, which keeps it on the source."""
    try:
        info = get(a.host, "/json/info")
        if info.get("gamma") == SOURCE_GAMMA and info.get("vid") == info0.get("vid"):
            post(a.host, "/json/cfg", {"light": {"gc": gamma_before}})
            return f"; its colour gamma is back at {json.dumps(gamma_before)}"
        return f"; it runs vid {info.get('vid')} without the gamma on the source, so its colour gamma stays 1"
    except Exception as e:
        return f"; its colour gamma stays 1 ({type(e).__name__}): check it"


def flash_build(a):
    """Sets the build number the lamp must report after the flash and what vouches for it: the image's build record,
    else (an image built before build-vid.patch) the number the caller expects, deploy's from the manifest."""
    expected, named = getattr(a, "expected_vid", None), getattr(a, "expected_from", "--expected-vid")
    if expected is not None and (type(expected) is not int or expected <= 0):
        sys.exit(f"REFUSED: {named} must name the positive build number expected after the upload")
    try:
        with open(a.firmware, "rb") as stream:
            record = image_vid(stream.read())
    except (OSError, ValueError) as error:
        sys.exit(f"REFUSED: image build cannot be verified: {error}")
    if record is None:
        if expected is None:
            sys.exit(f"REFUSED: the image carries no build record, so {named} must name the positive build number "
                     f"expected after the upload")
        a.evidence = f"{named} (image carries no build record)"
        return
    if expected is not None and record != expected:
        sys.exit(f"REFUSED: image build record {record} differs from {named} {expected}")
    a.expected_vid, a.evidence = record, "the candidate image record"


def cmd_flash(a):
    if not os.path.isfile(a.firmware):
        sys.exit(f"REFUSED: no firmware file at {a.firmware}; the lamp was not asked anything")
    flash_build(a)
    session = settings_access(a.host, a.credentials_file) if getattr(a, "credentials_file", None) else contextlib.nullcontext()
    with session as access:
        _cmd_flash(a, access)


def _cmd_flash(a, access):
    flash_build(a)
    info0, cfg0 = get(a.host, "/json/info"), get(a.host, "/json/cfg")
    try:
        pre0 = readback(a.host, "/presets.json")
    except FileNotFoundError:
        sys.exit("REFUSED: the lamp has no /presets.json (a booted WLED writes one); nothing uploaded")
    if presets_of(pre0) is None:
        raise ValueError("presets.json was not read as a complete preset object; nothing uploaded")
    if a.mac and info0.get("mac", "").lower() != a.mac.replace(":", "").lower():
        sys.exit("REFUSED: controller MAC does not match --mac")
    if not a.skip_validation:
        refusal = release_refusal(a.firmware, info0.get("release"))
        if refusal:
            sys.exit(f"REFUSED: {refusal}")
    # The lamp's gc.col sits on the source; an image without the string is taken for stock, whose show() would put
    # that table on the whole frame as well.
    # Set to 1 just before the upload (gamma_reset), so no refusal on the way leaves the lamp at 1.
    reset_gamma = info0.get("gamma") == SOURCE_GAMMA and colour_gamma(cfg0) != 1 and not image_has_source_gamma(a.firmware)
    gamma_before = cfg0["light"]["gc"] if reset_gamma else None
    # The same for an Exoy lamp's orig_limit: off just before the upload when the image does not send the originals.
    reset_exoy = exoy_orig_limit(cfg0) and not image_has_exoy_direct(a.firmware)
    expected_cfg = cfg0
    if a.cfg_migration:
        try:
            expected_cfg = cfg_migrate_015_to_16(cfg0, info0)
        except (ValueError, KeyError, IndexError, TypeError) as e:
            sys.exit(f"REFUSED: {e}")
        if a.release and a.release != info0.get("release"):
            sys.exit("REFUSED: reviewed migration must retain the release name")
        print("cfg migration: 0.15-to-16.0.1 (source-reviewed schema; all other settings remain strict)")
    state0 = get(a.host, "/json/state")
    snap = a.snapshot or os.path.join("captures", "flash", f"{a.host}-{int(time.time())}")
    os.makedirs(snap, mode=0o700, exist_ok=True)
    for name, data in (("info.json", json.dumps(info0, indent=1).encode()), ("cfg.json", json.dumps(cfg0, indent=1).encode()),
                       ("state.json", json.dumps(state0, indent=1).encode()), ("presets.json", pre0)):
        with os.fdopen(os.open(os.path.join(snap, name), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as f:
            f.write(data)
    print(f"{a.host} before: {info0['ver']} vid {info0['vid']} rel {info0.get('release')} up {info0['uptime']}s -> snapshot {snap}")
    if not access and cfg0.get("ota", {}).get("lock"):
        sys.exit("REFUSED: OTA is locked; supply --credentials-file")
    if reset_gamma:
        expected_cfg = gamma_reset(a, expected_cfg, gamma_before)
    if reset_exoy:
        expected_cfg = exoy_set(a, cfg0, expected_cfg, False)
    if access:
        try:
            access.unlock_ota(cfg0.get("ota", {}))
        except BaseException:
            if gamma_before:  # nothing was uploaded: the image that keeps the gamma on the source still runs
                post(a.host, "/json/cfg", {"light": {"gc": gamma_before}})
            if reset_exoy:
                exoy_set(a, cfg0, expected_cfg, True)
            raise
    # skipValidation=1 before the file: the release check is release_refusal() above, not the lamp's (see there).
    cmd = ["curl", "-s", "-m", "300", "-F", "skipValidation=1", "-F", f"update=@{a.firmware}", f"http://{a.host}/update"]
    r = subprocess.run(cmd, capture_output=True, text=True, errors="replace")
    if r.returncode != 0 or "success" not in r.stdout.lower():
        answer = page_text(r.stdout)
        # The lamp's answer goes out before the undo begins: nothing the undo meets can lose it.
        print(f"OTA refused or failed (curl {r.returncode}): {answer} {r.stderr.strip()}".rstrip(), file=sys.stderr, flush=True)
        report = undo_failed_upload(a, info0, state0, answer)
        if STOP:  # the stopper signalled curl too (GitLab Runner signals every process of the job): it cut the upload
            report = f"stopped by {STOP[0]} during the image upload; {report}"
        if access and (gamma_before or reset_exoy):
            try:
                access.unlock()  # a restart of the undo closed the PIN session the cfg writes below need
            except Exception as e:  # the cfg writes then say what they met
                report += f"; the settings did not open again ({type(e).__name__})"
        if gamma_before:
            report += gamma_restore(a, info0, gamma_before)
        if reset_exoy:
            report += exoy_restore(a, info0, cfg0, expected_cfg)
        sys.exit(report)
    a.uploaded = True
    look_changed(getattr(a, "looks", None))  # the upload reset the segments (beginOTA), and the lamp restarts on it
    t0 = time.time()
    time.sleep(8)
    info1 = wait_for_restart(a.host, t0, a.timeout)
    a.restarted = info1 is not None
    if info1 is None:
        sys.exit(f"{a.host} did not come back within {a.timeout}s -- stop, do not flash further lamps")
    if info1.get("mac") != info0.get("mac"):
        sys.exit("REFUSED: a different controller answered after OTA; no state was restored")
    if a.cfg_migration and (wled_major(info1.get("ver")) != 16 or info1.get("release") != info0.get("release")):
        sys.exit("firmware does not match the reviewed migration to WLED 16; stop")
    time.sleep(5)  # first boot after a flash rewrites cfg.json; read it after that settles
    if access:
        access.unlock()  # the restart closed the PIN session; it is open again before anything that needs it
    if gamma_before and info1.get("gamma") == SOURCE_GAMMA:
        post(a.host, "/json/cfg", {"light": {"gc": gamma_before}})
        expected_cfg = _merged(expected_cfg, {"light": {"gc": gamma_before}})
        print(f"light.gc: back to {json.dumps(gamma_before)}: the lamp runs vid {info1.get('vid')} with the gamma on "
              "the source, not the image uploaded")
    if reset_exoy and old_image(info0, info1):
        expected_cfg = exoy_set(a, cfg0, expected_cfg, True)
        print(f"um.Exoy.orig_limit: back to true: the lamp still runs vid {info1.get('vid')}, not the image uploaded")
    if access:
        access.restore_ota()
    cfg1 = get(a.host, "/json/cfg")
    # The look goes back before a read that failed ends the run: pre1 is only compared, further down.
    try:
        pre1, unread = readback(a.host, "/presets.json"), None
    except (OSError, RuntimeError) as error:
        pre1, unread = None, f"{type(error).__name__}: {error}"
    if unread is None and presets_of(pre1) is None:
        unread = "it does not read as a complete preset object"
    # A dark controller can have its startup playlist loaded, waiting for power. In 16.0.1
    # deserializeState sets brightness before it waits for the strip and applies segments.
    # handlePlaylist can queue the first shuffled entry in between. Unloading the playlist
    # in deserializeSegment does not cancel that already queued preset (Exoy boot slot 250).
    startup, stopped = cfg1.get("def", {}).get("ps", 0), False
    if startup and state0.get("on") and state0.get("pl", -1) < 0:
        booted = get(a.host, "/json/state")
        if booted.get("on") is False and booted.get("pl") == startup:
            post(a.host, "/json/state", {"playlist": {"ps": []}})
            if get(a.host, "/json/state").get("pl") != -1:
                sys.exit("the boot playlist is still active; restore stopped before switching on")
            stopped = True
    outcome, kept, note = put_look_back(a.host, state0, change=boot_change(state0, cfg1.get("def", {}), presets_of(pre0),
                                                                           stopped))
    same = outcome is not None
    if same and getattr(a, "looks", None) is not None:
        a.looks.append(outcome)
    print("  state:", f"{note}: the restart's own fields went back where the lamp still showed them, the rest stands"
          if outcome == "left" else ("restored" + ("" if kept else "; something else changed it afterwards")) if same
          else f"DIFFERS from before the flash{f' ({note})' if note else ''}")
    print(f"{a.host} after:  {info1['ver']} vid {info1['vid']} rel {info1.get('release')} up {info1['uptime']}s "
          f"usermods {sorted(info1.get('u', {}))}")
    usermods = getattr(a, "usermods", None)
    drift, gone = cfg_drift(expected_cfg, cfg1, usermods), usermods_gone(expected_cfg, cfg1, usermods)
    added = usermod_settings_added(expected_cfg, cfg1, usermods)
    for d in drift:
        print("  cfg drift:", d)
    if gone:
        print("  usermod blocks gone with the old image, which the new one does not carry:", ", ".join(gone))
    if added:
        print("  new usermod settings of this image:", ", ".join(added))
    clean = "matches reviewed migration" if a.cfg_migration else \
        "unchanged (vid / usermod blocks as the image declares / new usermod settings)" if usermods is not None else \
        "unchanged (vid / new usermod blocks and settings only)"
    print("  cfg:", clean if not drift else "CHANGED",
          "| presets.json:", "NOT READ" if unread else "byte-identical" if pre1 == pre0 else "CHANGED")
    if a.release and info1.get("release") != a.release:
        sys.exit(f"release is {info1.get('release')!r}, expected {a.release!r}")
    if unread:
        sys.exit(f"presets.json could not be read after the flash ({unread}); compare it with the snapshot")
    if drift or pre1 != pre0:
        sys.exit("flash changed more than the firmware; restore from the snapshot")
    if not same:
        raise LookFailure("flash changed more than the firmware; restore from the snapshot")
    running = get(a.host, "/json/info").get("vid")  # read now: the image may have changed since the restart answered
    if running != a.expected_vid:
        sys.exit(f"the lamp runs build {running} after the flash; expected {a.expected_vid}")
    if info0.get("vid") == a.expected_vid:
        print(f"  running build: {running}, as before the upload: the number cannot show which image booted")
    else:
        print(f"  running build: {running} matches {a.evidence}")


# ----------------------------------------------------------------------------- deploy
TYCLAMPS_MARKER = "/tyclamps.json"
DEPLOY_EXIT = {"current": 0, "deployed": 0, "pending": 0, "held": 10, "unreachable": 10, "latched": 10, "failed": 1}


class Terminated(Exception):
    """SIGTERM (a cancelled or timed-out job) at a stop_point(): the rollout ends as on any failure, locks put back,
    JSON line printed, when the tool gets there before a stopper kills it (terminate)."""


def terminate(signum, frame):
    """Notes the signal and nothing else; stop_point() between steps ends the rollout. A step with no child in flight
    (a restart wait, a look, the OTA relock) goes on to its end. A curl child the stopper signals too ends at once: a
    cut image upload fails the flash with the signal named; a cut file upload is one failed try, and put_file tries on.
    A hard kill before cleanup can leave the look unrestored or OTA unlocked. The next run's latched path
    attempts to restore the locks."""
    STOP.append(signal.Signals(signum).name)


class DeployEnd(Exception):
    """A deploy that ends before its last step, with the result, reason and stage its JSON line reports."""

    def __init__(self, result, reason, stage=None):
        super().__init__(reason)
        self.result, self.reason, self.stage = result, reason, stage


def bundle_file(directory, entry):
    """The path of a file the bundle's manifest names, once its bytes match the manifest's sha256."""
    relative = entry.get("path") if isinstance(entry, dict) else None
    if not isinstance(relative, str) or os.path.isabs(relative) or ".." in relative.split("/"):
        raise DeployEnd("failed", f"the bundle names a file outside it: {relative!r}", "refusal")
    try:
        with open(os.path.join(directory, relative), "rb") as f:
            digest = hashlib.sha256(f.read()).hexdigest()
    except OSError:
        raise DeployEnd("failed", f"the bundle lacks {relative}", "refusal") from None
    if digest != entry.get("sha256"):
        raise DeployEnd("failed", f"{relative} does not match its sha256 in bundle.json", "refusal")
    return os.path.join(directory, relative)


def read_bundle(directory, lamp):
    """The part of a release bundle (bundle.json, schema 1) that lamp `lamp` gets, every file checked."""
    try:
        with open(os.path.join(directory, "bundle.json")) as f:
            manifest = json.load(f)
    except (OSError, ValueError) as error:
        raise DeployEnd("failed", f"no readable bundle.json in {directory} ({type(error).__name__})", "refusal") from None
    schema = manifest.get("schema") if isinstance(manifest, dict) else None
    if schema != 1:
        raise DeployEnd("failed", f"bundle schema {schema!r}; this tool reads schema 1", "refusal")
    try:
        entry = manifest["lamps"][lamp]
        image = manifest["images"][entry["image"]]
        part = {key: manifest[key] for key in ("family", "tag", "commit", "wled")}
        part |= {"release": image["release"], "vid": image["vid"], "usermods": image.get("usermods"),
                 "image": bundle_file(directory, image),
                 "effects": bundle_file(directory, image["effects"]) if image.get("effects") else None,
                 "cfg": [bundle_file(directory, item) for item in entry.get("cfg") or []],
                 "presets": bundle_file(directory, entry["presets"]) if entry.get("presets") else None,
                 "files": [(bundle_file(directory, item), item["name"]) for item in entry.get("files") or []]}
    except (KeyError, TypeError) as error:
        raise DeployEnd("failed", f"bundle.json names no {error} for lamp {lamp!r}", "refusal") from None
    if type(part["vid"]) is not int or part["vid"] <= 0:
        raise DeployEnd("failed", f"bundle.json names no positive build number for lamp {lamp!r}'s image "
                                  f"({part['vid']!r})", "refusal")
    try:
        with open(part["image"], "rb") as stream:
            record = image_vid(stream.read())
    except (OSError, ValueError) as error:
        raise DeployEnd("failed", f"image build cannot be verified: {error}", "refusal") from None
    if record is not None and record != part["vid"]:
        raise DeployEnd("failed", f"image build record {record} differs from the manifest vid {part['vid']}", "refusal")
    for _, name in part["files"]:
        refusal = lamp_file_refusal(name)
        if refusal:
            raise DeployEnd("failed", f"the bundle names a lamp file {name!r}: {refusal}", "refusal")
    return part


def lamp_file_refusal(name):
    """Why deploy does not write a lamp file of this name, or None. WLED 16.0.1 tells files apart by substring: an
    upload whose name holds "cfg.json" restarts the lamp as a restored config (wled_server.cpp handleUpload), a path
    holding "sec" is never served (file.cpp handleFileRead), "index." is the start page; presets.json and the marker
    are the tool's own."""
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", name):
        return "not a plain file name"
    if "cfg.json" in name or "sec" in name or name.startswith("index."):
        return "the firmware reads a name like it as one of its own files"
    if "/" + name in (TYCLAMPS_MARKER, "/presets.json"):
        return "the tool writes that file itself"
    return None


def deploy_refusal(lamp, info, mac):
    """Why the lamp that answered with `info` must not get this part of the bundle, or None."""
    if info.get("mac", "").lower() != mac.replace(":", "").lower():
        return f"the controller's MAC is {info.get('mac')!r}, not {mac!r}"
    # A release of the bundle's major reads the lamp's cfg and presets, so a WLED bump rolls out like any image.
    if wled_major(info.get("ver")) is None or wled_major(info.get("ver")) != wled_major(lamp["wled"]):
        return f"the lamp runs WLED {info.get('ver')!r}, the bundle is for {lamp['wled']!r}"
    norm = (lambda name: name[:-3] if isinstance(name, str) and name.endswith("_V4") else name)
    if norm(info.get("release")) != norm(lamp["release"]):
        return f"the lamp runs release {info.get('release')!r}, its image is {lamp['release']!r}"
    return release_refusal(lamp["image"], info.get("release"))


def marker_bytes(lamp, state):
    return json.dumps({"family": lamp["family"], "tag": lamp["tag"], "commit": lamp["commit"], "state": state},
                      separators=(",", ":")).encode()


def read_marker(host):
    """What /tyclamps.json on the lamp says, or None when it has none or none that reads as one."""
    raw = read_file(host, TYCLAMPS_MARKER)
    try:
        marker = json.loads(raw) if raw is not None else None
    except ValueError:
        return None
    return marker if isinstance(marker, dict) else None


def write_marker(host, lamp, state, workdir):
    """Writes the marker (needs the settings PIN, as every upload) and reads it back."""
    body = marker_bytes(lamp, state)
    path = os.path.join(workdir, "tyclamps.json")
    with open(path, "wb") as f:
        f.write(body)
    upload(host, TYCLAMPS_MARKER, path)
    if read_file(host, TYCLAMPS_MARKER) != body:
        raise DeployEnd("failed", f"the marker {state!r} does not read back as written", "marker")
    print(f"marker: {lamp['tag']} {state}")


def lock_lamp(host, access, credentials, pin_missing):
    """Sets what is open of the settings PIN and the OTA and Wi-Fi locks, as secure does; a locked lamp gets no write."""
    ota = get(host, "/json/cfg").get("ota", {})
    if pin_missing or not ota.get("lock") or not ota.get("lock-wifi"):
        access.write_security(ota | {"lock": True, "lock-wifi": True}, pin=credentials["pin"] if pin_missing else None)
        print("locks: settings PIN, OTA and Wi-Fi locked")


def whole_playlist_hold(host, lamp, state, flash, overrides):
    """Why the rollout would end the playlist sent whole (playlist 0, which only its sender can start again) the lamp
    plays, or None: the flash's restart, a cfg change WLED takes only on a restart, or a file it shows being replaced
    (its playback ends first, and a segment write that names an effect unloads the playlist; json.cpp)."""
    if state.get("pl") != 0:
        return None
    whole = "the lamp plays a playlist sent to it whole, which "
    if flash:
        return whole + "the flash's restart would end"
    if overrides:
        before = get(host, "/json/cfg")
        planned = connect_only_planned(before, cfg_payload(overrides, before)) if cfg_unapplied(overrides, before) else []
        if planned:
            return whole + f"the restart for {', '.join(planned)} would end"
    shown = {seg.get("n") for seg in state.get("seg", []) if seg.get("fx") == IMAGE_FX}
    for path, name in lamp["files"]:
        if name in shown:
            with open(path, "rb") as f:
                if read_file(host, "/" + name) != f.read():
                    return whole + f"replacing {name}, which it shows, would end"
    return None


def lamp_vid(host):
    try:
        return get(host, "/json/info").get("vid")
    except Exception:  # a lamp that does not answer after its flash fails the build check
        return None


def deploy_cfg(lamp, collector):
    """The bundle's cfg files for the lamp merged in order, a later file's key winning, over the rollout's syslog
    collector. The images name none and a lamp keeps the one it stored (syslog_events.cpp readFromConfig), so it is
    written as the first cfg file would be: a lamp's own file that names one wins."""
    merged = {"um": {"Syslog": collector}} if collector else {}
    for path in lamp["cfg"]:
        with open(path) as f:
            merged = _merged(merged, json.load(f))
    return merged


def holds_collector(host, merged):
    """Whether the lamp's stored um.Syslog has the host and port `merged`, the cfg a rollout would write, names."""
    def block(cfg):
        um = cfg.get("um") if isinstance(cfg, dict) else None
        syslog = um.get("Syslog") if isinstance(um, dict) else None
        return syslog if isinstance(syslog, dict) else {}
    try:
        stored = block(get(host, "/json/cfg"))
    except (OSError, http.client.HTTPException) as error:
        raise DeployEnd("unreachable", f"{host} does not answer the read of its cfg ({type(error).__name__})") from None
    return all(stored.get(key) == value for key, value in block(merged).items() if key in ("host", "port"))


def _deploy(a, workdir, report, stage, looks):
    lamp = read_bundle(a.bundle, a.lamp)
    report["to_vid"] = lamp["vid"]
    try:
        credentials = load_credentials(a.credentials_file)
        collector = syslog_collector(credentials)
    except (OSError, ValueError) as error:
        raise DeployEnd("failed", f"credentials: {error}", "refusal") from None
    if "Syslog" not in (lamp["usermods"] or ()):
        collector = None  # the image has no usermod to send with
    try:
        info = get(a.host, "/json/info")
    except (OSError, http.client.HTTPException) as error:
        raise DeployEnd("unreachable", f"{a.host} does not answer ({type(error).__name__})") from None
    except ValueError:
        raise DeployEnd("failed", f"{a.host} answers without a WLED /json/info", "refusal") from None
    report["from_vid"] = info.get("vid")
    refusal = deploy_refusal(lamp, info, a.mac)
    if refusal:
        raise DeployEnd("failed", refusal, "refusal")
    if info.get("live"):
        raise DeployEnd("held", "the lamp plays a live stream")
    stage[0] = "marker"
    marker = read_marker(a.host)
    same_tag = marker is not None and marker.get("tag") == lamp["tag"]
    moved = ""
    if same_tag and marker.get("state") == "done" and info.get("vid") == lamp["vid"] and not a.force:
        # A lamp that lost the collector sends nothing and says nothing, so with one to hold its stored one is read too.
        if not collector or holds_collector(a.host, deploy_cfg(lamp, collector)):
            report["reason"] = "build number and done marker match; installed files and locks not checked"
            return "current"
        moved = "; its stored syslog collector is another"
    if same_tag and marker.get("state") == "deploying" and not a.force:
        reason = f"a rollout of {lamp['tag']} broke off on this lamp; --force rolls it out again"
        # A rollout that broke off between the OTA unlock and its relock left the lamp open: this run's one write.
        ota = get(a.host, "/json/cfg").get("ota", {})
        if not ota.get("lock") and a.plan:
            reason += "; its OTA lock is off"
        elif not ota.get("lock"):
            with settings_access(a.host, a.credentials_file) as access:
                access.write_security(ota | {"lock": True, "lock-wifi": True})
            reason += "; its OTA lock was off and is on again"
        raise DeployEnd("latched", reason)
    flash = info.get("vid") != lamp["vid"]
    cfg = overrides = None
    merged = deploy_cfg(lamp, collector)
    if lamp["cfg"] or merged:
        cfg = os.path.join(workdir, "cfg.json")
        with open(cfg, "w") as f:
            json.dump(merged, f)
        needs, overrides = cfg_requirements(merged)
        unmet = [f"{k} {info.get(k)!r}, wanted {v!r}" for k, v in needs.items() if info.get(k) != v]
        if unmet and not flash:
            raise DeployEnd("failed", f"the lamp's cfg needs /json/info {needs}; it reads {'; '.join(unmet)}", "refusal")
    hold = whole_playlist_hold(a.host, lamp, get(a.host, "/json/state"), flash, overrides)
    if hold:
        raise DeployEnd("held", hold)
    report["reason"] = (f"flash {info.get('vid')} to {lamp['vid']}, then install" if flash else "install") + \
        ("" if marker is None else f"; marker {marker.get('tag')} {marker.get('state')}") + moved
    if a.plan:
        return "pending"
    files = os.path.join(workdir, "files")
    os.makedirs(files, exist_ok=True)
    staged = []
    for path, name in lamp["files"]:
        shutil.copyfile(path, os.path.join(files, name))  # the install names a file on the lamp by its own name
        staged.append(os.path.join(files, name))
    pin_missing = settings_request(a.host, "/settings/sec") == 200
    error = failed_stage = None
    paused = False
    try:
        with settings_access(a.host, a.credentials_file) as access:
            try:
                stop_point()
                write_marker(a.host, lamp, "deploying", workdir)
                stop_point()
                if flash:
                    stage[0] = "flash"
                    image = argparse.Namespace(
                        host=a.host, firmware=lamp["image"], release=lamp["release"], mac=a.mac, cfg_migration=None,
                        skip_validation=False, usermods=lamp["usermods"], timeout=150, looks=looks,
                        expected_vid=lamp["vid"], expected_from="the manifest vid",
                        snapshot=os.path.join(workdir, "snapshot"), uploaded=False, restarted=False)
                    try:
                        _cmd_flash(image, access)
                    finally:
                        # The image went up and the lamp restarted on it; a refusal after that is the image's.
                        report["flashed"], stage[1] = image.restarted, image.uploaded
                    now = lamp_vid(a.host)
                    if now != lamp["vid"]:
                        raise DeployEnd("failed", f"the lamp runs build {now} after the flash; the bundle names "
                                                  f"{lamp['vid']}", "flash")
                stop_point()
                if lamp["effects"]:
                    stage[0] = "flash"
                    wrong = effect_id_mismatches(a.host, lamp["effects"])
                    if wrong:
                        raise DeployEnd("failed", "effect IDs on the lamp differ from the image's map: " +
                                        "; ".join(wrong), "flash")
                stop_point()
                stage[0] = "install"
                _cmd_install(argparse.Namespace(
                    host=a.host, ledmap=None, palette=None, presets=lamp["presets"], effects=None, cfg=cfg,
                    reboot=False, file=staged, recall=False, keep_playlist=True, looks=looks,
                    written=report["written"]), access)
                stop_point()
            except BaseException as failure:
                error, failed_stage = failure, stage[0]
            # A stop of the tool's own at a safe point (PlaylistInTheWay) ends like a finished rollout, marked paused.
            paused = isinstance(error, PlaylistInTheWay)
            try:
                stage[0] = "marker"
                access.restore_ota()  # what a flash opened is closed and read back before anything is marked
                lock_lamp(a.host, access, credentials, pin_missing)
                if error is None or paused:
                    # The firmware's own check of the lock (wled_server.cpp: /update answers 401 while OTA is locked).
                    if settings_request(a.host, "/update") != 401 or not get(a.host, "/json/cfg").get("ota", {}).get("lock"):
                        raise DeployEnd("failed", "the OTA lock does not read back after the rollout", "marker")
                    write_marker(a.host, lamp, "paused" if paused else "done", workdir)
            except Exception as failure:
                if error is None or paused:
                    error, failed_stage, paused = failure, "marker", False
                else:
                    print(f"the lamp could not be locked after the failure ({type(failure).__name__}: {failure})",
                          file=sys.stderr)
    except Exception as failure:  # the settings did not open with the PIN, or did not relock
        if error is None or paused:
            raise
        print(f"the settings did not relock after the failure ({type(failure).__name__}: {failure})", file=sys.stderr)
    if error is not None and not paused:
        stage[0] = failed_stage
        raise error
    # Only the PIN session ends after the marker; WLED ends a forgotten one itself after 15 minutes (PIN_TIMEOUT).
    if settings_request(a.host, "/settings/sec") != 401:
        raise DeployEnd("failed", "the settings answer without the PIN after the rollout", "marker")
    if paused:
        raise DeployEnd("held", f"the lamp plays a playlist sent to it whole and now shows {error.name}, which the "
                                f"rollout was to replace: stopped before it, marker paused; written before: "
                                f"{', '.join(report['written']) or 'nothing'}")
    report["reason"] = None
    return "deployed"


def cmd_deploy(a):
    """One lamp onto its part of a release bundle; the last line on standard output is the JSON of contract C3."""
    report = {"lamp": a.lamp, "result": None, "stage": None, "from_vid": None, "to_vid": None, "flashed": False,
              "written": [], "look": "untouched", "reason": None}
    stage, tempdir, looks = ["refusal", False], tempfile.tempdir, []
    workdir = a.workdir or tempfile.mkdtemp(prefix="wledlab-deploy-")
    STOP.clear()
    stopping = signal.signal(signal.SIGTERM, terminate)
    try:
        os.makedirs(workdir, mode=0o700, exist_ok=True)
        tempfile.tempdir = workdir  # the install's own temporary files go there too
        report["result"] = _deploy(a, workdir, report, stage, looks)
    except DeployEnd as end:
        report.update(result=end.result, reason=end.reason, stage=end.stage)
    except LookFailure as stop:
        report.update(result="failed", stage="look", reason=str(stop))
    except SystemExit as stop:
        reason = str(stop.code)
        refused = "flash" if stage[1] else "refusal"
        report.update(result="failed", stage=refused if reason.startswith("REFUSED") else stage[0], reason=reason)
    except Exception as error:
        report.update(result="failed", stage=stage[0], reason=f"{type(error).__name__}: {' '.join(str(error).split())}")
    finally:
        signal.signal(signal.SIGTERM, stopping)
        STOP.clear()
        tempfile.tempdir = tempdir
        if not a.workdir:
            shutil.rmtree(workdir, ignore_errors=True)
    report["look"] = look_label(looks)
    print(json.dumps(report), flush=True)
    sys.exit(DEPLOY_EXIT[report["result"]])


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--width", type=int, default=W, help="raster width the lamp reports (GLORB 20)")
    p.add_argument("--height", type=int, default=H, help="raster height (GLORB 6)")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("capture", help="record liveview frames from one lamp")
    s.add_argument("--host", required=True, help="lamp IP or hostname"); s.add_argument("--seconds", type=float, default=120, help="capture length (default 120)")
    s.add_argument("--out", required=True, help="output JSON (directory is created)"); s.set_defaults(fn=cmd_capture)
    s = sub.add_parser("analyse", help="fingerprint one or more captures side by side"); s.add_argument("file", nargs="+"); s.set_defaults(fn=cmd_analyse)
    s = sub.add_parser("rescore", help="re-run the check's structural scoring and verdict over saved verify captures, offline")
    s.add_argument("file", nargs="+"); add_tolerances(s); s.set_defaults(fn=cmd_rescore)
    s = sub.add_parser("compare", help="capture two lamps at the same time and print metrics side by side")
    s.add_argument("--ref", required=True, help="reference lamp (factory firmware)"); s.add_argument("--target", required=True, help="lamp under test")
    s.add_argument("--seconds", type=float, default=120, help="window per capture (default 120)"); s.add_argument("--preset", type=int, help="recall this preset on both lamps first"); s.set_defaults(fn=cmd_compare)
    s = sub.add_parser("calibrate-speed", help="iterate the target's sx until its drift matches the reference")
    s.add_argument("--ref", required=True); s.add_argument("--target", required=True); s.add_argument("--seconds", type=float, default=120, help="window per iteration")
    s.add_argument("--preset", type=int, help="preset to calibrate (recalled on both)"); s.add_argument("--ref-speed", type=int, help="set this sx on the reference first")
    s.add_argument("--start", type=int, default=4, help="first sx to try on the target"); s.add_argument("--iterations", type=int, default=3)
    s.add_argument("--seg", type=int, default=0, help="segment carrying the effect"); s.add_argument("--row", type=int, default=2, help="raster row to track")
    s.add_argument("--presets-file", help="write the final sx into this presets.json"); s.set_defaults(fn=cmd_calibrate_speed)
    s = sub.add_parser("check-ledmap", help="compare white-fill ABL estimates and check the target ledmap byte marker")
    s.add_argument("--ref", required=True); s.add_argument("--target", required=True); s.add_argument("--bri", type=int, default=64, help="fill brightness (default 64)")
    s.add_argument("--restore-preset", type=int, default=1, help="preset both lamps end on"); s.set_defaults(fn=cmd_check_ledmap)
    s = sub.add_parser("push-frame", help="push one identical frame to both lamps via the per-LED JSON API")
    s.add_argument("--ref"); s.add_argument("--target"); s.add_argument("--frame", help="JSON list of hex colours, default: uniform grey 40")
    s.add_argument("--ref-input-gamma", action="store_true", help="ref gamma-corrects per-LED input: WLED 0.14, or fleet_glorb while its gc.col is not 1")
    s.add_argument("--target-input-gamma", action="store_true", help="target gamma-corrects per-LED input: WLED 0.14, or fleet_glorb while its gc.col is not 1")
    s.set_defaults(fn=cmd_push_frame)
    s = sub.add_parser("verify", help="acceptance check: current ratio plus structural criteria (V-hist, hue EMD, saturation, spatial std, activity, peak, lit, mean V) from a same-window liveview capture")
    s.add_argument("--ref", required=True, help="factory lamp"); s.add_argument("--target", required=True, help="ported lamp"); s.add_argument("--presets-file", required=True)
    s.add_argument("--samples", type=int, default=200, help="current samples per preset (default 200)"); s.add_argument("--interval", type=float, default=0.5, help="seconds between samples (default 0.5 → 100 s window)")
    s.add_argument("--tolerance", type=float, default=0.15, help="allowed deviation of target/ref current (default 0.15)")
    s.add_argument("--current-only", action="store_true", help="legacy gate: current ratio only, no structural criteria")
    add_tolerances(s)
    s.add_argument("--save-captures", default="", metavar="DIR", help="save each preset capture as DIR/verify-pN.json with per-preset lamp meta")
    s.add_argument("--restore-preset", type=int, default=1, help="preset both lamps end on"); s.set_defaults(fn=cmd_verify)
    s = sub.add_parser("install", help="upload files byte-exact, reload, verify every preset")
    s.add_argument("--host", required=True); s.add_argument("--ledmap"); s.add_argument("--presets"); s.add_argument("--palette", action="append", help="palette file; paletteN.json in order, repeatable")
    s.add_argument("--effects", help="JSON map of fx ID -> effect name to assert against /json/eff (the usermod's IDs are assigned at boot)")
    s.add_argument("--cfg", help="cfg overrides JSON to POST to /json/cfg, carrying the lamp's ESP-NOW remotes along (WLED 16 drops them otherwise); each key is read back")
    s.add_argument("--reboot", action="store_true", help="reboot after upload instead of live reload"); s.set_defaults(fn=cmd_install)
    s.add_argument("--credentials-file", help="private JSON containing pin and ota_password; settings relock after maintenance")
    s.add_argument("--file", action="append", help="any other file for the lamp's filesystem (a GIF for the Image effect), stored under its own name and read back; repeatable")
    s.add_argument("--restore", action="store_true", help="after the presets are verified, put back the power, brightness and segments the lamp had before")
    s = sub.add_parser("flash", help="OTA a firmware image, prove cfg/presets unchanged and saved state restored")
    s.add_argument("--host", required=True); s.add_argument("--firmware", required=True, help="firmware.bin")
    s.add_argument("--expected-vid", type=int, help="build number the image's record must name; required for an image without a record, whose number the lamp must then report")
    s.add_argument("--release", help="release name the lamp must report afterwards")
    s.add_argument("--mac", help="refuse upload unless the controller has this Wi-Fi MAC")
    s.add_argument("--cfg-migration", choices=["0.15-to-16.0.1"], help="verify the source-reviewed migration of a 0.15.1/0.15.3/0.15.4 classic ESP32; all other cfg fields stay strict")
    s.add_argument("--skip-validation", action="store_true",
                   help="flash without the tool's check of the image: another release than the lamp's on purpose, or a "
                        "description newer than version 1")
    s.add_argument("--usermods", type=lambda names: [n for n in names.split(",") if n], metavar="NAME,...",
                   help="the usermod settings blocks (/json/cfg \"um\") the image carries: afterwards the lamp must have "
                        "exactly these, and a block from before that is not among them may go; without it only a new "
                        "block may appear")
    s.add_argument("--snapshot", help="where to keep the before-state (default captures/flash/<host>-<time>)")
    s.add_argument("--timeout", type=int, default=150, help="seconds to wait for the lamp to come back"); s.set_defaults(fn=cmd_flash)
    s.add_argument("--credentials-file", help="private JSON containing pin and ota_password; OTA lock restored before drift checks")
    s = sub.add_parser("secure", help="set WLED 16.0.1 settings PIN and OTA/Wi-Fi locks without changing light configuration")
    s.add_argument("--host", required=True); s.add_argument("--mac", required=True)
    s.add_argument("--credentials-file", required=True, help="private JSON containing pin and ota_password")
    s.set_defaults(fn=cmd_secure)
    s = sub.add_parser("remotes", help="report the paired ESP-NOW remotes and the last one heard; --link sets the list")
    s.add_argument("--host", required=True); s.add_argument("--mac", required=True)
    s.add_argument("--credentials-file", required=True, help="private JSON containing pin and ota_password")
    s.add_argument("--link", nargs="*", help="the complete list of remote addresses to pair (replaces the lamp's list)")
    s.set_defaults(fn=cmd_remotes)
    s = sub.add_parser("deploy", help="roll one lamp onto its part of a release bundle; ends with one JSON line "
                                      "(result current, deployed, pending, held, unreachable, latched or failed)")
    s.add_argument("--bundle", required=True, help="directory of the unpacked bundle (bundle.json, schema 1)")
    s.add_argument("--lamp", required=True, help="the lamp's key in bundle.json")
    s.add_argument("--host", required=True); s.add_argument("--mac", required=True)
    s.add_argument("--credentials-file", required=True,
                   help="private JSON containing pin and ota_password, and with collector {host, port} the syslog "
                        "collector the lamp is to send to")
    s.add_argument("--plan", action="store_true", help="say what the lamp would get; write and unlock nothing")
    s.add_argument("--force", action="store_true", help="roll out also a lamp that is current or latched")
    s.add_argument("--workdir", help="where snapshots and temporary files go (default: a new temporary directory, "
                                     "removed at the end)")
    s.set_defaults(fn=cmd_deploy)
    a = p.parse_args(); a.fn(a)


if __name__ == "__main__":
    main()
