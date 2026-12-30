# SPDX-License-Identifier: GPL-2.0-or-later
"""The drawing of the battle mixers (the DJM-S models), for a console face
whose `art` is "battle_art.BattleArt". What it adds to console_art.py's words:

  print style   "ink:WxH": the text's ink fills W by H mm, whatever the cut it
                is printed in on the unit; "dark" for print on a pale label;
                "◀", "▶", "-∞", "↻" and a plus are drawn. "broad" stretches the
                letters, which otherwise are spaced out. "label:WxH" a pale
                label ("slate" a grey green one, "white" a bright one) and
                "outline:WxH" a printed outline, under the text or alone; "dim"
                and "silver" for the greyer prints and "bold" for the heavy cut
  plates        jet (smooth gloss black), grained (the lower panel's matte
                black), speckled (the same with flecks of light), case (the
                chassis's own grey), inset (gloss black let into the case),
                housing (the raised pod round the screen), island (a flat
                raised part in a thin line), starry and dusted (gloss and
                matte black with more glitter), dots (starry under a printed
                grid of dots), pane (plain black in a thin line), red window
                (a window in the enamel), link (the bar between a pair of
                keys). A shape is a plate laid over the
                panel, its corners clockwise from the top left, its foot a step
  keys          `pane` a dark window in a frame that lights, `slab` a black
                bevelled key without a light, `block` a greyer one, `pad` a
                performance pad, `paddle` an effect lever in its metal frame,
                the bar across it its lamp, `lever` one in a thin bright line,
                `framed` a pane whose light is paler inward, `split` that with
                a name above and one below a line across it, `barred` a slab
                with a lamp bar in it and `capsule` a round-ended one, `cap` a
                small pad with its name. Their `legend` "ink:WxH,..." fits each
                line of the label as the print style does, "plate:WxH" puts
                that on a pale plate.
  knobs         `battle` a fluted black cap in a smooth skirt, `battle grey`
                and `battle pale`, whose cap is smaller, `battle metal` and
                `battle steel` with turned tops, `battle bright` all silver,
                `battle collar` in a deep collar, `battle black` a blacker
                one, `battle ring` that in a white ring and `battle small` one
                with a small cap, `battle spun` a small one with a turned top,
                `battle iron` a black one with a dark turned top; a `selector` is their switch, a `broad
                selector` one with a wider bar. Their `marks`: "dots:r" and
                "ends:r0-r1" and "middle:r0-r1", in mm from the centre, in
                black with "dark"; "arc:r" two arcs that widen, red with
                "red", "band:r" two of one width, and "but:6-8" for the dots
                of ten left out
  faders        `silver` a silver cap, `bright silver` a brighter one,
                `graphite` a dark one, `slate` a small dark one; their first
                and last lines are the bright ones
  switches      a `switch` whose `legend` is "winged" has a bridge between
                two hollows for its thumb, a "nub" a small block in a dish
  encoder       `battle`
  leds          a circle more than 5 mm in radius is a ring of light `halo`
                units wide round the knob in it
"""

import dataclasses
import math
import random

from PIL import Image, ImageChops, ImageDraw

from app import face as F, painter as ART
from app.console_art import ConsoleArt, _colour, _turned_disc
from app.painter import Painter

MM = F.UNITS_PER_MM
FLUTES = 12

# A knob's greys, each at its upper left, across its middle and at its lower
# right: the skirt and the wall of its cap; then the cap's top and its rim, and
# how far the wall and the top reach of its radius.
KNOBS = {
    "battle": ((152, 58, 28), (64, 11, 2), 86, 104, 0.83, 0.685),
    "battle collar": ((150, 60, 29), (70, 13, 2), 78, 94, 0.83, 0.685),
    "battle black": ((112, 48, 24), (84, 8, 2), 63, 78, 0.85, 0.74),
    "battle ring": ((246, 220, 150), (84, 8, 2), 63, 78, 0.85, 0.74),
    "battle small": ((80, 34, 20), (74, 10, 4), 42, 58, 0.7, 0.58),
    "battle grey": ((226, 158, 46), (168, 48, 22), 171, 204, 0.83, 0.685),
    "battle pale": ((214, 156, 84), (186, 126, 66), 164, 200, 0.64, 0.545),
}
METAL = "battle metal"
IRON = "battle iron"
SPUN = "battle spun"
# Where a knob's white line starts and ends, and its width, of its radius.
POINTERS = {
    "selector": (0.12, 1.0, 0.13),
    "broad selector": (0.0, 1.0, 0.13),
    METAL: (0.0, 0.94, 0.15),
    IRON: (0.0, 0.96, 0.13),
    "battle steel": (0.0, 0.96, 0.15),
    "battle bright": (0.0, 1.02, 0.15),
    SPUN: (0.02, 0.82, 0.16),
    "battle pale": (0.0, 0.8, 0.12),
    "battle small": (0.0, 0.76, 0.12),
}
# What turned metal shows of its surroundings, clockwise from the top.
METAL_TOP = (226, 236, 178, 128, 138, 206, 176, 238, 252, 244, 214, 236, 168, 150, 196, 124, 112, 152, 134, 176, 240, 246)
SPUN_TOP = (70, 34, 40, 36, 30, 34, 29, 24, 40, 96, 186, 170, 96, 40, 42, 36, 20, 24, 44, 84, 156, 148)

PANELS = {                              # base, the light over it, its grain
    "jet": ((7, 5, 6), 8, 0),
    "grained": ((11, 11, 11), 40, 2),
    "speckled": ((8, 8, 8), 30, 1),
    "case": ((30, 30, 31), 30, 1),
    "enamel": ((199, 27, 8), 12, 2),
    "hide": ((14, 14, 14), 44, 3),
    "starry": ((10, 10, 11), 26, 1),
    "dusted": ((19, 19, 20), 34, 2),
    "dots": ((10, 10, 11), 26, 1),
}
# The glitter in those that have it: flecks to a square unit, their greys.
FLECKS = {"speckled": (0.7, 24, 96), "starry": (0.8, 26, 150), "dusted": (0.7, 34, 120), "dots": (0.8, 26, 150)}
FLAT = ("starry", "dots")               # print on the panel, without a step at its foot
DOT_PITCH = 1.1                         # mm, of a printed ground's dots
INKS = {"red print": (203, 28, 10), "black print": (25, 24, 24), "label print": (134, 134, 134),
        "white print": (238, 238, 240)}
# A fader cap's greys along its travel: its sides, the slopes at its head and
# foot, the flats above and below the line, the edge that catches the light and
# the seam over the line.
CAPS = {
    "silver": ((66, 46), (86, 104), (98, 24), (146, 164), (140, 152), 236, (112, 128)),
    "bright silver": ((96, 70), (150, 150), (124, 52), (188, 202), (178, 190), 250, (140, 156)),
    "graphite": ((30, 18), (30, 40), (27, 15), (72, 58), (62, 48), 116, (22, 26)),
}
SLATE = (124, 135, 132)
UNLIT = ((88, 88, 91), (54, 54, 57))    # a key's frame without its light, top and foot
UNLIT_INK = (128, 128, 131)             # its name, which the light shines through


def _pair(text):
    return tuple(float(v) for v in text.split("x"))


def _span(text):
    return tuple(float(v) * MM for v in text.split("-"))


