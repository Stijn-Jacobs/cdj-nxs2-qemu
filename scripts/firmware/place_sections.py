# SPDX-License-Identifier: GPL-2.0-or-later
"""Lay the sections of an update out in the serial NOR flash as the player's
own updater does: each at its offset, the rest erased (0xFF).

A section is <offset>:<file>, the file beside the flash image; with
:<offset> after it the section's length is written there as a big-endian
word, for firmware that reads from flash how much of it to load. =<hex> in
the file's place is the bytes themselves, for what the update does not bring
but the factory writes.

usage: python3 -m scripts.firmware.place_sections [--size <bytes>] <flash.bin> <offset>:<file or =hex>[:<offset>]...
"""
import argparse
import os
import struct
import sys


def place(size, sections):
    """The image of `size` bytes holding (offset, bytes, length's offset or
    None) of `sections`; SystemExit for one that does not fit or meets another."""
    image = bytearray(b"\xff" * size)
    taken = []
    for at, blob, length_at in sections:
        parts = [(at, blob)] + ([(length_at, struct.pack(">I", len(blob)))] if length_at is not None else [])
        for start, data in parts:
            end = start + len(data)
            if end > size:
                raise SystemExit("0x%X bytes at 0x%X run past the flash's 0x%X" % (len(data), start, size))
            if any(start < other_end and other < end for other, other_end in taken):
                raise SystemExit("0x%X bytes at 0x%X meet another section" % (len(data), start))
            taken.append((start, end))
            image[start:end] = data
    return bytes(image)


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--size", type=lambda v: int(v, 0), default=0x200000)
    parser.add_argument("flash")
    parser.add_argument("section", nargs="+")
    args = parser.parse_args(argv)
    folder = os.path.dirname(args.flash)
    sections = []
    for item in args.section:
        at, name, *length_at = item.split(":")
        if name.startswith("="):
            blob = bytes.fromhex(name[1:])
        else:
            with open(os.path.join(folder, name), "rb") as f:
                blob = f.read()
        sections.append((int(at, 0), blob, int(length_at[0], 0) if length_at else None))
    with open(args.flash, "wb") as f:
        f.write(place(args.size, sections))


if __name__ == "__main__":
    main(sys.argv[1:])
