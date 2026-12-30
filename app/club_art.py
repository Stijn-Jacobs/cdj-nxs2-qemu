# SPDX-License-Identifier: GPL-2.0-or-later
"""The parts of the smaller DJ mixers' panels, for any console face that names
them (face.py lists the words): knobs in a wide smooth band, a selector in a
ring, sloped fader caps, two slide switches, keys and the printed dots."""

import math

from app import face as F, painter as ART
from app.painter import Painter

NOTCHES = 12

# A banded knob: its band from top to foot, how far in that goes, the slope
# inside it, the lit rim of its cap, how far out the cap's top goes and that
# from top to foot, the hollow of a notch, and where its pointer ends.
BANDED = {
    "banded": ((66, 66, 67), (34, 34, 35), 0.84, (15, 15, 16), (88, 88, 90), 0.645, (58, 58, 59), (46, 46, 47), (6, 6, 7), 0.94),
    "bright banded": ((236, 236, 237), (134, 134, 136), 0.81, (12, 12, 13), (50, 50, 51), 0.67, (52, 52, 53), (42, 42, 43), (6, 6, 7),
                      0.93),
    "grey banded": ((154, 154, 156), (92, 92, 94), 0.83, (116, 116, 118), (166, 166, 168), 0.55, (142, 142, 144), (124, 124, 126),
                    (88, 88, 90), 0.78),
}
LOBED = "lobed"                         # a tall knob of spun bright metal
RINGED = "ringed"                       # a rotary switch: a bar across a dish in a ring
POINTER = (228, 228, 230)


def _round_box(cx, cy, r):
    return cx - r, cy - r, cx + r, cy + r


