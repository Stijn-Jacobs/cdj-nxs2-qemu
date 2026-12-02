# SPDX-License-Identifier: GPL-2.0-or-later
"""The CDJ-400's VFD, drawn from MAIN's frame to the panel MCU.

The CDJ-400 has no framebuffer: its display is a vacuum fluorescent tube
whose segments, annunciators and 5x7 character cells the firmware sets bit
by bit in the 114-byte frame it sends the panel (`pnl <hex>`, panel_link.py).
So the face's screen is drawn here instead of read over VNC. It has the
interface the face view wants of a screen (frames.Screen): set_views(),
take_frame(), pointer(), key().

The artwork is app/faces/cdj400/display.svg. No SVG library is available, so
the small part of SVG that file uses is read here (parse_svg): svg/viewBox,
g with fill, stroke-width and transform, rect, circle, path (M L H V Z, either
case), use of an element in defs, text, and linearGradient. The file is read
once. Everything the frame does not decide is drawn once into a static layer;
a frame then redraws only the digits, bars, cells and annunciators whose
bits changed, and the result is scaled to the LCD's size.

DECODE below is the one table of where each part of the display is in the
frame; the bits are from the panel map (docs for the CDJ-400 bring-up), and a
guess is marked G.
"""

import math
import os
import re
import time
import xml.etree.ElementTree as ET

from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
SVG = os.path.join(HERE, "faces", "cdj400", "display.svg")
FRAME_LEN = 114
SS = 3                                   # the working canvas's pixels per SVG unit

UNLIT = "#2b2226"
DIM = {"#2b2226", "#342022"}             # colours the artwork gives a part that is off

# --- where the display is in the frame ------------------------------------

# 7-segment bytes: bit of each segment.
SEGMENT_BITS = {"a": 0x01, "b": 0x02, "f": 0x04, "g": 0x08, "c": 0x10, "e": 0x20, "d": 0x40}

# digit id (display.svg) -> tx byte
DIGITS = {
    "track-1": 14, "track-2": 13, "track-3": 12,
    "minutes-1": 32, "minutes-2": 31, "minutes-3": 30,
    "seconds-1": 51, "seconds-2": 50,
    "frames-1": 49, "frames-2": 48,
    "tempo-1": 68, "tempo-2": 67, "tempo-3": 66,
    "bpm-1": 71, "bpm-2": 70, "bpm-3": 69,
}

# part id (display.svg) -> (tx byte, mask): lit while any bit of mask is set.
# tempo-sign and the tempo-leading-one segments are parts of a unit with
# their own entries below.
FLAGS = {
    "remain": (34, 0x40),
    "auto-cue": (88, 0x40),
    "auto-cue-outline": (88, 0x40),
    "master-tempo": (103, 0x08),
    "range-6": (102, 0x02),
    "range-10": (102, 0x04),
    "range-16": (102, 0x08),
    "wide": (102, 0x40),
    "separator-3": (103, 0x20),          # the tempo's decimal point, 0.00
    "separator-4": (103, 0x10),          # and, in WIDE, 00.0
    "memory": (16, 0x80),
}
# unit id -> {part: (tx byte, mask)}
PARTS = {
    "tempo-leading-one": {"b": (103, 0x80), "c": (103, 0x80)},
    # Firmware sets 0x03 for '+', 0x02 for '-', 0 for 0.00%.
    "tempo-sign": {"plus": (103, 0x01), "minus": (103, 0x02)},
}
BARS = 84                                # 32 bars: bit n-1 of the little-endian u32 at tx 84..87
BAR_COUNT = 32
CELL_GLYPH_BYTES = 5                     # 12 cells: cell 2g+1 at 18g, 2g+2 at 18g+6; 5 bytes of glyph each
CELL_COUNT = 12
CELL_ROWS, CELL_COLS = 7, 5

# Colours the artwork shows only in its sample frame.
LIT_COLOR = {
    "auto-cue-outline": "#a3b5b7",
    "range-6": "#dc593d",
    "range-10": "#dc593d",
    "range-16": "#dc593d",
    "wide": "#dc593d",
}
UNLIT_COLOR = {"range-6": "#342022", "range-10": "#342022", "range-16": "#342022"}

_DIGIT_ID = re.compile(r"^(track|minutes|seconds|frames|tempo|bpm)-\d$")
_BAR_ID = re.compile(r"^bar-(\d+)$")
_CELL_ID = re.compile(r"^matrix-(\d+)$")


