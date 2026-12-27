#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""The display of a deck without a framebuffer, as picture files.

    python app/panel_screen.py --model cdj400 --state-port 40024 [--forward PORT] [--log FILE]

Such a deck's display (`display` in its face.json) is drawn from the frame
MAIN sends the panel, so there is nothing for QEMU's screendump to take. This
listens where the deck sends its frames and draws the display as the app does.
Each line on stdin names a file: the display as it is now is written there as
a PPM and answered with `ok`, or with `none` while no frame comes. The end of
stdin ends it.

The deck sends its frames to one port. --forward passes each one on, to the
app when that runs beside this. --log keeps the frame of every picture, a
line each: the time and the frame in hex.
"""

import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import face as FACE  # noqa: E402
from panel_link import PanelLink  # noqa: E402


class PanelTap(PanelLink):
    """The deck's state line, each message also passed on to `forward`."""

    def __init__(self, state_port, forward=0):
        super().__init__(forward, state_port)
        self.forward = forward

    def _take(self, msg):
        super()._take(msg)
        if self.forward:
            try:
                self.sock.sendto(msg, self.addr)
            except OSError:
                pass


class Pictures:
    """The display's pictures: the last one drawn, renewed as frames change."""

    def __init__(self, link, display, log=None):
        self.link, self.display, self.log = link, display, log
        self.image = None

    def write(self, path):
        """Write the display to `path`; False while the deck sends no frame."""
        frame = self.link.latest_frame(time.monotonic())
        if frame is None:
            return False
        drawn = self.display.take_frame()
        if drawn:
            self.image = drawn["face"]
        self.image.save(path, "PPM")
        if self.log:
            self.log.write("%.2f %s\n" % (time.time(), frame.hex()))
            self.log.flush()
        return True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--state-port", type=int, required=True)
    ap.add_argument("--forward", type=int, default=0)
    ap.add_argument("--log")
    a = ap.parse_args()
    link = PanelTap(a.state_port, a.forward)
    pictures = Pictures(link, FACE.named(FACE.load(a.model).display)(link),
                        open(a.log, "a", encoding="ascii") if a.log else None)
    link.start()
    for line in sys.stdin:
        print("ok" if pictures.write(line.rstrip("\r\n")) else "none", flush=True)
    link.close()


if __name__ == "__main__":
    main()
