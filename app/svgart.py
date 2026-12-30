# SPDX-License-Identifier: GPL-2.0-or-later
"""A small SVG rasteriser for face artwork drawn as SVG (players/<model>/*.svg).

No SVG library is available, so this reads the part of SVG that file uses and
draws it with Pillow, supersampled: svg/g/defs/use, rect, circle, ellipse,
path (M L H V Q T A Z, either case), text, linear and radial gradients
(objectBoundingBox), a tiled pattern, transforms (translate scale rotate
skewX skewY matrix),
fill/stroke/opacity, stroke-dasharray, and the font and letter-spacing the
legends use. Nothing else is drawn.

Svg(path).render(...) draws the whole document, or chosen nodes of it, into
an RGBA image. A caller can leave elements out and recolour a paint
(`skip`, `paint`), or pose a node (`extra`: a transform applied in its
parent's space): the face art uses that to draw a key lit or pressed, the jog
at a rotation phase, and the cap on the slider.
"""

import math
import re
import xml.etree.ElementTree as ET
from functools import lru_cache

from PIL import Image, ImageChops, ImageDraw

from app import painter as ART

_NUM = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")
IDENTITY = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
SKIP_TAGS = {"defs", "title", "linearGradient", "radialGradient", "pattern", "stop"}


def mul(m, n):
    """The matrix that applies n first, then m (a b c d e f, as in SVG)."""
    a, b, c, d, e, f = m
    A, B, C, D, E, F = n
    return (a * A + c * B, b * A + d * B, a * C + c * D, b * C + d * D,
            a * E + c * F + e, b * E + d * F + f)


def apply(m, x, y):
    return m[0] * x + m[2] * y + m[4], m[1] * x + m[3] * y + m[5]


def invert(m):
    a, b, c, d, e, f = m
    det = a * d - b * c
    return (d / det, -b / det, -c / det, a / det,
            (c * f - d * e) / det, (b * e - a * f) / det)


def parse_transform(text):
    m = IDENTITY
    for name, args in re.findall(r"(\w+)\s*\(([^)]*)\)", text or ""):
        v = [float(x) for x in _NUM.findall(args)]
        if name == "translate":
            t = (1, 0, 0, 1, v[0], v[1] if len(v) > 1 else 0)
        elif name == "scale":
            t = (v[0], 0, 0, v[-1], 0, 0)
        elif name == "rotate":
            a = math.radians(v[0])
            t = (math.cos(a), math.sin(a), -math.sin(a), math.cos(a), 0, 0)
            if len(v) == 3:
                t = mul(mul((1, 0, 0, 1, v[1], v[2]), t), (1, 0, 0, 1, -v[1], -v[2]))
        elif name == "skewX":
            t = (1, 0, math.tan(math.radians(v[0])), 1, 0, 0)
        elif name == "skewY":
            t = (1, math.tan(math.radians(v[0])), 0, 1, 0, 0)
        elif name == "matrix" and len(v) == 6:
            t = tuple(v)
        else:
            continue
        m = mul(m, t)
    return m


# -- paths ---------------------------------------------------------------------

def _quad(p0, p1, p2, n=20):
    return [((1 - t) ** 2 * p0[0] + 2 * t * (1 - t) * p1[0] + t * t * p2[0],
             (1 - t) ** 2 * p0[1] + 2 * t * (1 - t) * p1[1] + t * t * p2[1])
            for t in (i / n for i in range(1, n + 1))]