class BattleArt(ConsoleArt):

    SOURCES = (*ConsoleArt.SOURCES, __file__)
    HOLE_EDGE = (50, 50, 51)            # the line of light round a key's gap
    LABEL = (186, 184, 184)             # the pale plate behind a second name
    SLOT_EDGE = (42, 42, 43)            # the edge of a fader's slot
    SLOT_HALF = 1.7                     # mm from the middle of a big fader's slot to its edge
    TICKS_FROM = 0                      # mm from there to its scale; 0 when that starts at the slot
    TICKS_DARK = False                  # printed in black
    HOLE_SHIFT = 0                      # how far that lies to the right and below
    PAD_GAP = 0.4                       # mm of it round a pad
    PAD_EDGE = ((0, 0, 0), 0.18)        # what a pad's edge mixes with, and how much
    PAD_OFF = (104, 124, 144)           # its greys without its light: edge, middle, line
    FRAME_OFF = (44, 44, 46), (62, 62, 64), (84, 84, 87)    # a framed key's, inward
    PAD_RIM = 0.16                      # how much white is in the line round its top
    PAD_LIGHT = 0.24                    # how much white is in its light's middle
    SMALL_CAP = ((96, 66), (56, 62), (50, 68))      # a small fader cap's three slopes
    SCALE_LINE = 0.68                   # mm, a knob scale's lines
    MIDDLE_LINE = 0                     # that at its middle, where it is wider
    SCREW_CROSS = 0.28
    MINUS = (0.46, 0.8)                 # where the minus of "-∞" ends and the sign after it starts
    STEM = 0                            # how much heavier than its cut the print is

    # -- light ------------------------------------------------------------------

    @staticmethod
    def _slant(p, cx, cy, r, levels):
        """A disc shaded from its upper left to its lower right."""
        lit, middle, dark = levels
        curve = [round(lit + (middle - lit) * v / 110) if v < 110 else round(middle + (dark - middle) * (v - 110) / 145)
                 for v in range(256)]

        def fill(w, h):
            side = round(math.hypot(w, h))
            ramp = Image.linear_gradient("L").resize((side, side)).rotate(45, Image.BICUBIC)
            left, top = (side - w) // 2, (side - h) // 2
            grey = ramp.crop((left, top, left + w, top + h)).point(curve)
            return Image.merge("RGB", [grey] * 3).convert("RGBA")
        p._paste(fill, (cx - r, cy - r, cx + r, cy + r), ellipse=True)

    @staticmethod
    def _brighter(color, white):
        """A light's colour where it is strongest."""
        return ART._mix(tuple(min(255, round(v * 1.26)) for v in color), (255, 255, 255), white)

    @staticmethod
    def _inset(box, across, down=None):
        down = across if down is None else down
        return box[0] + across, box[1] + down, box[2] - across, box[3] - down

    # -- print ------------------------------------------------------------------

    def _infinity(self, p, cx, cy, w, h, ink):
        """"-∞" in one even stroke."""
        stroke = h * 0.15
        p.rrect((cx - w / 2, cy - stroke / 2, cx - w / 2 + h * self.MINUS[0], cy + stroke / 2), 0, fill=ink)
        far = cx + w / 2 - stroke / 2
        half = (far - (cx - w / 2 + h * self.MINUS[1] + stroke / 2)) / 2
        loop = []
        for i in range(73):
            a = math.radians(i * 5)
            d = 1 + math.sin(a) ** 2
            loop.append((far - half + half * math.cos(a) / d, cy + (h - stroke) * 1.414 * math.sin(a) * math.cos(a) / d))
        p.line(loop, ink, stroke)
        for x, y in loop:
            p.circle(x, y, stroke / 2, fill=ink)

    @staticmethod
    def _round_arrows(p, cx, cy, w, h, ink):
        """Two arrows after each other round a square."""
        stroke, bend = h * 0.14, h * 0.2
        across, up = w / 2 - stroke / 2, h * 0.34 - stroke / 2
        for way in (1, -1):
            curve = [(bend * (1 - math.cos(i * math.pi / 16)), bend * (1 - math.sin(i * math.pi / 16))) for i in range(9)]
            path = [(-across, h * 0.12), *((x - across, y - up) for x, y in curve), (across * 0.35, -up)]
            p.line([(cx + way * x, cy + way * y) for x, y in path], ink, stroke)
            p.d.polygon([p.p(cx + way * x, cy + way * y) for x, y in
                         ((across * 0.8, -up), (across * 0.15, -up - h * 0.17), (across * 0.15, -up + h * 0.17))], fill=ink)

    def _ink_text(self, p, cx, cy, text, w, h, ink, broad=False, bold=False):
        """`text` with its ink filling w by h units round (cx, cy)."""
        if text in "◀▶":
            tip = -w / 2 if text == "◀" else w / 2
            p.d.polygon([p.p(cx + tip, cy), p.p(cx - tip, cy - h / 2), p.p(cx - tip, cy + h / 2)], fill=ink)
            return
        if text == "-∞":
            self._infinity(p, cx, cy, w, h, ink)
            return
        if text == "↻":
            self._round_arrows(p, cx, cy, w, h, ink)
            return
        if text[0] == "+" and len(text) > 1:
            # Its bars are as heavy as the figures', and wider than the cut's own.
            wide, stem, left = h * 0.86, h * 0.145, cx - w / 2
            p.rrect((left, cy - stem / 2, left + wide, cy + stem / 2), 0, fill=ink)
            p.rrect((left + (wide - stem) / 2, cy - wide / 2, left + (wide + stem) / 2, cy + wide / 2), 0, fill=ink)
            rest = w - wide - h * 0.26
            self._ink_text(p, cx + w / 2 - rest / 2, cy, text[1:], rest, h, ink)
            return
        # Drawn at about its size and then fitted, so its stems keep their weight.
        size = h * 1.38
        own = p.width(text, size, bold)
        gap = 0 if broad or len(text) < 2 else max(0.0, w / 1.03 - own) / (len(text) - 1)
        room = (own + gap * len(text)) / 2 + size
        layer = Painter((-room, -size, room, size), p.scale, p.narrow)
        at = -(own + gap * (len(text) - 1)) / 2
        for ch in text if gap else (text,):
            wide = p.width(ch, size, bold)
            for shift in (0, self.STEM * size) if self.STEM and not bold else (0,):
                layer.text(at + wide / 2 + shift, 0, ch, size, (255, 255, 255), bold=bold)
            at += wide + gap
        mask = layer.img.getchannel("A")
        mask = mask.crop(mask.getbbox())
        x0, y0, x1, y1 = p.b((cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2))
        mask = mask.resize((max(1, round(x1 - x0)), max(1, round(y1 - y0))), Image.LANCZOS)
        p.img.paste(Image.new("RGBA", mask.size, (*ink, 255)), (round(x0), round(y0)), mask)

    def _label(self, p, x, y, text, size, style):
        words = dict((w.split(":") + [""])[:2] for w in style.split())
        for name in ("label", "outline"):
            if name in words:
                w, h = (v * MM / 2 for v in _pair(words[name]))
                box = (x - w, y - h, x + w, y + h)
                if name == "label":
                    tint = SLATE if "slate" in words else (232, 232, 234) if "white" in words else self.LABEL
                    p.rrect(box, 0.9 if tint == self.LABEL else 0.4, fill=tint)
                else:
                    p.rrect(box, h * 0.6, outline=self.ink_dim if "dim" in words else self.ink, width=0.3 * MM)
        if not text:
            return
        if "ink" not in words:
            super()._label(p, x, y, text, size, style)
            return
        w, h = _pair(words["ink"])
        ink = (17, 17, 18) if "dark" in words else self.ink_dim if "dim" in words else self.ink
        if "silver" in words:
            ink = (196, 196, 197)
        if "red" in words:
            ink = INKS["red print"]
        self._ink_text(p, x, y, text, w * MM, h * MM, ink, "broad" in words, "bold" in words)

    def _legend(self, p, key, cx, cy, lit, dark=False):
        if not key.label:
            return
        kind, _, sizes = key.legend.partition(":")
        if kind not in ("ink", "plate"):
            super()._legend(p, key, cx, cy, lit)
            return
        ink = (17, 17, 18) if dark else UNLIT_INK if key.kind in ("pane", "framed") else self.ink
        if lit and not dark:
            ink = ART._mix(key.color, (255, 255, 255), 0.28) if key.kind == "framed" else self._brighter(key.color, 0.06)
        lines, sizes = key.label.split("\n"), [_pair(s) for s in sizes.split(",")]
        if kind == "plate":
            w, h = (v * MM / 2 for v in sizes.pop(0))
            p.rrect((cx - w, cy - h, cx + w, cy + h), 0.8, fill=self.LABEL)
            ink = (17, 17, 18)
        gap = 0.45 * sizes[0][1] * MM
        top = cy - (sum(h for _, h in sizes) * MM + gap * (len(sizes) - 1)) / 2
        for text, (w, h) in zip(lines, sizes):
            self._ink_text(p, cx, top + h * MM / 2, text, w * MM, h * MM, ink, bold=lit and key.kind == "framed")
            top += h * MM + gap

    # -- plates -----------------------------------------------------------------

    def _plate(self, p, box, material, radius, light=()):
        if material in PANELS:
            base, peak, grain = PANELS[material]
            p.lit(box, base, peak, light or self.light, radius=radius, grain=grain)
            if material in FLECKS:
                self._flecks(p, box, *FLECKS[material])
            if material == "dots":
                self._ground_dots(p, box)
        elif material == "inset":
            p.rrect(self._inset(box, -0.75 * MM), radius + 1, fill=(3, 3, 4))
            p.rrect(self._inset(box, -0.25 * MM), radius, fill=(92, 92, 94))
            self._plate(p, box, "jet", radius, light)
        elif material == "island":
            p.rrect(self._inset(box, -0.4 * MM), radius + 1.2, fill=(3, 3, 4))
            p.rrect(self._inset(box, -0.2 * MM), radius + 0.6, fill=(112, 112, 113))
            p.gradient(box, (34, 34, 35), (30, 30, 31), radius=radius)
        elif material == "pane":
            p.rrect(self._inset(box, -0.18 * MM), radius + 0.4, fill=(104, 104, 106))
            p.rrect(box, radius, fill=(6, 6, 7))
        elif material == "red window":
            p.rrect(self._inset(box, -0.12 * MM), radius + 0.4, fill=(232, 120, 104))
            p.rrect((box[0], box[1], box[2] - 0.1 * MM, box[3] - 0.1 * MM), radius, fill=(120, 14, 6))
            p.rrect(self._inset(box, 0.2 * MM), radius, fill=(192, 25, 7))
        elif material == "housing":
            self._housing(p, box, radius)
        elif material == "link":
            x0, y0, x1, y1 = box
            p.rrect(box, 0, fill=(2, 2, 3))
            inner = (x0 + 0.6, y0 + 1.8, x1 - 0.6, y1 - 1.8)
            foot = y1 - (y1 - y0) * 0.24
            p.gradient(inner, (26, 26, 27), (26, 26, 27))
            p.gradient((inner[0], (y0 + y1) / 2 - 2, inner[2], foot), (26, 26, 27), (86, 86, 87))
            p.gradient((inner[0], foot, inner[2], inner[3]), (86, 86, 87), (30, 30, 31))
        else:
            super()._plate(p, box, material, radius, light)

    @staticmethod
    def _flecks(p, box, share, dark, bright):
        """The glitter in the paint: a fleck to each few square millimetres,
        always the same ones, few of them bright."""
        x0, y0, x1, y1 = box
        some = random.Random(9)
        for _ in range(round((x1 - x0) * (y1 - y0) * share)):
            x, y = some.uniform(x0 + 1, x1 - 1), some.uniform(y0 + 1, y1 - 1)
            grey, r = round(dark + bright * some.random() ** 4), some.uniform(0.1, 0.2)
            p.rrect((x - r, y - r, x + r, y + r), 0, fill=(grey, grey, grey + 1))

    def _ground_dots(self, p, box):
        """A printed grid of dots, the same one wherever its box begins."""
        x0, y0, x1, y1 = box
        pitch, middle = DOT_PITCH * MM, self.face.size[0] / 2
        for j in range(math.ceil(y0 / pitch), math.floor(y1 / pitch) + 1):
            for i in range(math.ceil((x0 - middle) / pitch), math.floor((x1 - middle) / pitch) + 1):
                p.circle(middle + i * pitch, j * pitch, 0.19 * MM, fill=(150, 150, 151))

    def _shape(self, p, outline, material):
        if material in INKS:
            p.d.polygon([p.p(*at) for at in outline], fill=INKS[material])
            return
        xs, ys = zip(*outline)
        layer = Painter((0, 0) + self.face.size, self.scale, self.narrow)
        self._plate(layer, (min(xs), min(ys), max(xs), max(ys)), material, 0)
        mask = Image.new("L", layer.img.size, 0)
        ImageDraw.Draw(mask).polygon([layer.p(*at) for at in outline], fill=255)
        p.img.paste(layer.img, (0, 0), ImageChops.multiply(mask, layer.img.getchannel("A")))
        for (x0, y0), (x1, y1) in zip(outline, outline[1:]):
            if x1 < x0 and material not in FLAT:
                p.line([(x0, y0), (x1, y1)], (1, 1, 2), 1.2)
                p.line([(x0, y0 + 0.9), (x1, y1 + 0.9)], (40, 40, 41), 0.7)

    def _housing(self, p, box, radius):
        """The pod the screen stands in: walls that slope up at both sides to
        a flat top, the left one towards the light."""
        x0, y0, x1, y1 = box
        wall = 7.6 * MM
        for grow, ink in ((1.8, (44, 44, 45)), (1, (2, 2, 3))):
            p.rrect((x0 - grow, y0, x1 + grow, y1 + grow), radius + grow, fill=ink)
            p.rrect((x0 - grow, y0 - 0.6, x1 + grow, y0 + 3 * radius), 0, fill=ink)
        body = (x0, y0 - radius, x1, y1)

        def square(q, inks):
            """The pod's outline filled: rounded at its foot only."""
            layer = Painter(box, q.scale, q.narrow)
            layer.gradient(body, *inks, radius=radius)
            return layer
        layer = square(p, ((30, 30, 31), (17, 17, 18)))
        p.img.alpha_composite(layer.img, tuple(round(v) for v in p.p(x0, y0)))

        def side(edge, foot, inks):
            layer = square(p, inks)
            mask = Image.new("L", layer.img.size, 0)
            ImageDraw.Draw(mask).polygon([layer.p(edge, y0), layer.p(foot, y0 + 1.8 * MM), layer.p(foot, y1), layer.p(edge, y1)],
                                         fill=255)
            layer.img.putalpha(ImageChops.multiply(mask, layer.img.getchannel("A")))
            p.img.alpha_composite(layer.img, tuple(round(v) for v in p.p(x0, y0)))
        side(x0, x0 + wall, ((104, 104, 106), (24, 24, 25)))
        side(x1, x1 - wall, ((22, 22, 23), (38, 38, 39)))
        p.gradient((x0 + wall, y0 + 1.8 * MM, x1 - wall, y0 + 29.6 * MM), (24, 24, 25), (29, 29, 30))
        p.line([(x0, y0 + 0.5), (x1, y0 + 0.5)], (74, 74, 76), 0.8)

    def _sunk_screen(self, p, glass, reach):
        """The screen at the foot of a rounded bevel, its lower right corner
        towards the light; without a bevel, flat behind its window."""
        x0, y0, x1, y1 = glass
        if not any(reach):
            p.rrect(glass, 0.6, fill=(0, 0, 0), outline=(16, 16, 17), width=0.6)
            return
        left, top, right, bottom = reach
        outer = (x0 - left, y0 - top, x1 + right, y1 + bottom)
        p.rrect((outer[0] - 0.9, outer[1] - 0.9, outer[2] + 0.9, outer[3] + 0.9), 6.9, fill=(112, 112, 114))
        p.rrect(outer, 6, fill=(20, 20, 21))
        layer = Painter(outer, p.scale, p.narrow)
        self._slopes(layer, outer, glass, ((13, 13, 14), (22, 22, 23), (46, 46, 47), (58, 58, 59)))
        mask = Image.new("L", layer.img.size, 0)
        ImageDraw.Draw(mask).rounded_rectangle(layer.b(outer), radius=p.n(6), fill=255)
        p.img.paste(layer.img, tuple(round(v) for v in p.p(*outer[:2])), mask)
        p.rrect((x0 - 0.8, y0 - 0.8, x1 + 0.8, y1 + 0.8), 0.6, fill=(34, 34, 35))
        p.rrect(glass, 0, fill=(2, 2, 3))

    # -- keys -------------------------------------------------------------------

    def _hole(self, p, box, radius):
        """The black gap a key moves in, its edge a thin line of light."""
        x0, y0, x1, y1 = box
        far = self.HOLE_SHIFT
        p.rrect((x0 - 0.5 + far, y0 - 0.5 + far, x1 + 0.5 + far, y1 + 0.5 + far), radius + 0.5, fill=self.HOLE_EDGE)
        p.rrect(box, radius, fill=(3, 3, 4))

    def _k_pane(self, p, key, lit, down):
        x0, y0, x1, y1 = key.box
        self._hole(p, key.box, 2.4)
        gap = 0.65 * MM if y1 - y0 > 8 * MM else 0.45 * MM
        frame = self._inset(key.box, gap)
        wide = 1.25 * MM
        if lit:
            light, deep = self._brighter(key.color, 0.05), ART._mix(key.color, (0, 0, 0), 0.12)
            p.glow(key.box, lambda d, c: d.rounded_rectangle(p.b(frame), radius=p.n(2), outline=c, width=p.w(wide)),
                   key.color, 1.4, 0.45)
            # Its lamp is behind the middle: the frame's ends are deeper.
            p.rrect(frame, 1.6, fill=deep)
            middle = (x0 + x1) / 2
            for i in range(12):
                half = (frame[2] - frame[0]) / 2 * (1 - (i / 12) ** 2 * 0.7)
                p.rrect((middle - half, frame[1] + 0.5, middle + half, frame[3] - 0.5), 1.2, fill=ART._mix(deep, light, (i + 1) / 12))
        else:
            p.gradient(frame, *UNLIT, radius=1.6)
        window = self._inset(frame, wide)
        p.rrect(self._inset(window, -0.5), 0.6, fill=ART._mix(key.color, (0, 0, 0), 0.72) if lit else (34, 34, 35))
        p.rrect(window, 0.3, fill=(6, 6, 7) if down else (18, 18, 19))
        self._legend(p, key, (x0 + x1) / 2, (y0 + y1) / 2, lit)

    def _k_framed(self, p, key, lit, down):
        x0, y0, x1, y1 = key.box
        self._hole(p, key.box, 2.4)
        frame = self._inset(key.box, 0.25 * MM)
        window = self._inset(key.box, 1.7 * MM)
        if lit:
            p.glow(key.box, lambda d, c: d.rounded_rectangle(p.b(frame), radius=p.n(2), outline=c, width=p.w(MM)), key.color, 1.4, 0.45)
            shades = [ART._mix(key.color, to, by) for to, by in (((0, 0, 0), 0.42), ((0, 0, 0), 0.04), ((255, 255, 255), 0.3))]
        else:
            shades = self.FRAME_OFF
        for i in range(9):
            near = i / 8
            shade = ART._mix(*shades[:2], near * 2.5) if near < 0.4 else ART._mix(*shades[1:], (near - 0.4) / 0.6)
            p.rrect(self._inset(frame, 1.1 * near * MM), 2 - 1.2 * near, fill=shade)
        p.rrect(window, 0.3, fill=(6, 6, 7) if down else (18, 18, 19))
        self._legend(p, key, (x0 + x1) / 2, (y0 + y1) / 2, lit)

    def _k_split(self, p, key, lit, down):
        """A framed key with a line across its window and a name on either
        side of it."""
        upper, _, lower = key.label.partition("\n")
        sizes = key.legend.partition(":")[2].split(",")
        cx, cy = (key.box[0] + key.box[2]) / 2, (key.box[1] + key.box[3]) / 2
        self._k_framed(p, dataclasses.replace(key, label=""), lit, down)
        ink = ART._mix(key.color, (255, 255, 255), 0.6) if lit else (74, 74, 77)
        p.rrect((key.box[0] + 1.7 * MM, cy - 0.2 * MM, key.box[2] - 1.7 * MM, cy + 0.2 * MM), 0, fill=ink)
        for text, size, y in ((upper, sizes[0], cy - 2.83 * MM), (lower, sizes[1], cy + 2.83 * MM)):
            w, h = _pair(size)
            self._ink_text(p, cx, y, text, w * MM, h * MM, ART._mix(key.color, (255, 255, 255), 0.8) if lit else UNLIT_INK)

    def _k_barred(self, p, key, lit, down):
        self._k_slab(p, key, lit, down)
        self._lamp_bar(p, key, lit, 3.3 * MM, 0.55 * MM)

    def _k_capsule(self, p, key, lit, down):
        x0, y0, x1, y1 = key.box
        r = (y1 - y0) / 2
        self._hole(p, key.box, r)
        p.gradient(self._inset(key.box, 0.5 * MM), (74, 74, 75), (24, 24, 25), radius=r - 0.5 * MM)
        p.rrect(self._inset(key.box, 1.0 * MM), r - MM, fill=(30, 30, 31) if down else (42, 42, 43))
        self._lamp_bar(p, key, lit, 2.1 * MM, 0.55 * MM)

    def _lamp_bar(self, p, key, lit, half, r):
        cx, cy = (key.box[0] + key.box[2]) / 2, (key.box[1] + key.box[3]) / 2
        bar = (cx - half, cy - r, cx + half, cy + r)
        p.rrect(self._inset(bar, -0.5), r + 0.5, fill=(8, 8, 9))
        if lit:
            p.glow(bar, lambda d, c: d.rounded_rectangle(p.b(bar), radius=p.n(r), fill=c), key.color, 1.6, 0.6, over=True)
        p.rrect(bar, r, fill=key.color if lit else (70, 70, 73))
        for i in range(6 if lit else 0):
            reach = half * (1 - 0.14 * i)
            p.rrect((cx - reach, cy - r * 0.8, cx + reach, cy + r * 0.8), r * 0.8,
                    fill=ART._mix(key.color, self._brighter(key.color, 0.12), (i + 1) / 6))

    def _k_cap(self, p, key, lit, down):
        self._k_pad(p, key, lit, down, 8)
        self._legend(p, key, (key.box[0] + key.box[2]) / 2, (key.box[1] + key.box[3]) / 2, lit, dark=True)

    def _k_block(self, p, key, lit, down):
        self._k_slab(p, key, lit, down, 20)

    def _k_slab(self, p, key, lit, down, paler=0):
        self._hole(p, key.box, 2.4)
        cap = self._inset(key.box, 0.65 * MM)
        top = self._inset(cap, 0.75 * MM)
        p.rrect(cap, 1.4, fill=(20, 20, 21))
        self._slopes(p, self._inset(cap, 0.3), top, ((86, 86, 88), (52, 52, 53), (40, 40, 41), (22, 22, 23)))
        head, foot = (26, 30) if down else (42, 38)
        p.gradient(top, (head + paler,) * 3, (foot + paler,) * 3, radius=0.4)
        self._legend(p, key, (key.box[0] + key.box[2]) / 2, (key.box[1] + key.box[3]) / 2, False)

    def _k_pad(self, p, key, lit, down, paler=0):
        """A translucent pad, brightest over its light; milky without it."""
        x0, y0, x1, y1 = key.box
        self._hole(p, key.box, 3)
        pad = self._inset(key.box, self.PAD_GAP * MM)
        if lit:
            edge, middle = ART._mix(key.color, (0, 0, 0), 0.03), self._brighter(key.color, self.PAD_LIGHT)
            rim = ART._mix(key.color, (255, 255, 255), self.PAD_RIM)
        else:
            edge, middle, rim = ((v + paler, v + paler, v + 2 + paler) for v in self.PAD_OFF)
        if down:
            edge, middle = ART._mix(edge, (0, 0, 0), 0.25), ART._mix(middle, (0, 0, 0), 0.2)

        def fill(w, h):
            spot = Image.radial_gradient("L").resize((w, h), Image.BICUBIC).point(lambda v: min(255, round(v * 1.12)))
            return Image.composite(Image.new("RGB", (w, h), edge), Image.new("RGB", (w, h), middle), spot).convert("RGBA")
        # Its edge falls away from a flat top.
        p.rrect(pad, 2.2, fill=ART._mix(edge, *self.PAD_EDGE))
        p.rrect(self._inset(pad, 0.55 * MM), 1.6, fill=rim)
        p._paste(fill, self._inset(pad, 0.55 * MM + 0.5), 1.4)

    def _k_paddle(self, p, key, lit, down):
        """A lever in the well of a polished frame. Held, it is nearer the
        player."""
        box = key.box
        corner = 4 * MM
        p.rrect(self._inset(box, -0.6), corner + 0.6, fill=(2, 2, 3))
        # Polished metal: a bright rim, inside it the slopes down to the well,
        # those above and below it turned to the light.
        thin = key.kind == "lever"
        for inset, top, foot in (((0, 60, 84), (0.45, 236, 240), (0.8, 74, 70), (1.3, 30, 26)) if thin else
                                 ((0, 176, 150), (0.25, 250, 236), (1.15, 128, 160), (1.4, 30, 26))):
            step = self._inset(box, inset * MM)
            p.gradient(step, (top,) * 3, (foot,) * 3, radius=corner - inset * MM * 0.9)
        x0, y0, x1, y1 = well = self._inset(box, 2.95 * MM, 2.75 * MM)
        across = lambda y, d: ((x0 - d, y), (x1 + d, y))
        for near, far, inks in ((box[1] + 1.45 * MM, y0 - 0.3, (88, 46) if thin else (118, 84)),
                                (box[3] - 1.45 * MM, y1 + 0.3, (132, 84) if thin else (212, 150))):
            for i in range(9):
                y = near + (far - near) * i / 8
                p.line(across(y, 0.3 * MM * (1 - i / 8)), (round(inks[0] + (inks[1] - inks[0]) * i / 8),) * 3, 0.7)
        if not thin:
            p.line([(x1 + 1.35 * MM, y0), (x1 + 1.35 * MM, y0 + (y1 - y0) * 0.55)], (150, 150, 151), 0.8)
        p.rrect(well, 1, fill=(4, 4, 5))
        p.gradient(self._inset(well, 0.8), (17, 17, 18), (24, 24, 25), radius=0.6)
        p.gradient((x0 + 0.8, y0 + 0.8, x1 - 0.8, y0 + (y1 - y0) * 0.36), (12, 12, 13), (42, 42, 43))
        for side in () if thin else (x0 + 2.2, x1 - 2.2):
            p.line([(side, y0 + 3), (side, y1 - 3)], (46, 46, 47) if side < (x0 + x1) / 2 else (34, 34, 35), 0.7)
        cy = (box[1] + box[3]) / 2 + 1.25 * MM + (2.6 * MM if down else 0)
        lever = (x0 + 0.4, cy - 4.15 * MM, x1 - 0.4, cy + 4.15 * MM)
        p.rrect(self._inset(lever, -0.8), 3, fill=(1, 1, 2))
        p.gradient(lever, (30, 30, 31), (10, 10, 11), radius=2.6)
        ridge = self._inset(lever, 1.5 * MM, 1.2 * MM)
        p.gradient((ridge[0], ridge[1], ridge[2], cy), (92, 92, 93), (24, 24, 25), radius=0.5)
        p.gradient((ridge[0], cy, ridge[2], ridge[3]), (46, 46, 47), (32, 32, 33), radius=0.5)
        p.line([(ridge[0] + 1, ridge[1] + 1), (ridge[0] + 1, ridge[3] - 1)], (104, 104, 105), 0.9)
        self._light_bar(p, (lever[0] + 0.45 * MM, cy - 1.25 * MM, lever[2] - 0.45 * MM, cy + 1.25 * MM), key, lit)

    def _light_bar(self, p, bar, key, lit):
        """The light along a lever's edge."""
        if not lit:
            p.gradient(bar, (124, 124, 128), (88, 88, 92), radius=2.6)
            return
        p.glow(bar, lambda d, c: d.rounded_rectangle(p.b(bar), radius=p.n(2.6), fill=c), key.color, 2.4, 0.55, over=True)
        p.rrect(bar, 2.6, fill=ART._mix(key.color, (0, 0, 0), 0.12))
        for i in range(10):
            end = (1 - i / 10) * 4 * MM
            p.rrect((bar[0] + 4.4 * MM - end, bar[1], bar[2] - 4.4 * MM + end, bar[3]), 2.6,
                    fill=ART._mix(ART._mix(key.color, (0, 0, 0), 0.12), self._brighter(key.color, 0.04), (i + 1) / 10))

    def _k_lever(self, p, key, lit, down):
        self._k_paddle(p, key, lit, down)

    # -- knobs ------------------------------------------------------------------

    @staticmethod
    def _fluted(p, r, depth, turn, shade):
        """A disc with FLUTES hollows round its edge, one of them at the
        pointer; `shade` fills it."""
        layer = Painter((-r, -r, r, r), p.scale, p.narrow)
        shade(layer)
        edge = []
        for i in range(0, 360, 2):
            t = math.radians(i)
            at = r - depth * (0.5 + 0.5 * math.cos(FLUTES * t)) ** 1.3
            edge.append(layer.p(at * math.cos(t + turn), at * math.sin(t + turn)))
        mask = Image.new("L", layer.img.size, 0)
        ImageDraw.Draw(mask).polygon(edge, fill=255)
        layer.img.putalpha(ImageChops.multiply(mask, layer.img.getchannel("A")))
        x, y = p.p(-r, -r)
        p.img.alpha_composite(layer.img, (round(x), round(y)))

    def _battle_cap(self, p, r, kind, turn):
        if kind == IRON:
            p.circle(0, 0, r, fill=(4, 4, 5))
            self._fluted(p, r * 0.98, r * 0.09, turn, lambda q: self._slant(q, 0, 0, r, (84, 22, 6)))
            self._fluted(p, r * 0.86, r * 0.05, turn, lambda q: self._slant(q, 0, 0, r * 0.86, (96, 44, 22)))
            _turned_disc(p, 0, 0, r * 0.79, SPUN_TOP)
            return
        if kind == METAL:
            p.circle(0, 0, r, fill=(6, 6, 7))
            self._fluted(p, r * 0.98, r * 0.12, turn, lambda q: self._slant(q, 0, 0, r, (248, 120, 40)))
            self._slant(p, 0, 0, r * 0.83, (120, 40, 8))
            p.circle(0, 0, r * 0.79, fill=(206, 206, 207))
            _turned_disc(p, 0, 0, r * 0.77, METAL_TOP)
            return
        if kind == "battle bright":
            p.circle(0, 0, r + 0.2, fill=(6, 6, 7))
            self._fluted(p, r, r * 0.09, turn, lambda q: self._slant(q, 0, 0, r, (232, 132, 30)))
            self._fluted(p, r * 0.93, r * 0.07, turn, lambda q: self._slant(q, 0, 0, r * 0.93, (255, 150, 52)))
            self._slant(p, 0, 0, r * 0.81, (236, 170, 90))
            _turned_disc(p, 0, 0, r * 0.79, METAL_TOP)
            return
        if kind == "battle steel":
            self._fluted(p, r, r * 0.09, turn, lambda q: self._slant(q, 0, 0, r, (54, 9, 3)))
            self._fluted(p, r * 0.9, r * 0.09, turn, lambda q: self._slant(q, 0, 0, r * 0.9, (236, 104, 44)))
            self._slant(p, 0, 0, r * 0.78, (228, 160, 90))
            _turned_disc(p, 0, 0, r * 0.75, METAL_TOP)
            return
        if kind == SPUN:
            p.circle(0, 0, r + 0.3, fill=(6, 6, 7))
            self._slant(p, 0, 0, r, (72, 40, 18))
            self._slant(p, 0, 0, r * 0.95, (48, 27, 22))
            p.circle(0, 0, r * 0.68, fill=(10, 10, 11))
            self._fluted(p, r * 0.66, r * 0.07, turn, lambda q: self._slant(q, 0, 0, r * 0.66, (62, 14, 6)))
            _turned_disc(p, 0, 0, r * 0.55, SPUN_TOP)
            return
        skirt, wall, top, rim, wide, flat = KNOBS[kind]
        p.circle(0, 0, r + 0.3, fill=(5, 5, 6))
        self._slant(p, 0, 0, r, tuple(round(v * 1.12) for v in skirt))
        self._slant(p, 0, 0, r * 0.95, skirt)
        for share, depth, shade in ((wide, 0.05, wall), (flat + 0.025, 0.075, (rim, rim - 6, rim)), (flat, 0.075, (top,) * 3)):
            self._fluted(p, r * share, r * depth, turn, lambda q: self._slant(q, 0, 0, r * share, shade))

    def _selector_cap(self, p, r, turn, broad=False):
        """The input switch: a bar with a raised rib across a shallow dish."""
        p.circle(0, 0, r + 0.3, fill=(6, 6, 7))
        if broad:
            for share, shade in ((1, (84, 62, 36)), (0.95, (66, 44, 24)), (0.82, (8, 5, 6))):
                self._slant(p, 0, 0, r * share, shade)
        else:
            for share, shade in ((1, (150, 84, 48)), (0.93, (86, 58, 38)), (0.8, (30, 26, 40))):
                self._slant(p, 0, 0, r * share, shade)
        ux, uy = math.cos(turn), math.sin(turn)

        def bar(near, far, end, ink):
            side = [math.sqrt(max(0, end * end - v * v)) for v in (near * r, far * r)]
            p.d.polygon([p.p(u * ux - v * r * uy, u * uy + v * r * ux)
                         for u, v in ((-side[0], near), (side[0], near), (side[1], far), (-side[1], far))], fill=ink)
        if broad:
            for half, reach, ink in ((0.4, 0.75, 78), (0.375, 0.73, 56)):
                lean = math.asin(half / reach)
                p.d.polygon([p.p(r * reach * math.cos(turn + side + lean * i / 8), r * reach * math.sin(turn + side + lean * i / 8))
                             for side in (0, math.pi) for i in range(-8, 9)], fill=(ink, ink, ink + 1))
            return
        bar(-0.34, 0.34, r * 0.93, (8, 8, 9))
        bar(-0.3, 0.3, r * 0.93, (58, 58, 59))
        bar(-0.3, 0.24, r * 0.93, (112, 112, 113))
        bar(-0.24, 0.24, r * 0.91, (88, 88, 89))

    def _pointer(self, p, r, a, start, end, wide):
        # Rounded, so that a knob at its centre points straight up.
        ux, uy = round(math.cos(a), 6), round(math.sin(a), 6)
        for ink, width, drift in (((40, 40, 41), wide * 1.1, 0.35), ((244, 244, 245), wide, 0)):
            near, far = r * start, r * (end - wide / 2)
            p.line([(near * ux + drift, near * uy + drift), (far * ux + drift, far * uy + drift)], ink, r * width)
            for d in (near, far):
                p.circle(d * ux + drift, d * uy + drift, r * width / 2, fill=ink)

    def _battle_sprite(self, r, a, kind, turn=0.0):
        """One of these knobs pointing at angle `a`, or an endless one (None)
        turned `turn` radians."""
        p = self._cast(r)
        at = turn if a is None else a
        if kind.endswith("selector"):
            self._selector_cap(p, r, at, kind.startswith("broad"))
        else:
            self._battle_cap(p, r, kind, at)
        if a is not None:
            self._pointer(p, r, a, *POINTERS.get(kind, (0.02, 0.88, 0.135)))
        else:
            self._shadow(p, r, r * 0.08, r * 0.08, 0.35)
        return p.finish()

    @staticmethod
    def _ours(c):
        return c.kind.startswith("battle") or c.kind in ("selector", "broad selector")

    def knob_sprite(self, c, pos):
        if not self._ours(c):
            return super().knob_sprite(c, pos)
        # A switch points exactly at its stops.
        steps = (c.positions or self.KNOB_STEPS) - 1
        k = ("battle knob", c.at[2], c.kind, c.sweep, round(pos * steps), steps)
        if k not in self._sprites:
            self._sprites[k] = self._battle_sprite(c.at[2], self._knob_angle(round(pos * steps) / steps, c.sweep), c.kind)
        return self._placed(self._sprites[k], c.at[0], c.at[1])

    def encoder_sprite(self, c, phase, down):
        if not self._ours(c):
            return super().encoder_sprite(c, phase, down)
        turn = int(phase) % 4
        k = ("battle encoder", c.at[2], turn)
        if k not in self._sprites:
            self._sprites[k] = self._battle_sprite(c.at[2], None, c.kind, math.radians(turn * 90 / FLUTES))
        return self._placed(self._sprites[k], c.at[0], c.at[1])

    def _encoder_well(self, p, c):
        if not self._ours(c):
            super()._encoder_well(p, c)

    def _knob_scale(self, p, c):
        if not self._ours(c):
            super()._knob_scale(p, c)
            return
        cx, cy, r = c.at
        # The knob's shadow falls under the print.
        self._shadow(p, r, *self._fall(r, c.kind), (cx, cy), over=True)
        if c.kind == "battle collar":
            self._slant(p, cx, cy, r * 1.15, (22, 88, 30))
            p.circle(cx, cy, r * 1.1, fill=(3, 3, 4))
        words = dict((w.split(":") + [""])[:2] for w in c.marks.split())

        ink = INKS["black print"] if "dark" in words else self.ink

        def at(share, d):
            a = self._knob_angle(share, c.sweep)
            return cx + d * math.cos(a), cy + d * math.sin(a)
        for i in range(1, 10):
            if "dots" in words and str(i) not in words.get("but", "").split("-") and (i != 5 or "middle" not in words):
                p.circle(*at(i / 10, float(words["dots"]) * MM), 0.54 * MM, fill=ink)
        for name, shares in (("ends", (0, 1)), ("middle", (0.5,))):
            for share in shares if name in words else ():
                p.line([at(share, d) for d in _span(words[name])], ink,
                       (self.MIDDLE_LINE if name == "middle" and self.MIDDLE_LINE else
                        0.56 if c.kind in (SPUN, "battle small") else self.SCALE_LINE) * MM)
        if "band" in words:
            out = (float(words["band"]) - 0.4) * MM
            for side in (-1, 1):
                p.line([(cx + out * math.sin(math.radians(side * a)), cy - out * math.cos(math.radians(a)))
                        for a in (2.4 + i * 147.6 / 48 for i in range(49))], ink, 0.8 * MM)
        if "arc" in words:
            self._filter_arcs(p, cx, cy, float(words["arc"]) * MM, INKS["red print"] if "red" in words else ink)

    @staticmethod
    def _filter_arcs(p, cx, cy, out, ink):
        """Two arcs from the top that widen inward to the end stops."""
        for side in (-1, 1):
            edge, inner = [], []
            for i in range(49):
                a = math.radians(-90 + side * (3 + i * 142 / 48))
                wide = (0.52 + 0.86 * i / 48) * MM
                edge.append(p.p(cx + out * math.cos(a), cy + out * math.sin(a)))
                inner.append(p.p(cx + (out - wide) * math.cos(a), cy + (out - wide) * math.sin(a)))
            p.d.polygon(edge + inner[::-1], fill=ink)

    # -- slide switches ---------------------------------------------------------

    def _switch(self, p, c, pos):
        if c.legend not in ("winged", "nub"):
            super()._switch(p, c, pos)
            return
        x0, y0, x1, y1 = c.at
        winged = c.legend == "winged"
        if winged:
            p.rrect((x0 - 0.3, y0 - 0.3, x1 + 0.4, y1 + 0.5), 1.9, fill=(150, 150, 152))
            p.rrect(c.at, 1.6, fill=(4, 4, 5))
            floor = self._inset(c.at, 0.5)
        else:
            # A dish in the panel, dark towards the light and bright away from it.
            p.rrect(c.at, 3.4, fill=(4, 4, 5))
            p.rrect((x0 + 1.4, y0 + 1.4, x1, y1), 3, fill=(112, 112, 114))
            p.rrect((x0 + 1, y0 + 1, x1 - 0.7, y1 - 0.8), 2.8, fill=(17, 17, 18))
            floor = self._inset(c.at, (x1 - x0) / 2 - c.cap[0] / 2 - c.reach - 0.6 * MM, MM)
        p.gradient(floor, (24, 24, 25), (36, 36, 37), radius=2)
        w, h = c.cap[0] / 2, c.cap[1] / 2
        cx = (x0 + x1) / 2 + (round(pos * (c.positions - 1)) / (c.positions - 1) * 2 - 1) * c.reach
        cy = (y0 + y1) / 2
        thumb = (cx - w, cy - h, cx + w, cy + h)
        cast = (thumb[0] + 0.5, thumb[1] + 1, thumb[2] + 1.6, thumb[3] + 0.6)
        p.glow(floor, lambda d, col: d.rounded_rectangle(p.b(cast), radius=p.n(1.6), fill=col), (0, 0, 0), 1.1, 0.7, over=True)
        p.rrect(thumb, 1.9, fill=(5, 5, 6))
        if winged:
            # A bridge between two hollows that fall away to the sides.
            half, deep, tall = 1.75 * MM, w - 0.4 * MM, h - 0.35 * MM
            for side, grey in ((-1, 80), (1, 27)):
                a, b = sorted((cx + side * deep, cx + side * (half - 0.5)))
                p.rrect((a, cy - tall, b, cy + tall), 1.5, fill=(grey,) * 3)
            p.rrect((cx - half, cy - tall + 1.1, cx + half, cy + tall - 1.1), 0.3, fill=(66, 66, 68))
            p.line([(cx - half + 0.3, cy - tall + 1.3), (cx + half, cy - tall + 1.3)], (128, 128, 130), 0.5)
            p.line([(cx - half, cy - tall + 1.1), (cx - half, cy + tall - 1.1)], (150, 150, 152), 0.9)
        else:
            top = self._inset(thumb, 0.35 * MM)
            p.rrect(top, 1.2, fill=(108, 108, 110))
            p.rrect((top[0] + 0.5, top[1] + 0.5, top[2], top[3]), 1.2, fill=(26, 26, 27))
            p.gradient((top[0] + 0.5, top[1] + 0.5, top[2] - 0.5, top[3] - 0.6), (50, 50, 51), (43, 43, 44), radius=1)
        p.rrect((cx - 0.45 * MM, cy - h * 0.62, cx + 0.45 * MM, cy + h * 0.62), 0, fill=(15, 15, 16))

    # -- faders -----------------------------------------------------------------

    def _fader_slot(self, p, c):
        if c.kind not in (*CAPS, "slate"):
            super()._fader_slot(p, c)
            return
        x0, y0, x1, y1 = c.at
        level = abs(x1 - x0) > abs(y1 - y0)
        half, out, end = self.SLOT_HALF * MM, c.reach, c.plate
        near = self.TICKS_FROM * MM or half + 0.25 * MM
        if c.kind == "slate":
            half = 1.45 * MM
            near = half + 0.25 * MM
        bright, faint = (INKS["black print"],) * 2 if self.TICKS_DARK else (self.ink, ART._mix(self.ink, (12, 12, 13), 0.36))

        def turned(along, across):
            return (x0 + (x1 - x0) * along, y0 + across) if level else (x0 + across, y0 + (y1 - y0) * along)
        for i in range(c.ticks):
            outer = i in (0, c.ticks - 1)
            for side in (-1, 1):
                p.line([turned(i / (c.ticks - 1), side * near), turned(i / (c.ticks - 1), side * out)],
                       bright if outer else faint, (0.52 if outer else 0.36) * MM)
        (lx0, lx1), (ly0, ly1) = sorted((x0, x1)), sorted((y0, y1))
        slot = (lx0 - end, ly0 - half, lx1 + end, ly1 + half) if level else (lx0 - half, ly0 - end, lx1 + half, ly1 + end)
        p.rrect((slot[0] - 0.4, slot[1] - 0.3, slot[2] + 0.6, slot[3] + 0.7), 1.2, fill=self.SLOT_EDGE)
        p.rrect(slot, 0.9, fill=(2, 2, 3))
        p.gradient((slot[0] + 1, slot[1] + 1.4, slot[2] - 0.8, slot[3] - 0.8), (5, 5, 6), (12, 12, 13))

    def cap_sprite(self, c, pos):
        if c.kind not in (*CAPS, "slate"):
            return super().cap_sprite(c, pos)
        x0, y0, x1, y1 = c.at
        level = abs(x1 - x0) > abs(y1 - y0)
        k = ("battle cap", c.cap, c.kind, level)
        if k not in self._sprites:
            self._sprites[k] = self._ridged_cap(*c.cap, level, CAPS.get(c.kind))
        return self._placed(self._sprites[k], x0 + (x1 - x0) * pos, y0 + (y1 - y0) * pos)

    def _ridged_cap(self, across, along, level, greys):
        """A cap that rises in a slope at each end of its travel to a flat top
        with a white line, in the `greys` of CAPS; without them a small one of
        dark grey."""
        reach = max(across, along) / 2 + 14
        p = Painter((-reach, -reach, reach, reach), self.scale, self.narrow)

        def quad(x0, y0, x1, y1):
            return (y0, x0, y1, x1) if level else (x0, y0, x1, y1)

        def shade(box, near, far, radius=0.0):
            # Along the travel, whichever way that is.
            fill = lambda w, h: (p._ramp(h, w, (near,) * 3, (far,) * 3).transpose(Image.ROTATE_90).transpose(Image.FLIP_LEFT_RIGHT)
                                 if level else p._ramp(w, h, (near,) * 3, (far,) * 3)).convert("RGBA").resize((w, h))
            p._paste(fill, p_box(box), radius)
        p_box = lambda box: quad(*box)
        x, y = across / 2, along / 2
        body = (-x, -y, x, y)
        cast = tuple(v + d for v, d in zip(quad(*body), (3, 4, 7, 8)))
        p.rrect(quad(*body), 3, fill=(12, 12, 13))
        if greys:
            sides, head, foot, upper, lower, ridge, seam = greys
            shade((-x + 0.5, -y + 0.5, x - 0.5, y - 0.5), *sides, 2.6)
            top = y * 0.6
            shade((-x + 0.8, -y + 1.2, x - 0.8, -top), *head, 1.8)
            shade((-x + 0.8, top, x - 0.8, y - 1.2), *foot, 1.8)
            shade((-x + 1.3 * MM, -top, x - 1.3 * MM, -1.5), *upper)
            shade((-x + 1.3 * MM, 1.5, x - 1.3 * MM, top), *lower)
            p.rrect(quad(-x + 1.3 * MM, -top - 0.2, x - 1.3 * MM, -top + 1), 0.3, fill=(ridge, ridge, ridge + 1))
            p.rrect(quad(-x + 1.3 * MM, -top, -x + 1.3 * MM + 0.9, -1.5), 0.3, fill=(ridge - 26, ridge - 26, ridge - 25))
            p.rrect(quad(-x + 1.3 * MM, 1.5, -x + 1.3 * MM + 0.8, top), 0.3, fill=(ridge - 40, ridge - 40, ridge - 39))
            shade((-x + 0.7, -2.5, x - 0.7, -1.6), *seam)
            p.rrect(quad(-x + 0.6, -1.8, x - 0.6, 1.7), 1.5, fill=(250, 250, 251))
        else:
            shade((-x + 0.4, -y + 0.4, x - 0.4, y - 0.4), 34, 14, 2)
            for near, far, inks in zip((-0.78, -0.42, 0), (-0.42, 0, 0.74), self.SMALL_CAP):
                shade((-x + 1.5, y * near, x - 1.5, y * far), *inks, 0.6 if near + far else 0)
            p.rrect(quad(-x + 1.2, -1.2, x - 1.2, 1.2), 0.8, fill=(248, 248, 249))
        p.glow(cast, lambda d, c: d.rounded_rectangle(p.b(cast), radius=p.n(4), fill=c), (0, 0, 0), 3, 0.75)
        return p.finish()

    def _screw(self, p, cx, cy, r):
        """A black button-head screw in its countersink."""
        p.gradient((cx - r, cy - r, cx + r, cy + r), (12, 12, 13), (58, 58, 59), ellipse=True)
        p.circle(cx, cy, r * 0.93, fill=(4, 4, 5))
        self._slant(p, cx, cy, r * 0.82, (84, 46, 20))
        self._slant(p, cx, cy, r * 0.72, (66, 44, 26))
        across = self.SCREW_CROSS
        for dx, dy in ((across, across / 4), (across / 4, across)):
            p.rrect((cx - r * dx, cy - r * dy, cx + r * dx, cy + r * dy), 0.3, fill=(10, 10, 11))

    # -- lights -------------------------------------------------------------------

    def _meter(self, p, m):
        """Its unlit segments; the window they are in is the face's own plate."""
        for seg, color in self._segments(m):
            p.rrect(seg, 0.7, fill=ART._dim(color, 0.2))

    def meter_sprite(self, m, lit):
        k = ("meter", m.box, lit)
        if k not in self._sprites:
            x0, y0, x1, y1 = m.box
            p = Painter((x0 - 2, y0 - 2, x1 + 2, y1 + 2), self.scale, self.narrow)
            for i, (seg, color) in enumerate(self._segments(m)):
                if i in lit:
                    p.rrect(seg, 0.7, fill=ART._mix(color, (255, 255, 255), 0.06))
            self._sprites[k] = (p.finish(), p.px)
        return self._sprites[k]

    def _status_led(self, p, led, level):
        if len(led.at) != 3 or led.at[2] < 5 * MM:
            super()._status_led(p, led, level)
            return
        cx, cy, r = led.at
        p.circle(cx, cy, r + 0.5, fill=(6, 6, 7))
        if level == F.LampLevel.LIT:
            p.glow((cx - r, cy - r, cx + r, cy + r), lambda d, c: d.ellipse(p.c(cx, cy, r), fill=c), (255, 255, 255), 1.6, 0.5)
        near, far = ((78, 78, 80), (56, 56, 58)) if level != F.LampLevel.LIT else ((252, 252, 253), (238, 238, 240))
        p.gradient((cx - r, cy - r, cx + r, cy + r), near, far, ellipse=True)
        p.circle(cx, cy, r - led.halo, fill=(10, 10, 11))


