"""Verify the XIAO S140 v7 ARM application slot before handing off a linked ELF."""

import struct
import sys
from pathlib import Path

FLASH = (0x27000, 0xED000)
RAM = (0x20006000, 0x20040000)


def fits(region, address, length):
    return region[0] <= address < region[1] and address + length <= region[1]


def check(data):
    if data[:6] != b"\x7fELF\x01\x01":
        raise ValueError("expected a little-endian 32-bit ELF")
    kind, machine, _, entry, phoff, _, flags, _, size, count = struct.unpack_from("<HHIIIIIHHH", data, 16)
    if (kind, machine, flags >> 24) != (2, 40, 5) or not entry & 1 or not fits(FLASH, entry & ~1, 2):
        raise ValueError("expected an ARM EABI5 application with a Thumb entry point")
    vectors = False
    executable_entry = False
    for index in range(count):
        kind, off, va, pa, filesz, memsz, perms, _ = struct.unpack_from("<8I", data, phoff + index * size)
        if kind != 1:
            continue
        if filesz > memsz or off + filesz > len(data):
            raise ValueError("truncated load segment")
        if filesz and not fits(FLASH, pa, filesz):
            raise ValueError(f"load address {pa:#x} outside the application flash slot")
        if not (fits(FLASH, va, memsz) or fits(RAM, va, memsz)):
            raise ValueError("mapped segment exceeds application memory")
        if perms & 1 and va <= (entry & ~1) < va + filesz:
            executable_entry = True
        if va == pa == FLASH[0] and filesz >= 8:
            stack, reset = struct.unpack_from("<II", data, off)
            vectors = RAM[0] < stack <= RAM[1] and stack % 8 == 0 and reset == entry
    if not vectors or not executable_entry:
        raise ValueError("invalid application reset vector or stack")


if __name__ == "__main__":
    try:
        check(Path(sys.argv[1]).read_bytes())
    except (OSError, ValueError, struct.error) as exc:
        sys.exit(f"ELF check failed: {exc}")
    print("Verified ARM application segments, entry point and vector table")
