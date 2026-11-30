#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cut named byte ranges out of a flat image, beside it.

usage: cut_image.py <image> <name>:<start>:<end> ...
"""
import os
import sys


def main(argv):
    if len(argv) < 3:
        print(__doc__)
        return 1
    with open(argv[1], 'rb') as f:
        image = f.read()
    for spec in argv[2:]:
        name, start, end = spec.split(':')
        start, end = int(start, 0), int(end, 0)
        if not 0 <= start < end <= len(image):
            print(f"{spec}: outside the {len(image)}-byte image", file=sys.stderr)
            return 1
        with open(os.path.join(os.path.dirname(argv[1]), name), 'wb') as f:
            f.write(image[start:end])
        print(f"{name} <- 0x{start:X}-0x{end:X}")
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