def glyph(frame, cell):
    """The 35-bit glyph of text cell `cell` (1..12) as an int."""
    g, odd = divmod(cell - 1, 2)
    base = 18 * g + 6 * odd
    return int.from_bytes(frame[base:base + CELL_GLYPH_BYTES], "little")


def glyph_dots(value):
    """The (row, column) pairs, one-based from the top left, a glyph lights.
    The glyph is stored bottom row first: bits 5k..5k+4 are the row k rows up
    from the bottom, and the leftmost column is the highest bit of the five
    (the firmware's own font has T as a bar in row 0 and J's hook there)."""
    return frozenset((r, c) for r in range(1, CELL_ROWS + 1) for c in range(1, CELL_COLS + 1)
                     if value >> (5 * (CELL_ROWS - r) + CELL_COLS - c) & 1)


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
        if uid == "tempo-sign":
            # Positive tempo sets tx[103] |= 0x03; negative sets |= 0x02.
            bits = frame[103] & 0x03
            out[uid] = frozenset({"plus"} if bits & 0x01 else {"minus"} if bits == 0x02 else ())
        else:
            out[uid] = frozenset(p for p, (off, mask) in parts.items() if frame[off] & mask)
    bars = int.from_bytes(frame[BARS:BARS + 4], "little")
    for n in range(1, BAR_COUNT + 1):
        out[f"bar-{n}"] = frozenset({"on"}) if bars >> (n - 1) & 1 else frozenset()
    for n in range(1, CELL_COUNT + 1):
        out[f"matrix-{n}"] = glyph_dots(glyph(frame, n))
    return out


# --- the SVG subset ---------------------------------------------------------

_NUM = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?"
_PATH_TOKEN = re.compile(rf"[A-Za-z]|{_NUM}")
_NUMBER = re.compile(_NUM)
IDENTITY = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


def _mul(m, n):
    """The matrix that applies n first, then m (a b c d e f, as in SVG)."""
    a, b, c, d, e, f = m
    p, q, r, s, t, u = n
    return (a * p + c * q, b * p + d * q, a * r + c * s, b * r + d * s,
            a * t + c * u + e, b * t + d * u + f)


def parse_transform(text):
    m = IDENTITY
    for name, args in re.findall(r"(\w+)\s*\(([^)]*)\)", text or ""):
        v = [float(x) for x in _NUMBER.findall(args)]
        if name == "translate":
            n = (1, 0, 0, 1, v[0], v[1] if len(v) > 1 else 0)
        elif name == "scale":
            n = (v[0], 0, 0, v[1] if len(v) > 1 else v[0], 0, 0)
        elif name == "skewX":
            n = (1, 0, math.tan(math.radians(v[0])), 1, 0, 0)
        elif name == "matrix":
            n = tuple(v)
        else:
            raise ValueError(f"display.svg: transform {name} is not supported")
        m = _mul(m, n)
    return m


def _apply(m, x, y):
    return m[0] * x + m[2] * y + m[4], m[1] * x + m[3] * y + m[5]


def parse_path(d):
    """The subpaths of a path's data, each ([(x, y)...], closed). M L H V Z in
    either case; that is all display.svg draws."""
    tokens = _PATH_TOKEN.findall(d)
    subpaths, pts, closed = [], [], False
    x = y = sx = sy = 0.0
    i, cmd = 0, None

    def number():
        nonlocal i
        v = float(tokens[i])
        i += 1
        return v

    while i < len(tokens):
        if tokens[i].isalpha():
            cmd = tokens[i]
            i += 1
            if cmd in "Zz":
                if pts:
                    subpaths.append((pts, True))
                pts, x, y = [], sx, sy
                continue
        elif cmd is None:
            raise ValueError("path data starts with a number")
        rel = cmd.islower()
        c = cmd.upper()
        if c == "M":
            nx, ny = number(), number()
            x, y = (x + nx, y + ny) if rel else (nx, ny)
            if pts:
                subpaths.append((pts, False))
            pts, sx, sy = [(x, y)], x, y
            cmd = "l" if rel else "L"
        elif c == "L":
            nx, ny = number(), number()
            x, y = (x + nx, y + ny) if rel else (nx, ny)
            pts.append((x, y))
        elif c == "H":
            nx = number()
            x = x + nx if rel else nx
            pts.append((x, y))
        elif c == "V":
            ny = number()
            y = y + ny if rel else ny
            pts.append((x, y))
        else:
            raise ValueError(f"display.svg: path command {cmd} is not supported")
    if pts:
        subpaths.append((pts, False))
    return subpaths