def _arc(p0, rx, ry, rot, large, sweep, p1):
    """Points along an SVG elliptical arc from p0 to p1 (end point included)."""
    if rx == 0 or ry == 0 or p0 == p1:
        return [p1]
    rx, ry = abs(rx), abs(ry)
    phi = math.radians(rot)
    cp, sp = math.cos(phi), math.sin(phi)
    dx, dy = (p0[0] - p1[0]) / 2, (p0[1] - p1[1]) / 2
    x1, y1 = cp * dx + sp * dy, -sp * dx + cp * dy
    lam = x1 * x1 / (rx * rx) + y1 * y1 / (ry * ry)
    if lam > 1:
        rx, ry = rx * math.sqrt(lam), ry * math.sqrt(lam)
    num = rx * rx * ry * ry - rx * rx * y1 * y1 - ry * ry * x1 * x1
    den = rx * rx * y1 * y1 + ry * ry * x1 * x1
    co = math.sqrt(max(0.0, num / den)) * (-1 if large == sweep else 1)
    cxp, cyp = co * rx * y1 / ry, -co * ry * x1 / rx
    cx = cp * cxp - sp * cyp + (p0[0] + p1[0]) / 2
    cy = sp * cxp + cp * cyp + (p0[1] + p1[1]) / 2

    def ang(ux, uy, vx, vy):
        a = math.atan2(ux * vy - uy * vx, ux * vx + uy * vy)
        return a

    t1 = ang(1, 0, (x1 - cxp) / rx, (y1 - cyp) / ry)
    dt = ang((x1 - cxp) / rx, (y1 - cyp) / ry, (-x1 - cxp) / rx, (-y1 - cyp) / ry)
    if not sweep and dt > 0:
        dt -= 2 * math.pi
    elif sweep and dt < 0:
        dt += 2 * math.pi
    n = max(6, int(abs(dt) / math.radians(3)) + 1)
    out = []
    for i in range(1, n + 1):
        t = t1 + dt * i / n
        x, y = rx * math.cos(t), ry * math.sin(t)
        out.append((cp * x - sp * y + cx, sp * x + cp * y + cy))
    out[-1] = p1
    return out


def parse_path(d):
    """[(points, closed)] for a path's data, curves flattened."""
    toks = re.findall(r"[A-Za-z]|" + _NUM.pattern, d)
    i = 0
    subs = []
    cur = []
    pos = start = (0.0, 0.0)
    cmd = None
    ctl = None

    def num():
        nonlocal i
        v = float(toks[i])
        i += 1
        return v

    def flag():
        # An arc flag is one digit, and may run into the number after it.
        nonlocal i
        t = toks[i]
        if len(t) > 1 and t[0] in "01":
            toks[i] = t[1:]
            return float(t[0])
        i += 1
        return float(t)

    while i < len(toks):
        if toks[i].isalpha():
            cmd = toks[i]
            i += 1
            if cmd in "Zz":
                if cur:
                    subs.append((cur, True))
                cur = []
                pos = start
                continue
        c = cmd
        rel = c.islower()
        u = c.upper()
        ox, oy = pos if rel else (0.0, 0.0)
        if u == "M":
            if cur:
                subs.append((cur, False))
            pos = start = (num() + ox, num() + oy)
            cur = [pos]
            cmd = "l" if rel else "L"
            ctl = None
            continue
        if not cur:
            cur = [pos]
        if u == "L":
            pos = (num() + ox, num() + oy)
            cur.append(pos)
            ctl = None
        elif u == "H":
            pos = (num() + ox, pos[1])
            cur.append(pos)
            ctl = None
        elif u == "V":
            pos = (pos[0], num() + oy)
            cur.append(pos)
            ctl = None
        elif u == "Q":
            c1 = (num() + ox, num() + oy)
            end = (num() + ox, num() + oy)
            cur += _quad(pos, c1, end)
            ctl, pos = c1, end
        elif u == "T":
            c1 = (2 * pos[0] - ctl[0], 2 * pos[1] - ctl[1]) if ctl else pos
            end = (num() + ox, num() + oy)
            cur += _quad(pos, c1, end)
            ctl, pos = c1, end
        elif u == "A":
            rx, ry, rot = num(), num(), num()
            large, sweep = flag(), flag()
            end = (num() + ox, num() + oy)
            cur += _arc(pos, rx, ry, rot, large, sweep, end)
            pos = end
            ctl = None
        else:
            raise ValueError(f"path command {c}")
    if cur:
        subs.append((cur, False))
    return subs


def _ellipse(cx, cy, rx, ry, n=None):
    n = n or max(32, int(max(rx, ry) * 24))
    return [(cx + rx * math.cos(2 * math.pi * i / n), cy + ry * math.sin(2 * math.pi * i / n))
            for i in range(n)]


def _rrect(x0, y0, x1, y1, rx, ry=None, n=10):
    ry = rx if ry is None else ry
    rx, ry = min(rx, (x1 - x0) / 2), min(ry, (y1 - y0) / 2)
    if rx <= 0 or ry <= 0:
        return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    pts = []
    for cx, cy, a0 in ((x1 - rx, y0 + ry, -90), (x1 - rx, y1 - ry, 0),
                       (x0 + rx, y1 - ry, 90), (x0 + rx, y0 + ry, 180)):
        for j in range(n + 1):
            a = math.radians(a0 + 90 * j / n)
            pts.append((cx + rx * math.cos(a), cy + ry * math.sin(a)))
    return pts


