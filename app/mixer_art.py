# SPDX-License-Identifier: GPL-2.0-or-later
"""The parts of the DJ mixers' panels, for any console face that names them
(face.py lists the words): fluted knobs on a wide skirt, slide switches in a
moulded collar and the sliding doors of the USB ports."""

import dataclasses
import math

from PIL import Image, ImageChops, ImageDraw, ImageFilter

from app import face as F, painter as ART
from app.painter import Painter

# A fluted knob's greys, each from the lit upper left to the lower right: its
# skirt's edge and top, the groove round its cap, and its cap.
FLUTED = {
    "fluted": ((104, 34), (62, 40), (18, 6), (62, 54)),
    "pale fluted": ((158, 74), (108, 72), (58, 24), (118, 106)),
    "ringed fluted": ((255, 176), (252, 168), (20, 6), (62, 54)),
}


@dataclasses.dataclass(frozen=True)
class Cup:
    """A cap with finger hollows: the shares of the radius their ridges and
    their feet are at, their number, and its greys: two for the skirt and the
    top from the lit upper left to the lower right, the hollows' lit and dark."""
    crest: float
    foot: float
    skirt: tuple = (70, 27)
    top: tuple = (59, 53)
    hollow: tuple = (150, 8)
    flutes: int = 14


CUPPED = {
    "cupped": Cup(0.845, 0.735),
    "narrow cupped": Cup(0.72, 0.61),
    "pale cupped": Cup(0.755, 0.64, (116, 62), (102, 96), (150, 18)),
    "broad cupped": Cup(0.84, 0.775, (24, 10), (60, 56), (140, 8), 38),
}
SPUN = "spun fluted"                    # black flutes round a top of spun dark metal
SILVER = "silver spun fluted"           # the same with a pale top
BRIGHT = "bright spun fluted"           # that in bright metal
BANDED = "banded fluted"                # black flutes round a spun ring with a black top
DISHED = "dished selector"              # a rotary switch: a bar in a black dish with a raised edge
FLAT = "flat selector"                  # one with a broad bar on a plain black disc
SELECTORS = DISHED, FLAT
# Where the line on them begins and ends and how wide it is, in shares of the
# radius, where it does not run from the middle to near the edge.
POINTERS = {SPUN: (0, 1.12, 0.17), SILVER: (0, 1.12, 0.17), BRIGHT: (0, 1.05, 0.13), DISHED: (0, 1.05, 0.18), FLAT: (0, 1.05, 0.17), BANDED: (0.38, 1.18, 0.16), "broad cupped": (0, 0.92, 0.082)}
LIGHT = math.radians(-135)              # where the light on them comes from


