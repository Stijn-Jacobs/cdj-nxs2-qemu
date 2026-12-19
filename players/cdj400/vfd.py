# SPDX-License-Identifier: GPL-2.0-or-later
"""The CDJ-400's VFD, drawn from MAIN's frame to the panel MCU.

The CDJ-400 has no framebuffer: its display is a vacuum fluorescent tube
whose segments, annunciators and 5x7 character cells the firmware sets bit
by bit in the 114-byte frame it sends the panel (`pnl <hex>`, panel_link.py).
So the face's screen is drawn here instead of read over VNC. It has the
interface the face view wants of a screen (frames.Screen): set_views(),
take_frame(), pointer(), key().

The artwork is display.svg beside this file, drawn by svgart.py. Everything
the frame does not decide is drawn once into a static layer. The parts it does
decide are the "units" of the file (digits, bars, character cells,
annunciators), found by the ids of its groups; a unit is drawn lit or unlit
part by part, and a frame redraws only the units whose bits changed.

Where each unit is in the frame is data: the "vfd" entry of face.json (the
byte of each digit, the byte and mask of each annunciator, the bars and the
character cells). A part's lit colour is the colour display.svg gives it in its
sample frame, unless the entry names another.
"""

import json
import os
import re
import time

from PIL import Image

import svgart

HERE = os.path.dirname(os.path.abspath(__file__))
SVG = os.path.join(HERE, "display.svg")
SS = 3                                   # pixels to the SVG unit in the working canvas

with open(os.path.join(HERE, "face.json"), encoding="utf-8") as _f:
    TABLE = json.load(_f)["vfd"]

FRAME_LEN = TABLE["frame"]
UNLIT = TABLE["unlit"]
UNLIT_OF = TABLE["unlit_of"]           # unit id -> its own off colour
DIM = set(TABLE["dim"])                  # colours the artwork gives a part that is off
SEGMENT_BITS = TABLE["segment_bits"]
DIGITS = TABLE["digits"]                 # digit id -> tx byte
FLAGS = {k: tuple(v) for k, v in TABLE["flags"].items()}   # part id -> (tx byte, mask)
PARTS = {u: {p: tuple(bm) for p, bm in parts.items()} for u, parts in TABLE["parts"].items()}
SIGN = TABLE["sign"]
BARS, BAR_COUNT = TABLE["bars"]["at"], TABLE["bars"]["count"]
CELLS = TABLE["cells"]
CELL_COUNT, CELL_ROWS, CELL_COLS = CELLS["count"], CELLS["rows"], CELLS["cols"]

_DIGIT_ID = re.compile(r"^(track|minutes|seconds|frames|tempo|bpm)-\d$")
_BAR_ID = re.compile(r"^bar-(\d+)$")
_CELL_ID = re.compile(r"^matrix-(\d+)$")
_LEAVES = ("use", "rect", "path", "circle", "text")
_XLINK = "{http://www.w3.org/1999/xlink}"


def glyph(frame, cell):
    """The 35-bit glyph of text cell `cell` (1..12) as an int."""
    g, odd = divmod(cell - 1, 2)
    base = CELLS["per_pair"] * g + CELLS["second"] * odd
    return int.from_bytes(frame[base:base + CELLS["glyph_bytes"]], "little")


def glyph_dots(value):
    """The (row, column) pairs, one-based from the top left, a glyph lights.
    The glyph is stored bottom row first: bits 5k..5k+4 are the row k rows up
    from the bottom, and the leftmost column is the highest bit of the five
    (the firmware's own font has T as a bar in row 0 and J's hook there)."""
    return frozenset((r, c) for r in range(1, CELL_ROWS + 1) for c in range(1, CELL_COLS + 1)
                     if value >> (CELL_COLS * (CELL_ROWS - r) + CELL_COLS - c) & 1)


def digit_segments(byte):
    return frozenset(s for s, bit in SEGMENT_BITS.items() if byte & bit)