# -- paints --------------------------------------------------------------------

def parse_color(text):
    text = text.strip()
    if len(text) == 4:
        text = "#" + "".join(ch * 2 for ch in text[1:])
    return tuple(int(text[i:i + 2], 16) for i in (1, 3, 5))


def parse_paint(text):
    """None, ('color', (r, g, b)) or ('url', id)."""
    if text is None or text == "none":
        return None
    if text.startswith("url("):
        return ("url", text[text.index("#") + 1:text.index(")")])
    return ("color", parse_color(text))


def mix(a, b, t):
    return tuple(round(x + (y - x) * t) for x, y in zip(a, b))


def tint(paint, toward, t):
    """A paint mixed t of the way to the colour `toward`."""
    return ("tint", paint, toward, t)


INHERITED = ("fill", "stroke", "stroke-width", "stroke-opacity", "stroke-dasharray",
             "stroke-dashoffset", "font-family", "font-size", "font-weight", "font-style",
             "text-anchor", "letter-spacing")


class Svg:
    """faceplate.svg read once; render() draws any part of it."""

    def __init__(self, path):
        root = ET.parse(path).getroot()
        vb = [float(v) for v in root.get("viewBox").split()]
        self.size = (vb[2], vb[3])
        self.root = root
        self.ids = {}
        self.parent = {}
        for node in root.iter():
            if node.get("id"):
                self.ids[node.get("id")] = node
            for child in node:
                self.parent[child] = node
        self.ctx = {}                       # node -> (matrix and style its own attributes apply to)
        self._context(root, IDENTITY, {"fill": "#000000"})

    @staticmethod
    def tag(node):
        return node.tag.rsplit("}", 1)[-1]

    def _context(self, node, ctm, style):
        self.ctx[node] = (ctm, style)
        own = parse_transform(node.get("transform"))
        ctm = mul(ctm, own)
        style = {**style, **{k: node.get(k) for k in INHERITED if node.get(k) is not None}}
        for child in node:
            if self.tag(child) != "use":
                self._context(child, ctm, style)
            else:
                self.ctx[child] = (ctm, style)

    def controls(self):
        return {n.get("data-control"): n for n in self.root.iter() if n.get("data-control")}

    def find(self, node, tag):
        return [n for n in node.iter() if self.tag(n) == tag]

    # -- rendering ------------------------------------------------------------

    def render(self, box, k, ss=3, nodes=None, skip=None, paint=None, extra=None, size=None, dash=None):
        """RGBA image of `box` (x0, y0, x1, y1 in the SVG's units) at k pixels a unit.

        nodes: draw only these (default: the whole document). skip(node) leaves
        an element out. paint(node, prop, p) may return another paint for a
        node's 'fill' or 'stroke'. extra: {node: matrix}, applied in the
        node's parent's space before its own transform. size: (w, h) pixels,
        for a box that has to land on exact pixels.
        """
        x0, y0, x1, y1 = box
        w, h = size or (max(1, round((x1 - x0) * k)), max(1, round((y1 - y0) * k)))
        r = _Raster(self, (w * ss, h * ss), (w / (x1 - x0) * ss, h / (y1 - y0) * ss),
                    (x0, y0), skip, paint, extra or {}, dash or {})
        for node in nodes if nodes is not None else [self.root]:
            ctm, style = self.ctx[node]
            r.node(node, mul(r.base, ctm), style)
        img = r.img
        return img.resize((w, h), Image.BOX) if ss > 1 else img


