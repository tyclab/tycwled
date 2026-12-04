"""Verify refusals, public acceptance summaries and private capture diagnostics."""
from contextlib import redirect_stderr, redirect_stdout
import io
import itertools
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import check_private_lamp_data  # noqa: E402
import wledlab  # noqa: E402


class VerifyRefusals(unittest.TestCase):
    def refused(self, presets):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "presets.json"
            path.write_text(json.dumps(presets))
            args = SimpleNamespace(presets_file=str(path), samples=200, interval=0.5,
                                   ref="reference", target="target", restore_preset=4)
            with patch.object(wledlab, "post") as post, patch.object(wledlab, "get") as get, \
                    patch.object(wledlab, "lamp_meta") as meta, \
                    self.assertRaises(SystemExit) as result:
                wledlab.cmd_verify(args)
        for device_io in (post, get, meta):
            device_io.assert_not_called()
        return str(result.exception.code)

    def test_empty_or_all_skipped_presets(self):
        for presets in ({}, {"0": {}, "1": None}):
            with self.subTest(presets=presets):
                self.assertIn("no testable preset", self.refused(presets))

    def test_same_controller_is_refused_before_any_write(self):
        for target, target_mac in (("reference", "00005e005301"), ("alias", "00:00:5E:00:53:01"),
                                   ("target", None)):
            with self.subTest(target=target), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "presets.json"
                path.write_text('{"1":{"n":"sample"}}')
                def get(host, route):
                    if route == "/json/state":
                        return {"ps": 1}
                    return {"ver": "16.0.1", "mac": "00005e005301" if host == "reference" else target_mac,
                            "leds": {"pwr": 400}}
                argv = ["wledlab", "verify", "--ref", "reference", "--target", target,
                        "--presets-file", str(path), "--samples", "1", "--interval", "1", "--current-only"]
                with patch.object(sys, "argv", argv), patch.object(wledlab, "get", side_effect=get), \
                        patch.object(wledlab, "post") as post, patch.object(wledlab.time, "sleep"), \
                        patch.object(wledlab.time, "time", side_effect=itertools.count(0, .6)), \
                        redirect_stdout(io.StringIO()), self.assertRaises(SystemExit) as result:
                    wledlab.main()
                self.assertNotEqual(result.exception.code, 0)
                post.assert_not_called()


class Calibration(unittest.TestCase):
    def test_calibration_requires_a_positive_measurement_count(self):
        for iterations in (0, -1):
            args = SimpleNamespace(ref="reference", target="target", start=64, preset=None, ref_speed=None,
                                   iterations=iterations, presets_file=None)
            with self.subTest(iterations=iterations), patch.object(wledlab, "post") as post, \
                    patch.object(wledlab.time, "sleep"), redirect_stdout(io.StringIO()) as output:
                code = 0
                try:
                    wledlab.cmd_calibrate_speed(args)
                except SystemExit as error:
                    code = error.code
                self.assertNotEqual(code, 0, output.getvalue())
                self.assertNotIn("result:", output.getvalue())
                post.assert_not_called()


