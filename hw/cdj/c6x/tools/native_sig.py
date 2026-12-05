#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Print the signature fields of a native kernel descriptor (c66x_native_*.c).

  native_sig.py <main_unpacked.bin> <boot table offset> <start> <size> [wild...]

The DSP program is the boot table MAIN ships (offset 0x34E0 on the NXS2).
start is the first fetch packet of the code, size its length in bytes. Each
wild is the byte offset of an instruction word whose MVK/MVKH constant a
relink changes, or offset:mask for any other field (a branch out of the code).
"""
import struct
import sys

MVK_CST = 0x007FFF80


def boot_table(path, offset):
    data = open(path, "rb").read()
    p = offset + 4
    while True:
        size, = struct.unpack_from("<I", data, p)
        if not size:
            return
        addr, = struct.unpack_from("<I", data, p + 4)
        yield addr, data[p + 8:p + 8 + size]
        p += 8 + ((size + 3) & ~3)


def main(argv):
    if len(argv) < 5:
        sys.exit(__doc__)
    start, size = int(argv[3], 0), int(argv[4], 0)
    if start % 32 or size % 4:
        sys.exit("start must be a fetch packet and size a whole number of words")
    code = None
    for addr, data in boot_table(argv[1], int(argv[2], 0)):
        if addr <= start and start + size <= addr + len(data):
            code = bytearray(data[start - addr:start - addr + size])
    if code is None:
        sys.exit("0x%08x..+0x%x is not inside one section of the boot table" % (start, size))
    for w in argv[5:]:
        off, _, mask = w.partition(":")
        off, mask = int(off, 0), int(mask, 0) if mask else MVK_CST
        word, = struct.unpack_from("<I", code, off)
        if mask == MVK_CST:
            print("0x%03x: MVK/MVKH constant 0x%04x" % (off, (word & MVK_CST) >> 7))
        struct.pack_into("<I", code, off, word & ~mask)
    h = 1469598103934665603
    for b in code:
        h = ((h ^ b) * 1099511628211) & 0xFFFFFFFFFFFFFFFF
    first, = struct.unpack_from("<I", code, 0)
    print("first 0x%08x size 0x%x hash 0x%016xull" % (first, size, h))


if __name__ == "__main__":
    main(sys.argv)
