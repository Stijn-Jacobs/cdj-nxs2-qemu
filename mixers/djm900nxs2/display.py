# SPDX-License-Identifier: GPL-2.0-or-later
"""The DJM-900NXS2's effect display, drawn from the main's frame to the panel
MCU, which draws it on the unit. The frame says what is shown and not how, so
the layout is the one in the maker's manual ("Main unit display").

It is dark until the main has started, and on the screens that are not worked out:
UTILITY and the test screens. The X-PAD's scale under the beats is not drawn.
Where the unit puts the effect's time or amount is not known; it is here beside
the word BEAT.

It has the interface the face view wants of a screen (frames.Screen).
"""

import time

from PIL import Image

from app import segdisplay
from app.painter import HEROS, Painter

TAG = "mx1"
SIZE = (358, 282)                       # its glass, tenths of a millimetre
UPPER, LOWER = 134, 147                 # the foot of its upper window, and the head of the lower
INK, GLASS, FRAME = (232, 236, 240), (4, 4, 6), (12, 12, 13)

# By number, spelled as the manual's picture and its list of effects have them.
EFFECTS = ("DELAY", "ECHO", "PINGPONG", "SPIRAL", "REVERB", "TRANS", "FILTER", "FLANGER", "PHASER", "PITCH", "SLIP ROLL",
           "ROLL", "VINYL BRAKE", "HELIX")
# What a cell's code stands for: a beat fraction, or a per cent.
CELLS = dict(enumerate(("1/16", "1/8", "1/4", "1/2", "3/4", "1", "2", "4", "8", "16", "32", "64", "0", "10", "25", "50", "75",
                        "90", "100", "26", "-50", "-66", "-100", "-25", "-37")))
PER_CENT = 12                           # the first of the per cents

MODE, STATE, EFFECT, FLAGS, BPM, SHOWN, CELL, NUMBER = 0x02, 0x04, 0x2C, 0x2D, 0x2E, 0x30, 0x31, 0x34
STARTING, RUNS = 0, 1                   # what STATE holds; anything else is the code of a start-up that failed


def state(frame):
    """How far the main is, by the frame: STARTING, RUNS or an error's code."""
    return int.from_bytes(frame[STATE:STATE + 2], "little") if frame else STARTING


def decode(frame):
    """What the frame has the display show, or None for a screen that is not
    drawn: a dict of effect, auto, tap, quantize, bpm, number, unit,
    beats (the cells are beats and not per cents), left, right and cells, three (text, whether it is inverted) or None."""
    if frame is None or len(frame) < NUMBER + 2 or state(frame) != RUNS or frame[MODE] or frame[EFFECT] >= len(EFFECTS):
        return None
    flags, shown = frame[FLAGS], frame[SHOWN]
    bpm = int.from_bytes(frame[BPM:BPM + 2], "little")
    number = int.from_bytes(frame[NUMBER:NUMBER + 2], "little", signed=True)
    return {
        "effect": EFFECTS[frame[EFFECT]],
        "auto": bool(flags & 0x08), "tap": bool(flags & 0x10), "quantize": bool(flags & 0x04),
        "bpm": str(bpm & 0x3FFF) if flags & 0x02 else "",
        "number": str(number) if shown & 0x80 else "",
        "unit": "ms" if shown & 0x20 else "%" if shown & 0x40 else "",
        "beats": all(frame[CELL + n] & 0x1F < PER_CENT for n in range(3) if shown & 4 >> n),
        "left": bool(shown & 0x10), "right": bool(shown & 0x08),
        "cells": tuple((CELLS.get(frame[CELL + n] & 0x1F, ""), bool(frame[CELL + n] & 0x20)) if shown & 4 >> n else None
                       for n in range(3))}


def draw(shows, size):
    """The display at `size` pixels, dark for None."""
    if shows is None:
        return Image.new("RGB", size, GLASS)
    w, h = SIZE
    p = Painter((0, 0, w, h), size[0] / w, HEROS)

    def fitted(x, y, text, px, wide, ink=INK, bold=False):
        p.text(x, y, text, min(px, px * wide / max(1, p.width(text, px, bold))), ink, bold=bold)

    p.rrect((0, 0, w, h), 0, fill=GLASS)
    fitted(w / 2, 30, shows["effect"], 60, 326)
    word = "AUTO" if shows["auto"] else "TAP" if shows["tap"] else ""
    if word:
        p.rrect((22, 71, 108, 93), 2, outline=INK, width=2)
        p.text(65, 82, word, 18, INK)
    if shows["quantize"]:
        p.text(65, 111, "QUANTIZE", 18, INK)
    if shows["bpm"]:
        fitted(197, 97, shows["bpm"], 58, 118)
        p.text(303, 108, "BPM", 30, INK)
    p.rrect((0, UPPER, w, LOWER), 0, fill=FRAME)
    if any(shows["cells"]):
        for y in (157, 213):
            p.line([(12, y), (w - 12, y)], INK, 2)
        for x0, x1, cell in zip((24, 124, 232), (124, 232, 334), shows["cells"]):
            p.line([(x0, 157), (x0, 213)], INK, 2)
            p.line([(x1, 157), (x1, 213)], INK, 2)
            if cell:
                text, inverted = cell
                if inverted:
                    p.rrect((x0 + 4, 161, x1 - 4, 209), 0, fill=INK)
                fitted((x0 + x1) / 2, 185, text, 44, x1 - x0 - 16, GLASS if inverted else INK)
        for on, x, way in ((shows["left"], 7, -1), (shows["right"], w - 7, 1)):
            if on:
                p.d.polygon([p.p(x + 5 * way, 185), p.p(x - 5 * way, 175), p.p(x - 5 * way, 195)], fill=INK)
    if shows["number"]:
        fitted(276, 236, f"{shows['number']} {shows['unit']}".strip(), 26, 130)
    if any(shows["cells"]) and shows["beats"]:
        p.text(w / 2 if not shows["number"] else 65, 236, "BEAT", 20, INK)
    return p.finish().convert("RGB").resize(size)


class Display:
    connected = True
    status = "display drawn from the main's frame"

    def __init__(self, link):
        self.link = link
        self.updates = segdisplay.Updates()
        self.sizes = {"face": SIZE}
        self.shown = False              # what was last drawn; False is nothing yet

    def start(self):
        pass

    close = start

    def trouble(self, now):
        return None

    def via(self):
        return "the panel frame"

    def pointer(self, x, y, down):
        pass

    def key(self, sym, down):
        pass

    def set_views(self, sizes):
        self.sizes = {name: tuple(size) for name, size in sizes.items()}
        self.shown = False

    def take_frame(self):
        """{view name: its picture} when that changed, else None."""
        page = self.link.state(TAG)
        shows = decode(page.pnl) if page.live else None
        if shows == self.shown:
            return None
        self.shown = shows
        self.updates.hit(time.monotonic())
        return {name: draw(shows, size) for name, size in self.sizes.items()}

    def health(self):
        """The status bar's (text, whether all is well)."""
        if not self.link.connected:
            return "Waiting for the mixer", False
        page = self.link.state(TAG)
        at = state(page.pnl) if page.live else STARTING
        if at == STARTING:
            return "Controls connected  ·  the mixer is starting", True
        if at != RUNS:
            return f"The mixer could not start: error {at:04X}", False
        return "Running", True