class AcceptancePolicy(unittest.TestCase):
    def frames(self, blue=False):
        colours = ["0000ff", "000033"] if blue else ["ff0000", "330000"]
        return [(i / 10, colours if i < 5 else colours[::-1]) for i in range(11)]

    def verify(self, target, *, reference=None, current=400, current_only=False, width=2):
        reference = self.frames() if reference is None else reference
        active, posts = {}, []

        def post(host, route, body):
            self.assertEqual(route, "/json/state")
            active[host] = body["ps"]
            posts.append((host, body))

        def get(host, route):
            if route == "/json/state":
                return {"ps": active.get(host, 1)}
            self.assertEqual(route, "/json/info")
            return {"ver": "16.0.1", "mac": "00005e005301" if host == "reference" else "00005e005302",
                    "leds": {"pwr": current, "fps": 42}}

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "presets.json"
            path.write_text(json.dumps({"1": {"n": "sample"}}))
            argv = ["wledlab", "--width", str(width), "--height", "1", "verify", "--ref", "reference",
                    "--target", "target", "--presets-file", str(path), "--samples", "1", "--interval", "1",
                    "--restore-preset", "4"] + (["--current-only"] if current_only else [])
            output = io.StringIO()
            with patch.object(sys, "argv", argv), patch.object(wledlab, "get", side_effect=get), \
                    patch.object(wledlab, "post", side_effect=post), patch.object(wledlab.time, "sleep"), \
                    patch.object(wledlab.time, "time", side_effect=itertools.count(0, .6)), \
                    patch.object(wledlab, "live", side_effect=lambda host, *a, **k:
                                 reference if host == "reference" else target), \
                    redirect_stdout(output), self.assertRaises(SystemExit) as result:
                wledlab.main()
        self.assertEqual(posts[-2:], [(host, {"on": True, "bri": 255, "ps": 4})
                                     for host in ("reference", "target")])
        return result.exception.code, output.getvalue()

    def rescore(self, target, *, reference=None, window=1, width=2):
        reference = self.frames() if reference is None else reference
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "capture.json"
            path.write_text(json.dumps({"meta": {"window": window}, "ref": reference, "tgt": target}))
            output = io.StringIO()
            with patch.object(sys, "argv", ["wledlab", "--width", str(width), "--height", "1", "rescore", str(path)]), \
                    redirect_stdout(output):
                self.rescore_code = 0
                try:
                    wledlab.main()
                except SystemExit as error:
                    self.rescore_code = error.code
        return output.getvalue()

    def test_rescore_rejects_missing_pairs_and_failed_scores(self):
        for frames, label in (([], "no paired frames"), (self.frames(True), "FAIL hue")):
            with self.subTest(label=label):
                self.assertIn(label, self.rescore(frames))
                self.assertEqual(self.rescore_code, 1)

    def test_rescore_requires_window_and_checks_gaps_without_it(self):
        frames = [(t * 100, cells) for t, cells in self.frames()]
        summary = self.rescore(frames, reference=frames, window=None)
        self.assertIn("window unavailable", summary)
        self.assertIn("gap > 2 s", summary)
        self.assertNotIn("PASS", summary)
        self.assertEqual(self.rescore_code, 1)

    def test_rescore_rejects_nonfinite_windows(self):
        for window in (float("nan"), float("inf"), -float("inf")):
            with self.subTest(window=window):
                summary = self.rescore(self.frames(), window=window)
                self.assertEqual(self.rescore_code, 1, summary)
                self.assertIn("window unavailable", summary)
                self.assertNotIn("PASS", summary)

    def test_equal_current_does_not_hide_a_structural_failure(self):
        for blue, expected in ((False, 0), (True, 1)):
            with self.subTest(blue=blue):
                code, summary = self.verify(self.frames(blue))
                self.assertEqual(code, expected)
                self.assertIn("ratio 1.000", summary)
                self.assertIn("FAIL hue" if blue else "verify: PASS", summary)

    def test_rescore_applies_the_same_structural_refusal(self):
        self.assertIn("PASS", self.rescore(self.frames()))
        self.assertIn("FAIL hue", self.rescore(self.frames(blue=True)))

    def test_unhealthy_captures_fail_verify_and_rescore(self):
        short = [(t / 2, cells) for t, cells in self.frames()]
        gap = [(t if t < .5 else t + 3, cells) for t, cells in self.frames()]
        changing = [(t, cells + ["000000"] if i == 5 else cells)
                    for i, (t, cells) in enumerate(self.frames())]
        for frames, width, reason in ((self.frames()[:9], 2, "too few frames"), (short, 2, "window coverage"),
                                      (gap, 2, "gap > 2 s"), (changing, 2, "frame size changes mid-capture"),
                                      (self.frames(), 3, "2 cells, expected 3")):
            for role in ("reference", "target"):
                with self.subTest(reason=reason, role=role):
                    reference, target = (frames, self.frames()) if role == "reference" else (self.frames(), frames)
                    code, summary = self.verify(target, reference=reference, width=width)
                    self.assertEqual(code, 1)
                    self.assertIn("FAIL capture", summary)
                    self.assertIn(reason, summary)
                    rescored = self.rescore(target, reference=reference, width=width)
                    self.assertIn("capture UNHEALTHY", rescored)
                    self.assertIn(reason, rescored)
                    self.assertIn("FAIL", rescored)

    def test_rescore_uses_the_recorded_window(self):
        self.assertIn("PASS", self.rescore(self.frames(), window=1))
        summary = self.rescore(self.frames(), window=2)
        self.assertIn("capture UNHEALTHY", summary)
        self.assertIn("window coverage", summary)
        self.assertIn("FAIL", summary)

    def test_no_available_criterion_is_a_failure(self):
        self.assertEqual(self.verify(self.frames(), current_only=True)[0], 0)
        code, summary = self.verify(self.frames(), current=0, current_only=True)
        self.assertEqual(code, 1)
        self.assertIn("FAIL no-criteria", summary)


