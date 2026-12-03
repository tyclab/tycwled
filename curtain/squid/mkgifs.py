#!/usr/bin/env python3
"""Render the squid loops in headless Chromium and write them as GIFs.

draw.js holds the drawing: the curtain's loops at the ledmap's 68x42 cells (its TycStation logo one
still frame, delay 0), and the arm waves and TycStation looks for the other lamps at their own sizes
(fleet/squid/). Each loop is reduced
to one 256-colour table, or one per frame where a look asks for exact colours (frameTables), and
written as whole frames, the form WLED's Image effect plays from the controller's filesystem. No
colour may be pale (operator, 2026-11-18: "no white except it is white really selected"): the
writer refuses a table with one. Standard library only; Chromium draws.
"""
import argparse
import base64
import colorsys
import json
import os
import re
import subprocess
import sys
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
CURTAIN = os.path.dirname(HERE)
ROWS = os.path.join(os.path.dirname(CURTAIN), "fleet", "squid")
NAMES = {"a": "squid-breathing", "b": "squid-ink", "c": "squid-deepsea", "e": "squid-eyes", "f": "squid-skin", "w": "squid-skin-water",
         "t": "tycstation"}
# The looks are drawn values (fleet/colour-contract.md): every lamp gives them the duty that table 2.8 makes of them.
# A drawn pixel whose channels all stay below this is stored as black: table 2.8 is 0 up to 27.
BLACK_BELOW = 24
# From this drawn value on the printed "LEDs on" share counts an LED as lit, in every file: the lowest that table 2.8
# and then the GLORB build's dimming, (v * (bri + 1)) >> 8, leave above 0 at brightness 160. WLED 16's own fade
# rounds and lights from 28 there, so the share is low for the other lamps. No preset sets 160 any more.
ON_LEVEL = 41
# WLED's table 2.8.
GAMMA_28 = [int((i / 255) ** 2.8 * 255 + 0.5) for i in range(256)]
# Pale: the lowest channel is half the highest or more, tested here on drawn values. The lightshow's isPale
# (src/shared/color.ts) tests the same ratio on duty: about 0.144 for a drawn 0.5 (0.5 ** 2.8; the table rounds).
PALE = 0.5
# Canvas mixes colours channel by channel, where the website's blue and violet, or violet and red, meet a little
# below that line (CSS draws its own gradient the same way). Every drawn colour is held at least as saturated as
# the website's violet, the least saturated of its three tokens; hue and brightness stay.
FLOOR = 0.55


def vivid(c):
    """A drawn colour with its saturation raised to FLOOR, hue and brightness kept; black stays black."""
    h, s, v = colorsys.rgb_to_hsv(*(x / 255 for x in c))
    if not v or s >= FLOOR:
        return c
    return tuple(round(x * 255) for x in colorsys.hsv_to_rgb(h, FLOOR, v))


def pale(c):
    return max(c) > 0 and min(c) >= max(c) * PALE


def stored(table, lamp_gamma):
    """A colour table of drawn values as the file holds it. lamp_gamma is draw.js's lampGamma: 2.8 where the lamp's
    output table 2.8 acts on GIF pixels, so the file holds the drawn values; 1 where no table acts on them (the
    GLORBs), so the file holds table 2.8 of the drawn values, which is their duty."""
    if lamp_gamma not in (1, 2.8):
        raise ValueError(f"no file form for lampGamma {lamp_gamma}")
    return [tuple(GAMMA_28[v] for v in c) for c in table] if lamp_gamma == 1 else list(table)


def drawn(held):
    """The most saturated drawn colour that table 2.8 turns into the values a lampGamma 1 file holds: the table
    folds several drawn values into one at the bottom, and a colour is pale only if none of them is not."""
    lo = [GAMMA_28.index(v) if v in GAMMA_28 else None for v in held]
    hi = [max(i for i, x in enumerate(GAMMA_28) if x == v) if v in GAMMA_28 else None for v in held]
    if None in lo:
        return None
    top = max(range(3), key=lambda i: hi[i])
    return tuple(hi[i] if i == top else lo[i] for i in range(3))


def pale_entries(table, lamp_gamma):
    """The colours of a GIF's table (other than black) whose drawn values are pale; lamp_gamma as in stored()."""
    out = []
    for c in table:
        if c == (0, 0, 0):
            continue
        shown = c if lamp_gamma == 2.8 else drawn(c)
        if shown is None or pale(shown):
            out.append(c)
    return out

