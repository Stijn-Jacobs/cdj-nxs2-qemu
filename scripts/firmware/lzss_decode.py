#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Decode a packed MAIN image: lzss_decode.py <packed> <stream offset> [<end>]
writes main_unpacked.bin beside <packed>, decoding from the offset to <end>
(default: the end of the file). The decoder is firmware/formats/lzss.py;
the ring parameters were confirmed live at the firmware's decompressor loop
head.
"""
import sys, os, collections, math, re

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..'))
from firmware.formats.lzss import unpack  # noqa: E402,F401


def report(out, label):
    f = collections.Counter(out)
    ent = -sum((c/len(out))*math.log2(c/len(out)) for c in f.values())
    strs = re.findall(rb'[\x20-\x7e]{8,}', out)
    real = [s for s in strs if not all(c == 0x20 for c in s)]
    print(f"{label}: {len(out):,} bytes  entropy {ent:.3f}  strings>=8 {len(real):,}")
    return ent, real


def main(argv):
    path = argv[0]
    start = int(argv[1], 0)
    d = open(path, 'rb').read()
    if len(argv) > 2:
        d = d[:int(argv[2], 0)]

    out = unpack(d, start, 0x20, 4078, limit=300000)
    ent, strs = report(out, "emulator params (init=0x20 pos=4078)")

    print("\n--- first 256 bytes ---")
    for o in range(0, 256, 16):
        c = out[o:o+16]
        print("%08x  %-47s |%s|" % (o, ' '.join('%02x' % b for b in c),
              ''.join(chr(b) if 32 <= b < 127 else '.' for b in c)))

    print("\n--- first real strings ---")
    for s in strs[:20]:
        print("   ", s.decode('ascii', 'replace')[:70])

    outp = path.rsplit('/', 1)[0] + '/main_unpacked.bin'
    full = unpack(d, start, 0x20, 4078)
    open(outp, 'wb').write(full)
    report(full, "\nFULL")
    print(f"wrote {outp}")


if __name__ == '__main__':
    main(sys.argv[1:])
