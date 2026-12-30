# SPDX-License-Identifier: GPL-2.0-or-later
"""A segment, annunciator and character-cell display drawn from a status frame.

A display with no framebuffer (the CDJ-400's vacuum fluorescent tube, the
CDJ-900's segment readout) is drawn here: the face supplies an SVG of the
display and a table saying where each unit's bits are in the frame its player
sends; the display is drawn from the frame, a frame redrawing only the units
whose bits changed.

The SVG's groups are found by id. A unit is a group of parts (a digit's
segments a-g, an annunciator, a bar, one cell's 5 x 7 dots); each part a
frame can light is a leaf node of the group, named by `data-segment` (or
`data-dot` for a cell's dots). The part is drawn lit in the colour the file
gives it in its sample frame, unless the table names another, and unlit in
the table's dim colour. Everything the frame does not decide is drawn once
into a static layer.

The table is a face.json entry, a dict of:

  frame         the frame's length in bytes
  unlit         the colour of a part that is off
  unlit_of      {unit id: its own off colour}
  dim           the colours the artwork gives a part that is off
  lit           {unit id: the colour it shows lit}
  segment_bits  {segment letter: bit} of a digit byte
  digits        {unit id: the byte of a seven-segment digit}
  flags         {unit id: [byte, mask]} for a unit with one bit
  parts         {unit id: {part: [byte, mask]}} for a unit with several
  sign          {"unit", "at", "plus", "minus"}: a +/- pair sharing one byte
  bars          {"at", "count"}: bar-1.. the bits of a little-endian word, the
                first bar its top bit
  cells         {"count", "rows", "cols", "per_pair", "second", "glyph_bytes"}:
                character cells (matrix-1..), stored as bit rows

Every key but `frame` is optional.
"""

import re
import time

from PIL import Image

from app import svgart

SS = 3                                   # pixels to the SVG unit in the working canvas

_BAR_ID = re.compile(r"^bar-(\d+)$")
_CELL_ID = re.compile(r"^matrix-(\d+)$")
_LEAVES = ("use", "rect", "path", "circle", "text")


class Table:
    """The face's table, with the entries a display leaves out empty."""

    def __init__(self, entry):
        self.entry = entry
        self.frame = entry["frame"]
        self.unlit = entry["unlit"]
        self.unlit_of = entry.get("unlit_of", {})
        self.dim = set(entry.get("dim", ()))
        self.lit = entry.get("lit", {})
        self.segment_bits = entry.get("segment_bits", {})
        self.digits = entry.get("digits", {})
        self.flags = {k: tuple(v) for k, v in entry.get("flags", {}).items()}
        self.parts = {u: {p: tuple(bm) for p, bm in parts.items()}
                      for u, parts in entry.get("parts", {}).items()}
        self.sign = entry.get("sign")
        self.bars = entry.get("bars")
        self.cells = entry.get("cells")


def glyph(table, frame, cell):
    """The glyph of text cell `cell` (1..) as an int."""
    c = table.cells
    g, odd = divmod(cell - 1, 2)
    base = c["per_pair"] * g + c["second"] * odd
    return int.from_bytes(frame[base:base + c["glyph_bytes"]], "little")


def glyph_dots(table, value):
    """The (row, column) pairs, one-based from the top left, a glyph lights.
    The glyph is stored bottom row first: bits cols*k .. cols*k+cols-1 are
    the row k rows up from the bottom, and the leftmost column is the
    highest bit of the row."""
    rows, cols = table.cells["rows"], table.cells["cols"]
    return frozenset((r, c) for r in range(1, rows + 1) for c in range(1, cols + 1)
                     if value >> (cols * (rows - r) + cols - c) & 1)


def digit_segments(table, byte):
    return frozenset(s for s, bit in table.segment_bits.items() if byte & bit)


