# SPDX-License-Identifier: GPL-2.0-or-later
"""Decode an update that is scrambled with a repeating XOR and carve its
sections (the DJ mixers' .upd files).

The file is XORed with a key of a few dozen bytes and then inverted; the key
shows in the 0xFF padding, as the most common byte at each key position. With
a key that keeps step with the 32-bit words, the positions that fall on byte 1
of every word have as many 0x00 as 0xFF bytes, so the key comes out complemented
there and the decoded file has every such byte inverted; they are inverted
back. A key of another length (the DJM-V5's and the RMX-IGNITE's, 29 bytes)
goes round over all four bytes and comes out right as it is; those files leave
their own 32-byte label readable. The DJM-A9's is packed with LZSS on top of
that: a file that shows no label either way is unpacked first. The decoded file
is a run of labelled sections: a 16-byte name, a 16-byte 'Ver.nnn ...' and
a 4-byte little-endian length, then the section. Section N is written to
<outdir>/sec<N>_<name without punctuation>.bin, counting from the first
section after the file's own header label.

An update that is not scrambled (the DJM-750MK2's and DJM-450's) opens with a
readable label and is carved as it is.

usage: python3 -m scripts.firmware.xor_sections <update> <outdir>
"""
import collections
import os
import re
import struct
import sys

from firmware.formats import lzss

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
    labelled = LABEL.match(data, 16)
    if labelled and LABEL.search(data, 48):
        return data
    period, key = key_of(data)
    # one long number: a loop over 27 MB takes many times as long
    pad = (bytes(k ^ 0xFF for k in key) * (len(data) // period + 1))[:len(data)]
    plain = bytearray((int.from_bytes(data, "little") ^ int.from_bytes(pad, "little")).to_bytes(len(data), "little"))
    if period % 4 == 0:
        plain[1::4] = plain[1::4].translate(bytes(range(255, -1, -1)))
    if labelled:
        plain[:32] = data[:32]
    return bytes(plain)


def open_update(data):
    """The labelled sections, whatever the file is wrapped in."""
    plain = decode(data)
    if not LABEL.search(plain, 48):
        plain = decode(lzss.unpack(data, 0))
        if not LABEL.search(plain, 48):
            sys.exit("no labelled sections: the update is encrypted, or of another kind")
    return plain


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
        plain = open_update(f.read())
    os.makedirs(outdir, exist_ok=True)
    print("header", plain[:32])
    for number, (name, version, blob) in enumerate(sections(plain), 1):
        print("sec%d %-18s %-18s %8d bytes" % (number, name, version, len(blob)))
        with open(os.path.join(outdir, "sec%d_%s.bin" % (number, re.sub(r"\W", "", name))), "wb") as f:
            f.write(blob)


if __name__ == "__main__":
    main(sys.argv[1:])