def decode(frame):
    """{unit id: frozenset of the unit's lit parts} for a panel frame, or
    for no frame (None): everything the frame decides unlit."""
    frame = bytes(frame or b"")
    frame = frame.ljust(FRAME_LEN, b"\0")[:FRAME_LEN] if frame else bytes(FRAME_LEN)
    out = {}
    for uid, off in DIGITS.items():
        out[uid] = digit_segments(frame[off])
    for uid, (off, mask) in FLAGS.items():
        out[uid] = frozenset({"on"}) if frame[off] & mask else frozenset()
    for uid, parts in PARTS.items():
        out[uid] = frozenset(p for p, (off, mask) in parts.items() if frame[off] & mask)
    # The sign byte sets both bits for '+' and only the minus bit for '-'.
    bits = frame[SIGN["at"]] & (SIGN["plus"] | SIGN["minus"])
    out[SIGN["unit"]] = frozenset({"plus"} if bits & SIGN["plus"] else {"minus"} if bits == SIGN["minus"] else ())
    bars = int.from_bytes(frame[BARS:BARS + 4], "little")
    for n in range(1, BAR_COUNT + 1):
        out[f"bar-{n}"] = frozenset({"on"}) if bars >> (n - 1) & 1 else frozenset()
    for n in range(1, CELL_COUNT + 1):
        out[f"matrix-{n}"] = glyph_dots(glyph(frame, n))
    return out


class Unit:
    """A part of the display the frame decides: its nodes in display.svg by
    part, the colour it shows lit, and where it is (a box in SVG units)."""

    def __init__(self, uid, lit):
        self.id = uid
        self.parts = {}
        self.lit = lit
        self.box = None

    def nodes(self, parts=None):
        return [n for p, nodes in self.parts.items() if parts is None or p in parts for n in nodes]


class Artwork:
    """display.svg read: its size, and the units the frame decides."""

    def __init__(self, path=SVG):
        self.svg = svgart.Svg(path)
        self.size = tuple(round(v) for v in self.svg.size)
        self.units = {}
        self.leaves = set()               # every node of a unit
        self._seen = {}
        self._walk(self.svg.root, ())
        for unit in self.units.values():
            unit.box = self._bounds(unit.nodes())

    def _walk(self, node, ids):
        if node.get("id"):
            ids += (node.get("id"),)
        tag = self.svg.tag(node)
        if tag in svgart.SKIP_TAGS:
            return
        if tag not in _LEAVES:
            for child in node:
                self._walk(child, ids)
            return
        uid, part = self._classify(ids, node)
        if uid is None:
            return
        if uid not in self.units:
            self.units[uid] = Unit(uid, TABLE["lit"].get(uid) or self._lit_fill(node))
        self.units[uid].parts.setdefault(part, []).append(node)
        self.leaves.add(node)

    def _classify(self, ids, node):
        """(unit id, part) for a leaf under the groups `ids`, else (None, None)."""
        for uid in ids:
            if _DIGIT_ID.match(uid) or uid in PARTS:
                return uid, node.get("data-segment")
            if _BAR_ID.match(uid):
                return uid, "on"                # both halves and the marker, one bit
            if _CELL_ID.match(uid):
                r, c = node.get("data-dot").split("-")
                return uid, (int(r), int(c))
            if uid == SIGN["unit"]:
                n = self._seen.get(uid, 0)
                self._seen[uid] = n + 1
                return uid, ("plus", "minus")[n]
            if uid in FLAGS:
                return uid, "on"
        return None, None

    def _lit_fill(self, node):
        """The colour of the nearest fill the artwork gives that is not one of
        its off colours."""
        while node is not None:
            fill = node.get("fill")
            if fill and fill not in DIM and fill != "none" and not fill.startswith("url"):
                return fill
            node = self.svg.parent.get(node)
        return "#d9e8e9"

    def _bounds(self, nodes):
        """The box, in whole SVG units, that the nodes cover."""
        w, h = self.size
        shown = self.svg.render((0, 0, w, h), 1, 1, nodes, paint=lambda n, prop, p: ("color", (255, 255, 255)))
        x0, y0, x1, y1 = shown.getchannel("A").getbbox()
        return x0 - 1, y0 - 1, x1 + 1, y1 + 1


class Updates:
    """The rate a screen reports its updates at (frames.Screen's `updates`)."""

    def __init__(self):
        self.times = []

    def hit(self, now):
        self.times = [t for t in self.times if now - t < 2.0] + [now]

    def rate(self, now):
        return len([t for t in self.times if now - t < 2.0]) / 2.0


