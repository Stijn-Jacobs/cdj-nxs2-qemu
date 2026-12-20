#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Encoder for the LZSS stream lzss_decode.py reads back (see that file for
the confirmed parameters): a 4096-byte ring pre-filled with the space
character, read position starting at N-F=4078, matches of 3-18 bytes stored
as (low 8 bits of the ring position, its high nibble | (length-3)), one flag
bit per item -- least-significant first, eight items per flag byte.

This is the classic Okumura/Yoshizaki LZSS bitstream (public-domain lzss.c,
1989). The decoder doesn't care how a match was chosen, only that offset and
length describe bytes it can actually reproduce, so this encoder is a plain
greedy hash-chain matcher rather than a reimplementation of that reference
tool's own search.

pack_tree() is the reference tool's own search, for when the exact shipped
stream matters (the CDJ-850 repack proves itself by reproducing it).

    usage: lzss_encode.py [--tree] <infile> <outfile>

The encoder itself is firmware/formats/lzss.py.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..'))
from firmware.formats.lzss import pack, pack_tree  # noqa: E402,F401


def main():
    args = sys.argv[1:]
    tree = '--tree' in args
    args = [a for a in args if a != '--tree']
    if len(args) != 2:
        raise SystemExit(__doc__)
    sys.argv[1:] = args
    with open(sys.argv[1], 'rb') as f:
        data = f.read()
    out = pack_tree(data) if tree else pack(data)
    with open(sys.argv[2], 'wb') as f:
        f.write(out)
    print('lzss_encode: %d -> %d bytes' % (len(data), len(out)))


if __name__ == '__main__':
    main()
