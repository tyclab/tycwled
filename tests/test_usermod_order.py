"""fleet/check_usermod_order.py on ELF files made here: the order WLED's linker gave the usermods."""
import struct
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fleet"))
import check_usermod_order as order  # noqa: E402

BASE, SECTION, OBJECT, FILE = 0x3F400000, 1, 1, 4


def elf(members, bounds=True, table=True, extra=()):
    """A 32-bit ELF with one data section and a symbol table: `members` are (name, slot) pairs of the usermod
    array, `extra` further (name, address, type, section) symbols."""
    names = b"\0"
    entries = [struct.pack("<IIIBBH", 0, 0, 0, 0, 0, 0)]

    def symbol(name, value, kind=OBJECT, section=SECTION, size=4):
        nonlocal names
        entries.append(struct.pack("<IIIBBH", len(names), value, size, kind, 0, section))
        names += name.encode() + b"\0"

    symbol("um_manager.cpp", 0, FILE, 0xFFF1, 0)
    slots = max((slot for _, slot in members), default=-1) + 1
    if bounds:
        symbol("_ZL14usermods_begin", BASE, size=0)
        symbol("_ZL12usermods_end", BASE + 4 * slots, size=0)
    for name, slot in members:
        symbol(f"_ZL{len(name) + 3}um_{name}", BASE + 4 * slot)
    for name, value, kind, section in extra:
        symbol(name, value, kind, section)
    symtab = b"".join(entries)
    shstr = b"\0.rodata\0.symtab\0.strtab\0.shstrtab\0"
    body = b"\0" * 64
    offsets, at = [], 52
    for blob in (body, symtab, names, shstr):
        offsets.append(at)
        at += len(blob)
    headers = [struct.pack("<10I", *([0] * 10)),
               struct.pack("<10I", 1, 1, 2, BASE, offsets[0], len(body), 0, 0, 4, 0)]
    if table:
        headers.append(struct.pack("<10I", 9, 2, 0, 0, offsets[1], len(symtab), 3, 1, 4, 16))
    else:
        headers.append(struct.pack("<10I", 9, 1, 0, 0, offsets[1], len(symtab), 0, 0, 4, 0))
    headers.append(struct.pack("<10I", 17, 3, 0, 0, offsets[2], len(names), 0, 0, 1, 0))
    headers.append(struct.pack("<10I", 25, 3, 0, 0, offsets[3], len(shstr), 0, 0, 1, 0))
    header = b"\x7fELF\x01\x01\x01" + b"\0" * 9 + struct.pack("<HHIIIIIHHHHHH", 2, 94, 1, 0, 0, at, 0, 52, 0, 0, 40,
                                                              len(headers), 4)
    return header + body + symtab + names + shstr + b"".join(headers)


CUBE = [("ar_module", 0), ("syslog_events", 1), ("tycstation_fx", 2), ("hypercube_fx", 3)]
NAMES = [name for name, _ in CUBE]


class UsermodOrder(unittest.TestCase):
    def test_the_order_is_the_arrays_whatever_order_the_symbol_table_lists(self):
        self.assertEqual(order.check(elf(CUBE), NAMES), NAMES)
        self.assertEqual(order.check(elf(CUBE[::-1]), NAMES), NAMES)

    def test_another_order_another_usermod_or_a_missing_one_stops_the_release(self):
        glorb = [("ar_module", 0), ("hypercube_fx", 1), ("syslog_events", 2), ("tycstation_fx", 3)]
        for members in (glorb,                                # the linker put ours before tycstation_fx
                        CUBE + [("user_fx", 4)],              # a usermod the replay does not know
                        CUBE[:3]):                            # ours is not in the image
            with self.subTest(members=members), self.assertRaisesRegex(order.OrderError, "registers its usermods as"):
                order.check(elf(members), NAMES)

    def test_an_image_that_tells_no_order_is_refused(self):
        for name, data, words in (
                ("stripped", elf(CUBE, table=False), "no symbol table"),
                ("no array", elf(CUBE, bounds=False), "usermods_begin"),
                ("unnamed pointer", elf([m for m in CUBE if m[1] != 1]), "4 pointers, 3 of them are named"),
                ("no ELF", b"WLED" * 64, "no 32-bit little-endian ELF"),
                ("truncated", elf(CUBE)[:40], "")):
            with self.subTest(name=name), self.assertRaises((order.OrderError, struct.error)) as raised:
                order.check(data, NAMES)
            self.assertIn(words, str(raised.exception))

    def test_a_name_that_only_looks_like_a_usermod_does_not_count(self):
        extra = [("_ZL7um_lost", BASE + 400, OBJECT, SECTION),  # outside the array
                 ("um_other.cpp", 0, FILE, 0xFFF1)]             # a file name
        self.assertEqual(order.check(elf(CUBE, extra=extra), NAMES), NAMES)

    def test_a_usermod_taken_for_adding_no_effect_must_add_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            quiet, loud = Path(tmp, "quiet"), Path(tmp, "loud")
            quiet.mkdir()
            loud.mkdir()
            (quiet / "a.cpp").write_text("// strip.addEffect(255, &mode, name) is not called here\n"
                                         "/* nor addEffect(1, a, b) */ void setup() {}\n")
            (loud / "src").mkdir()
            (loud / "src" / "b.h").write_text("void setup() { strip.addEffect (255, &mode, name); }\n")
            self.assertEqual(order.check(elf(CUBE), NAMES, [quiet]), NAMES)
            with self.assertRaisesRegex(order.OrderError, "adds effects"):
                order.check(elf(CUBE), NAMES, [quiet, loud])
            with self.assertRaisesRegex(order.OrderError, "no directory"):
                order.check(elf(CUBE), NAMES, [Path(tmp, "absent")])


if __name__ == "__main__":
    unittest.main()