class Vfd400:
    """The deck's screen: the VFD drawn from the panel frame `link` holds."""

    connected = True
    status = "VFD drawn from the panel frame"
    SS = SS

    def __init__(self, link, svg=SVG):
        self.link = link
        self.art = Artwork(svg)
        self.updates = Updates()
        self.size = self.art.size
        self.state = {}                   # unit id -> lit parts, as drawn
        self.sprites = {}                 # (unit id, lit parts) -> its picture
        self.force = True
        self.last = False
        w, h = self.art.size
        static = self.art.svg.render((0, 0, w, h), SS, 2, skip=lambda n: n in self.art.leaves)
        self.base = Image.new("RGBA", static.size, (0, 0, 0, 255))
        self.base.alpha_composite(static)
        self.canvas = self.base.copy()
        self.order = list(self.art.units.values())

    # -- the screen interface ------------------------------------------------------

    def start(self):
        pass

    def close(self):
        pass

    def trouble(self, now):
        return None

    def via(self):
        return "panel frame"

    def pointer(self, x, y, down):
        pass

    def key(self, sym, down):
        pass

    def set_views(self, sizes):
        size = tuple(sizes["face"])
        if size != self.size:
            self.size = size
            self.force = True

    def take_frame(self, now=None):
        """{"face": the LCD's image} when anything changed since the last
        frame, else None."""
        now = time.monotonic() if now is None else now
        frame = self.link.latest_frame(now)
        if frame is self.last and not self.force:
            return None
        self.last = frame
        state = decode(frame)
        changed = [uid for uid, lit in state.items() if self.state.get(uid) != lit]
        if not changed and not self.force:
            return None
        self._paint(changed, state)
        self.force = False
        self.updates.hit(now)
        return {"face": self.image()}

    # -- drawing ---------------------------------------------------------------------

    def render(self, frame):
        """The whole display for a panel frame (None: all unlit), at its SVG size."""
        state = decode(frame)
        self._paint(list(state), state)
        return self._rgb()

    def image(self, size=None):
        img = self._rgb()
        size = size or self.size
        return img if tuple(size) == img.size else img.resize(tuple(size), Image.LANCZOS)

    def _rgb(self):
        return self.canvas.convert("RGB").reduce(SS)

    def _box(self, unit):
        return tuple(v * SS for v in unit.box)

    def _sprite(self, unit):
        """The unit as it is drawn now, over its box."""
        lit = self.state.get(unit.id, frozenset())
        key = (unit.id, lit)
        if key not in self.sprites:
            x0, y0, x1, y1 = self._box(unit)
            at = (x0 / SS, y0 / SS, x1 / SS, y1 / SS)
            img = Image.new("RGBA", (x1 - x0, y1 - y0), (0, 0, 0, 0))
            for parts, fill in ((set(unit.parts) & set(lit), unit.lit),
                                (set(unit.parts) - set(lit), UNLIT_OF.get(unit.id, UNLIT))):
                nodes = unit.nodes(parts)
                if nodes:
                    colour = svgart.parse_color(fill)
                    img.alpha_composite(self.art.svg.render(
                        at, SS, 2, nodes, paint=lambda n, prop, p: ("color", colour), size=img.size))
            self.sprites[key] = img
        return self.sprites[key]

    def _paint(self, changed, state):
        """Redraw the boxes of the units that changed, from the static layer
        up, with every unit that touches them in its place."""
        for uid in changed:
            self.state[uid] = state[uid]
        for uid in changed:
            unit = self.art.units.get(uid)
            if unit is None:
                continue
            box = self._box(unit)
            self.canvas.paste(self.base.crop(box), box[:2])
            for other in self.order:
                ox = self._box(other)
                x0, y0 = max(box[0], ox[0]), max(box[1], ox[1])
                x1, y1 = min(box[2], ox[2]), min(box[3], ox[3])
                if x0 < x1 and y0 < y1:
                    part = self._sprite(other).crop((x0 - ox[0], y0 - ox[1], x1 - ox[0], y1 - ox[1]))
                    self.canvas.alpha_composite(part, (x0, y0))

    def part_center(self, uid, part=None):
        """The centre, in SVG units, of a unit (or one of its parts)."""
        unit = self.art.units[uid]
        parts = None if part is None else {part}
        x0, y0, x1, y1 = self._box(unit)
        shown = self.art.svg.render((x0 / SS, y0 / SS, x1 / SS, y1 / SS), SS, 1, unit.nodes(parts),
                                    paint=lambda n, prop, p: ("color", (255, 255, 255)), size=(x1 - x0, y1 - y0))
        a, b, c, d = shown.getchannel("A").getbbox()
        return (x0 + (a + c) / 2) / SS, (y0 + (b + d) / 2) / SS

