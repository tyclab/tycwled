"""The GLORB ledger: the page is current, every factory preset has a row, and planted errors are refused."""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "glorb"))
import ledger  # noqa: E402

DEVIATION = {"id": "test-difference", "layer": "colour and output", "presets": [2], "differs": "something",
             "where": "somewhere", "since": "11db4b7, 2026-11-30", "decision": "agent's choice, no ruling",
             "original": "not in the port"}


def cells(**lists):
    return {row["slot"]: row["cells"] for row in ledger.build(**lists)["rows"]}


class Page(unittest.TestCase):
    def test_the_committed_page_is_what_the_generator_writes(self):
        self.assertEqual(ledger.PAGE.read_text(), ledger.render(ledger.build()))
        self.assertEqual(ledger.main(["--check"]), 0)

    def test_every_factory_preset_has_a_row(self):
        named = sorted(int(slot) for slot, preset in json.loads(ledger.PRESETS.read_text()).items()
                       if preset.get("n"))
        self.assertEqual([row["slot"] for row in ledger.build()["rows"]], named)
        self.assertEqual(len(named), 12)

    def test_only_the_effects_with_a_sound_option_have_an_open_sound_cell(self):
        rows = ledger.build(deviations=[], viewings=[])["rows"]
        self.assertEqual({row["effect"] for row in rows if row["cells"]["sound"] == "unchecked"},
                         {"Colorwaves", "Running"})
        self.assertEqual({row["cells"]["sound"] for row in rows if row["effect"] not in ("Colorwaves", "Running")},
                         {"no sound input"})

    def test_nothing_but_a_deviation_or_a_viewing_fills_a_cell(self):
        for row in cells(deviations=[], viewings=[]).values():
            self.assertEqual({row[column] for column in ledger.COLUMNS if column != "sound"}, {"unchecked"})


class Lists(unittest.TestCase):
    def test_a_deviation_fills_its_layer_for_its_presets_only(self):
        result = cells(deviations=[DEVIATION], viewings=[])
        self.assertEqual(result[2]["colour and output"], "known difference: test-difference")
        self.assertEqual(result[14]["colour and output"], "unchecked")
        self.assertEqual(result[2]["engine and timing"], "unchecked")

    def test_a_dated_viewing_fills_its_cell_only(self):
        result = cells(deviations=[], viewings=[
            {"preset": 4, "column": ledger.EYE, "value": "accepted 2026-12-20 (glorb/4.mp4)"},
            {"preset": 4, "column": "sound", "value": "seen side by side 2026-12-20"}])
        self.assertEqual(result[4][ledger.EYE], "accepted 2026-12-20 (glorb/4.mp4)")
        self.assertEqual(result[4]["sound"], "seen side by side 2026-12-20")
        self.assertEqual(result[5][ledger.EYE], "unchecked")

    def test_planted_viewings_are_refused(self):
        for entry in [
            {"preset": 4, "column": ledger.EYE, "value": "looks right"},
            {"preset": 4, "column": ledger.EYE, "value": "accepted (clip.mp4)"},
            {"preset": 4, "column": ledger.EYE, "value": "unchecked"},
            {"preset": 4, "column": "effect code", "value": "bytes match: seen on the lamp"},
            {"preset": 4, "column": "engine and timing", "value": "known difference: hiphotic-pace"},
            {"preset": 4, "column": "engine and timing", "value": "seen side by side"},
            {"preset": 2, "column": "sound", "value": "seen side by side 2026-12-20"},
            {"preset": 6, "column": ledger.EYE, "value": "accepted 2026-12-20 (glorb/6.mp4)"},
            {"preset": 4, "column": ledger.EYE},
        ]:
            with self.subTest(entry=entry), self.assertRaises(ledger.Invalid):
                ledger.build(deviations=[], viewings=[entry])
        twice = {"preset": 4, "column": ledger.EYE, "value": "accepted 2026-12-20 (glorb/4.mp4)"}
        with self.assertRaises(ledger.Invalid):
            ledger.build(deviations=[], viewings=[twice, dict(twice)])

    def test_planted_deviations_are_refused(self):
        for change in [{"since": "2026-11-30"}, {"since": "11db4b7"}, {"layer": "the look"}, {"presets": [6]},
                       {"presets": []}, {"id": "Upper Case"}, {"decision": ""}, {"differs": "a | b"}]:
            with self.subTest(change=change), self.assertRaises(ledger.Invalid):
                ledger.build(deviations=[{**DEVIATION, **change}], viewings=[])
        with self.assertRaises(ledger.Invalid):
            ledger.build(deviations=[DEVIATION, dict(DEVIATION)], viewings=[])
        short = dict(DEVIATION)
        del short["original"]
        with self.assertRaises(ledger.Invalid):
            ledger.build(deviations=[short], viewings=[])

    def test_a_hand_edited_page_fails_the_check(self):
        page = ledger.PAGE.read_text()
        cell = ledger.build()["rows"][0]["cells"][ledger.EYE]
        edited = page.replace(cell, "accepted", 1)
        self.assertNotEqual(page, edited)
        self.assertNotEqual(edited, ledger.render(ledger.build()))

    def test_only_accepted_presets_count_as_done(self):
        slots = [row["slot"] for row in ledger.build()["rows"]]
        accepted = [{"preset": slot, "column": ledger.EYE, "value": "accepted 2026-12-20 (glorb/all.mp4)"}
                    for slot in slots]
        self.assertIn("**Done: yes.**", ledger.render(ledger.build(deviations=[], viewings=accepted)))
        one_off = accepted[1:] + [{"preset": slots[0], "column": ledger.EYE,
                                   "value": "off 2026-12-20: other colours"}]
        self.assertIn("**Done: no: 1 presets are `off` in the operator's eye.**",
                      ledger.render(ledger.build(deviations=[], viewings=one_off)))
        self.assertIn("**Done: no: 1 presets are `unchecked` in the operator's eye; 1 presets are `off`",
                      ledger.render(ledger.build(deviations=[], viewings=one_off[1:])))


if __name__ == "__main__":
    unittest.main()