class GlitterBattleArt(BattleArt):
    """The DJM-S9's: its keys sit closer in the panel, its pads' edges catch
    the light."""

    HOLE_EDGE = (16, 16, 17)
    PAD_GAP = 0.8
    PAD_EDGE = ((255, 255, 255), 0.06)
    PAD_LIGHT = 0.08
    SMALL_CAP = ((52, 40), (32, 30), (27, 40))
    SCALE_LINE = 0.56
    SCREW_CROSS = 0.42
    STEM = 0.026


class SatinBattleArt(BattleArt):
    """The DJM-S7's: each key's gap catches the light at its lower right, and
    its levers come out of a drum in a black frame."""

    HOLE_EDGE = (92, 92, 93)
    HOLE_SHIFT = 0.45
    PAD_RIM = 0.04
    SCALE_LINE = 0.56
    STEM = 0.026

    # The levers, in mm: the frame's corner, its steps inward with their greys
    # at top and foot, and how far in the well starts; half the drum's width and
    # its greys down to the lever and below it; half the lever's width and
    # height, the ridge's on it and its lamp's, and how far it hangs below the
    # middle.
    CORNER = 3.6
    FRAME = ((0, 62, 132), (0.28, 22, 18), (0.72, 126, 96), (1.0, 26, 18))
    WELL = 2.6, 2.7
    DRUM = 12.1, (16, 48, 112), (44, 12)
    LEVER, RIDGE, LAMP = (11.75, 4), (9.8, 2.6), (10.85, 1.05)
    HANGS = 1.2
    RIDGE_GREY = 71

    def _k_lever(self, p, key, lit, down):
        box, corner = key.box, self.CORNER * MM
        p.rrect(self._inset(box, -0.6), corner + 0.6, fill=(2, 2, 3))
        for inset, top, foot in self.FRAME:
            p.gradient(self._inset(box, inset * MM), (top,) * 3, (foot,) * 3, radius=corner - inset * MM * 0.8)
        # The frame falls away to the well all round.
        for i in range(12):
            t = i / 11
            p.rrect(self._inset(box, *((1.7 + (far - 1.7) * t) * MM for far in self.WELL)), 2.2 * MM * (1 - t) + 1,
                    fill=(round(21 - 17 * t),) * 3)
        cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2 + self.HANGS * MM + (2.6 * MM if down else 0)
        y0, y1 = box[1] + (self.WELL[1] + 0.2) * MM, box[3] - (self.WELL[1] + 0.2) * MM
        wide, high, across, rise, cut = (v * MM for v in (*self.LEVER, *self.RIDGE, 0.7))
        half, (top, mid, bright), (under, foot) = self.DRUM[0] * MM, *self.DRUM[1:]
        # The drum, lit from above down to where the lever leaves it.
        p.gradient((cx - half, y0, cx + half, (y0 + cy) / 2 + 0.5), (top,) * 3, (mid,) * 3)
        p.gradient((cx - half, (y0 + cy) / 2, cx + half, cy - high * 0.9), (mid,) * 3, (bright,) * 3)
        p.gradient((cx - half, cy, cx + half, y1), (under,) * 3, (foot,) * 3)
        for x, ink in ((cx - half, bright - 4), (cx + half, bright * 0.66)):
            for i in range(12):
                a, b = (y0 + (y1 - y0) * (0.2 + 0.6 * (i + n) / 12) for n in (0, 1))
                p.line([(x, a), (x, b)], (round(20 + (ink - 20) * math.sin(math.pi * (i + 0.5) / 12)),) * 3, 0.9)

        # The lever, its corners cut off.
        def block(grow, ink):
            w, h = wide + grow, high + grow
            p.d.polygon([p.p(cx + a * (w - (cut if n else 0)), cy + b * (h - (0 if n else cut)))
                         for a, b, n in ((-1, -1, 0), (-1, -1, 1), (1, -1, 1), (1, -1, 0), (1, 1, 0), (1, 1, 1), (-1, 1, 1), (-1, 1, 0))],
                        fill=(ink,) * 3)
        block(0.5, 2)
        block(0, 13)
        ridge = (cx - across, cy - rise, cx + across, cy + rise)
        p.gradient((cx - wide + cut, cy - high, cx + wide - cut, ridge[1]), (34, 34, 35), (20, 20, 21))
        flat = self.RIDGE_GREY
        p.gradient(ridge, (flat + 5,) * 3, (flat - 5,) * 3, radius=0.6)
        for x, w, ink in ((ridge[0] + 0.5 * MM, 0.8 * MM, round(flat * 1.8)), (ridge[2] - 0.5 * MM, MM, round(flat * 0.62))):
            p.gradient((x - w / 2, ridge[1], x + w / 2, ridge[3]), (ink,) * 3, (max(0, ink - 12),) * 3)
        w, h = (v * MM for v in self.LAMP)
        self._light_bar(p, (cx - w, cy - h, cx + w, cy + h), key, lit)


