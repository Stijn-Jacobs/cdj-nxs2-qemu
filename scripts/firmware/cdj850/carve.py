# SPDX-License-Identifier: GPL-2.0-or-later
"""Carve Pioneer's single-file CDJ-850 or CDJ-350 update (C850MAIN.UPD,
C350MAIN.UPD). Both players share the container: a flat big-endian binary
flash image, no manifest, no S-records, with a 32-byte label at 0x60000
(b'CDJ-850 MAIN' + b'1.13', b'CDJ-350 MAIN' + b'1.14'; cf.
main_decode.LABEL_SIZE). The label picks the pinned size and SHA-256.

    carve.py <dir>

reads the update setup copies to <dir>/section1.bin and writes main_flat.bin
(the MAIN region) and boot.bin beside it.
"""
import hashlib
import os
import sys
C850_SIZE = 2156300
C850_SHA256 = "12ed34539d844e4c3d9230eebccbc31f0b6ff2ac4d813455084987c53beac3b7"
C850_LABEL_OFF = 0x60000
# The supported update of each player with this container: label -> size, SHA-256.
KNOWN = {
    b"CDJ-850 MAIN": (C850_SIZE, C850_SHA256),
    b"CDJ-350 MAIN": (2100203, "f3ded5970b11037a50041144a8d36bdb7f54534d001da63bdded05b71679c565"),
}
def model_label(data):
    """The 12-byte model label at 0x60000, or None if it names no known player."""
    label = bytes(data[C850_LABEL_OFF:C850_LABEL_OFF + 12])
    return label if label in KNOWN else None
def read_upd(path):
    data = open(path, "rb").read()
    label = model_label(data)
    if label is None:
        raise ValueError("no known model label at 0x%x" % C850_LABEL_OFF)
    size, digest = KNOWN[label]
    if len(data) != size:
        raise ValueError("unexpected size %d" % len(data))
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError("SHA-256 mismatch")
    return data
def find_main_label(data):
    off = data.find(b"CDJ-850 MAIN")
    if off != C850_LABEL_OFF:
        raise ValueError("label at 0x%x, expected 0x%x" % (off, C850_LABEL_OFF))
    return off
def carve_regions(data):
    return {
        "boot": data[0x000000:0x040000],
        "erased": data[0x040000:0x060000],
        "main": data[0x060000:0x200000],
        "tail": data[0x200000:],
    }


def main(argv):
    if len(argv) != 2:
        print(__doc__)
        return 2
    regions = carve_regions(read_upd(os.path.join(argv[1], "section1.bin")))
    for name, region in (("main_flat.bin", "main"), ("boot.bin", "boot")):
        with open(os.path.join(argv[1], name), "wb") as f:
            f.write(regions[region])
        print("%s <- %s" % (name, region))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
