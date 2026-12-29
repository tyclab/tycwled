#!/usr/bin/env python3
"""Check the order in which a built image's usermods register, read from the image's ELF.

WLED keeps its usermods in an array the linker collects (wled00/dynarray.h): every REGISTER_USERMOD puts one
pointer under the same key, and the order of those "will be up to the linker". A usermod's addEffect(255, ...)
takes the next free effect id, so that order decides which id each usermod's effects get. The effect id checks
(check_glorb_engine.py here, count_effect_ids.py of the cube and the Exoys) replay WLED's source in an order they
take for granted; this reads the order the image has, before it is released.

  check_usermod_order.py IMAGE.elf NAME [NAME ...] [--no-effects DIR ...]

NAME: the usermods in the order the id check replays, as REGISTER_USERMOD names them (ar_module, tycstation_fx).
The image must hold exactly these, in this order. --no-effects DIR: the source of a usermod the id check takes
for adding no effect; an addEffect( call in it fails the check.
"""
import argparse
import re
import struct
import sys
from pathlib import Path

SYMTAB, OBJECT = 2, 1
MEMBER = re.compile(r"(?:_ZL\d+)?um_(\w+)")
BOUND = re.compile(r"(?:_ZL\d+)?usermods_(begin|end)")
COMMENT = re.compile(r"//[^\n]*|/\*.*?\*/", re.S)


class OrderError(Exception):
    pass


def symbols(data):
    """(name, address, type, section) of every entry of an ELF32 little-endian file's symbol table."""
    if data[:6] != b"\x7fELF\x01\x01":
        raise OrderError("no 32-bit little-endian ELF file")
    shoff, = struct.unpack_from("<I", data, 32)
    shentsize, shnum = struct.unpack_from("<HH", data, 46)
    if shoff == 0 or shentsize != 40:
        raise OrderError("the ELF file has no section headers")
    if shnum == 0:  # more sections than the header field holds: the count is the first header's size
        shnum, = struct.unpack_from("<I", data, shoff + 20)
    sections = [struct.unpack_from("<10I", data, shoff + i * shentsize) for i in range(shnum)]
    tables = [s for s in sections if s[1] == SYMTAB]
    if len(tables) != 1:
        raise OrderError("the ELF file has no symbol table: a stripped image tells no order")
    _, _, _, _, offset, size, link, _, _, entsize = tables[0]
    if entsize != 16 or link >= len(sections):
        raise OrderError("the ELF file's symbol table is not one of 16-byte entries with a string table")
    strings = data[sections[link][4]:sections[link][4] + sections[link][5]]
    out = []
    for at in range(offset, offset + size, entsize):
        name, value, _, info, _, shndx = struct.unpack_from("<IIIBBH", data, at)
        end = strings.find(b"\0", name)
        out.append((strings[name:end].decode(errors="replace"), value, info & 0xF, shndx))
    return out


def order(data):
    """The usermods of an image in the order of WLED's usermod array: REGISTER_USERMOD's pointers between
    usermods_begin and usermods_end, by address."""
    bounds, members = {}, {}
    for name, value, kind, section in symbols(data):
        if kind != OBJECT:
            continue
        bound, member = BOUND.fullmatch(name), MEMBER.fullmatch(name)
        if bound:
            if bound[1] in bounds:
                raise OrderError(f"usermods_{bound[1]} is in the image twice")
            bounds[bound[1]] = (value, section)
        elif member:
            if value in members:
                raise OrderError(f"{members[value][0]} and {member[1]} share one place in the usermod array")
            members[value] = (member[1], section)
    if set(bounds) != {"begin", "end"}:
        raise OrderError("the image names no usermods_begin and usermods_end: WLED's usermod array is not found")
    (begin, section), (end, _) = bounds["begin"], bounds["end"]
    slots = list(range(begin, end, 4))
    if end < begin or (end - begin) % 4 or bounds["end"][1] != section:
        raise OrderError(f"the usermod array runs from {begin:#x} to {end:#x}: no array of pointers")
    inside = {at: name for at, (name, where) in members.items() if begin <= at < end and where == section}
    if sorted(inside) != slots:
        raise OrderError(f"the usermod array holds {len(slots)} pointers, {len(inside)} of them are named "
                         f"({', '.join(inside[at] for at in sorted(inside)) or 'none'}): the order cannot be read")
    return [inside[at] for at in slots]


def adds_effects(directory):
    """The files under `directory` that call addEffect( outside a comment."""
    found = []
    for path in sorted(Path(directory).rglob("*")):
        if path.suffix in (".cpp", ".h", ".hpp", ".c", ".ino") and path.is_file():
            if re.search(r"\baddEffect\s*\(", COMMENT.sub("", path.read_text(errors="replace"))):
                found.append(str(path))
    return found


def check(data, expected, no_effects=()):
    got = order(data)
    if got != list(expected):
        raise OrderError(f"the image registers its usermods as {' '.join(got)}; the effect ids are replayed for "
                         f"{' '.join(expected)}. Usermods take their effect ids in this order: look at the ids "
                         "before a release")
    for directory in no_effects:
        if not Path(directory).is_dir():
            raise OrderError(f"{directory} is no directory: nothing was read for added effects")
        calls = adds_effects(directory)
        if calls:
            raise OrderError(f"{', '.join(calls)} adds effects; the effect ids are replayed without them")
    return got


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Check the order in which a built image's usermods register.")
    parser.add_argument("elf")
    parser.add_argument("usermod", nargs="+")
    parser.add_argument("--no-effects", action="append", default=[], metavar="DIR")
    args = parser.parse_args()
    try:
        names = check(Path(args.elf).read_bytes(), args.usermod, args.no_effects)
    except (OrderError, OSError, struct.error) as error:
        sys.exit(f"check_usermod_order.py {args.elf}: {error}")
    print(f"{args.elf}: usermods register as {' '.join(names)}")