def _local(tag):
    return tag.rsplit("}", 1)[-1]


def _gradient(node):
    stops = []
    for s in node:
        if _local(s.tag) == "stop":
            color = s.get("stop-color", "#000000")
            stops.append((float(s.get("offset", "0").rstrip("%")), _rgb(color)))
    g = {"x1": 0.0, "y1": 0.0, "x2": 1.0, "y2": 0.0}
    for k in g:
        if node.get(k) is not None:
            g[k] = float(node.get(k))
    g["stops"] = stops
    return g


def _rgb(text):
    text = text.strip()
    if len(text) == 4:
        text = "#" + "".join(ch * 2 for ch in text[1:])
    return tuple(int(text[i:i + 2], 16) for i in (1, 3, 5))


class Shape:
    """One drawable: kind poly (pts), rrect (box, rx), circle (cx, cy, r),
    line (pts, width) or text. Coordinates are SVG user units, transformed."""

    def __init__(self, kind, **kw):
        self.kind = kind
        self.__dict__.update(kw)

    def bbox(self):
        k = self.kind
        if k in ("poly", "line"):
            xs = [p[0] for p in self.pts]
            ys = [p[1] for p in self.pts]
            pad = getattr(self, "width", 0) / 2
            return min(xs) - pad, min(ys) - pad, max(xs) + pad, max(ys) + pad
        if k == "rrect":
            pad = getattr(self, "width", 0) / 2
            return self.x0 - pad, self.y0 - pad, self.x1 + pad, self.y1 + pad
        if k == "circle":
            return self.cx - self.r, self.cy - self.r, self.cx + self.r, self.cy + self.r
        w = self.advance() / 2
        return self.x - w, self.y - self.size, self.x + w, self.y + self.size * 0.3

    def advance(self):
        f = _font(self.size * SS)
        return (sum(f.getlength(ch) for ch in self.text) / SS + self.spacing * len(self.text))


def _font(px):
    try:
        import art
        return art.font(px, True)
    except ImportError:
        from PIL import ImageFont
        return ImageFont.load_default(size=round(px))


class Unit:
    """A part of the display the frame decides: its shapes by part, and the
    colours it shows lit and unlit."""

    def __init__(self, uid, lit, unlit):
        self.id = uid
        self.parts = {}
        self.lit = lit
        self.unlit = unlit
        self.text = False

    def add(self, part, shape):
        self.parts.setdefault(part, []).append(shape)
        self.text = self.text or shape.kind == "text"

    def bbox(self, part=None):
        boxes = [s.bbox() for p, shapes in self.parts.items() if part in (None, p) for s in shapes]
        return (min(b[0] for b in boxes), min(b[1] for b in boxes),
                max(b[2] for b in boxes), max(b[3] for b in boxes))


