#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Flatten an S-record section into a raw image that starts at its lowest
address, gaps filled with 0xFF (the erased state of the flash it came from).

usage: srec_flat.py section.bin out.flat
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..'))
from firmware.formats import srec


def main(argv):
    recs = list(srec.records(open(argv[0], 'rb').read().split(b'\n')))
    base, image = srec.flat(recs)
    open(argv[1], 'wb').write(image)
    print('wrote %s, base 0x%08x, %d bytes' % (argv[1], base, len(image)))


if __name__ == '__main__':
    main(sys.argv[1:])