class ClubParts:

    CLUB_KNOBS = (*BANDED, LOBED, RINGED)

    # -- knobs ------------------------------------------------------------------

    def _club_knob(self, r, a, kind, turn=0.0):
        """A knob pointing at angle `a`, or an endless one (None), turned
        `turn` radians, with its shadow."""
        p = self._cast(r)
        at = turn if a is None else a
        if kind == LOBED:
            self._lobed_cap(p, r, at)
            line = (-0.14, 1.08, 0.24, (178, 178, 180))
        elif kind == RINGED:
            self._ringed_cap(p, r, at)
            line = (-0.03, 1.02, 0.14, POINTER)
        else:
            self._banded_cap(p, r, at, kind)
            line = (-0.03, BANDED[kind][-1], 0.14, POINTER)
        if a is not None:
            self._raised_line(p, r, a, *line)
        self._shadow(p, r, r * 0.12, r * 0.16, 0.75)
        return p.finish()

    @staticmethod
    def _raised_line(p, r, a, start, end, wide, ink):
        """A knob's pointer: a round-ended rib, its edge a little darker."""
        # Rounded, so that a knob at its centre points straight up.
        ux, uy = round(math.cos(a), 6), round(math.sin(a), 6)
        for width, tone in ((wide, ART._mix(ink, (0, 0, 0), 0.28)), (wide * 0.74, ink)):
            near, far = r * (start + wide / 2), r * (end - wide / 2)
            p.line([(near * ux, near * uy), (far * ux, far * uy)], tone, r * width)
            for d in (near, far):
                p.circle(d * ux, d * uy, r * width / 2, fill=tone)

    @staticmethod
    def _notched(p, r, turn, n, depth, top, foot):
        """A flat top with `n` round notches cut in its edge."""
        layer = Painter((-r, -r, r, r), p.scale, p.narrow)
        layer.gradient((-r, -r, r, r), top, foot, ellipse=True)
        for i in range(n):
            b = turn + (i + 0.5) * 2 * math.pi / n
            layer.circle(r * 1.03 * math.cos(b), r * 1.03 * math.sin(b), r * depth, fill=(0, 0, 0, 0))
        x, y = layer.px[0] - p.px[0], layer.px[1] - p.px[1]
        p.img.alpha_composite(layer.img, (round(x * ART.SS), round(y * ART.SS)))

    def _banded_cap(self, p, r, turn, kind):
        band, band_foot, inner, slope, rim, top, light, foot, hollow, _ = BANDED[kind]
        p.circle(0, 0, r, fill=ART._mix(band_foot, (0, 0, 0), 0.45))
        p.gradient((-r * 0.985, -r * 0.985, r * 0.985, r * 0.985), band, band_foot, ellipse=True)
        p.circle(0, 0, r * inner, fill=ART._mix(slope, band_foot, 0.5))
        p.circle(0, 0, r * (inner - 0.015), fill=slope)
        # The cap's wall, dark at its foot, and the flat top in a lit rim.
        wall = top + min(0.13, (inner - top) * 0.75)
        p.gradient((-r * wall, -r * wall, r * wall, r * wall), ART._mix(slope, rim, 0.24), ART._mix(slope, rim, 0.12), ellipse=True)
        edge = r * (top + 0.02)
        p.gradient((-edge, -edge, edge, edge), rim, ART._mix(rim, light, 0.75), ellipse=True)
        p.gradient((-r * top, -r * top, r * top, r * top), light, foot, ellipse=True)
        # The notches run down the wall, round at their upper end.
        for grow, ink in ((0.016, ART._mix(rim, light, 0.4)), (0, hollow)):
            for i in range(NOTCHES):
                b = turn + i * 2 * math.pi / NOTCHES
                ux, uy = math.cos(b), math.sin(b)
                half = 0.092 * top / 0.66 + grow
                near, far = r * (top + 0.035), r * wall
                p.circle(near * ux, near * uy, r * half, fill=ink)
                if not grow:
                    p.line([(near * ux, near * uy), (far * ux, far * uy)], ink, r * half * 2)
        p.circle(0, 0, r * (inner - 0.01), outline=ART._mix(slope, (0, 0, 0), 0.22), width=r * 0.02)

    def _lobed_cap(self, p, r, turn):
        lobes = 14
        self._notched(p, r, turn, lobes, 0.13, (92, 92, 94), (52, 52, 54))
        layer = Painter((-r, -r, r, r), p.scale, p.narrow)
        layer.chrome(0, 0, r * 0.95, tint=(-14, -14, -13), lobes=2, spin=-20)
        for i in range(lobes):
            b = turn + (i + 0.5) * 2 * math.pi / lobes
            layer.circle(r * 1.02 * math.cos(b), r * 1.02 * math.sin(b), r * 0.16, fill=(0, 0, 0, 0))
        p.img.alpha_composite(layer.img, (round((layer.px[0] - p.px[0]) * ART.SS), round((layer.px[1] - p.px[1]) * ART.SS)))
        p.circle(0, 0, r * 0.8, fill=(96, 96, 98))
        p.chrome(0, 0, r * 0.785, tint=(-12, -12, -11), lobes=3, spin=25)

    @staticmethod
    def _ringed_cap(p, r, turn):
        p.circle(0, 0, r, fill=(20, 20, 21))
        p.gradient((-r * 0.985, -r * 0.985, r * 0.985, r * 0.985), (58, 58, 60), (30, 30, 31), ellipse=True)
        dish, half = r * 0.81, 0.4
        p.circle(0, 0, dish + r * 0.02, fill=(5, 5, 6))
        p.gradient((-dish, -dish, dish, dish), (32, 32, 33), (9, 9, 10), ellipse=True)
        ux, uy = math.cos(turn), math.sin(turn)
        end = dish * 0.98
        arc = [math.asin(half * r / end) * (i / 8 - 1) for i in range(17)]

        def bar(grow, near, far):
            pts = [(near * math.cos(b), (end * math.sin(b)) * grow) for b in arc]
            pts += [(-far * math.cos(b), (end * math.sin(b)) * grow) for b in arc[::-1]]
            return [p.p(u * ux - v * uy, u * uy + v * ux) for u, v in pts]
        p.d.polygon(bar(1.06, end, end), fill=(4, 4, 5))
        p.d.polygon(bar(1, end, end), fill=(82, 82, 84))
        p.d.polygon(bar(1, end * 0.955, end * 0.955), fill=(45, 45, 46))

    # -- faders -----------------------------------------------------------------

    def _moulded_cap(self, w, h, level, kind):
        """`sloped`: a black cap whose four sides slope down from a flat
        top, a broad white line across all of it."""
        if kind != "sloped":
            return super()._moulded_cap(w, h, level, kind)
        across, along = (h, w) if level else (w, h)
        reach = across * 0.5 + 10
        p = Painter((-reach, -reach, reach, reach), self.scale, self.narrow)

        def quad(x0, y0, x1, y1):
            # A crossfader's is the same cap, turned to the left.
            return (y0, -x1, y1, -x0) if level else (x0, y0, x1, y1)
        x, y = across / 2, along / 2
        outer = quad(-x, -y, x, y)
        inner = quad(-x + across * 0.085, -y + along * 0.17, x - across * 0.085, y - along * 0.17)
        p.rrect(outer, 1.4, fill=(5, 5, 6))
        box = tuple(v + d for v, d in zip(outer, (0.5, 0.5, -0.5, -0.5)))
        self._slopes(p, box, inner, ((27, 27, 28), (22, 22, 23), (18, 18, 19), (14, 14, 15)))
        p.gradient(inner, (55, 55, 56), (37, 37, 38), radius=0.6)
        rim = tuple(v + d for v, d in zip(inner, (0.8, 0.9, -0.8, -0.8)))
        p.gradient(rim, (43, 43, 44), (40, 40, 41), radius=0.4)
        thick = along * 0.085
        for grow, ink in ((0.7, (8, 8, 9)), (0, (206, 206, 208)), (-0.45, (238, 238, 240))):
            p.rrect(quad(-x + 1.2 - grow / 2, -thick - grow, x - 1.2 + grow / 2, thick + grow), thick * 0.8, fill=ink)
        cast = (outer[0] + 1.5, outer[1] + 2.5, outer[2] + 1.5, outer[3] + 3.5)
        p.glow(cast, lambda d, col: d.rounded_rectangle(p.b(cast), radius=p.n(3), fill=col), (0, 0, 0), 2, 0.8)
        return p.finish()

    # -- slide switches -----------------------------------------------------------

    def _k_slide_framed(self, p, key, lit, down):
        """A small slide switch deep in a moulded frame, a fine line round its
        floor; its stops are 2 mm apart."""
        x0, y0, x1, y1 = key.box
        stop, stops = key.thumb
        p.rrect(key.box, 3.6, fill=(56, 56, 58))
        p.rrect((x0 + 0.3, y0 + 0.3, x1 - 0.5, y1 - 0.8), 3.4, fill=(3, 3, 4))
        p.gradient((x0 + 1.2, y0 + 1.2, x1 - 1.2, y1 - 1.4), (25, 25, 26), (31, 31, 32), radius=2.8)
        m = 4.4
        p.rrect((x0 + m, y0 + m * 0.95, x1 - m, y1 - m * 0.95), 1.8, fill=(4, 4, 5))
        p.rrect((x0 + m, y0 + m * 0.95, x1 - m, y1 - m * 0.95), 1.8, outline=(116, 116, 118), width=0.55)
        cx, cy = (x0 + x1) / 2 + (stop - (stops - 1) / 2) * 2 * F.UNITS_PER_MM, (y0 + y1) / 2
        self._slotted_thumb(p, (cx - 7.8, cy - 9.2, cx + 7.8, cy + 9.2), 1.4, 6.6)

    def _k_slide_printed(self, p, key, lit, down, edge=(158, 158, 160)):
        """A slide switch level with the panel in a printed outline, its broad
        thumb hollow at both sides."""
        x0, y0, x1, y1 = key.box
        stop, stops = key.thumb
        p.rrect(key.box, 2.6, fill=edge)
        p.rrect((x0 + 0.8, y0 + 0.8, x1 - 0.8, y1 - 0.8), 2, fill=(7, 7, 8))
        half, gap = 14, 1.6
        travel = (x1 - x0) / 2 - half - gap
        cx = (x0 + x1) / 2 + travel * (2 * stop / (stops - 1) - 1)
        top, foot = y0 + gap * 1.2, y1 - gap * 1.4
        p.rrect((cx - half - 0.8, top - 0.8, cx + half + 0.8, foot + 1), 2.4, fill=(1, 1, 2))
        p.gradient((cx - half, top, cx + half, foot), (52, 52, 54), (20, 20, 21), radius=2)
        for side in (-1, 1):
            a, b = sorted((cx + side * 6, cx + side * (half - 0.8)))
            p.gradient((a, top + 1, b, foot - 1), (34, 34, 35), (24, 24, 25), radius=1.6)
        self._slotted_thumb(p, (cx - 6, top + 1.2, cx + 6, foot - 1.2), 1.6, (foot - top) * 0.32)

    def _k_slide_flush(self, p, key, lit, down):
        """The same in a thin dark edge."""
        self._k_slide_printed(p, key, lit, down, (68, 68, 70))

    def _k_slide_sunk(self, p, key, lit, down):
        """A small slide switch in a slot at the bottom of a wide moulded
        recess, a white line on its thumb; its stops are 2 mm apart."""
        x0, y0, x1, y1 = key.box
        stop, stops = key.thumb
        p.rrect((x0, y0, x1, y1), 4.6, fill=(84, 84, 86))
        p.rrect((x0, y0, x1 - 0.5, y1 - 0.9), 4.4, fill=(3, 3, 4))
        p.gradient((x0 + 0.9, y0 + 0.9, x1 - 1.3, y1 - 1.7), (10, 10, 11), (22, 22, 23), radius=3.6)
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        slot = (cx - 19.6, cy - 10.9, cx + 19.6, cy + 10.9)
        p.rrect(slot, 3.4, fill=(58, 58, 60))
        p.rrect((slot[0], slot[1], slot[2] - 0.5, slot[3] - 0.6), 3.2, fill=(2, 2, 3))
        at = cx + (stop - (stops - 1) / 2) * 2 * F.UNITS_PER_MM
        thumb = (at - 8.5, cy - 10.1, at + 8.5, cy + 10.1)
        p.rrect((thumb[0] - 0.7, thumb[1], thumb[2] + 1.2, thumb[3] + 0.6), 1.8, fill=(1, 1, 2))
        p.gradient(thumb, (58, 58, 60), (18, 18, 19), radius=1.6)
        p.gradient((thumb[0] + 1.2, thumb[1] + 1.4, thumb[2] - 1.2, thumb[3] - 1.4), (36, 36, 37), (28, 28, 29), radius=1)
        p.rrect((at - 0.85, cy - 7.2, at + 0.85, cy + 7.2), 0.5, fill=(236, 236, 238))

    # How far a lever's tip leans out past the ends of its slot, in face units.
    LEAN = 9

    def _k_slide_lever(self, p, key, lit, down):
        """A metal lever in a round-ended slot, seen from above: at an end stop
        it leans over that end, in the middle it stands and shows its tip."""
        x0, y0, x1, y1 = key.box
        stop, stops = key.thumb
        half, cx, cy = (y1 - y0) / 2, (x0 + x1) / 2, (y0 + y1) / 2
        p.rrect((x0 - 0.7, y0 - 0.7, x1 + 0.7, y1 + 0.7), half + 0.7, fill=(72, 72, 74))
        p.rrect((x0 - 0.7, y0 - 0.7, x1 + 0.4, y1 - 0.2), half + 0.5, fill=(18, 18, 19))
        p.gradient(key.box, (2, 2, 3), (14, 14, 15), radius=half)
        lean = 2 * stop / (stops - 1) - 1
        tip = cx + lean * (x1 - x0 + 1.8) / 2
        thick = half * 0.8
        foot = cx - lean * thick * 0.2
        shade = (min(tip, foot) - thick, cy - thick + 2.4, max(tip, foot) + thick, cy + thick + 2.4)
        p.glow(key.box, lambda d, c: d.rounded_rectangle(p.b(shade), radius=p.n(thick), fill=c), (0, 0, 0), 1.6, 0.8, over=True)
        # The stem, a bright line high on it and a second one near its foot.
        stem = (min(tip, foot) - thick, cy - thick, max(tip, foot) + thick, cy + thick)
        p.gradient(stem, (126, 128, 128), (30, 31, 31), radius=thick)
        for share, wide, ink in ((-0.42, 0.34, (176, 178, 178)), (0.02, 0.5, (62, 64, 64)), (0.52, 0.12, (150, 152, 152))):
            y, w = cy + thick * share, thick * wide / 2
            p.rrect((stem[0] + thick * 0.6, y - w, stem[2] - thick * 0.6, y + w), w, fill=ink)
        r = half * 0.8
        p.circle(tip, cy, r + 0.5, fill=(96, 98, 98))
        p.gradient((tip - r, cy - r, tip + r, cy + r), (246, 246, 247), (206, 206, 208), ellipse=True)

    @staticmethod
    def _slotted_thumb(p, box, slot, reach):
        """A switch's thumb with one groove down its middle."""
        x0, y0, x1, y1 = box
        p.rrect((x0 - 0.8, y0 - 0.8, x1 + 0.8, y1 + 1), 1.8, fill=(1, 1, 2))
        p.gradient(box, (68, 68, 70), (24, 24, 25), radius=1.4)
        p.gradient((x0 + 0.9, y0 + 0.9, x1 - 0.9, y1 - 0.9), (43, 43, 44), (36, 36, 37), radius=1)
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        p.rrect((cx - slot, cy - reach, cx + slot, cy + reach), 0.3, fill=(5, 5, 6))
        p.line([(cx + slot, cy - reach), (cx + slot, cy + reach)], (62, 62, 64), 0.4)

    # -- keys -------------------------------------------------------------------

    def _k_stud(self, p, key, lit, down):
        """A small round key with a flat matte top in a bevel, its LED in the middle."""
        cx, cy, r = key.circle
        self._gap_ring(p, cx, cy, r)
        cap = r * 0.82
        p.gradient((cx - cap, cy - cap, cx + cap, cy + cap), (98, 98, 100), (24, 24, 25), ellipse=True)
        flat = cap * 0.82
        p.circle(cx, cy, flat, fill=(24, 24, 25) if down else (40, 40, 41))
        if key.dot:
            self._led(p, cx, cy, r * 0.32, key.dot, lit)

    def _k_printed_ring(self, p, key, lit, down):
        """A round gloss black key, its legend white on it, in a printed ring."""
        cx, cy, r = key.circle
        p.circle(cx, cy, r, fill=self.ink)
        p.circle(cx, cy, r - 1.5, fill=(15, 15, 16))
        self._gap_ring(p, cx, cy, r * 0.83)
        cap = r * 0.75
        p.gradient((cx - cap, cy - cap, cx + cap, cy + cap), (30, 30, 32) if down else (62, 62, 64), (7, 7, 8), ellipse=True)
        p.gradient((cx - cap * 0.95, cy - cap * 0.93, cx + cap * 0.95, cy + cap * 0.97), (30, 30, 31), (5, 5, 6), ellipse=True)
        self._legend(p, key, cx, cy, lit)

    def _k_lamp_ring(self, p, key, lit, down):
        """A round key whose lens lights, a ring round it glowing deep in the
        same colour."""
        cx, cy, r = key.circle
        self._gap_ring(p, cx, cy, r)
        ring, lens = r * 0.93, r * 0.725
        glow = ART._mix(key.color, (0, 0, 0), 0.68)
        p.circle(cx, cy, ring, fill=glow if lit else (30, 30, 32))
        p.circle(cx, cy, r * 0.82, fill=ART._mix(glow, (0, 0, 0), 0.5) if lit else (17, 17, 18))
        p.circle(cx, cy, lens + 0.8, fill=(3, 3, 6))
        box = (cx - lens, cy - lens, cx + lens, cy + lens)
        if lit:
            edge, middle = key.color, ART._mix(key.color, (170, 245, 255), 0.75)
        else:
            edge, middle = ART._dim(key.color, 0.36), ART._dim(key.color, 0.5)
        if down:
            edge = ART._mix(edge, (0, 0, 0), 0.2)

        def fill(w, h):
            spot = ART.Image.radial_gradient("L").resize((w, h), ART.Image.BICUBIC).point(lambda v: min(255, round(v * 1.5)))
            return ART.Image.composite(ART.Image.new("RGB", (w, h), edge), ART.Image.new("RGB", (w, h), middle), spot).convert("RGBA")
        p._paste(fill, box, ellipse=True)

    def _k_lamp_dish(self, p, key, lit, down):
        """A round key whose lens lights, standing in a black dish; brightest
        in its middle if it has a `top` colour."""
        cx, cy, r = key.circle
        p.circle(cx, cy, r, fill=(24, 24, 25))
        p.gradient((cx - r * 0.96, cy - r * 0.96, cx + r * 0.96, cy + r * 0.96), (3, 3, 4), (30, 30, 32), ellipse=True)
        lens = r * 0.76
        if lit:
            p.glow((cx - lens, cy - lens, cx + lens, cy + lens), lambda d, c: d.ellipse(p.c(cx, cy, lens), fill=c), key.color, r * 0.1, 0.5)
        p.circle(cx, cy, lens + 0.8, fill=(3, 3, 5))
        edge = key.color if lit else ART._dim(key.color, 0.36)
        top = ART._mix(edge, (255, 255, 255), 0.12)
        if down:
            edge, top = (ART._mix(c, (0, 0, 0), 0.2) for c in (edge, top))
        p.circle(cx, cy, lens, fill=edge)
        if lit and key.top:
            p._paste(self._spot(edge, key.top), _round_box(cx, cy, lens * 0.96), ellipse=True)
        else:
            p.circle(cx, cy, lens * 0.93, fill=top)

    def _k_lamp_cap(self, p, key, lit, down):
        """A round translucent cap that lights through, bevelled at its edge,
        brightest in its middle if it has a `top` colour."""
        cx, cy, r = key.circle
        p.circle(cx, cy, r + 1.2, fill=(3, 3, 4))
        if lit:
            p.glow(_round_box(cx, cy, r), lambda d, c: d.ellipse(p.c(cx, cy, r), fill=c), key.color, r * 0.12, 0.6)
        edge = key.color if lit else ART._dim(key.color, 0.34)
        if down:
            edge = ART._mix(edge, (0, 0, 0), 0.2)
        p.gradient(_round_box(cx, cy, r), ART._mix(edge, (255, 255, 255), 0.1), ART._mix(edge, (0, 0, 0), 0.25), ellipse=True)
        p._paste(self._spot(edge, key.top if lit and key.top else ART._mix(edge, (255, 255, 255), 0.06)), _round_box(cx, cy, r * 0.84), ellipse=True)

    @staticmethod
    def _spot(edge, middle):
        """A fill that goes from `middle` in its centre to `edge`."""
        def fill(w, h):
            spot = ART.Image.radial_gradient("L").resize((w, h), ART.Image.BICUBIC).point(lambda v: min(255, round(v * 1.4)))
            return ART.Image.composite(ART.Image.new("RGB", (w, h), edge), ART.Image.new("RGB", (w, h), middle), spot).convert("RGBA")
        return fill

    def _k_bevelled(self, p, key, lit, down):
        """A matte key with bevelled edges in a recess outlined in light."""
        x0, y0, x1, y1 = key.box
        p.rrect(key.box, 2.6, fill=(104, 104, 106))
        p.rrect((x0 + 0.6, y0 + 0.4, x1 - 0.6, y1 - 0.8), 2.3, fill=(3, 3, 4))
        cap = (x0 + 2.4, y0 + 2.4, x1 - 2.4, y1 - 2.6)
        p.gradient(cap, (84, 84, 86) if not down else (40, 40, 42), (20, 20, 21), radius=1.4)
        p.gradient((cap[0] + 1.3, cap[1] + 1.3, cap[2] - 1.3, cap[3] - 1.3), (27, 27, 28) if down else (43, 43, 44),
                   (24, 24, 25) if down else (38, 38, 39), radius=0.8)
        self._legend(p, key, (x0 + x1) / 2, (y0 + y1) / 2, False)

    @staticmethod
    def _port_lid(p, box):
        """A USB socket behind its closed sliding lid, a thumb's dent at the
        lid's foot."""
        x0, y0, x1, y1 = box
        w, h = x1 - x0, y1 - y0
        p.rrect(box, 2.6, fill=(1, 1, 2), outline=(48, 48, 50), width=0.7)
        lid = (x0 + w * 0.05, y0 + h * 0.07, x1 - w * 0.05, y1 - h * 0.06)
        p.rrect(lid, 2.2, fill=(74, 74, 77))
        p.gradient((lid[0] + 0.5, lid[1] + 0.6, lid[2] - 0.5, lid[3] - 0.4), (45, 45, 47), (32, 32, 34), radius=2)
        mid, foot = (x0 + x1) / 2, lid[3] - 0.4
        for reach, ink in ((0.235, (22, 22, 23)), (0.21, (27, 27, 28))):
            p.d.pieslice(p.b((mid - w * reach, foot - h * reach * 1.2, mid + w * reach, foot + h * reach * 1.2)), 180, 360, fill=ink)

    @staticmethod
    def _port_combo(p, cx, cy, r):
        """A socket that takes an XLR or a large jack plug: a ring, a round
        gap with the plug's key at its top, and a core with three contacts."""
        p.circle(cx, cy, r, fill=(12, 12, 13))
        p.gradient((cx - r * 0.98, cy - r * 0.98, cx + r * 0.98, cy + r * 0.98), (92, 92, 94), (26, 26, 27), ellipse=True)
        p.gradient((cx - r * 0.93, cy - r * 0.93, cx + r * 0.93, cy + r * 0.93), (56, 56, 58), (34, 34, 35), ellipse=True)
        gap, core = r * 0.84, r * 0.635
        p.circle(cx, cy, gap, fill=(5, 5, 6))
        p.d.pieslice(p.c(cx, cy, r * 0.93), 238, 302, fill=(5, 5, 6))
        p.circle(cx, cy, core + 0.5, fill=(82, 82, 84))
        p.gradient((cx - core, cy - core, cx + core, cy + core), (58, 58, 60), (44, 44, 45), ellipse=True)
        p.rrect((cx - r * 0.095, cy - core - 1, cx + r * 0.095, cy - core + r * 0.08), 0.3, fill=(5, 5, 6))
        for grow, ink in ((0.7, (74, 74, 76)), (0, (3, 3, 4))):
            p.circle(cx, cy, r * 0.35 + grow, fill=ink)
            for dx, dy in ((-1, 0), (1, 0), (0, 1)):
                p.circle(cx + dx * r * 0.345, cy + dy * r * 0.345, r * 0.115 + grow, fill=ink)
        p.circle(cx, cy, r * 0.35, fill=(3, 3, 4))

    @staticmethod
    def _port_dome(p, cx, cy, r):
        """The small black dome a status light shines in."""
        p.circle(cx, cy, r, fill=(66, 66, 68))
        p.circle(cx - 0.3, cy - 0.3, r - 0.6, fill=(2, 2, 3))
        p.gradient((cx - r * 0.84, cy - r * 0.84, cx + r * 0.84, cy + r * 0.84), (30, 30, 32), (6, 6, 7), ellipse=True)
        p.circle(cx, cy, r * 0.62, fill=(8, 8, 9))

    # -- print ------------------------------------------------------------------

    def _plate_label(self, p, x, y, text, size, plate, fit):
        """Black print on a printed plate, `plate` its "wide x high" in mm,
        the words `fit` mm wide if it says."""
        w, h = (float(v) * F.UNITS_PER_MM / 2 for v in plate.split("x"))
        p.rrect((x - w, y - h, x + w, y + h), 0.9, fill=ART._mix(self.ink, (140, 140, 140), 0.45))
        # Centred by the ink: capitals stand above a line's middle less than they do below it.
        foot = y - size * (0.17 if "∞" in text else 0.0675)
        if fit:
            self._fitted(p, x, foot, text, size, float(fit) * F.UNITS_PER_MM, (14, 14, 15), False)
        else:
            p.text(x, foot, text, size, (14, 14, 15))

    def _printed_panel(self, p, box, material):
        """The panel printed a shade lighter, or black, with a grid of dots
        1.1 mm apart on it or plain, as it is round a title."""
        x0, y0, x1, y1 = box
        p.d.rectangle(p.b(box), fill=(5, 5, 6) if "black" in material else (32, 32, 33))
        if "dots" not in material:
            return
        pitch = 1.1 * F.UNITS_PER_MM
        across, down = max(1, round((x1 - x0) / pitch)), max(1, round((y1 - y0) / pitch))
        for j in range(down):
            for i in range(across):
                p.circle(x0 + (i + 0.5) * (x1 - x0) / across, y0 + (j + 0.5) * (y1 - y0) / down, 0.52, fill=(168, 168, 170))