class MixerParts:

    FLUTES = 14

    @staticmethod
    def _slant(p, cx, cy, r, near, far):
        """A disc shaded from `near` at its upper left to `far` at its lower right."""
        def fill(w, h):
            side = round(math.hypot(w, h))
            ramp = p._ramp(side, side, near, far).rotate(45, Image.BICUBIC)
            left, top = (side - w) // 2, (side - h) // 2
            return ramp.crop((left, top, left + w, top + h)).convert("RGBA")
        p._paste(fill, (cx - r, cy - r, cx + r, cy + r), ellipse=True)

    # -- knobs ------------------------------------------------------------------

    def _turned_sprite(self, r, a, kind, turn=0.0, ink=()):
        """One of these knobs pointing at angle `a`, or an endless one (None),
        turned `turn` radians, over its long soft shadow."""
        p = self._cast(r)
        if a is None:
            self._shadow(p, r, *self._fall(r, kind))
        turn = turn if a is None else a
        draw = {SPUN: self._spun_cap, SILVER: self._spun_cap, BRIGHT: self._spun_cap, BANDED: self._spun_ring_cap, DISHED: self._dished_bar, FLAT: self._flat_bar}.get(kind, self._cupped_cap if kind in CUPPED else self._fluted_cap)
        draw(p, r, turn, kind)
        if a is not None:
            # Rounded, so that a knob at its centre points straight up.
            ux, uy = round(math.cos(a), 6), round(math.sin(a), 6)
            near, tip, wide = POINTERS.get(kind, (0, 0.93, 0.14))
            near, tip = near and (near + wide / 2) * r, (tip - wide / 2) * r
            edge, ink = (ART._dim(ink, 0.6), ink) if ink else ((150, 150, 152), (244, 244, 246))
            for ink, d in ((edge, 0.03), (ink, 0)):
                p.line([(near * ux, near * uy), (tip * ux, tip * uy)], ink, r * (wide + d))
                p.circle(tip * ux, tip * uy, r * (wide + d) / 2, fill=ink)
                p.circle(near * ux, near * uy, r * (wide + d) / 2, fill=ink)
        return p.finish()

    def _lobed(self, p, r, depth, turn, shade):
        """A disc with hollows `depth` deep round its edge, filled by `shade`,
        which draws it whole."""
        layer = Painter((-r, -r, r, r), p.scale, p.narrow)
        shade(layer)
        mask = Image.new("L", layer.img.size, 0)
        edge = []
        for i in range(0, 360, 2):
            t = math.radians(i)
            at = r - depth * (0.5 - 0.5 * math.cos(self.FLUTES * t)) ** 1.6
            edge.append(layer.p(at * math.cos(t + turn), at * math.sin(t + turn)))
        ImageDraw.Draw(mask).polygon(edge, fill=255)
        x, y = p.p(-r, -r)
        layer.img.putalpha(ImageChops.multiply(mask, layer.img.getchannel("A")))
        p.img.alpha_composite(layer.img, (round(x), round(y)))

    def _fluted_cap(self, p, r, turn, kind):
        edge, skirt, groove, cap = (tuple((v, v, v) for v in pair) for pair in FLUTED[kind])
        p.circle(0, 0, r + 0.3, fill=(8, 8, 9))
        self._slant(p, 0, 0, r, *edge)
        self._slant(p, 0, 0, r * 0.95, *skirt)
        self._slant(p, 0, 0, r * 0.83, *groove)
        lit = tuple(round(v * 1.5) for v in cap[0])
        self._lobed(p, r * 0.795, r * 0.09, turn, lambda q: self._slant(q, 0, 0, r * 0.795, lit, groove[1]))
        self._lobed(p, r * 0.755, r * 0.095, turn, lambda q: self._slant(q, 0, 0, r * 0.755, *cap))

    def _cupped_cap(self, p, r, turn, kind):
        """A cap that meets its skirt in a ring of finger hollows, lit where
        they face the light."""
        cup = CUPPED[kind]
        crest, foot = r * cup.crest, r * cup.foot
        p.circle(0, 0, r + 0.3, fill=(7, 7, 8))
        self._slant(p, 0, 0, r, *(((v, v, v)) for v in cup.skirt))
        self._slant(p, 0, 0, r * 0.955, *(((v + 5, v + 5, v + 5)) for v in cup.skirt))
        # What the cap keeps from the light, on the skirt.
        fall = r * 0.07
        p.glow((-crest + fall, -crest + fall, crest + fall, crest + fall),
               lambda d, c: d.ellipse(p.c(fall, fall, crest), fill=c), (4, 4, 5), r * 0.05, 0.6, over=True)
        layer = Painter((-crest, -crest, crest, crest), p.scale, p.narrow)
        for i in range(120):
            a = math.radians(i * 3)
            lit = max(0.0, math.cos(a - LIGHT)) ** 2
            v = round(cup.hollow[1] + (cup.hollow[0] - cup.hollow[1]) * lit)
            layer.d.pieslice(layer.c(0, 0, crest), i * 3 - 2, i * 3 + 2, fill=(v, v, v))
        self._cups(layer, crest, crest - foot, turn, cup)
        soft = layer.img.filter(ImageFilter.GaussianBlur(p.n(0.45)))
        mask = Image.new("L", soft.size, 0)
        ImageDraw.Draw(mask).ellipse((1, 1, soft.width - 2, soft.height - 2), fill=255)
        soft.putalpha(mask.filter(ImageFilter.GaussianBlur(p.n(0.3))))
        x, y = p.p(-crest, -crest)
        p.img.alpha_composite(soft, (round(x), round(y)))
        self._slant(p, 0, 0, foot * 0.97, *((v, v, v) for v in cup.top))

    def _cups(self, p, r, depth, turn, cup):
        """The cap's side between its hollows, each ridge as narrow as an edge."""
        edge = []
        for i in range(720):
            t = math.radians(i / 2)
            at = r - depth * (0.5 - 0.5 * math.cos(cup.flutes * t)) ** 0.8
            edge.append(p.p(at * math.cos(t + turn), at * math.sin(t + turn)))
        v = cup.top[0] - 6
        p.d.polygon(edge, fill=(v, v, v))

    def _spun_ring_cap(self, p, r, turn, kind):
        self._lobed(p, r * 1.02, r * 0.11, turn, lambda q: q.circle(0, 0, r * 1.02, fill=(4, 4, 5)))
        self._lobed(p, r, r * 0.11, turn, lambda q: self._slant(q, 0, 0, r, (46, 46, 47), (18, 18, 19)))
        p.circle(0, 0, r * 0.81, fill=(6, 6, 7))
        self._spun_metal(p, r * 0.79, 0.12, 2, 45)
        p.circle(0, 0, r * 0.56, fill=(12, 12, 13))

    def _spun_cap(self, p, r, turn, kind):
        self._lobed(p, r * 1.02, r * 0.1, turn, lambda q: q.circle(0, 0, r * 1.02, fill=(5, 5, 6)))
        self._lobed(p, r, r * 0.1, turn, lambda q: self._slant(q, 0, 0, r, (46, 46, 47), (16, 16, 17)))
        if kind == BRIGHT:
            self._lobed(p, r * 0.95, r * 0.09, turn, lambda q: q.chrome(0, 0, r * 0.95, tint=(-8, -8, -7), lobes=2, spin=-25))
            p.circle(0, 0, r * 0.785, fill=(92, 92, 93))
            p.chrome(0, 0, r * 0.77, tint=(-26, -26, -25), lobes=2, spin=45)
            return
        self._lobed(p, r * 0.92, r * 0.09, turn, lambda q: self._spun_metal(q, r * 0.92, 0.1, 2, -25))
        p.circle(0, 0, r * 0.795, fill=(24, 24, 25))
        p.circle(0, 0, r * 0.785, fill=(100, 100, 101))
        if kind == SILVER:
            self._spun_metal(p, r * 0.77, 0.62, 2, 45, (176, 173, 171))
        else:
            self._spun_metal(p, r * 0.77, 0.6, 2, 45)

    @staticmethod
    def _spun_metal(p, r, dull, lobes, spin, base=(46, 46, 47), at=(0, 0)):
        def fill(w, h):
            bright = Painter((-r, -r, r, r), p.scale, p.narrow)
            bright.chrome(0, 0, r, tint=(-40, -40, -39), lobes=lobes, spin=spin)
            img = bright.img.convert("RGB").resize((w, h), Image.BICUBIC)
            return Image.blend(img, Image.new("RGB", (w, h), base), dull).convert("RGBA")
        p._paste(fill, (at[0] - r, at[1] - r, at[0] + r, at[1] + r), ellipse=True)

    def _flat_bar(self, p, r, turn, kind):
        p.circle(0, 0, r + 0.3, fill=(6, 6, 7))
        self._slant(p, 0, 0, r, (92, 92, 93), (20, 20, 21))
        self._slant(p, 0, 0, r * 0.95, (44, 44, 45), (24, 24, 25))
        self._slant(p, 0, 0, r * 0.87, (15, 15, 16), (30, 30, 31))
        ux, uy = math.cos(turn), math.sin(turn)
        for v0, v1, grey in ((-0.37, 0.37, 9), (-0.35, 0.35, 74), (-0.32, 0.35, 43)):
            p.d.polygon([p.p((u * ux - v * uy) * r, (u * uy + v * ux) * r)
                         for u, v in ((-0.86, v0), (0.9, v0), (0.9, v1), (-0.86, v1))], fill=(grey, grey, grey))

    def _dished_bar(self, p, r, turn, kind):
        p.circle(0, 0, r + 0.3, fill=(6, 6, 7))
        self._slant(p, 0, 0, r, (176, 176, 177), (44, 44, 45))
        self._slant(p, 0, 0, r * 0.95, (112, 112, 113), (38, 38, 39))
        self._slant(p, 0, 0, r * 0.86, (10, 10, 11), (24, 24, 25))
        ux, uy = math.cos(turn), math.sin(turn)

        def across(v0, v1, end, ink):
            p.d.polygon([p.p(u * ux * end - v * uy, u * uy * end + v * ux)
                         for u, v in ((-1, v0), (1, v0), (1, v1), (-1, v1))], fill=ink)

        half = r * 0.33
        across(-half - 0.4, half + 0.4, r * 0.8, (5, 5, 6))
        across(-half, half, r * 0.78, (56, 56, 57))
        across(-half * 0.86, half, r * 0.78, (30, 30, 31))
        across(-half * 0.86, half * 0.8, r * 0.72, (40, 40, 41))

    # -- fader caps ---------------------------------------------------------------

    def _bevelled_cap(self, w, h, level):
        """A fader's cap with a bevel on all four sides, its line down the middle."""
        away = 7
        p = Painter((-w / 2 - away * 2, -h / 2 - away * 2, w / 2 + away * 2, h / 2 + away * 2), self.scale, self.narrow)
        box = (-w / 2, -h / 2, w / 2, h / 2)
        p.glow((box[0], box[1], box[2] + away, box[3] + away), lambda d, c: d.rounded_rectangle(
            p.b((box[0] + 2, box[1] + 3, box[2] + 4, box[3] + 5)), radius=p.n(3), fill=c), (0, 0, 0), 3, 0.7)
        p.rrect((box[0] - 0.5, box[1] - 0.5, box[2] + 0.5, box[3] + 0.6), 2.4, fill=(4, 4, 5))
        ends, sides = 4.6, 0.17 * (w if level else h)
        dx, dy = (sides, ends * 0.8) if level else (ends, sides)
        top = (box[0] + dx, box[1] + dy, box[2] - dx, box[3] - dy)
        inset = (box[0] + 0.4, box[1] + 0.4, box[2] - 0.4, box[3] - 0.4)
        p.rrect(box, 2, fill=(34, 34, 35))
        self._slopes(p, inset, top, ((42, 42, 43), (52, 52, 53), (33, 33, 34), (27, 27, 28)))
        p.gradient(top, (60, 60, 61), (54, 54, 55), radius=1)
        half = 0.075 * w if level else 0.085 * h
        line = (-half, box[1] + 1.2, half, box[3] - 1.2) if level else (box[0] + 1.2, -half, box[2] - 1.2, half)
        p.rrect(line, half, fill=(196, 196, 198))
        p.rrect((line[0], line[1] + dy * 0.8, line[2], line[3] - dy * 0.8) if level else
                (line[0] + dx * 0.4, line[1], line[2] - dx * 0.4, line[3]), half, fill=(250, 250, 250))
        return p.finish()

    def _hollowed_cap(self, w, h):
        """A tall cap hollowed for the thumb, a thin line right across it."""
        away = 7
        p = Painter((-w / 2 - away * 2, -h / 2 - away * 2, w / 2 + away * 2, h / 2 + away * 2), self.scale, self.narrow)
        box = (-w / 2, -h / 2, w / 2, h / 2)
        p.glow((box[0], box[1], box[2] + away, box[3] + away), lambda d, c: d.rounded_rectangle(
            p.b((box[0] + 2, box[1] + 3, box[2] + 4, box[3] + 5)), radius=p.n(4), fill=c), (0, 0, 0), 3, 0.7)
        p.rrect((box[0] - 0.5, box[1] - 0.5, box[2] + 0.5, box[3] + 0.6), 4.4, fill=(4, 4, 5))
        p.rrect(box, 4, fill=(33, 33, 34))
        x, y = w * 0.38, h * 0.425
        self._slopes(p, (box[0] + 1, box[1] + 1.4, box[2] - 1, box[3] - 1.4), (-x, -y, x, y),
                     ((40, 40, 41), (36, 36, 37), (28, 28, 29), (30, 30, 31)))
        p.gradient((-x, -y, x, 0), (112, 112, 114), (96, 96, 98), radius=1)
        p.gradient((-x, 0, x, y), (40, 40, 41), (58, 58, 60), radius=1)
        # The hollow, its ends curved.
        x, top, deep = w * 0.4, h * 0.365, h * 0.03
        hollow = [(-x, -top), *((-x * math.cos(math.radians(a)), -top - deep * math.sin(math.radians(a))) for a in range(20, 170, 15)), (x, -top)]
        hollow += [(a, -b) for a, b in reversed(hollow)]
        p.d.polygon([p.p(*at) for at in hollow], fill=(46, 46, 47))
        p.gradient((-x, -top, x, 0), (45, 45, 46), (56, 56, 57))
        p.gradient((-x, 0, x, top), (66, 66, 68), (47, 47, 48))
        p.line([*hollow, hollow[0]], (92, 92, 94), 0.5)
        p.rrect((box[0] - 0.9, -2.6, box[2] + 0.9, 2.6), 0.8, fill=(150, 150, 152))
        p.rrect((box[0] - 0.9, -2.1, box[2] + 0.9, 1.6), 0.6, fill=(236, 236, 238))
        return p.finish()

    # -- round keys -----------------------------------------------------------------

    def _k_disc(self, p, key, lit, down, share=0.9):
        """A flat matte round key in a black gap, its LED in its middle."""
        cx, cy, r = key.circle
        p.circle(cx, cy, r + 0.5, fill=(38, 38, 39))
        p.circle(cx, cy, r, fill=(2, 2, 3))
        cap = r * share
        at = lambda f: (cx - cap * f, cy - cap * f, cx + cap * f, cy + cap * f)
        self._slant(p, cx, cy, cap, (58, 58, 59), (92, 92, 94))
        self._slant(p, cx, cy, cap * 0.95, (74, 74, 76), (24, 24, 25))
        p.gradient(at(0.86), *(((26, 26, 27),) * 2 if down else ((44, 44, 45), (37, 37, 38))), ellipse=True)
        self._on_disc(p, key, lit, share)

    def _k_gloss_disc(self, p, key, lit, down):
        """That with a glossy edge, which catches the light at its upper left."""
        cx, cy, r = key.circle
        p.circle(cx, cy, r + 0.5, fill=(46, 46, 47))
        p.circle(cx, cy, r, fill=(2, 2, 3))
        cap = r * 0.89
        at = lambda f: (cx - cap * f, cy - cap * f, cx + cap * f, cy + cap * f)
        self._slant(p, cx, cy, cap, (40, 40, 41), (19, 19, 20))
        for inset, wide, grey, middle in ((0.08, 2.4, 235, 235), (0.06, 1.8, 110, 60)):
            # The light on the edge, and a little of it on the far side.
            self._glint(p, at(1 - inset), middle, 62, wide, grey, 0.9)
        p.gradient(at(0.83), *(((24, 24, 25),) * 2 if down else ((38, 38, 39), (33, 33, 34))), ellipse=True)
        self._on_disc(p, key, lit, 0.9)

    def _on_disc(self, p, key, lit, share):
        """A round key's LED, label or ring of light."""
        cx, cy, r = key.circle
        words = dict((w.split(":") + [""])[:2] for w in key.legend.split())
        if "ring" in words:
            self._hoop(p, key, float(words["ring"]) * F.UNITS_PER_MM, lit)
        elif key.dot and not key.label:
            self._led(p, cx, cy, r * (0.34 if share > 0.8 else 0.27), key.dot, lit)
        if words and key.label:
            ink = ART._mix(key.color, (255, 255, 255), 0.2) if lit else (214, 216, 220)
            self._worded(p, cx, cy, key.label, key.font, ink, words)
        else:
            self._legend(p, key, cx, cy, lit)

    @staticmethod
    def _hoop(p, key, r, lit):
        """The ring of light let into a key's face."""
        cx, cy, _ = key.circle
        if lit:
            p.glow((cx - r, cy - r, cx + r, cy + r), lambda d, c: d.ellipse(p.c(cx, cy, r), outline=c, width=p.w(2.4)),
                   key.color, 2, 0.5, over=True)
        ink = ART._mix(key.color, (255, 255, 255), 0.12) if lit else (92, 92, 95)
        p.d.ellipse(p.c(cx, cy, r + 1.1), outline=ink, width=p.w(2.2))

    def _worded(self, p, cx, cy, label, size, ink, words):
        """A label of one or more lines, the widest `fit` wide without the last
        word that `tail` makes that many times as large."""
        lines = label.split("\n")
        heads = [line.rpartition(" ")[0] for line in lines] if "tail" in words else lines
        cut = float(words["fit"]) * F.UNITS_PER_MM / max(p.width(line, size, True) for line in heads) if "fit" in words else 1
        for i, line in enumerate(lines):
            y = cy + (i - (len(lines) - 1) / 2) * size * float(words.get("lead") or 1.2)
            head, _, last = line.rpartition(" ") if "tail" in words else (line, "", "")
            big = size * float(words.get("tail") or 1)
            wide, end = p.width(head, size, True) * cut, p.width(last, big, True)
            gap = size * 0.28 if last else 0
            x = cx - (wide + gap + end) / 2
            for off in (-0.22, 0.22) if "heavy" in words else (0,):
                self._fitted(p, x + wide / 2 + off, y, head, size, wide, ink, True)
            p.text(x + wide + gap, y - (big - size) * 0.36, last, big, ink, anchor="lm", bold=True)

    def _k_sunk_disc(self, p, key, lit, down):
        """The same, small in a wide black well."""
        cx, cy, r = key.circle
        self._slant(p, cx, cy, r + 0.5, (16, 16, 17), (104, 104, 106))
        p.circle(cx, cy, r, fill=(9, 9, 10))
        self._k_disc(p, dataclasses.replace(key, circle=(cx, cy, r * 0.76)), lit, down)

    def _k_dish(self, p, key, lit, down):
        """A round translucent key lit through its whole face, in a wide black
        dish whose far edge catches the light."""
        cx, cy, r = key.circle
        self._slant(p, cx, cy, r, (22, 22, 23), (124, 124, 126))
        self._slant(p, cx - r * 0.012, cy - r * 0.012, r * 0.965, (17, 17, 18), (40, 40, 41))
        self._slant(p, cx, cy, r * 0.9, (8, 8, 9), (16, 16, 17))
        lens = r * 0.82
        at = lambda f: (cx - lens * f, cy - lens * f, cx + lens * f, cy + lens * f)
        if not lit:
            p.gradient(at(1), ART._dim(key.color, 0.26), ART._dim(key.color, 0.2), ellipse=True)
            p.gradient(at(0.93), ART._dim(key.color, 0.4), ART._dim(key.color, 0.3), ellipse=True)
            return
        p.glow(at(1), lambda d, c: d.ellipse(p.b(at(1)), fill=c), key.color, 4, 0.5, over=True)
        p.gradient(at(1), ART._dim(key.color, 0.8), ART._dim(key.color, 0.72), ellipse=True)
        p.gradient(at(0.93), ART._mix(key.color, (255, 255, 255), 0.38), ART._mix(key.color, (255, 255, 255), 0.25), ellipse=True)

    def _k_round_lens(self, p, key, lit, down):
        """A round translucent key in a black gap, lit through its whole
        face, its label dark on the light."""
        cx, cy, r = key.circle
        at = lambda f: (cx - r * f, cy - r * f, cx + r * f, cy + r * f)
        p.circle(cx, cy, r + 0.7, fill=(5, 5, 6))
        if lit:
            p.glow(at(1), lambda d, c: d.ellipse(p.b(at(1)), fill=c), key.color, 3, 0.4)
            p.circle(cx, cy, r * 0.96, fill=ART._mix(key.color, (150, 40, 0), 0.45))
            p.glow(at(0.8), lambda d, c: d.ellipse(p.b(at(0.8)), fill=c), key.color, r * 0.14, 1.0, over=True)
        else:
            p.gradient(at(0.96), ART._dim(key.color, 0.42), ART._dim(key.color, 0.22), ellipse=True)
            p.gradient(at(0.86), ART._dim(key.color, 0.2 if down else 0.28), ART._dim(key.color, 0.17), ellipse=True)
        p.text(cx, cy, key.label, key.font, ART._mix(key.color, *(((0, 0, 0), 0.75) if lit else ((255, 255, 255), 0.2))), bold=True)

    def _k_ringed_dome(self, p, key, lit, down):
        """A glossy black dome in a broad ring of light."""
        cx, cy, r = key.circle
        self._slant(p, cx, cy, r + 0.4, (30, 30, 31), (150, 150, 152))
        self._slant(p, cx, cy, r * 0.96, (6, 6, 7), (46, 46, 47))
        at = lambda f: (cx - r * f, cy - r * f, cx + r * f, cy + r * f)
        if lit:
            p.circle(cx, cy, r * 0.88, fill=ART._dim(key.color, 0.5))
            p.glow(at(0.88), lambda d, c: d.ellipse(p.c(cx, cy, r * 0.83), fill=c), ART._mix(key.color, (255, 255, 255), 0.2), r * 0.04, 1.0, over=True)
        else:
            p.gradient(at(0.86), (70, 70, 72), (48, 48, 50), ellipse=True)
        p.circle(cx, cy, r * 0.69, fill=(2, 2, 3))
        self._slant(p, cx, cy, r * 0.67, *(((9, 9, 10),) * 2 if down else ((34, 34, 35), (3, 3, 4))))
        ink = ART._mix(key.color, (255, 255, 255), 0.25) if lit else ART._dim(key.color, 0.62)
        p.text(cx, cy, key.label, key.font, ink, bold=True)

    def _k_light_bar(self, p, key, lit, down):
        """A round-ended translucent bar lit through its whole face, its
        `symbol` dark on it."""
        x0, y0, x1, y1 = key.box
        r = 0.36 * (y1 - y0)
        p.rrect((x0 - 0.8, y0 - 0.8, x1 + 0.8, y1 + 0.8), r + 0.8, fill=(5, 5, 6))
        if lit:
            p.glow(key.box, lambda d, c: d.rounded_rectangle(p.b(key.box), radius=p.n(r), fill=c), key.color, 5, 0.45)
            p.gradient(key.box, ART._mix(key.color, (120, 140, 190), 0.35), key.color, radius=r)
        else:
            p.gradient(key.box, (86, 87, 90), (112, 113, 117), radius=r)
        self._symbol(p, key.symbol, (x0 + x1) / 2, (y0 + y1) / 2, key.font, (22, 24, 30))

    # -- slide switches -----------------------------------------------------------

    def _lever(self, p, c, pos):
        """A short metal bar that leans out of a slot with round ends, `cap`
        [across, along] its size, `reach` how far its tip goes either way."""
        x0, y0, x1, y1 = c.at
        cy, r = (y0 + y1) / 2, (y1 - y0) / 2
        p.rrect((x0 - 0.7, y0 - 0.7, x1 + 0.7, y1 + 1), r + 0.7, fill=(62, 62, 64))
        p.rrect(c.at, r, fill=(3, 3, 4))
        stop = round(pos * (c.positions - 1)) / (c.positions - 1) * 2 - 1
        thick, long = c.cap[0] / 2, c.cap[1]
        root = (x0 + x1) / 2 + stop * (c.reach - long + thick)
        tip = (x0 + x1) / 2 + stop * c.reach
        lo, hi = sorted((root, tip))
        p.glow((lo, cy - thick, hi + 4, cy + thick + 3), lambda d, col: d.rounded_rectangle(
            p.b((lo, cy - thick + 2, hi + 3, cy + thick + 2.4)), radius=p.n(thick), fill=col), (0, 0, 0), 1.6, 0.7, over=True)
        for i in range(24):
            # A turned bar: bright along its upper side, dark at its foot.
            v = -1 + (i + 0.5) / 12
            grey = round(48 + 150 * math.exp(-((v + 0.42) / 0.34) ** 2) + 46 * math.exp(-((v - 0.55) / 0.3) ** 2))
            reach = math.sqrt(1 - v * v) * thick * 0.55
            ends = (root - reach, tip) if stop >= 0 else (tip, root + reach)
            p.d.rectangle(p.b((ends[0], cy + (v - 1 / 24) * thick, ends[1], cy + (v + 1 / 24) * thick + 0.1)), fill=(grey, grey, grey))
        p.circle(tip, cy, thick, fill=(224, 224, 225))
        self._spun_metal(p, thick * 0.9, 0.0, 2, 45, at=(tip, cy))

    def _switch(self, p, c, pos):
        """A slide switch: `cap` [across, along] is its thumb, `reach` how far
        that goes from the middle to an end stop. Its `legend` in words:
        "pale" a light floor, "bare" without the raised collar."""
        x0, y0, x1, y1 = c.at
        words = c.legend.split()
        if "lever" in words:
            self._lever(p, c, pos)
            return
        level = x1 - x0 > y1 - y0
        across, along = c.cap
        if "bare" in words or "plain" in words:
            slot = c.at
            p.rrect((x0 - 0.6, y0 - 0.6, x1 + 0.7, y1 + 0.9), 1.6, fill=(50, 50, 52))
        else:
            p.rrect(c.at, 4.2, fill=(3, 3, 4))
            p.gradient((x0 + 0.9, y0 + 0.9, x1 - 0.6, y1 - 0.6), (20, 20, 21), (46, 46, 48), radius=3.6)
            p.gradient((x0 + 1.8, y0 + 1.8, x1 - 1.6, y1 - 1.6), (27, 27, 28), (22, 22, 23), radius=3)
            rim = 3.4
            slot = (x0 + rim * 1.25, y0 + rim, x1 - rim * 1.25, y1 - rim) if level else (x0 + rim, y0 + rim * 1.25, x1 - rim, y1 - rim * 1.25)
        p.rrect(slot, 1.4, fill=(4, 4, 5))
        floor = (slot[0] + 0.8, slot[1] + 1.2, slot[2] - 0.6, slot[3] - 0.6)
        p.gradient(floor, *(((104, 104, 106), (150, 150, 152)) if "pale" in words else ((13, 13, 14), (24, 24, 25))), radius=1)
        stop = round(pos * (c.positions - 1)) / (c.positions - 1) * 2 - 1
        cx, cy = (x0 + x1) / 2 + (stop * c.reach if level else 0), (y0 + y1) / 2 + (0 if level else stop * c.reach)
        w, h = (along, across) if level else (across, along)
        thumb = (cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2)
        shade = (thumb[0] + 0.6, thumb[1] + 1, thumb[2] + 2.6, thumb[3] + 1.6)
        p.glow(slot, lambda d, col: d.rounded_rectangle(p.b(shade), radius=p.n(1.6), fill=col), (0, 0, 0), 1.1, 0.75, over=True)
        p.rrect(thumb, 1.8, fill=(3, 3, 4))
        p.gradient((thumb[0] + 0.5, thumb[1] + 0.5, thumb[2] - 0.5, thumb[3] - 0.5), (62, 62, 64), (28, 28, 29), radius=1.5)
        p.gradient((thumb[0] + 1.3, thumb[1] + 1.3, thumb[2] - 1.3, thumb[3] - 1.3), (37, 37, 38), (31, 31, 32), radius=1)
        across, along = (h, w) if level else (w, h)

        def bar(half, far, fill):
            p.rrect((cx - half, cy - far, cx + half, cy + far) if level else (cx - far, cy - half, cx + far, cy + half), 0.4, fill=fill)

        if "bare" in words:
            # A raised rib across the thumb, a slit along its top.
            ridge = along * 0.22
            bar(ridge + 0.5, across / 2 - 1.2, (74, 74, 76))
            bar(ridge, across / 2 - 1.2, (43, 43, 44))
            bar(0.8, across * 0.27, (7, 7, 8))
        else:
            bar(0.75, across * 0.32, (236, 236, 238))

    def switch_sprite(self, c, pos):
        """(image, pixel position) of a slide switch with its thumb at the stop nearest `pos`."""
        k = ("switch", c.at, round(pos * (c.positions - 1)))
        if k not in self._sprites:
            x0, y0, x1, y1 = c.at
            p = Painter((x0 - 1, y0 - 1, x1 + 1, y1 + 1), self.scale, self.narrow)
            self._switch(p, c, pos)
            self._sprites[k] = (p.finish(), p.px)
        return self._sprites[k]

    # -- meters ---------------------------------------------------------------------

    def _round_meter(self, p, m, across, along):
        """A column of round LEDs, unlit, in a black window with round ends."""
        x0, y0, x1, y1 = m.box
        box = (x0 - across, y0 - along, x1 + across, y1 + along)
        r = (box[2] - box[0]) / 2
        p.rrect((box[0] - 0.7, box[1] - 0.7, box[2] + 0.7, box[3] + 0.9), r + 0.7, fill=(74, 74, 76))
        p.rrect(box, r, fill=(3, 3, 4))
        p.gradient((box[0] + 0.8, box[1] + 0.8, box[2] - 0.8, box[3] - 0.8), (24, 24, 25), (17, 17, 18), radius=r - 0.8)
        for seg, color in self._segments(m):
            r = (seg[2] - seg[0]) / 2
            p.rrect((seg[0] - 0.5, seg[1] - 0.5, seg[2] + 0.5, seg[3] + 0.5), r + 0.5, fill=(6, 6, 7))
            p.rrect(seg, r, fill=ART._dim(color, 0.2))

    # -- plates ---------------------------------------------------------------------

    @staticmethod
    def _mesh(p, box, base, peak, light):
        """A printed area in a fine halftone: rows of small grey dots, every
        other row half a step along."""
        p.lit(box, base, peak, light)
        x0, y0, x1, y1 = box
        step = 0.65 * F.UNITS_PER_MM
        for j in range(int((y1 - y0) / (step / 2))):
            y = y0 + (j + 0.5) * step / 2
            for i in range(int((x1 - x0) / step + (0.5 if j % 2 else 0))):
                p.circle(x0 + (i + (0.25 if j % 2 else 0.75)) * step, y, step * 0.21, fill=(112, 113, 116))

    # -- ports ----------------------------------------------------------------------

    def _combo(self, p, cx, cy, r, latch):
        """An XLR and jack socket: a dark collar round its insert, with the
        jack's hole and the three contacts' in it."""
        p.circle(cx, cy, r + 0.8, fill=(6, 6, 7))
        self._slant(p, cx, cy, r, (92, 92, 94), (24, 24, 25))
        self._slant(p, cx, cy, r * 0.955, (40, 40, 41), (66, 66, 67))
        self._slant(p, cx, cy, r * 0.86, (22, 22, 23), (108, 108, 110))
        p.circle(cx, cy, r * 0.835, fill=(4, 4, 5))
        if latch:
            p.d.pieslice(p.c(cx, cy, r * 0.93), 242, 298, fill=(5, 5, 6))
        self._slant(p, cx, cy, r * 0.64, (66, 66, 67), (30, 30, 31))
        self._slant(p, cx, cy, r * 0.61, (44, 44, 45), (39, 39, 40))
        if latch:
            p.rrect((cx - r * 0.13, cy - r * 0.66, cx + r * 0.13, cy - r * 0.55), 0.3, fill=(5, 5, 6))
        self._slant(p, cx, cy, r * 0.31, (18, 18, 19), (78, 78, 80))
        for dx, dy, hole in ((0, 0, 0.285), (-0.33, 0.0, 0.125), (0.33, 0.0, 0.125), (0, 0.33, 0.125)):
            p.circle(cx + dx * r, cy + dy * r, hole * r, fill=(3, 3, 4))

    def _door(self, p, box):
        """The sliding door over a USB port, its ridge along the side it is
        pushed by: the foot of a wide one, the left of a tall one."""
        x0, y0, x1, y1 = box
        p.rrect((x0 - 1.4, y0 - 1.4, x1 + 1.4, y1 + 1.4), 1.6, fill=(2, 2, 3))
        p.gradient(box, (58, 58, 59), (47, 47, 48), radius=0.8)
        if x1 - x0 > y1 - y0:
            p.gradient((x0, y0, x1, y0 + 6.6), (22, 22, 23), (42, 42, 43), radius=0.8)
            p.line([(x0 + 0.6, y0 + 6.8), (x1 - 0.6, y0 + 6.8)], (82, 82, 84), 0.7)
            ridge = y1 - 7.6
            p.line([(x0 + 1.4, ridge - 0.6), (x1 - 1.4, ridge - 0.6)], (92, 92, 94), 0.8)
            p.gradient((x0 + 0.8, ridge, x1 - 0.8, y1 - 0.8), (30, 30, 31), (64, 64, 66), radius=0.8)
            p.gradient((x0 + 1.4, ridge + 0.8, x1 - 1.4, y1 - 3), (40, 40, 41), (46, 46, 47), radius=0.6)
        else:
            ridge = x0 + 5.4
            p.gradient((x0, y0, ridge, y1), (30, 30, 31), (22, 22, 23), radius=0.8)
            p.line([(ridge - 1.6, y0 + 1), (ridge - 1.6, y1 - 1)], (76, 76, 78), 0.8)
            p.line([(ridge + 0.4, y0 + 1), (ridge + 0.4, y1 - 1)], (8, 8, 9), 0.9)
            p.gradient((x1 - 4.6, y0 + 0.6, x1 - 0.6, y1 - 0.6), (34, 34, 35), (27, 27, 28), radius=0.6)

    def _steel_screw(self, p, cx, cy, r):
        """A domed steel screw on the panel, lit from its upper left."""
        p.circle(cx + r * 0.06, cy + r * 0.1, r * 1.04, fill=(6, 6, 7))
        self._slant(p, cx, cy, r, (176, 174, 168), (62, 61, 58))
        self._slant(p, cx, cy, r * 0.72, (138, 136, 131), (104, 103, 99))
        for dx, dy in ((0.52, 0.13), (0.13, 0.52)):
            p.rrect((cx - r * dx, cy - r * dy, cx + r * dx, cy + r * dy), r * 0.08, fill=(16, 15, 14))
        p.circle(cx, cy, r * 0.24, fill=(16, 15, 14))

    @staticmethod
    def _lid(p, box):
        """The flush lid of a USB port in a narrow gap, a hollow for the thumb
        at its foot and the lit edge of the opening under it."""
        x0, y0, x1, y1 = box
        foot = y1 - (y1 - y0) * 0.24
        p.rrect((x0 - 0.5, y0 - 0.5, x1 + 0.5, y1), 1, fill=(3, 3, 4))
        p.line([(x0 + 1, y1 + 0.3), (x1 - 1, y1 + 0.3)], (150, 150, 152), 0.7)
        p.gradient((x0 + 1.4, y0 + 1.6, x1 - 1.4, foot), (60, 60, 61), (50, 50, 51), radius=1)
        cx, wide, high = (x0 + x1) / 2, (x1 - x0) * 0.33, (foot - y0) * 0.24
        p.glow((x0 + 1.4, y0 + 1.6, x1 - 1.4, foot), lambda d, c: d.pieslice(
            p.b((cx - wide, foot - high, cx + wide, foot + high)), 180, 360, fill=c), (84, 84, 86), 0.5, 1.0, over=True)
        p.glow((x0 + 1.4, y0 + 1.6, x1 - 1.4, foot), lambda d, c: d.pieslice(
            p.b((cx - wide * 0.97, foot - high * 0.86, cx + wide * 0.97, foot + high)), 180, 360, fill=c), (34, 34, 35), 0.9, 1.0, over=True)

    def _hatch(self, p, box, foot):
        """A USB port's well behind a flap with a notch for the thumb, `foot`
        of the well open under it."""
        x0, y0, x1, y1 = box
        p.rrect((x0 - 0.7, y0 - 0.7, x1 + 0.7, y1 + 0.9), 4.6, fill=(66, 66, 68))
        p.rrect(box, 4, fill=(3, 3, 4))
        p.gradient((x0 + 1.4, y0 + 1.4, x1 - 1.4, y1 - 1.4), (44, 44, 45), (62, 62, 64), radius=3)
        p.rrect((x0 + 3, y0 + 3, x1 - 3, y1 - 3), 2.2, fill=(6, 6, 7))
        x0, y0, x1, y1 = x0 + 5.4, y0 + 3.6, x1 - 5.4, y1 - 3.6
        p.gradient((x0, y1 - foot, x1, y1), (24, 24, 25), (42, 42, 43), radius=0.8)
        sill = y1 - foot
        p.rrect((x0 - 0.6, sill, x1 + 0.6, sill + 1.6), 0.4, fill=(4, 4, 5))
        p.gradient((x0, y0, x1, y0 + 5), (22, 22, 23), (36, 36, 37), radius=0.6)
        p.gradient((x0, y0 + 5, x1, sill), (50, 50, 51), (44, 44, 45), radius=0.6)
        p.line([(x0, y0 + 5), (x1, y0 + 5)], (70, 70, 72), 0.6)
        p.line([(x0 + 0.6, sill - 0.3), (x1 - 0.6, sill - 0.3)], (86, 86, 88), 0.7)
        cx, wide, high = (x0 + x1) / 2, 12.4, 6.9
        notch = (cx - wide, sill - high, cx + wide, sill + high)
        p.glow((x0, y0, x1, sill), lambda d, c: d.pieslice(p.b(notch), 180, 360, fill=c), (12, 12, 13), 0.5, 1.0, over=True)

    def _dish(self, p, cx, cy, r):
        """The hollow a key sits in, its far side catching the light."""
        self._slant(p, cx, cy, r, (17, 17, 18), (25, 25, 26))
        self._slant(p, cx, cy, r * 0.93, (11, 11, 12), (19, 19, 20))
        rim = (cx - r * 0.96, cy - r * 0.96, cx + r * 0.96, cy + r * 0.96)
        self._glint(p, rim, 34, 88, r * 0.17, 205, 1.5)

    @staticmethod
    def _glint(p, box, middle, half, wide, grey, blur):
        """The light an edge catches: strongest at `middle` degrees, clockwise
        from the right, and gone `half` degrees from there."""
        def arc(d, c):
            for i in range(-half, half, 4):
                share = math.cos(math.radians(90 * i / half)) ** 1.5
                d.arc(p.b(box), middle + i, middle + i + 5, fill=c[:3] + (round(c[3] * share),), width=p.w(wide))
        p.glow(box, arc, (grey,) * 3, blur, 1.0, over=True)

    def _thin_jack(self, p, cx, cy, r):
        """A large headphone socket in a thin bright ring."""
        p.circle(cx, cy, r, fill=(52, 52, 54))
        p.circle(cx, cy, r * 0.95, fill=(5, 5, 6))
        self._slant(p, cx, cy, r * 0.87, (190, 160, 40), (246, 226, 104))
        self._slant(p, cx, cy, r * 0.79, (250, 236, 140), (166, 132, 28))
        p.circle(cx, cy, r * 0.69, fill=(2, 2, 3))

    def _brass_jack(self, p, cx, cy, r):
        """A large headphone socket in a pale gold ring."""
        p.circle(cx, cy, r, fill=(62, 60, 56))
        p.circle(cx, cy, r * 0.965, fill=(5, 5, 6))
        self._slant(p, cx, cy, r * 0.87, (240, 218, 166), (176, 138, 74))
        self._slant(p, cx, cy, r * 0.77, (156, 120, 60), (222, 190, 124))
        self._slant(p, cx, cy, r * 0.64, (92, 68, 30), (150, 118, 64))
        p.circle(cx, cy, r * 0.585, fill=(2, 2, 3))