class EnamelBattleArt(SatinBattleArt):
    """The DJM-S5's: a red panel with black print under one of black hide, the
    levers without a lamp, a pale bar in its place."""

    LABEL = INKS["label print"]
    SCALE_LINE = 0.66
    MIDDLE_LINE = 0.95
    HOLE_EDGE = (44, 44, 45)
    PAD_GAP = 0.55
    PAD_RIM = 0.16
    SLOT_EDGE = (228, 128, 112)
    SLOT_HALF = 1.9
    TICKS_FROM = 10.85
    TICKS_DARK = True
    CORNER = 4.6
    FRAME = ((0, 14, 26), (0.45, 7, 7), (0.8, 78, 98), (1.1, 27, 22))
    WELL = 3.8, 5.0
    DRUM = 13.6, (12, 30, 76), (22, 8)
    LEVER, RIDGE, LAMP = (12.8, 4.5), (10.9, 2.75), (8.8, 1.15)
    HANGS = 0.55
    RIDGE_GREY = 40

    def _light_bar(self, p, bar, key, lit):
        p.gradient(bar, (186, 186, 187), (172, 172, 173))

    def _screw(self, p, cx, cy, r):
        """A round-headed screw in a hole through the enamel."""
        p.circle(cx, cy, r, fill=(214, 74, 62))
        p.circle(cx + 0.25, cy + 0.3, r * 0.955, fill=(150, 22, 10))
        p.circle(cx, cy, r * 0.84, fill=(3, 3, 4))
        self._slant(p, cx, cy, r * 0.8, (214, 38, 5))
        p.circle(cx + r * 0.14, cy + r * 0.12, r * 0.5, fill=(18, 18, 19))
        for dx, dy in ((0.32, 0.1), (0.1, 0.32)):
            p.rrect((cx - r * dx, cy - r * dy, cx + r * dx, cy + r * dy), 0.3, fill=(5, 5, 6))