RENDER = """
const SS = 4, res = {};
for (const [id, lp] of Object.entries({ ...LOOPS, ...ROWS })) {
  const w = lp.w || W, h = lp.h || H, hi = document.createElement('canvas'), lo = document.createElement('canvas');
  hi.width = w * SS; hi.height = h * SS; lo.width = w; lo.height = h;
  const g = hi.getContext('2d'), l = lo.getContext('2d', { willReadFrequently: true });
  const n = lp.delay ? Math.round(lp.L / lp.delay) : 1, buf = new Uint8Array(n * w * h * 3); let o = 0;
  for (let f = 0; f < n; f++) {
    g.setTransform(SS, 0, 0, SS, 0, 0); g.globalCompositeOperation = 'source-over'; g.globalAlpha = 1;
    g.fillStyle = '#000'; g.fillRect(0, 0, w, h); g.save(); lp.draw(g, f * lp.delay); g.restore();
    l.imageSmoothingEnabled = true; l.imageSmoothingQuality = 'high'; l.drawImage(hi, 0, 0, w, h);
    const d = l.getImageData(0, 0, w, h).data;
    for (let i = 0; i < d.length; i += 4) { buf[o++] = d[i]; buf[o++] = d[i + 1]; buf[o++] = d[i + 2]; }
  }
  let s = ''; for (let i = 0; i < buf.length; i += 32768) s += String.fromCharCode.apply(null, buf.subarray(i, i + 32768));
  res[id] = { n, delay: lp.delay, L: lp.L, w, h, lampGamma: lp.lampGamma || 2.8, frameTables: !!lp.frameTables, rgb: btoa(s) };
}
document.getElementById('out').textContent = JSON.stringify(res);
"""


def render(chrome, workdir):
    page = os.path.join(workdir, "squid-render.html")
    with open(page, "w") as f:
        f.write("<!doctype html><meta charset=utf-8><pre id=out></pre><script>"
                + open(os.path.join(HERE, "draw.js")).read() + RENDER + "</script>")
    env = {k: v for k, v in os.environ.items() if k not in ("DISPLAY", "WAYLAND_DISPLAY")}
    r = subprocess.run([chrome, "--headless=new", "--no-sandbox", "--disable-gpu", "--virtual-time-budget=60000",
                        "--dump-dom", "file://" + page], capture_output=True, env=env, timeout=300)
    os.remove(page)
    m = re.search(r'<pre id="out">(.*?)</pre>', r.stdout.decode("utf-8", "replace"), re.S)
    if not m:
        sys.exit("Chromium returned no frames\n" + r.stderr.decode()[-600:])
    return json.loads(m.group(1))


def median_cut(items, n):
    """items: [(r, g, b, count)] -> (palette, {colour: index}) with at most n entries."""
    def stats(box):
        rng = [max(c[ch] for c in box) - min(c[ch] for c in box) for ch in range(3)]
        ch = rng.index(max(rng))
        return (rng[ch], ch, box)

    boxes = [stats(items)]
    while len(boxes) < n:
        boxes.sort(key=lambda b: (b[0], len(b[2])))
        rng, ch, box = boxes[-1]
        if rng == 0:
            break
        boxes.pop()
        box.sort(key=lambda c: c[ch])
        half, acc = sum(c[3] for c in box) / 2, 0
        for i, c in enumerate(box[:-1]):
            acc += c[3]
            if acc >= half and box[i + 1][ch] != c[ch]:
                cut = i + 1
                break
        else:
            cut = next(i + 1 for i in range(len(box) - 1) if box[i + 1][ch] != box[i][ch])
        boxes += [stats(box[:cut]), stats(box[cut:])]
    pal, index = [], {}
    for _, _, box in boxes:
        tot = sum(c[3] for c in box)
        pal.append(tuple(round(sum(c[ch] * c[3] for c in box) / tot) for ch in range(3)))
        for c in box:
            index[c[:3]] = len(pal) - 1
    return pal, index


def lzw(indices, mcs):
    clear, eoi = 1 << mcs, (1 << mcs) + 1
    out, cur, nbits = bytearray(), 0, 0
    table, nxt, size = {}, eoi + 1, mcs + 1

    def emit(code):
        nonlocal cur, nbits
        cur |= code << nbits
        nbits += size
        while nbits >= 8:
            out.append(cur & 255)
            cur >>= 8
            nbits -= 8

    emit(clear)
    prefix = indices[0]
    for k in indices[1:]:
        key = (prefix << 8) | k
        if key in table:
            prefix = table[key]
            continue
        emit(prefix)
        if nxt < 4096:
            table[key] = nxt
            nxt += 1
            # The reader grows its code width one entry later than the writer adds one.
            if nxt > (1 << size) and size < 12:
                size += 1
        else:
            emit(clear)
            table, nxt, size = {}, eoi + 1, mcs + 1
        prefix = k
    emit(prefix)
    emit(eoi)
    if nbits:
        out.append(cur & 255)
    return bytes(out)