class Artwork:
    """display.svg read: its size, the shapes drawn once (static) and the
    units the frame decides."""

    def __init__(self, path=SVG):
        root = ET.parse(path).getroot()
        vb = [float(v) for v in root.get("viewBox").split()]
        self.size = (round(vb[2]), round(vb[3]))
        self.static = []                  # (Shape, fill, stroke, stroke width)
        self.units = {}
        self.gradients = {}
        self.defs = {}
        self._seen = {}
        self._collect(root)
        self._walk(root, IDENTITY, "#000000", None, UNLIT, 0.0, ())

    def _collect(self, node):
        for n in node.iter():
            tag = _local(n.tag)
            if tag == "linearGradient" and n.get("id"):
                self.gradients[n.get("id")] = _gradient(n)
            elif n.get("id") and tag in ("rect", "path"):
                self.defs[n.get("id")] = n

    # -- shapes ---------------------------------------------------------------

    def _shapes(self, node, m):
        tag = _local(node.tag)
        if tag == "rect":
            x, y = float(node.get("x", 0)), float(node.get("y", 0))
            w, h = float(node.get("width")), float(node.get("height"))
            rx = float(node.get("rx", 0))
            if m[1] == 0 and m[2] == 0:
                x0, y0 = _apply(m, x, y)
                x1, y1 = _apply(m, x + w, y + h)
                return [Shape("rrect", x0=x0, y0=y0, x1=x1, y1=y1, rx=rx * m[0])]
            return [Shape("poly", pts=[_apply(m, px, py) for px, py in
                                       ((x, y), (x + w, y), (x + w, y + h), (x, y + h))])]
        if tag == "circle":
            cx, cy = _apply(m, float(node.get("cx", 0)), float(node.get("cy", 0)))
            return [Shape("circle", cx=cx, cy=cy, r=float(node.get("r")) * m[0])]
        if tag == "path":
            return [Shape("poly", pts=[_apply(m, px, py) for px, py in pts], closed=closed)
                    for pts, closed in parse_path(node.get("d"))]
        return []

    # -- the walk ---------------------------------------------------------------

    def _walk(self, node, m, lit_fill, fill, unlit, stroke_w, ids, stroke=None):
        tag = _local(node.tag)
        if tag in ("defs", "title", "linearGradient", "stop"):
            return
        m = _mul(m, parse_transform(node.get("transform")))
        own = node.get("fill")
        fill = own if own is not None else fill
        if own is not None and own not in DIM and own != "none" and not own.startswith("url"):
            lit_fill = own
        stroke = node.get("stroke", stroke)
        stroke_w = float(node.get("stroke-width", stroke_w))
        nid = node.get("id")
        if nid:
            ids = ids + (nid,)
        if tag == "svg" or tag == "g":
            for child in node:
                self._walk(child, m, lit_fill, fill, unlit, stroke_w, ids, stroke)
            return
        if tag == "use":
            ref = self.defs[node.get("{http://www.w3.org/1999/xlink}href", node.get("href"))[1:]]
            m = _mul(m, (1, 0, 0, 1, float(node.get("x", 0)), float(node.get("y", 0))))
            shapes = self._shapes(ref, m)
        elif tag == "text":
            x, y = _apply(m, float(node.get("x")), float(node.get("y")))
            shapes = [Shape("text", x=x, y=y, size=float(node.get("font-size")) * m[0],
                            text=node.text or "", spacing=float(node.get("letter-spacing", 0)),
                            anchor=node.get("text-anchor", "middle"))]
        else:
            shapes = self._shapes(node, m)
        if tag == "path" and stroke and stroke != "none":
            for s in shapes:
                s.kind, s.width = "line", stroke_w
        elif tag == "rect" and stroke and stroke != "none" and (not fill or fill == "none"):
            for s in shapes:
                s.width = stroke_w
        unit, part = self._classify(ids, node)
        for s in shapes:
            if unit is None:
                self.static.append((s, fill, stroke, stroke_w))
            else:
                u = self.units.get(unit)
                if u is None:
                    u = self.units[unit] = Unit(unit, LIT_COLOR.get(unit, lit_fill),
                                                UNLIT_COLOR.get(unit, UNLIT))
                u.add(part, s)

    _tempo_sign_parts = ("plus", "minus")

    def _classify(self, ids, node):
        """(unit id, part) for a leaf under the groups `ids`, else (None, None)."""
        for uid in ids:
            if _DIGIT_ID.match(uid) or uid in PARTS and uid != "tempo-sign":
                return uid, node.get("data-segment")
            if _BAR_ID.match(uid):
                return uid, "on"                # both halves and the marker, one bit
            if _CELL_ID.match(uid):
                r, c = node.get("data-dot").split("-")
                return uid, (int(r), int(c))
            if uid == "tempo-sign":
                n = self._seen.get(uid, 0)
                self._seen[uid] = n + 1
                return uid, self._tempo_sign_parts[n]
            if uid in FLAGS:
                return uid, "on"
        return None, None

    # -- at draw time -------------------------------------------------------------

    def gradient_image(self, name, size):
        """The gradient `name` over a bbox of `size`, as an RGB image."""
        g = self.gradients[name]
        w, h = size
        dx, dy = g["x2"] - g["x1"], g["y2"] - g["y1"]
        norm = dx * dx + dy * dy
        stops = g["stops"]

        def color(t):
            t = min(1.0, max(0.0, t))
            for (o0, c0), (o1, c1) in zip(stops, stops[1:]):
                if t <= o1:
                    k = (t - o0) / (o1 - o0) if o1 > o0 else 0.0
                    return tuple(round(a + (b - a) * k) for a, b in zip(c0, c1))
            return stops[-1][1]

        # Smooth: sample on a coarse grid and let the resize interpolate.
        gw, gh = max(2, w // 8), max(2, h // 8)
        img = Image.new("RGB", (gw, gh))
        img.putdata([color(((x + 0.5) / gw - g["x1"]) * dx / norm + ((y + 0.5) / gh - g["y1"]) * dy / norm)
                     for y in range(gh) for x in range(gw)])
        return img.resize(size, Image.BICUBIC)


def _hexrgb(color):
    return _rgb(color) if isinstance(color, str) else color


def draw_shape(draw, s, color, scale=SS, stroke=None, stroke_w=0.0):
    """Draw one Shape in `color` on a canvas `scale` pixels to the unit."""
    k = s.kind
    if k == "poly":
        draw.polygon([(x * scale, y * scale) for x, y in s.pts], fill=color)
    elif k == "line":
        draw.line([(x * scale, y * scale) for x, y in s.pts], fill=color,
                  width=max(1, round(s.width * scale)), joint="curve")
    elif k == "rrect":
        x0, y0, x1, y1 = s.x0 * scale, s.y0 * scale, s.x1 * scale - 1, s.y1 * scale - 1
        radius = min(s.rx * scale, (x1 - x0) / 2, (y1 - y0) / 2)
        if stroke_w:
            half = stroke_w * scale / 2
            draw.rounded_rectangle([x0 - half, y0 - half, x1 + half, y1 + half], radius=radius + half,
                                   outline=color, width=max(1, round(stroke_w * scale)))
        elif radius > 0.5:
            draw.rounded_rectangle([x0, y0, x1, y1], radius=radius, fill=color)
        else:
            draw.rectangle([x0, y0, x1, y1], fill=color)
    elif k == "circle":
        draw.ellipse([(s.cx - s.r) * scale, (s.cy - s.r) * scale,
                      (s.cx + s.r) * scale - 1, (s.cy + s.r) * scale - 1], fill=color)
    elif k == "text":
        f = _font(s.size * scale)
        x = s.x * scale - s.advance() * scale / 2
        for ch in s.text:
            draw.text((x, s.y * scale), ch, font=f, fill=color, anchor="ls")
            x += f.getlength(ch) + s.spacing * scale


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
        self.base = self.canvas = None
        self.force = True
        self.last = False
        self._build_static()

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
        self._paint(list(decode(frame)), decode(frame))
        return self.canvas.reduce(SS)

    def image(self, size=None):
        img = self.canvas.reduce(SS)
        size = size or self.size
        return img if tuple(size) == img.size else img.resize(tuple(size), Image.LANCZOS)

    def _build_static(self):
        w, h = self.art.size
        canvas = Image.new("RGB", (w * SS, h * SS))
        draw = ImageDraw.Draw(canvas)
        for shape, fill, stroke, stroke_w in self.art.static:
            if fill and fill.startswith("url("):
                grad = self.art.gradient_image(fill[5:-1], canvas.size)
                mask = Image.new("L", canvas.size, 0)
                draw_shape(ImageDraw.Draw(mask), shape, 255)
                canvas.paste(grad, (0, 0), mask)
            elif shape.kind in ("line",) or (stroke and stroke != "none" and (not fill or fill == "none")):
                draw_shape(draw, shape, _hexrgb(stroke), stroke_w=stroke_w if shape.kind == "rrect" else 0)
            else:
                draw_shape(draw, shape, _hexrgb(fill or "#d9e8e9"))
        self.base = canvas
        self.canvas = canvas.copy()

    def _paint(self, changed, state):
        draw = ImageDraw.Draw(self.canvas)
        for uid in changed:
            unit = self.art.units.get(uid)
            self.state[uid] = state[uid]
            if unit is None:
                continue
            if unit.text:
                x0, y0, x1, y1 = [round(v * SS) for v in unit.bbox()]
                box = (max(0, x0 - 2 * SS), max(0, y0 - 2 * SS), x1 + 2 * SS, y1 + 2 * SS)
                self.canvas.paste(self.base.crop(box), box[:2])
            lit = _hexrgb(unit.lit)
            unlit = _hexrgb(unit.unlit)
            for part, shapes in unit.parts.items():
                color = lit if part in state[uid] else unlit
                for s in shapes:
                    draw_shape(draw, s, color, stroke_w=getattr(s, "width", 0.0) if s.kind == "rrect" else 0.0)

    def part_center(self, uid, part=None):
        """The centre, in SVG units, of a unit (or one of its parts)."""
        x0, y0, x1, y1 = self.art.units[uid].bbox(part)
        return (x0 + x1) / 2, (y0 + y1) / 2