class StarryBattleArt(GlitterBattleArt):
    """The DJM-S3's: glitter all over, and lights that are milky white when
    they are out."""

    SLOT_HALF = 1.5
    SCALE_LINE = 0.5
    HOLE_EDGE = (70, 70, 71)
    PAD_GAP = 0.6
    PAD_LIGHT = 0.2
    PAD_OFF = (178, 196, 212)
    FRAME_OFF = (92, 92, 94), (140, 140, 143), (164, 164, 167)
    STEM = 0.045
    MINUS = (0.98, 1.28)
    OUT = (158, 158, 160)               # a meter's segment or its CLIP without light

    def _meter(self, p, m):
        for seg, _ in self._segments(m):
            p.rrect(seg, 0.3, fill=self.OUT)

    def _status_led(self, p, led, level):
        x0, y0, x1, y1 = led.at
        lit, color = level == F.LampLevel.LIT, _colour(led.color)
        ink = ART._mix(color, (255, 255, 255), 0.06) if lit else self.OUT
        if led.text:
            self._ink_text(p, (x0 + x1) / 2, (y0 + y1) / 2, led.text, x1 - x0, y1 - y0, ink)
            return
        if lit:
            p.glow(led.at, lambda d, c: d.rectangle(p.b(led.at), fill=c), color, 1.6, 0.5)
        p.rrect(led.at, 0.3, fill=ink)
