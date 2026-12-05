"""The committed look GIFs: the size each lamp's Image effect plays unscaled, the frame count, looping, and never pale."""
import base64
import contextlib
import glob
import io
import json
import os
import re
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import patch
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "curtain", "squid"))
sys.path.insert(0, os.path.join(ROOT, "tests"))
import mkgifs  # noqa: E402
import wledlab  # noqa: E402
from test_tycstation_fx import gif_decode  # noqa: E402

# file -> (width, height, frames, table): the curtain's ledmap (its TycStation logo one still frame), the couch strip, a
# GLORB's raster, the Moon's matrix, an Exoy lamp's matrix (30 edges of 16 LEDs). table is draw.js's lampGamma
# (fleet/colour-contract.md): 2.8, the file holds drawn values and its lamp's output table 2.8 makes them duty; 1, no
# table acts on its lamp's GIF pixels (the GLORBs, whose light.gc reads 2.8 all the same) and the file holds table 2.8
# of the drawn values. tests/test_colour_contract.py holds this column against each family's row.
GIFS = {
    "curtain/squid-breathing.gif": (68, 42, 200, 2.8), "curtain/squid-ink.gif": (68, 42, 120, 2.8),
    "curtain/squid-deepsea.gif": (68, 42, 200, 2.8), "curtain/squid-eyes.gif": (68, 42, 200, 2.8),
    "curtain/squid-skin.gif": (68, 42, 120, 2.8), "curtain/squid-skin-water.gif": (68, 42, 128, 2.8),
    "curtain/tycstation.gif": (68, 42, 1, 2.8),
    "fleet/squid/squid-arms-300x1.gif": (300, 1, 40, 2.8),
    "fleet/squid/squid-arms-links-20x6.gif": (20, 6, 1720, 1), "fleet/squid/squid-arms-rechts-20x6.gif": (20, 6, 1720, 1),
    "fleet/squid/squid-arms-8x8.gif": (8, 8, 40, 2.8), "fleet/squid/squid-arms-30x16.gif": (30, 16, 40, 2.8),
    "fleet/squid/tycstation-20x6.gif": (20, 6, 80, 1), "fleet/squid/tycstation-8x8.gif": (8, 8, 80, 2.8),
}
# Column 0 faces the wall behind both GLORBs and column 10, opposite it, the room (operator, 2026-11-24 test:
# "green atz wall directly behuind", "blue circles straight up front").
ROOM_COLUMN = 10
# Modeled channel steps use (v * (bri + 1)) >> 8 at brightness 45 (glorb-output-stage.patch).
# This arithmetic does not measure optical changes or frame presentation on a lamp.
# Each ball has its own file: the colour turns one way round TycGlorbRechts and the other way round TycGlorbLinks.
GLORB_ARMS, MAX_CHANNEL_STEP = {side: f"fleet/squid/squid-arms-{side}-20x6.gif" for side in ("links", "rechts")}, 2 / 255


def glorb_fade(colour, bri):
    return [(v * (bri + 1)) >> 8 for v in colour]


def read(path):
    with open(os.path.join(ROOT, path), "rb") as f:
        return f.read()


class Generator(unittest.TestCase):
    def generate(self, rendered, *, decoded=b"\xff\x00\x00", status=0, diagnostic=b""):
        output = io.StringIO()
        with tempfile.TemporaryDirectory() as directory:
            argv = ["mkgifs.py", "--chrome", "unused", "--magick", "unused",
                    "--out", directory, "--rows-out", directory]
            answer = SimpleNamespace(stdout=decoded, returncode=status, stderr=diagnostic)
            with patch.object(mkgifs, "render", return_value=rendered), \
                    patch.object(mkgifs.subprocess, "run", return_value=answer), \
                    patch.object(sys, "argv", argv), contextlib.redirect_stdout(output), \
                    self.assertRaises(SystemExit) as result:
                mkgifs.main()
        return result.exception.code, output.getvalue()

    def loop(self, **fields):
        return {"n": 1, "delay": .1, "L": .1, "w": 1, "h": 1, "lampGamma": 2.8,
                "rgb": base64.b64encode(b"\xff\x00\x00").decode()} | fields

    def test_empty_rendering_and_empty_frames_cannot_pass(self):
        for rendered in ({}, {"proof": self.loop(n=0)}, {"proof": self.loop(w=0)},
                         {"proof": self.loop(h=0)}, {"proof": self.loop(rgb="")}):
            with self.subTest(rendered=rendered):
                code, output = self.generate(rendered, decoded=b"")
                self.assertNotEqual(code, 0)
                self.assertNotIn("decodes to", output)


    def test_matching_decoder_bytes_require_successful_completion(self):
        for status in (0, 9):
            with self.subTest(status=status):
                code, output = self.generate({"proof": self.loop()}, status=status, diagnostic=b"decoder failed")
                if status:
                    self.assertNotEqual(code, 0)
                    self.assertIn("decoder failed", str(code))
                    self.assertNotIn("decodes to", output)
                else:
                    self.assertEqual(code, 0)
                    self.assertIn("decodes to", output)

    def test_decoder_verdict_names_processed_indexed_frames(self):
        rendered = self.loop(rgb=base64.b64encode(b"\xff\xff\xff").decode())
        code, output = self.generate({"proof": rendered}, decoded=b"\xff\x73\x73")
        self.assertEqual(code, 0)
        self.assertIn("decodes to the processed indexed frames", output)
        self.assertNotIn("decodes to the rendered frames", output)

    def test_renderer_frames_require_successful_completion(self):
        rendered = '<pre id="out">' + json.dumps({"proof": self.loop()}) + '</pre>'
        answer = SimpleNamespace(stdout=rendered.encode(), stderr=b"renderer failed", returncode=9)
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(mkgifs.subprocess, "run", return_value=answer), \
                self.assertRaises(SystemExit) as result:
            mkgifs.render("unused", directory)
        self.assertNotEqual(result.exception.code, 0)
        self.assertIn("renderer failed", str(result.exception.code))