class _Raster:
    def __init__(self, svg, size, k, origin, skip, paint, extra, dash):
        self.svg = svg
        self.img = Image.new("RGBA", size, (0, 0, 0, 0))
        self.kx, self.ky = k
        self.base = (self.kx, 0, 0, self.ky, -origin[0] * self.kx, -origin[1] * self.ky)
        self.skip, self.hook, self.extra, self.dash = skip, paint, extra, dash

    # -- the tree -------------------------------------------------------------

    def node(self, node, ctm, style):
        tag = self.svg.tag(node)
        if tag in SKIP_TAGS or (self.skip and self.skip(node)):
            return
        if node in self.extra:
            ctm = mul(ctm, self.extra[node])
        ctm = mul(ctm, parse_transform(node.get("transform")))
        style = {**style, **{k: node.get(k) for k in INHERITED if node.get(k) is not None}}
        if tag in ("svg", "g"):
            for child in node:
                self.node(child, ctm, style)
        elif tag == "use":
            target = self.svg.ids[node.get("{http://www.w3.org/1999/xlink}href",
                                           node.get("href"))[1:]]
            ctm = mul(ctm, (1, 0, 0, 1, float(node.get("x", 0)), float(node.get("y", 0))))
            self.node(target, ctm, style)
        elif tag == "text":
            self.text(node, ctm, style)
        elif tag in ("rect", "circle", "ellipse", "path"):
            self.shape(node, tag, ctm, style)

    # -- shapes ---------------------------------------------------------------

    def _fnum(self, node, name, default=0.0):
        return float(node.get(name, default))

    def shape(self, node, tag, ctm, style):
        fill = parse_paint(style.get("fill", "#000000"))
        stroke = parse_paint(style.get("stroke"))
        if self.hook:
            fill = self.hook(node, "fill", fill) if fill else fill
            stroke = self.hook(node, "stroke", stroke) if stroke else stroke
        sw = float(style.get("stroke-width", 1))
        opacity = float(node.get("opacity", 1))
        fo = float(node.get("fill-opacity", 1)) * opacity
        so = float(style.get("stroke-opacity", 1)) * opacity
        # Geometry in local units: outline polylines, and the rings stroking them.
        if tag == "rect":
            x, y = self._fnum(node, "x"), self._fnum(node, "y")
            w, h = self._fnum(node, "width"), self._fnum(node, "height")
            rx = self._fnum(node, "rx", node.get("ry", 0))
            ry = self._fnum(node, "ry", rx)
            subs = [(_rrect(x, y, x + w, y + h, rx, ry), True)]
            bbox = (x, y, x + w, y + h)
            ring = lambda d: _rrect(x - d, y - d, x + w + d, y + h + d, max(0, rx + d), max(0, ry + d))  # noqa: E731
        elif tag in ("circle", "ellipse"):
            cx, cy = self._fnum(node, "cx"), self._fnum(node, "cy")
            rx = self._fnum(node, "r") if tag == "circle" else self._fnum(node, "rx")
            ry = rx if tag == "circle" else self._fnum(node, "ry")
            subs = [(_ellipse(cx, cy, rx, ry), True)]
            bbox = (cx - rx, cy - ry, cx + rx, cy + ry)
            ring = lambda d: _ellipse(cx, cy, max(0.0, rx + d), max(0.0, ry + d))  # noqa: E731
        else:
            subs = parse_path(node.get("d"))
            pts = [p for s, _ in subs for p in s]
            bbox = (min(p[0] for p in pts), min(p[1] for p in pts),
                    max(p[0] for p in pts), max(p[1] for p in pts))
            ring = None
        if fill:
            polys = [[apply(ctm, *p) for p in s] for s, _ in subs]
            mask, origin = self._polys(polys)
            if mask:
                self.paint(fill, mask, origin, fo, bbox, ctm, node)
        if stroke and sw > 0:
            dash = style.get("stroke-dasharray")
            mask = None
            if dash and dash != "none":
                mask, origin = self._dashed(subs, ctm, sw, [float(v) for v in _NUM.findall(dash)],
                                            float(style.get("stroke-dashoffset", 0)) + self.dash.get(node, 0.0))
            elif ring:
                mask, origin = self._ring(ring, ctm, sw)
            else:
                mask, origin = self._lines([([apply(ctm, *p) for p in s], c) for s, c in subs],
                                           sw * math.sqrt(abs(ctm[0] * ctm[3] - ctm[1] * ctm[2])))
            if mask:
                self.paint(stroke, mask, origin, so, bbox, ctm, node)

    def _canvas_box(self, pts, pad=1):
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        W, H = self.img.size
        x0, y0 = max(0, int(math.floor(min(xs)) - pad)), max(0, int(math.floor(min(ys)) - pad))
        x1, y1 = min(W, int(math.ceil(max(xs)) + pad)), min(H, int(math.ceil(max(ys)) + pad))
        return (x0, y0, x1, y1) if x1 > x0 and y1 > y0 else None

    def _polys(self, polys):
        box = self._canvas_box([p for poly in polys for p in poly])
        if not box:
            return None, None
        mask = Image.new("L", (box[2] - box[0], box[3] - box[1]), 0)
        d = ImageDraw.Draw(mask)
        for poly in polys:
            if len(poly) > 2:
                d.polygon([(x - box[0], y - box[1]) for x, y in poly], fill=255)
        return mask, box[:2]

    def _ring(self, ring, ctm, sw):
        half = sw / 2
        outer = [apply(ctm, *p) for p in ring(half)]
        box = self._canvas_box(outer)
        if not box:
            return None, None
        mask = Image.new("L", (box[2] - box[0], box[3] - box[1]), 0)
        d = ImageDraw.Draw(mask)
        d.polygon([(x - box[0], y - box[1]) for x, y in outer], fill=255)
        inner_r = ring(-half) if half else None
        scale = math.sqrt(abs(ctm[0] * ctm[3] - ctm[1] * ctm[2]))
        if inner_r and len(inner_r) > 2 and sw * scale >= 1:
            d.polygon([(x - box[0], y - box[1]) for x, y in (apply(ctm, *p) for p in inner_r)], fill=0)
        elif sw * scale < 1:
            # Thinner than a pixel: a pixel-wide ring at the coverage the width gives.
            mask = Image.new("L", mask.size, 0)
            d = ImageDraw.Draw(mask)
            line = [apply(ctm, *p) for p in ring(0)]
            d.line([(x - box[0], y - box[1]) for x, y in line + line[:1]], fill=round(255 * sw * scale),
                   width=1)
        return mask, box[:2]

    def _lines(self, paths, width):
        pts = [p for path, _ in paths for p in path]
        pad = max(2, width)
        box = self._canvas_box(pts, pad=int(pad) + 1)
        if not box:
            return None, None
        mask = Image.new("L", (box[2] - box[0], box[3] - box[1]), 0)
        d = ImageDraw.Draw(mask)
        value, px = (255, max(1, round(width))) if width >= 1 else (round(255 * width), 1)
        for path, closed in paths:
            line = [(x - box[0], y - box[1]) for x, y in path]
            if closed:
                line = line + line[:1]
            if len(line) > 1:
                d.line(line, fill=value, width=px, joint="curve")
        return mask, box[:2]

    def _dashed(self, subs, ctm, sw, dash, offset):
        if len(dash) % 2:
            dash = dash * 2
        paths = []
        total = sum(dash)
        for pts, closed in subs:
            line = pts + pts[:1] if closed else pts
            at = -offset % total
            idx = 0
            # Walk to the dash the offset lands in.
            while at >= dash[idx % len(dash)]:
                at -= dash[idx % len(dash)]
                idx += 1
            remain = dash[idx % len(dash)] - at
            on = idx % 2 == 0
            cur = [line[0]] if on else []
            for (ax, ay), (bx, by) in zip(line, line[1:]):
                seg = math.hypot(bx - ax, by - ay)
                done = 0.0
                while seg - done > remain:
                    done += remain
                    t = done / seg
                    q = (ax + (bx - ax) * t, ay + (by - ay) * t)
                    if on:
                        cur.append(q)
                        paths.append(([apply(ctm, *p) for p in cur], False))
                        cur = []
                    else:
                        cur = [q]
                    on = not on
                    idx += 1
                    remain = dash[idx % len(dash)]
                remain -= seg - done
                if on:
                    cur.append((bx, by))
            if on and len(cur) > 1:
                paths.append(([apply(ctm, *p) for p in cur], False))
        return self._lines(paths, sw * math.sqrt(abs(ctm[0] * ctm[3] - ctm[1] * ctm[2])))

    # -- paint ----------------------------------------------------------------

    def paint(self, p, mask, origin, opacity, bbox, ctm, node):
        if opacity < 1:
            mask = mask.point(_fade(round(opacity, 3)))
        layer = self.fill_image(p, mask.size, origin, bbox, ctm)
        if layer is None:
            return
        a = layer.getchannel("A")
        layer.putalpha(ImageChops.multiply(a, mask))
        self.img.alpha_composite(layer, origin)

    def fill_image(self, p, size, origin, bbox, ctm):
        """RGBA fill of `size` pixels whose top left is canvas pixel `origin`."""
        kind = p[0]
        if kind == "color":
            return Image.new("RGBA", size, (*p[1], 255))
        if kind == "tint":
            return self._tinted(p[1], p[2], p[3], size, origin, bbox, ctm)
        node = self.svg.ids.get(p[1])
        if node is None:
            return None
        tag = self.svg.tag(node)
        if tag == "pattern":
            return self.pattern(node, size, origin, ctm)
        return self.gradient(node, tag, size, origin, bbox, ctm, None)

    def _tinted(self, inner, toward, t, size, origin, bbox, ctm):
        if inner[0] == "color":
            return Image.new("RGBA", size, (*mix(inner[1], toward, t), 255))
        node = self.svg.ids[inner[1]]
        return self.gradient(node, self.svg.tag(node), size, origin, bbox, ctm, (toward, t))

    def _stops(self, node, tinted):
        stops = []
        for s in node:
            if self.svg.tag(s) != "stop":
                continue
            color = parse_color(s.get("stop-color", "#000000"))
            if tinted:
                color = mix(color, *tinted)
            stops.append((float(s.get("offset", 0)), (*color, round(255 * float(s.get("stop-opacity", 1))))))
        return stops

    def _lut(self, stops, lo, hi, n):
        """n RGBA samples of the gradient over t in [lo, hi)."""
        out = []
        for i in range(n):
            t = lo + (hi - lo) * (i + 0.5) / n
            if t <= stops[0][0]:
                out.append(stops[0][1])
                continue
            for (o0, c0), (o1, c1) in zip(stops, stops[1:]):
                if t <= o1:
                    f = (t - o0) / (o1 - o0) if o1 > o0 else 1.0
                    out.append(tuple(round(a + (b - a) * f) for a, b in zip(c0, c1)))
                    break
            else:
                out.append(stops[-1][1])
        return out

    def gradient(self, node, tag, size, origin, bbox, ctm, tinted):
        stops = self._stops(node, tinted)
        if not stops:
            return None
        bx0, by0, bx1, by1 = bbox
        bw, bh = (bx1 - bx0) or 1e-6, (by1 - by0) or 1e-6
        # layer pixel -> local units -> bounding-box units
        inv = invert(ctm)
        to_unit = mul((1 / bw, 0, 0, 1 / bh, -bx0 / bw, -by0 / bh),
                      mul(inv, (1, 0, 0, 1, origin[0], origin[1])))
        a, b, c, d, e, f = to_unit
        if tag == "linearGradient":
            x1, y1 = float(node.get("x1", 0)), float(node.get("y1", 0))
            x2, y2 = float(node.get("x2", 1)), float(node.get("y2", 0))
            vx, vy = x2 - x1, y2 - y1
            n = vx * vx + vy * vy
            # t = ((u-x1)*vx + (v-y1)*vy) / n, u = a x + c y + e, v = b x + d y + f
            ta, tb = (a * vx + b * vy) / n, (c * vx + d * vy) / n
            tc = ((e - x1) * vx + (f - y1) * vy) / n
            lo, hi, width = -1.0, 2.0, 1024
            strip = Image.new("RGBA", (width, 3))
            row = self._lut(stops, lo, hi, width)
            strip.putdata(row * 3)
            k = width / (hi - lo)
            # source x = (t - lo) * k ; the half pixel of the layer is already in `to_unit`
            coeffs = (ta * k, tb * k, (tc - lo) * k, 0, 0, 1.5)
            return self._sample(strip, size, coeffs)
        cx, cy = float(node.get("cx", 0.5)), float(node.get("cy", 0.5))
        r = float(node.get("r", 0.5))
        # source image: value v is 2 px from the centre, so t = d / r maps (u - cx) / r * 256 px
        src = _radial()
        s = 256 / r
        coeffs = (a * s, c * s, (e - cx) * s + 384, b * s, d * s, (f - cy) * s + 384)
        lvl = self._sample(src, size, coeffs)
        lut = self._lut(stops, 0.0, 2.0, 256)
        chans = [lvl.point([c[i] for c in lut]) for i in range(4)]
        return Image.merge("RGBA", chans)

    @staticmethod
    def _sample(src, size, coeffs):
        """src sampled through an affine map: a big layer at a quarter of its
        size, then stretched (a gradient is smooth)."""
        f = 4 if min(size) >= 64 else 1
        small = (-(-size[0] // f), -(-size[1] // f))
        a, b, c, d, e, g = coeffs
        out = src.transform(small, Image.AFFINE, (a * f, b * f, c + (a + b) * (f - 1) / 2,
                                                  d * f, e * f, g + (d + e) * (f - 1) / 2), Image.BILINEAR)
        return out if f == 1 else out.resize(size, Image.BILINEAR)

    def pattern(self, node, size, origin, ctm):
        """Tile the pattern's content over this layer (userSpaceOnUse, no rotation):
        the tile is drawn once and laid at each repeat's own rounded pixel."""
        pw, ph = float(node.get("width")), float(node.get("height"))
        sx, sy = ctm[0], ctm[3]
        tile = _Raster(self.svg, (math.ceil(pw * sx) + 1, math.ceil(ph * sy) + 1),
                       (self.kx, self.ky), (0, 0), self.skip, self.hook, {}, {})
        tile.base = (sx, 0, 0, sy, 0, 0)
        for child in node:
            tile.node(child, tile.base, {"fill": "#000000"})
        layer = Image.new("RGBA", size, (0, 0, 0, 0))
        i0 = math.floor((origin[0] - ctm[4]) / (pw * sx))
        i1 = math.ceil((origin[0] + size[0] - ctm[4]) / (pw * sx))
        j0 = math.floor((origin[1] - ctm[5]) / (ph * sy))
        j1 = math.ceil((origin[1] + size[1] - ctm[5]) / (ph * sy))
        for i in range(i0, i1):
            x = round(ctm[4] + i * pw * sx) - origin[0]
            for j in range(j0, j1):
                y = round(ctm[5] + j * ph * sy) - origin[1]
                layer.alpha_composite(tile.img, (max(x, 0), max(y, 0)),
                                      (max(-x, 0), max(-y, 0))) if x < size[0] and y < size[1] else None
        return layer

    # -- text -----------------------------------------------------------------

    def text(self, node, ctm, style):
        fill = parse_paint(style.get("fill", "#000000"))
        if self.hook and fill:
            fill = self.hook(node, "fill", fill)
        if not fill or not node.text:
            return
        size = float(style.get("font-size", 16))
        scale = math.sqrt(abs(ctm[0] * ctm[3] - ctm[1] * ctm[2]))
        px = size * scale
        weight = str(style.get("font-weight", "400"))
        bold = weight == "bold" or (weight.isdigit() and int(weight) >= 600)
        font = ART.font(px, bold)
        spacing = float(style.get("letter-spacing", 0)) * scale
        text = node.text
        # Fonts lack the small square (U+25AA) the legends use: it is drawn.
        def adv(ch):
            return 0.62 * px if ch == "\u25aa" else font.getlength(ch)

        advance = sum(adv(ch) for ch in text) + spacing * (len(text) - 1)
        anchor = style.get("text-anchor", "start")
        x, y = apply(ctm, float(node.get("x", 0)), float(node.get("y", 0)))
        x -= {"start": 0, "middle": advance / 2, "end": advance}[anchor]
        pad = int(px) + 2
        box = self._canvas_box([(x - pad, y - pad), (x + advance + pad, y + pad)], 0)
        if not box:
            return
        mask = Image.new("L", (box[2] - box[0], box[3] - box[1]), 0)
        d = ImageDraw.Draw(mask)
        gx = x - box[0]
        for ch in text:
            if ch == "\u25aa":
                side = 0.4 * px
                d.rectangle((gx + 0.1 * px, y - box[1] - 0.62 * px, gx + 0.1 * px + side,
                             y - box[1] - 0.62 * px + side), fill=255)
            else:
                d.text((gx, y - box[1]), ch, font=font, fill=255, anchor="ls")
            gx += adv(ch) + spacing
        if style.get("font-style") == "italic":
            base = y - box[1]
            mask = mask.transform(mask.size, Image.AFFINE, (1, 0.2, -0.2 * base, 0, 1, 0), Image.BICUBIC)
        opacity = float(node.get("opacity", 1)) * float(node.get("fill-opacity", 1))
        self.paint(fill, mask, box[:2], opacity, (x, y - size * scale, x + advance, y), (1, 0, 0, 1, 0, 0), node)


@lru_cache(maxsize=None)
def _fade(opacity):
    return [round(v * opacity) for v in range(256)]


_RADIAL = None


def _radial():
    """A 768 px square whose pixel value v is 2 v pixels from the centre."""
    global _RADIAL
    if _RADIAL is None:
        img = Image.new("L", (768, 768), 192)
        d = ImageDraw.Draw(img)
        for v in range(191, -1, -1):
            r = 2 * v + 1
            d.ellipse((384 - r, 384 - r, 384 + r, 384 + r), fill=v)
        _RADIAL = img
    return _RADIAL
