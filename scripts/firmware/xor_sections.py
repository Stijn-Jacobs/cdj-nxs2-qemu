#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Decode an update that is scrambled with a repeating XOR and carve its
sections (the DJ mixers' .upd files).

The file is XORed with a key of a few dozen bytes and then inverted; the key
shows in the 0xFF padding, as the most common byte at each key position. At
the positions that fall on byte 1 of every 32-bit word the code has as many
0x00 as 0xFF bytes, so the key comes out complemented there and the decoded
file has every such byte inverted; they are inverted back. The decoded file
is a run of labelled sections: a 16-byte name, a 16-byte 'Ver.nnn ...' and
a 4-byte little-endian length, then the section. Section N is written to
<outdir>/sec<N>_<name without punctuation>.bin, counting from the first
section after the file's own header label.

An update that is not scrambled (the DJM-750MK2's and DJM-450's) opens with a
readable label and is carved as it is.

usage: xor_sections.py <update> <outdir>
"""
import collections
import os
import re
import struct
import sys

# The bytes of the file the key is read from, and the longest period tried.
BODY = 1 << 20
MAX_PERIOD = 64

LABEL = re.compile(rb"(?<=[\x20-\x7e]{16})Ver\.[0-9]{3,4}")


def key_of(data):
    """(period, key) of the repeating XOR: the shortest period whose most
    common byte per position covers the file's body, within 3 percent of the
    best any period does."""
    body = data[:BODY]
    best = None
    for period in range(1, MAX_PERIOD + 1):
        counts = [collections.Counter(body[i::period]).most_common(1)[0][1] for i in range(period)]
        share = sum(counts) / len(body)
        if best is None or share > best[0] * 1.03:
            key = bytes(collections.Counter(body[i::period]).most_common(1)[0][0] for i in range(period))
            best = (share, period, key)
    return best[1], best[2]


def decode(data):
    if LABEL.match(data, 16):
        return data
    period, key = key_of(data)
    plain = bytearray(b ^ key[i % period] ^ 0xFF for i, b in enumerate(data))
    for i in range(1, len(plain), 4):
        plain[i] ^= 0xFF
    return bytes(plain)


def sections(plain):
    """[(name, version, bytes)] of the labelled sections after the header label."""
    labels = [m.start() - 16 for m in LABEL.finditer(plain)]
    found = []
    for at in labels[1:]:
        name = plain[at:at + 16].decode("latin1").strip()
        version = plain[at + 16:at + 32].decode("latin1").strip()
        length = struct.unpack("<I", plain[at + 32:at + 36])[0]
        found.append((name, version, plain[at + 36:at + 36 + length]))
    return found


def main(argv):
    path, outdir = argv[0], argv[1]
    with open(path, "rb") as f:
        plain = decode(f.read())
    os.makedirs(outdir, exist_ok=True)
    print("header", plain[:32])
    for number, (name, version, blob) in enumerate(sections(plain), 1):
        print("sec%d %-18s %-18s %8d bytes" % (number, name, version, len(blob)))
        with open(os.path.join(outdir, "sec%d_%s.bin" % (number, re.sub(r"\W", "", name))), "wb") as f:
            f.write(blob)


if __name__ == "__main__":
    main(sys.argv[1:])
