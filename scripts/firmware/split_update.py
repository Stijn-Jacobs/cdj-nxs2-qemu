#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Carve a Pioneer .UPD into its sections.

Container layout: a plaintext manifest of CRLF-separated decimal section
lengths, then the sections concatenated in order. The manifest ends where the
lengths stop parsing; sizes summing exactly to filesize-headerlen confirms it.
"""
import sys, os, collections, re

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..'))
from firmware.formats import upd
from firmware.stats import entropy


def main(argv):
    path, outdir = argv[0], argv[1]
    data = open(path, 'rb').read()
    os.makedirs(outdir, exist_ok=True)

    update = upd.Upd(data)
    sizes, hdr = update.sizes, update.header
    print(f"manifest: {hdr} bytes, {len(sizes)} sections")
    print(f"sections: {sizes}")
    print(f"sum+header = {sum(sizes)+hdr:,} vs filesize {len(data):,} -> "
          f"{'MATCH' if sum(sizes)+hdr == len(data) else 'MISMATCH'}\n")

    off = hdr
    for i, (size, blob) in enumerate(zip(sizes, update.sections), 1):
        name = os.path.join(outdir, f"section{i}.bin")
        open(name, 'wb').write(blob)

        f = collections.Counter(blob)
        printable = sum(f.get(b, 0) for b in list(range(32, 127)) + [10, 13]) / len(blob)

        # A leading printable run is usually a per-section label (name + version).
        label = re.match(rb'[\x20-\x7e]{4,64}', blob)
        label = label.group().decode('ascii', 'replace').strip() if label else '(binary)'

        print(f"section{i}: offset 0x{off:08x}  size {size:,}  entropy {entropy(blob):.2f}  "
              f"printable {printable*100:.1f}%")
        print(f"           label: {label}")
        print(f"           head: {blob[:32].hex()}")
        off += size


if __name__ == '__main__':
    main(sys.argv[1:])
