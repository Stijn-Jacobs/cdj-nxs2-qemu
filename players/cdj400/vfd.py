# SPDX-License-Identifier: GPL-2.0-or-later
"""The CDJ-400's VFD, drawn from MAIN's frame to the panel MCU.

The CDJ-400 has no framebuffer: its display is a vacuum fluorescent tube
whose segments, annunciators and 5x7 character cells the firmware sets bit
by bit in the 114-byte frame it sends the panel (`pnl <hex>`, panel_link.py).
So the face's screen is drawn here instead of read over VNC. It has the
interface the face view wants of a screen (frames.Screen): set_views(),
take_frame(), pointer(), key().

The artwork is display.svg beside this file, drawn by app/segdisplay.py from
the "vfd" entry of face.json (the byte of each digit, the byte and mask of
each annunciator, the bars and the character cells); this file only binds
that table and that SVG.
"""

import functools
import json
import os

from app import segdisplay

HERE = os.path.dirname(os.path.abspath(__file__))
SVG = os.path.join(HERE, "display.svg")
SS = segdisplay.SS

with open(os.path.join(HERE, "face.json"), encoding="utf-8") as _f:
    TABLE = segdisplay.Table(json.load(_f)["vfd"])

FRAME_LEN = TABLE.frame
UNLIT = TABLE.unlit
UNLIT_OF = TABLE.unlit_of
DIGITS = TABLE.digits
FLAGS = TABLE.flags

Unit, Updates = segdisplay.Unit, segdisplay.Updates
decode = functools.partial(segdisplay.decode, TABLE)
glyph = functools.partial(segdisplay.glyph, TABLE)
glyph_dots = functools.partial(segdisplay.glyph_dots, TABLE)
digit_segments = functools.partial(segdisplay.digit_segments, TABLE)


def Artwork(path=SVG):
    return segdisplay.Artwork(TABLE, path)


class Vfd400(segdisplay.SegDisplay):
    """The deck's screen: the VFD drawn from the panel frame `link` holds."""

    status = "VFD drawn from the panel frame"
    source = "panel frame"

    def __init__(self, link, svg=SVG):
        super().__init__(link, TABLE, svg)