def gif(tables, frames, delay_cs, w, h):
    """tables: one colour table for the whole loop, or one per frame (written as each frame's local table)."""
    def table(pal):
        bits = max(1, (len(pal) - 1).bit_length())
        return bits, b"".join(bytes(c) for c in pal) + bytes(3 * ((1 << bits) - len(pal)))

    def le(v):
        return v.to_bytes(2, "little")

    local = len(tables) > 1
    bits, colours = table(tables[0])
    out = bytearray(b"GIF89a" + le(w) + le(h) + (b"\x70\x00\x00" if local else bytes([0xF0 | (bits - 1), 0, 0]) + colours))
    out += b"\x21\xFF\x0BNETSCAPE2.0\x03\x01\x00\x00\x00"
    for k, f in enumerate(frames):
        bits, colours = table(tables[k if local else 0])
        mcs = max(2, bits)
        out += b"\x21\xF9\x04\x04" + le(delay_cs) + b"\x00\x00"
        out += b"\x2C" + le(0) + le(0) + le(w) + le(h) + (bytes([0x80 | (bits - 1)]) + colours if local else b"\x00") + bytes([mcs])
        data = lzw(f, mcs)
        for i in range(0, len(data), 255):
            out += bytes([len(data[i:i + 255])]) + data[i:i + 255]
        out += b"\x00"
    return bytes(out + b"\x3B")


def main():
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--chrome", required=True, help="a Chromium binary; it renders the frames headless")
    ap.add_argument("--magick", help="an ImageMagick binary; decodes every written GIF and compares it frame by frame")
    ap.add_argument("--out", default=CURTAIN, help="where the curtain's GIFs are written (default: curtain/)")
    ap.add_argument("--rows-out", default=ROWS, help="where the other lamps' GIFs are written (default: fleet/squid/)")
    a = ap.parse_args()

    with open(os.path.join(CURTAIN, "ledmap.json")) as f:
        ledmap = json.load(f)["map"]
    leds = [i for i, v in enumerate(ledmap) if v >= 0]
    rendered, bad = render(a.chrome, a.out), 0
    os.makedirs(a.rows_out, exist_ok=True)
    for key, r in rendered.items():
        name, out, cells = (NAMES[key], a.out, leds) if key in NAMES else (key, a.rows_out, range(r["w"] * r["h"]))
        raw, n, px = base64.b64decode(r["rgb"]), r["n"], r["w"] * r["h"]
        pixels = [(raw[i], raw[i + 1], raw[i + 2]) for i in range(0, len(raw), 3)]
        pixels = [vivid(c) if max(c) >= BLACK_BELOW else (0, 0, 0) for c in pixels]
        shots = [pixels[f * px:(f + 1) * px] for f in range(n)]
        if r.get("frameTables") and n > 1:
            tables = [[(0, 0, 0)] + sorted(set(shot) - {(0, 0, 0)}) for shot in shots]
            if max(map(len, tables)) > 256:
                sys.exit(f"{name}: a frame draws more than 255 colours")
            indexes = [{c: i for i, c in enumerate(t)} for t in tables]
        else:
            count = Counter(pixels)
            count.pop((0, 0, 0), None)
            pal, index = median_cut([c + (k,) for c, k in count.items()], 255)
            # A table entry is the mean of its colours, which can be less saturated than any of them.
            tables = [[(0, 0, 0)] + [vivid(c) for c in pal]]
            index = {c: i + 1 for c, i in index.items()}
            index[(0, 0, 0)] = 0
            indexes = [index]
        try:
            tables = [stored(pal, r["lampGamma"]) for pal in tables]
        except ValueError as error:
            sys.exit(f"{name}: {error}")
        pales = [c for pal in tables for c in pale_entries(pal, r["lampGamma"])]
        if pales:
            sys.exit(f"{name}: pale colours {pales[:5]}")
        frames = [bytes(indexes[f % len(indexes)][c] for c in shot) for f, shot in enumerate(shots)]
        shown = [tables[f % len(tables)] for f in range(n)]
        path = os.path.join(out, name + ".gif")
        with open(path, "wb") as f:
            f.write(gif(tables, frames, round(r["delay"] * 100), r["w"], r["h"]))
        on_level = GAMMA_28[ON_LEVEL] if r["lampGamma"] == 1 else ON_LEVEL
        on = [sum(max(pal[f[p]]) >= on_level for p in cells) / len(cells) for f, pal in zip(frames, shown)]
        check = "not decoded"
        if a.magick:
            got = subprocess.run([a.magick, path, "-coalesce", "-depth", "8", "rgb:-"], capture_output=True, timeout=120).stdout
            want = b"".join(bytes(pal[i]) for f, pal in zip(frames, shown) for i in f)
            check = "decodes to the rendered frames" if got == want else "DECODE MISMATCH"
            bad += got != want
        print(f"{name}.gif: {n} frames, {r['L']} s, {os.path.getsize(path)} bytes, "
              f"LEDs on {100 * sum(on) / n:.0f} % (min {100 * min(on):.0f}, max {100 * max(on):.0f}), {check}")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