def gif_delays(raw):
    pos = 13 + (3 * (2 << (raw[10] & 7)) if raw[10] & 0x80 else 0)
    delays, pending = [], None
    while raw[pos] != 0x3B:
        if raw[pos] == 0x21:
            if raw[pos + 1] == 0xF9:
                assert raw[pos + 2] == 4 and pending is None, "one control block per image"
                pending = int.from_bytes(raw[pos + 4:pos + 6], "little") * 10
            pos += 2
        else:
            assert raw[pos] == 0x2C and pending is not None, "each image has a delay"
            delays.append(pending)
            pending = None
            flags = raw[pos + 9]
            pos += 11 + (3 * (2 << (flags & 7)) if flags & 0x80 else 0)
        while raw[pos]:
            pos += 1 + raw[pos]
        pos += 1
    assert pending is None, "control block without an image"
    return delays


class SquidGifs(unittest.TestCase):
    def test_every_loop_has_its_lamps_size_and_frame_count(self):
        for path, (width, height, frames, _) in GIFS.items():
            with self.subTest(path=path):
                raw = read(path)
                self.assertEqual((raw[:6], int.from_bytes(raw[6:8], "little"), int.from_bytes(raw[8:10], "little")),
                                 (b"GIF89a", width, height))
                self.assertEqual(wledlab.gif_frames(raw), frames)
                self.assertIn(b"NETSCAPE2.0\x03\x01\x00\x00\x00", raw, "loops forever")

    def test_the_files_no_table_acts_on_hold_duty_and_the_others_hold_drawn_values(self):
        # The row's blue end is the mark's (90, 162, 255) at some level: drawn, its red is about a third of its blue;
        # after table 2.8 it is about a twentieth.
        for path, (_, _, _, gamma) in GIFS.items():
            if not path.startswith("fleet/squid/squid-arms-"):
                continue
            with self.subTest(path=path):
                shown = {frame[i:i + 3] for frame in gif_decode(read(path)) for i in range(0, len(frame), 3)}
                blues = [c for c in shown if c[2] > 240 and c[0] < c[1] < c[2]]
                self.assertTrue(blues, "the blue end is shown")
                ratio = min(c[0] / c[2] for c in blues)
                self.assertTrue(ratio < 0.12 if gamma == 1 else ratio > 0.25, ratio)

    def test_no_committed_gif_pixel_violates_the_drawn_value_pale_rule(self):
        # Operator, 2026-11-18: "no white except it is white really selected"; none of these looks selects white. Every
        # GIF committed in the record's folders: one the record lacks fails here.
        found = sorted({os.path.relpath(gif, ROOT) for path in GIFS
                        for gif in glob.glob(os.path.join(ROOT, os.path.dirname(path), "*.gif"))})
        self.assertTrue(found, "no committed GIF")
        for path in found:
            with self.subTest(path=path):
                gamma = GIFS[path][3]
                shown = {tuple(frame[i:i + 3]) for frame in gif_decode(read(path)) for i in range(0, len(frame), 3)}
                self.assertEqual(mkgifs.pale_entries(sorted(shown), gamma), [])

    def test_a_glorbs_front_display_faces_the_room(self):
        # The front display is the block of columns lit above half the brightest; the back mirrors it dimmed.
        for path in (*GLORB_ARMS.values(), "fleet/squid/tycstation-20x6.gif"):
            with self.subTest(path=path):
                light = [0] * 20
                for frame in gif_decode(read(path)):
                    for i in range(0, len(frame), 3):
                        light[i // 3 % 20] += sum(frame[i:i + 3])
                lit = [x for x in range(20) if light[x] > max(light) / 2]
                self.assertEqual(lit, list(range(lit[0], lit[-1] + 1)), "one block, not round column 0")
                self.assertEqual((lit[0] + lit[-1]) / 2, ROOM_COLUMN)
        with open(os.path.join(ROOT, "curtain", "squid", "draw.js")) as f:
            front = re.search(r"ball: \{ front: (\d+),", f.read())
        self.assertEqual(int(front.group(1)), ROOM_COLUMN, "LOOK.ball.front in draw.js")

    def test_glorb_arm_wave_frame_delays_do_not_exceed_one_draw_period(self):
        # File arithmetic: every stored frame delay is at most 1000 // fps ms of the GLORB cfg (23 ms at fps 42).
        with open(os.path.join(ROOT, "glorb", "wled16-port", "cfg-overrides.json")) as f:
            fps = json.load(f)["hw"]["led"]["fps"]
        for path in GLORB_ARMS.values():
            raw = read(path)
            delays = gif_delays(raw)
            self.assertTrue(delays, path)
            self.assertEqual(len(delays), wledlab.gif_frames(raw), path)
            for frame, delay in enumerate(delays):
                with self.subTest(path=path, frame=frame):
                    self.assertLessEqual(delay, 1000 // fps)

    def test_modeled_channel_steps_at_brightness_45_stay_within_two_counts(self):
        # Apply the modeled brightness scaling to the decoded file pixels.
        with open(os.path.join(ROOT, "glorb", "wled16-port", "ledmap.json")) as f:
            leds = [i for i, v in enumerate(json.load(f)["map"]) if v >= 0]
        for path in GLORB_ARMS.values():
            frames = gif_decode(read(path))
            shown = [[glorb_fade(frame[3 * i:3 * i + 3], 45) for i in leds] for frame in frames]
            step = max(abs(a - b) for f in range(len(shown)) for p, q in zip(shown[f - 1], shown[f])
                       for a, b in zip(p, q)) / 255  # normalized channel-byte difference
            self.assertLessEqual(step, MAX_CHANNEL_STEP, path)

    def test_the_colour_turns_opposite_ways_round_the_two_glorbs(self):
        # Operator, 2026-11-25: "clour should rotate in the other direction on left one". The left ball's file is the
        # right ball's seen in a mirror standing in the front column: the same waves, the colour coming the other way.
        # The gradient lies a quarter turn off the front, so the mirror image is half a colour turn (5 waves) on. The
        # canvas rounds each drawn channel to 8 bits, so a value drawn the two ways may land on neighbouring counts; the
        # file stores what the 2.8 table makes of them, so two such bytes are neighbours in that table.
        links, rechts = (gif_decode(read(GLORB_ARMS[side])) for side in ("links", "rechts"))
        n = len(rechts)
        self.assertEqual(len(links), n)
        mirror = [(2 * ROOM_COLUMN - x) % 20 for x in range(20)]
        rank = {v: i for i, v in enumerate(sorted({int((i / 255) ** 2.8 * 255 + 0.5) for i in range(256)}))}

        def apart(a, b):
            return max(abs(rank[p] - rank[q]) for p, q in zip(a, b))
        for f in range(n):
            other = rechts[(f + n // 2) % n]
            want = b"".join(other[3 * (20 * y + mirror[x]):][:3] for y in range(6) for x in range(20))
            self.assertLessEqual(apart(links[f], want), 1, f"frame {f}")
        self.assertGreater(apart(links[n // 4], rechts[n // 4]), 1, "the two files are not the same")

    def test_the_check_finds_white_lavender_and_a_pale_colour_held_as_duty(self):
        self.assertEqual(mkgifs.pale_entries([(0, 0, 0), (255, 255, 255), (180, 140, 245), (90, 162, 255)], 2.8),
                         [(255, 255, 255), (180, 140, 245)])
        lavender = tuple(mkgifs.GAMMA_28[v] for v in (180, 140, 245))
        self.assertEqual(mkgifs.pale_entries([lavender, (14, 72, 255)], 1), [lavender])

    def test_the_floor_keeps_the_websites_tokens_and_lifts_their_mixes(self):
        for token in ((90, 162, 255), (139, 108, 240), (255, 74, 61)):
            self.assertEqual(mkgifs.vivid(token), token)
        violet_to_red = (174, 98, 186)  # 30 % of the way, mixed channel by channel as canvas and CSS do
        self.assertTrue(mkgifs.pale(violet_to_red))
        self.assertFalse(mkgifs.pale(mkgifs.vivid(violet_to_red)))


if __name__ == "__main__":
    unittest.main()
