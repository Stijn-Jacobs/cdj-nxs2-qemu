# SPDX-License-Identifier: GPL-2.0-or-later
"""The CDJ-900's screen: the dot-matrix glass from the display micro's VNC
window, and the segment readout below it drawn from the micro's lamp rows.

The display micro scans a 180 x 45 dot glass itself, which the window shows,
and clocks the readout out of a second serial line as 15 rows of 8 bytes. The
board sends those rows as status page 2 of the panel link (`pnl2`), in
ascending row select, the row that selects nothing first. readout.json has the
bit of every lamp of readout.svg.

Three lamps light with the display and never change, so which is which cannot
be told: two are taken for the TRACK legend and the tempo range's frame, and
row 0 word 2 bit 13 is not drawn. Neither are row 0 word 1 bit 10, lit while a
track is loaded, and bits 14 and 15 of that word and 9 and 10 of the next,
which have not been seen lit on the player.

The window also draws the time digits itself, at the bottom of its surface;
only its glass is taken here, in the readout's colours.
"""

import json
import os

from PIL import Image, ImageOps

import segdisplay
from rfb import RfbClient

HERE = os.path.dirname(os.path.abspath(__file__))
SVG = os.path.join(HERE, "readout.svg")
with open(os.path.join(HERE, "readout.json"), encoding="utf-8") as _f:
    TABLE = segdisplay.Table(json.load(_f))

GLASS_H = 225                           # the glass in the window: 45 dots of 5 pixels
READOUT_Y = 418                         # the readout's top, from the glass's
BLACK, WHITE = "#070607", "#f1efec"     # the display's ground and its white, as in readout.svg
WINDOW_GREYS = (28, 213)                # what the window's two colours are as greys
LAMP_PAGE = 2


class Cdj900Screen(segdisplay.SegDisplay):
    """The deck's screen: the VNC glass with the readout below it."""

    framebuffer = True
    status = "glass over VNC, readout from the lamp rows"
    source = "VNC and lamp rows"

    def __init__(self, link, vnc, port_file=None):
        super().__init__(link, TABLE, SVG)
        self.rfb = RfbClient(*vnc, port_file=port_file)
        self.glass_seen = None
        self.size = (self.art.size[0], READOUT_Y + self.art.size[1])

    @property
    def connected(self):
        return self.rfb.connected

    def start(self):
        self.rfb.start()

    def close(self):
        self.rfb.close()

    def trouble(self, now):
        if self.connected or now - self.rfb.down_since < 45:
            return None
        return f"{self.rfb.error or 'no answer'} on port {self.rfb.addr[1]}"

    def key(self, sym, down):
        self.rfb.key(sym, down)

    def pointer(self, x, y, down):
        pass

    def frame(self, now):
        return self.link.latest_frame(now, LAMP_PAGE)

    def take_frame(self, now=None):
        with self.rfb.lock:
            fresh = self.rfb.dirty and self.rfb.frame is not None
            if fresh:
                # The client draws into this image in place.
                glass = self.rfb.frame.crop((0, 0, self.art.size[0], GLASS_H)).convert("L")
                self.glass_seen = ImageOps.colorize(glass, BLACK, WHITE, blackpoint=WINDOW_GREYS[0],
                                                    whitepoint=WINDOW_GREYS[1])
            self.rfb.dirty = False
        if fresh:
            self.force = True
        return super().take_frame(now)

    def image(self, size=None):
        readout = self._rgb()
        out = Image.new("RGB", (readout.width, READOUT_Y + readout.height), BLACK)
        if self.glass_seen is not None:
            out.paste(self.glass_seen, (0, 0))
        out.paste(readout, (0, READOUT_Y))
        size = size or self.size
        return out if tuple(size) == out.size else out.resize(tuple(size), Image.LANCZOS)

    def set_views(self, sizes):
        self.size = tuple(sizes["face"])
        self.force = True