def decode(table, frame):
    """{unit id: frozenset of the unit's lit parts} for a status frame, or
    for no frame (None): everything the frame decides unlit."""
    frame = bytes(frame or b"")
    frame = frame.ljust(table.frame, b"\0")[:table.frame] if frame else bytes(table.frame)
    out = {}
    for uid, off in table.digits.items():
        out[uid] = digit_segments(table, frame[off])
    for uid, (off, mask) in table.flags.items():
        out[uid] = frozenset({"on"}) if frame[off] & mask else frozenset()
    for uid, parts in table.parts.items():
        out[uid] = frozenset(p for p, (off, mask) in parts.items() if frame[off] & mask)
    if table.sign:
        sign = table.sign
        # The sign byte sets both bits for '+' and only the minus bit for '-'.
        bits = frame[sign["at"]] & (sign["plus"] | sign["minus"])
        out[sign["unit"]] = frozenset({"plus"} if bits & sign["plus"] else {"minus"} if bits == sign["minus"] else ())
    if table.bars:
        at = table.bars["at"]
        bars = int.from_bytes(frame[at:at + 4], "little")
        for n in range(1, table.bars["count"] + 1):
            out[f"bar-{n}"] = frozenset({"on"}) if bars >> (table.bars["count"] - n) & 1 else frozenset()
    if table.cells:
        for n in range(1, table.cells["count"] + 1):
            out[f"matrix-{n}"] = glyph_dots(table, glyph(table, frame, n))
    return out


class Unit:
    """A part of the display the frame decides: its nodes in the SVG by
    part, the colour it shows lit, and where it is (a box in SVG units)."""

    def __init__(self, uid, lit):
        self.id = uid
        self.parts = {}
        self.lit = lit
        self.box = None

    def nodes(self, parts=None):
        return [n for p, nodes in self.parts.items() if parts is None or p in parts for n in nodes]


class Artwork:
    """The SVG read: its size, and the units the frame decides."""

    def __init__(self, table, path):
        self.table = table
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
            self.units[uid] = Unit(uid, self.table.lit.get(uid) or self._lit_fill(node))
        self.units[uid].parts.setdefault(part, []).append(node)
        self.leaves.add(node)

    def _classify(self, ids, node):
        """(unit id, part) for a leaf under the groups `ids`, else (None, None)."""
        t = self.table
        for uid in ids:
            if uid in t.digits or uid in t.parts:
                return uid, node.get("data-segment")
            if t.bars and _BAR_ID.match(uid):
                return uid, "on"                # both halves and the marker, one bit
            if t.cells and _CELL_ID.match(uid):
                r, c = node.get("data-dot").split("-")
                return uid, (int(r), int(c))
            if t.sign and uid == t.sign["unit"]:
                n = self._seen.get(uid, 0)
                self._seen[uid] = n + 1
                return uid, ("plus", "minus")[n]
            if uid in t.flags:
                return uid, "on"
        return None, None

    def _lit_fill(self, node):
        """The colour of the nearest fill the artwork gives that is not one of
        its off colours."""
        while node is not None:
            fill = node.get("fill")
            if fill and fill not in self.table.dim and fill != "none" and not fill.startswith("url"):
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


class SegDisplay:
    """A deck's screen: the display drawn from the status frame `link` holds.
    It has the interface the face view wants of a screen (frames.Screen):
    set_views(), take_frame(), pointer(), key()."""

    connected = True
    SS = SS
    status = "display drawn from the status frame"
    source = "status frame"

    def __init__(self, link, table, svg):
        self.link = link
        self.table = table
        self.art = Artwork(table, svg)
        self.updates = Updates()
        self.size = self.art.size
        self.sizes = {}                   # view name -> the size it shows the display at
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
        return self.source

    def pointer(self, x, y, down):
        pass

    def key(self, sym, down):
        pass

    def set_views(self, sizes):
        sizes = {name: tuple(size) for name, size in sizes.items()}
        if sizes != self.sizes:
            self.size, self.sizes = sizes["face"], sizes
            self.force = True

    def frame(self, now):
        """The status frame to draw, as the link holds it."""
        return self.link.latest_frame(now)

    def take_frame(self, now=None):
        """{view name: the display's image} when anything changed since the last
        frame, else None."""
        now = time.monotonic() if now is None else now
        frame = self.frame(now)
        if frame is self.last and not self.force:
            return None
        self.last = frame
        state = decode(self.table, frame)
        changed = [uid for uid, lit in state.items() if self.state.get(uid) != lit]
        if not changed and not self.force:
            return None
        self._paint(changed, state)
        self.force = False
        self.updates.hit(now)
        return {name: self.image(size) for name, size in (self.sizes or {"face": self.size}).items()}

    # -- drawing ---------------------------------------------------------------------

    def render(self, frame):
        """The whole display for a status frame (None: all unlit), at its SVG size."""
        state = decode(self.table, frame)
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
                                (set(unit.parts) - set(lit), self.table.unlit_of.get(unit.id, self.table.unlit))):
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
