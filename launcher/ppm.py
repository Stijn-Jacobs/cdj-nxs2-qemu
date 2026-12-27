# SPDX-License-Identifier: GPL-2.0-or-later
"""The binary PPM (P6) screendumps QEMU writes."""

import re

HEAD = re.compile(rb"P6\s+(\d+)\s+(\d+)\s+\d+\s")


def size(head):
    """(width, height) from the first bytes of a P6 file, None when it is not one."""
    m = HEAD.match(head)
    return (int(m.group(1)), int(m.group(2))) if m else None


def parse(data):
    """(width, height, RGB bytes) of a P6 file, None when it is not one or is short."""
    m = HEAD.match(data)
    if not m:
        return None
    w, h = int(m.group(1)), int(m.group(2))
    px = data[m.end():]
    return (w, h, px) if len(px) >= w * h * 3 else None