class VerifySummary(unittest.TestCase):
    def run_verify(self, presets):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "presets.json"
            path.write_text(json.dumps({k: {"n": "private-preset-name"} for k in presets}))
            captures = Path(directory) / "private-capture-path"
            ref, target = "private-ref.invalid", "private-target.invalid"
            bssid = ":".join(["02"] * 6)
            active = {}
            frames = [(i / 10, ["ff0000", "003300"] if i < 5 else ["003300", "ff0000"])
                      for i in range(11)]

            def post(host, route, body):
                active[host] = body["ps"]

            def get(host, route):
                preset = active.get(host)
                if route == "/json/state":
                    if preset == 3:
                        raise OSError("private-diagnostic")
                    return {"ps": 0 if preset == 2 and host == target else preset}
                return {"ver": "16.0.1-private-build", "mac": "00005e005301" if host == ref else "00005e005302", "wifi": {"bssid": bssid},
                        "leds": {"pwr": 800 if preset == 4 and host == target else 400,
                                 "fps": 42, "maxpwr": "private-invalid-number"}}

            args = ["wledlab", "--width", "2", "--height", "1", "verify", "--ref", ref,
                    "--target", target, "--presets-file", str(path), "--samples", "1",
                    "--interval", "1", "--save-captures", str(captures)]
            out, err = io.StringIO(), io.StringIO()
            with patch.object(sys, "argv", args), patch.object(wledlab, "get", get), \
                    patch.object(wledlab, "post", post), patch.object(wledlab.time, "sleep"), \
                    patch.object(wledlab.time, "time", side_effect=itertools.count(0, 0.6)), \
                    patch.object(wledlab, "live_ws", side_effect=OSError("private-stream-error")), \
                    patch.object(wledlab, "live_http", return_value=frames), \
                    redirect_stdout(out), redirect_stderr(err), self.assertRaises(SystemExit) as result:
                wledlab.main()
            recording = wledlab.load_capture(captures / "verify-p1.json")
            saved = (captures / "verify-p1.json").read_bytes()
            for lamp in ("ref", "tgt"):
                self.assertEqual(sorted(recording["meta"][lamp]), ["cpalcount", "fps", "maxpwr", "state", "ver"])
            for private in (ref, target, bssid):
                self.assertNotIn(private.encode(), saved)
            self.assertEqual(check_private_lamp_data.findings("saved.json", saved), ["a raw lamp recording"])
            self.assertEqual(len(recording["ref"]), 11)
            self.assertNotIn("private", out.getvalue())
            self.assertIn("private-stream-error", err.getvalue())
            self.assertIn("HTTP polling fallback", out.getvalue())
            self.assertIn("ref: version 16.0.1 fps 42", out.getvalue())
            self.assertIn("structural tolerances vhist 0.25", out.getvalue())
            self.assertIn("400 mA  target   400 mA  ratio 1.000", out.getvalue())
            return result.exception.code, out.getvalue(), err.getvalue()

    def test_success(self):
        code, summary, _ = self.run_verify([1])
        self.assertEqual(code, 0)
        self.assertIn("1/1 presets passed, 1/1 measured", summary)
        self.assertTrue(summary.rstrip().endswith("verify: PASS"))

    def test_partial_and_scored_failures(self):
        code, summary, diagnostics = self.run_verify([1, 2, 3, 4])
        self.assertEqual(code, 1)
        self.assertIn("preset  2 FAIL (preset did not apply on target)", summary)
        self.assertIn("preset  3 FAIL (measurement error)", summary)
        self.assertIn("private-diagnostic", diagnostics)
        self.assertIn("FAIL current", summary)
        self.assertIn("1/4 presets passed, 2/4 measured", summary)
        self.assertIn("verify: FAIL", summary)


if __name__ == "__main__":
    unittest.main()
