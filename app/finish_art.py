# SPDX-License-Identifier: GPL-2.0-or-later
"""The finishes of the OPUS-QUAD and the OMNIS-DUO, for any console face that
names them (face.py lists the words): keys in a frame of light or flush in
the panel, scalloped and ribbed knobs with their shadow, moulded fader caps,
a jog with a grooved rim and a glass hub, and a rounded front edge."""

import math

from app import face as F, mixer_art, painter as ART
from app.painter import Painter

DARK_WELL = (3, 3, 4)
UNLIT_FRAME = (98, 98, 101)              # a key's frame of light, off: grey translucent plastic
UNLIT_SEGMENT = (43, 43, 44)
HUB_STEPS = 36                              # the places of a jog's position and cue point round its hub

# A black grooved rim's light, clockwise from the top.
DEEP_RUBBER = (44, 26, 22, 20, 18, 17, 18, 20, 24, 40, 62, 60)

# The same with hardly any light on it.
DIM_RUBBER = (36, 33, 28, 24, 21, 19, 19, 22, 28, 34, 38, 39)

# A rounded edge's light from its top line to its foot.
RAIL = (34, 26, 20, 17, 22, 34, 43, 46, 42, 34, 26, 19, 14, 11, 8, 12)


class Finishes:

    # -- keys -------------------------------------------------------------------

    def _k_bordered(self, p, key, lit, down):
        """A dark key whose light is a broad frame round its top."""
        x0, y0, x1, y1 = key.box
        p.rrect((x0 - 1.4, y0 - 1.4, x1 + 1.4, y1 + 1.8), 3, fill=(1, 1, 2))
        self._light_frame(p, key.box, key, lit, down, (y1 - y0) * 0.16)

    def _k_well(self, p, key, lit, down):
        """A small bordered key deep in a wide black collar; with a `legend`
        box it has no light, only its printed outline."""
        x0, y0, x1, y1 = key.box
        p.rrect((x0 - 0.8, y0 - 0.8, x1 + 0.8, y1 + 1.2), 5, fill=(52, 52, 54))
        p.rrect(key.box, 4.4, fill=DARK_WELL)
        p.gradient((x0 + 1.6, y0 + 1.6, x1 - 1.6, y1 - 1.6), (18, 18, 19), (40, 40, 42), radius=3.4)
        dx, dy = (x1 - x0) * 0.105, (y1 - y0) * 0.175
        inner = (x0 + dx, y0 + dy, x1 - dx, y1 - dy)
        p.rrect((inner[0] - 1, inner[1] - 1, inner[2] + 1, inner[3] + 1), 2.6, fill=(1, 1, 2))
        if key.legend == "box":
            p.gradient(inner, (40, 40, 42) if not down else (22, 22, 24), (27, 27, 28), radius=2)
            self._legend(p, key, (x0 + x1) / 2, (y0 + y1) / 2, False)
        else:
            self._light_frame(p, inner, key, lit, down, (y1 - y0) * 0.12)

    def _light_frame(self, p, box, key, lit, down, wide):
        x0, y0, x1, y1 = box
        if lit:
            p.glow(box, lambda d, c: d.rounded_rectangle(p.b(box), radius=p.n(2), fill=c), key.color, 2.2, 0.7)
            p.gradient(box, ART._mix(key.color, (255, 255, 255), 0.35), ART._mix(key.color, (0, 0, 0), 0.08), radius=2)
        else:
            p.gradient(box, UNLIT_FRAME, ART._mix(UNLIT_FRAME, (0, 0, 0), 0.35), radius=2)
        top = (x0 + wide, y0 + wide, x1 - wide, y1 - wide)
        p.rrect(top, 0.6, fill=(8, 8, 9))
        p.gradient((top[0] + 0.5, top[1] + 0.5, top[2] - 0.5, top[3] - 0.5),
                   (18, 18, 19) if down else (38, 38, 40), (28, 28, 30), radius=0.4)
        self._legend(p, key, (x0 + x1) / 2, (y0 + y1) / 2, lit)

    def _k_tile(self, p, key, lit, down):
        """A dark key in a black gap with a plain printed legend and no lamp;
        with `arch` its top and foot follow two circles."""
        x0, y0, x1, y1 = key.box
        if key.arch:
            cx, cy, inner, outer = key.arch

            def arched(grow):
                xs = [x0 - grow + (x1 - x0 + 2 * grow) * i / 24 for i in range(25)]
                return ([p.p(x, cy - math.sqrt((outer + grow) ** 2 - (x - cx) ** 2)) for x in xs]
                        + [p.p(x, cy - math.sqrt((inner - grow) ** 2 - (x - cx) ** 2)) for x in reversed(xs)])
            p.d.polygon(arched(1.6), fill=(1, 1, 2))
            p.d.polygon(arched(0), fill=(20, 20, 20) if down else (31, 31, 31))
            p.d.line(arched(-0.6)[:25], fill=(84, 84, 86), width=p.w(0.8))
            return
        self._sunk_top(p, key.box, down)
        self._legend(p, key, (x0 + x1) / 2, (y0 + y1) / 2, False)

    def _k_halo(self, p, key, lit, down):
        """A round flat dark key in a thin ring of light."""
        cx, cy, r = key.circle
        p.circle(cx, cy, r + 1.4, fill=(1, 1, 2))
        if lit:
            p.glow((cx - r, cy - r, cx + r, cy + r), lambda d, c: d.ellipse(p.c(cx, cy, r + 0.6), fill=c),
                   key.color, 2.4, 0.7)
        p.circle(cx, cy, r, fill=ART._mix(key.color, (255, 255, 255), 0.25) if lit else UNLIT_FRAME)
        top = r - max(2.2, r * 0.12)
        p.circle(cx, cy, top, fill=(4, 4, 5))
        box = (cx - top + 0.7, cy - top + 0.7, cx + top - 0.7, cy + top - 0.7)
        p.gradient(box, (24, 24, 24) if down else (46, 46, 46), (30, 30, 30), ellipse=True)
        if r > 20:
            # A wide cap has a flat top inside its bevel.
            p.circle(cx, cy, top * 0.9, fill=(24, 24, 24) if down else (37, 37, 37))
        self._legend(p, key, cx, cy, lit)

    def _k_moat(self, p, key, lit, down):
        """A round dark key deep in a wide black collar, a thin ring of light
        round it and its legend in the same light."""
        cx, cy, r = key.circle
        self._gap_ring(p, cx, cy, r)
        cap = r * 0.79
        if lit:
            p.glow((cx - cap, cy - cap, cx + cap, cy + cap), lambda d, c: d.ellipse(p.c(cx, cy, cap), outline=c, width=p.w(3)),
                   key.color, 1.8, 0.6)
        p.circle(cx, cy, cap, fill=ART._mix(key.color, (255, 255, 255), 0.12) if lit else ART._dim(key.color, 0.4))
        p.circle(cx, cy, cap - max(1.2, r * 0.06), fill=(14, 14, 14) if down else (7, 7, 8))
        self._legend(p, key, cx, cy, lit)

    def _k_bowl(self, p, key, lit, down):
        """A round black key at the bottom of a wide gloss black bowl whose
        far edge catches the light, its lamp a ring round the key and its
        legend."""
        cx, cy, r = key.circle
        p.gradient((cx - r, cy - r, cx + r, cy + r), (52, 53, 55), (168, 169, 172), ellipse=True)
        p.gradient((cx - r * 0.96, cy - r * 0.96, cx + r * 0.94, cy + r * 0.94), (34, 34, 36), (2, 2, 3), ellipse=True)
        ring = r * 0.68
        if lit:
            p.glow((cx - ring, cy - ring, cx + ring, cy + ring), lambda d, c: d.ellipse(p.c(cx, cy, ring), outline=c, width=p.w(3)),
                   key.color, 1.8, 0.6)
        p.circle(cx, cy, ring, fill=ART._mix(key.color, (255, 255, 255), 0.12) if lit else ART._dim(key.color, 0.5))
        p.circle(cx, cy, ring - r * 0.07, fill=(16, 16, 17) if down else (6, 6, 7))
        ink = ART._mix(key.color, (255, 255, 255), 0.2) if lit else ART._dim(key.color, 0.95)
        p.text(cx, cy, key.label, key.font, ink, bold=True)

    @staticmethod
    def _gap_ring(p, cx, cy, r):
        """The black gap round a round key, its far edge catching the light."""
        p.gradient((cx - r - 0.9, cy - r - 0.9, cx + r + 0.9, cy + r + 0.9), (16, 16, 17), (104, 105, 108), ellipse=True)
        p.circle(cx, cy, r, fill=(2, 2, 3))

    def _k_bead(self, p, key, lit, down):
        """A small glossy key in a black gap, the light a crescent along its
        upper left; `top` the colour of that light. Its LED is in its middle."""
        cx, cy, r = key.circle
        self._gap_ring(p, cx, cy, r)
        cap = r * 0.86
        shine = key.top or (112, 113, 116)
        p.gradient((cx - cap, cy - cap, cx + cap, cy + cap), ART._dim(shine, 0.5) if down else shine, (12, 12, 13),
                   ellipse=True)
        p.glow((cx - cap, cy - cap, cx + cap, cy + cap), lambda d, c: d.ellipse(
            p.c(cx + cap * 0.14, cy + cap * 0.16, cap * 0.8), fill=c), (9, 9, 10), cap * 0.1, 1.0, over=True)
        if key.dot:
            self._led(p, cx, cy, max(2.2, r * 0.32), key.dot, lit)
        self._legend(p, key, cx, cy, lit)

    def _k_collar(self, p, key, lit, down):
        """The black collar round a key that is drawn over it: no key itself."""
        cx, cy, r = key.circle
        p.circle(cx, cy, r, fill=(46, 46, 48))
        p.circle(cx, cy, r - 0.7, fill=(2, 2, 3))
        p.gradient((cx - r + 2, cy - r + 2, cx + r - 2, cy + r - 2), (9, 9, 10), (50, 50, 52), ellipse=True)

    def _k_cue_line(self, p, key, lit, down):
        """A HOT CUE key with its letter at the top left and its LED line
        across the middle."""
        x0, y0, x1, y1 = key.box
        w, h = x1 - x0, y1 - y0
        self._sunk_top(p, key.box, down)
        line = (x0 + w * 0.135, y0 + h * 0.5 - 1.2, x1 - w * 0.12, y0 + h * 0.5 + 1.2)
        if lit:
            p.glow(line, lambda d, c: d.rounded_rectangle(p.b(line), radius=p.n(1.2), fill=c), key.color, 2.4, 0.9)
        p.rrect(line, 1.2, fill=ART._mix(key.color, (255, 255, 255), 0.25) if lit else UNLIT_FRAME)
        p.text(x0 + w * 0.1, y0 + h * 0.13, key.label, key.font, self.ink, anchor="lt", bold=True)

    def _sunk_top(self, p, box, down):
        """The top of a key moulded as the panel is, level in a black gap,
        its upper left edge catching the light."""
        x0, y0, x1, y1 = box
        base, light = ((18, 18, 18), 24) if down else ((29, 29, 29), 62)
        p.rrect((x0 - 1.8, y0 - 1.6, x1 + 1.8, y1 + 1.8), 2.4, fill=(2, 2, 2))
        p.lit(box, (40, 40, 40), light, self.light, radius=1.4)
        p.lit((x0 + 1, y0 + 1, x1, y1), base, light, self.light, radius=1, grain=2)

    # -- knobs ------------------------------------------------------------------

    CAPS = ("scalloped", "faceted", "copper", "ribbed")
    CAP_LOBES = 14

    def _knob_marks(self, p, c):
        """The print round a knob by the words of its `marks`: `ends` a line at
        each end stop, `middle` one at its centre, `dots` a dot a tenth of the
        way between them (`dots:r` r mm from its centre), `arc` two arcs that
        widen to the end stops, `arc:r` r mm from its centre."""
        cx, cy, r = c.at
        # The knob's shadow falls under the print.
        self._shadow(p, r, *self._fall(r, c.kind), (cx, cy), over=True)
        words = dict((w.split(":") + [""])[:2] for w in c.marks.split())

        def line(share, start, end, width):
            a = self._knob_angle(share, c.sweep)
            p.line([(cx + d * math.cos(a), cy + d * math.sin(a)) for d in (r + start, r + end)], self.ink, width)

        if "ends" in words:
            reach = (0, float(words["ends"]) * F.UNITS_PER_MM - r) if words["ends"] else (2, 8.2)
            line(0, *reach, 1.4)
            line(1, *reach, 1.4)
        if "middle" in words:
            line(0.5, *((0, float(words["middle"]) * F.UNITS_PER_MM - r) if words["middle"] else (1, 4.6)), 1.2)
        dot = float(words["dot"]) * F.UNITS_PER_MM if "dot" in words else 0.85
        if "dots" in words:
            out = float(words["dots"]) * F.UNITS_PER_MM if words["dots"] else r + 3.2
            for i in range(1, 10):
                if i != 5 or "middle" not in words:
                    a = self._knob_angle(i / 10, c.sweep)
                    p.circle(cx + out * math.cos(a), cy + out * math.sin(a), dot, fill=self.ink)
        if "arc" in words:
            near = float(words["arc"]) * F.UNITS_PER_MM if words["arc"] else r + 9
            for side in (-1, 1):
                inner, outer = [], []
                for i in range(41):
                    a = math.radians(-90 + side * (5 + i * 140 / 40))
                    inner.append(p.p(cx + near * math.cos(a), cy + near * math.sin(a)))
                    wide = near + 1.2 + near * 0.115 * (i / 40) ** 1.5
                    outer.append(p.p(cx + wide * math.cos(a), cy + wide * math.sin(a)))
                p.d.polygon(inner + outer[::-1], fill=self.ink)

    def _cast(self, r):
        """A canvas for a knob at the origin with room for its shadow."""
        reach = r * 2.4
        return Painter((-reach, -reach, reach, reach), self.scale, self.narrow)

    @staticmethod
    def _shadow(p, r, away, blur, strength, at=(0, 0), over=False):
        """The shadow under a round knob, `away` to its lower right."""
        x, y = at[0] + away, at[1] + away * 1.2
        p.glow((x - r, y - r, x + r, y + r), lambda d, col: d.ellipse(p.c(x, y, r), fill=col), (0, 0, 0), blur,
               strength, over=over)

    @staticmethod
    def _fall(r, kind):
        """How far a knob's shadow falls, its blur and its strength."""
        if kind == "broad cupped":
            return r * 0.2, r * 0.13, 0.55
        if kind.endswith(("fluted", "cupped")) or kind in mixer_art.SELECTORS:
            return r * 0.34, r * 0.26, 0.62
        return (r * 0.42, r * 0.3, 0.62) if kind == "ribbed" else (r * 0.14, r * 0.14, 0.7)

    def _cap_sprite(self, r, a, kind, turn=0.0):
        """A knob pointing at angle `a`, or None for an endless one, which
        has no pointer, is only turned and brings its own shadow."""
        p = self._cast(r)
        deep = kind == "ribbed"
        turn = turn if a is None else a
        if deep:
            self._ribbed_cap(p, r, turn)
        else:
            self._scalloped_cap(p, r, turn, kind)
        # Rounded, so that a knob at its centre points straight up.
        ux, uy = (0, 0) if a is None else (round(math.cos(a), 6), round(math.sin(a), 6))
        if a is not None and deep:
            p.circle(r * 0.54 * ux, r * 0.54 * uy, r * 0.13, fill=(168, 170, 170))
        elif a is not None:
            start = 0.45 if kind == "copper" else -0.04
            half = 0.07
            p.d.polygon([p.p(r * (u * ux - v * uy), r * (u * uy + v * ux))
                         for u, v in ((start, -half), (0.92, -half), (0.92, half), (start, half))], fill=(226, 226, 229))
        if a is None:
            self._shadow(p, r, *self._fall(r, kind))
        return p.finish()

    def _scalloped_cap(self, p, r, turn, kind):
        """A black skirt under a fluted top; `faceted` spun black metal,
        `copper` one with a copper ring let in."""
        p.gradient((-r, -r, r, r), (70, 70, 70), (18, 18, 18), ellipse=True)
        p.gradient((-r * 0.95, -r * 0.95, r * 0.95, r * 0.95), (44, 44, 44), (24, 24, 24), ellipse=True)
        top = r * 0.8

        def lobes(rr):
            return [p.p((rr + rr * 0.045 * math.cos(self.CAP_LOBES * t)) * math.cos(t + turn),
                        (rr + rr * 0.045 * math.cos(self.CAP_LOBES * t)) * math.sin(t + turn))
                    for t in (math.radians(d) for d in range(0, 360, 3))]
        p.circle(0, 0, top * 1.06, fill=(18, 18, 18))
        p.d.polygon(lobes(top), fill=(11, 11, 11))
        p.d.polygon(lobes(top * 0.96), fill=(30, 30, 30))
        p.d.polygon(lobes(top * 0.9), fill=(40, 40, 40))
        if kind == "faceted":
            p.chrome(0, 0, top * 0.86, tint=(-104, -104, -104), lobes=2, spin=math.degrees(turn))
        elif kind == "copper":
            p.circle(0, 0, r * 0.73, fill=(20, 14, 11))
            self._copper(p, r * 0.7, 3, 0)
            p.circle(0, 0, r * 0.5, fill=(60, 34, 24))
            p.circle(0, 0, r * 0.47, fill=(19, 19, 20))
        else:
            p.gradient((-top * 0.84, -top * 0.84, top * 0.84, top * 0.84), (47, 47, 47), (39, 39, 39), ellipse=True)

    @staticmethod
    def _ribbed_cap(p, r, turn):
        """A finely ribbed skirt under a smooth top."""
        p.gradient((-r, -r, r, r), (34, 34, 34), (17, 17, 17), ellipse=True)
        for i in range(48):
            b = turn + math.radians(i * 7.5)
            p.line([(r * d * math.cos(b), r * d * math.sin(b)) for d in (0.8, 1.0)], (13, 13, 13), r * 0.045)
        p.circle(0, 0, r * 0.83, fill=(54, 54, 54))
        p.gradient((-r * 0.81, -r * 0.81, r * 0.82, r * 0.82), (46, 46, 46), (38, 38, 38), ellipse=True)

    COPPER = (232, 158, 120)

    def _copper(self, p, r, lobes, spin):
        def fill(w, h):
            grey = ART._conic(lobes, spin, (0, 0, 0)).resize((w, h), ART.Image.BICUBIC).convert("L")
            # Its lights go to a pale gold, its shadows to a red brown.
            light, dark = ART._mix(self.COPPER, (255, 240, 214), 0.55), ART._mix(self.COPPER, (40, 14, 6), 0.6)
            curves = [grey.point(lambda v, a=a, b=b: int(a + (b - a) * v / 255)) for a, b in zip(dark, light)]
            return ART.Image.merge("RGB", curves).convert("RGBA")
        p._paste(fill, (-r, -r, r, r), ellipse=True)

    TEETH = 72

    def _endless_sprite(self, r, kind, turn, down):
        """An endless knob: `copper` a knurled copper collar round a black
        dished top, `tall copper` a higher one, `spun` a ribbed edge round spun metal, `scalloped` the
        knobs' own without a pointer. `turn` in degrees."""
        if kind == "scalloped":
            return self._cap_sprite(r, None, kind, math.radians(turn))
        if kind in ("fluted", "cupped"):
            return self._turned_sprite(r, None, kind, math.radians(turn))
        p = self._cast(r)
        teeth = [math.radians(i * 360 / self.TEETH + turn) for i in range(self.TEETH)]
        if kind in ("copper", "tall copper"):
            # A tall one is upright down to its top, seen from straight above.
            collar, top = (0.84, 0.77) if kind == "tall copper" else (0.93, 0.62)
            p.circle(0, 0, r, fill=(70, 42, 30))
            self._copper(p, r - 0.4, 2, -30)
            for b in teeth:
                p.line([(r * d * math.cos(b), r * d * math.sin(b)) for d in (collar + 0.02, 1.0)], (128, 78, 56), r * 0.02)
            self._copper(p, r * collar, 1, -50)
            if kind == "copper":
                # The slope down to its top, turned the other way to the light.
                self._copper(p, r * 0.8, 1, 130)
            top *= r
            p.circle(0, 0, top + 0.8, fill=(96, 58, 40))
            p.circle(0, 0, top, fill=(8, 8, 8))
            p.gradient((-top + 1, -top + 1, top - 1, top - 1), (10, 10, 10), (72, 72, 72), ellipse=True)
            p.circle(0, 0, top * 0.82, fill=(26, 26, 26) if down else (37, 37, 37))
        else:
            p.circle(0, 0, r, fill=(20, 20, 20))
            for b in teeth:
                p.line([(r * d * math.cos(b), r * d * math.sin(b)) for d in (0.86, 0.99)], (40, 40, 40), r * 0.035)
            p.circle(0, 0, r * 0.9, fill=(24, 24, 24))
            p._paste(lambda w, h: ART._conic(4, turn, (0, 0, 0)).point(
                lambda v: int(6 + v * (0.24 if down else 0.36))).resize((w, h)).convert("RGBA"),
                (-r * 0.88, -r * 0.88, r * 0.88, r * 0.88), ellipse=True)
        self._shadow(p, r, r * 0.34, r * 0.28, 0.7)
        return p.finish()

    def _pad_dish(self, p, c):
        """The round pad a copper selector stands on, cut off straight at both
        sides, its lower right lip catching the light."""
        cx, cy, _ = c.at
        r, half = c.dish
        layer = Painter((cx - half, cy - r, cx + half, cy + r), p.scale, p.narrow)
        # Lit from the upper left, cut from its middle: turned, its corners are empty.
        light = ART.Image.linear_gradient("L").rotate(35, ART.Image.BICUBIC).crop((45, 45, 211, 211))
        for i in range(24):
            rr = r * (1 - 0.3 * i / 23)
            tone = 1 - i / 23
            layer._paste(lambda w, h: light.resize((w, h)).point(
                lambda v: int(17 + tone * 190 * max(0.0, v / 255 - 0.42) ** 1.4)).convert("RGBA"),
                (cx - rr, cy - rr, cx + rr, cy + rr), ellipse=True)
        layer.circle(cx, cy, r * 0.7, fill=(22, 22, 23))
        x, y = layer.px[0] - p.px[0], layer.px[1] - p.px[1]
        p.img.alpha_composite(layer.img, (round(x * ART.SS), round(y * ART.SS)))

    # -- faders -----------------------------------------------------------------

    def _square_slot(self, p, c):
        """A square-ended slot across its ruled lines."""
        x0, y0, x1, y1 = c.at
        level = abs(x1 - x0) > abs(y1 - y0)
        out, half, end = c.reach or c.cap[0] * 0.5, 4.6, c.plate or c.cap[1] / 2
        for i in range(c.ticks):
            share = i / (c.ticks - 1)
            x, y = x0 + (x1 - x0) * share, y0 + (y1 - y0) * share
            p.line([(x, y - out), (x, y + out)] if level else [(x - out, y), (x + out, y)], self.ink, 1.1)
        lx0, lx1 = sorted((x0, x1))
        ly0, ly1 = sorted((y0, y1))
        slot = ((lx0 - end, ly0 - half, lx1 + end, ly1 + half) if level
                else (lx0 - half, ly0 - end, lx1 + half, ly1 + end))
        p.rrect((slot[0] - 0.6, slot[1] - 0.6, slot[2] + 0.7, slot[3] + 0.9), 1, fill=(48, 48, 50))
        p.rrect(slot, 0.6, fill=(4, 4, 5))
        if c.cover:
            p.rrect((slot[0] + 0.5, slot[1] + 0.5, slot[2] - 0.5, slot[3] - 0.5), 0.5, fill=(33, 33, 34))
            x, y = (slot[0] + slot[2]) / 2, (slot[1] + slot[3]) / 2
            p.line([(slot[0] + 1, y), (slot[2] - 1, y)] if level else [(x, slot[1] + 1), (x, slot[3] - 1)], (14, 14, 15), 0.9)

    def _moulded_cap(self, w, h, level, kind):
        """A fader's cap with its shadow: `bar` a black one with a bright
        line, `pebble` a rounded one of the panel's colour with a pale line."""
        reach = max(w, h) * 0.5 + 16
        p = Painter((-reach, -reach, reach, reach), self.scale, self.narrow)
        box = (-w / 2, -h / 2, w / 2, h / 2)
        along = w if level else h
        if kind == "pebble":
            r = min(w, h) * 0.42
            p.rrect(box, r, fill=(12, 12, 13))
            p.gradient((box[0] + 0.5, box[1] + 0.5, box[2] - 0.5, box[3] - 0.5), (44, 44, 46), (22, 22, 23), radius=r)
            p.gradient((box[0] + 1.6, box[1] + 1.6, box[2] - 1.6, box[3] - 1.6), (35, 35, 36), (27, 27, 28), radius=r - 1.6)
            thick, ink, inset, shade = along * 0.2, (188, 190, 190), 2.4, (5, 7)
        else:
            p.rrect(box, 2, fill=(4, 4, 5))
            ridge = along * 0.2
            dark, light = (24, 24, 25), (74, 74, 77)
            if level:
                p.rrect((box[0] + 0.6, box[1] + 0.6, box[2] - 0.6, box[3] - 0.6), 1.6, fill=(34, 34, 36))
                for x in (-ridge * 1.5, ridge * 1.5):
                    p.line([(x, box[1] + 1.5), (x, box[3] - 1.5)], light if x < 0 else dark, 1.4)
            else:
                p.gradient((box[0] + 0.6, box[1] + 0.6, box[2] - 0.6, -ridge), light, dark, radius=1.6)
                p.gradient((box[0] + 0.6, ridge, box[2] - 0.6, box[3] - 0.6), dark, (46, 46, 48), radius=1.6)
                p.rrect((box[0] + 0.6, -ridge, box[2] - 0.6, ridge), 0, fill=(42, 42, 44))
            thick, ink, inset, shade = along * 0.16, (244, 244, 247), 1.0, (2, 3.5)
        line = ((-thick / 2, box[1] + inset, thick / 2, box[3] - inset) if level
                else (box[0] + inset, -thick / 2, box[2] - inset, thick / 2))
        p.rrect(line, thick * 0.45, fill=ink)
        cast = (box[0] + shade[0], box[1] + shade[1], box[2] + shade[0], box[3] + shade[1])
        p.glow(cast, lambda d, col: d.rounded_rectangle(p.b(cast), radius=p.n(4), fill=col), (0, 0, 0), 2.4, 0.75)
        return p.finish()

    def _tempo_marks(self, p, c):
        """The three marks beside a tempo slider's plate, where they are not
        dotted: its `numbers` from the top."""
        x, y0, _, y1 = c.at
        top, bottom = min(y0, y1), max(y0, y1)
        for i, mark in enumerate(c.numbers):
            y = top + (bottom - top) * i / (len(c.numbers) - 1)
            p.text(x - c.plate[0] / 2 - 7.5, y, mark, 7.6 if mark == "0" else 14, self.ink)

    # -- the jog ----------------------------------------------------------------

    def _surround(self, p, c):
        """A jog's still rings from the outside in, each (share of its
        radius, grey), and the rubber band inside them."""
        cx, cy, r = c.at
        for share, grey in c.surround:
            p.circle(cx, cy, r * share, fill=(int(grey),) * 3)

    def _swirl(self, c, phase):
        """A rim whose grooves wind inward clockwise, one starting at every
        `dimples`th of a turn, turned by `phase` degrees."""
        cx, cy, r = c.at
        p = Painter((cx - r - 1, cy - r - 1, cx + r + 1, cy + r + 1), self.scale, self.narrow)
        out, inner = r * self._rubber_edge(c), r * self.platter_edge(c)[1]
        n, span, steps = self._domes(c), 76, 26
        for i in range(n):
            start = i * 360 / n + phase - 90
            for shift, gain, width in ((0, 0.35, 3.4), (1.7, 1.75, 2.3)):
                pts = []
                for j in range(steps + 1):
                    a = math.radians(start + span * j / steps)
                    rr = out - (out - inner) * j / steps - shift
                    pts.append((cx + rr * math.cos(a), cy + rr * math.sin(a)))
                for j in range(steps):
                    tone = self._rim_tone(c, start + 90 + span * j / steps)
                    p.line(pts[j:j + 2], (min(255, round(tone * gain)),) * 3, width)
        # They end under the platter's dark edge.
        p.circle(cx, cy, inner + 3, outline=(5, 5, 6), width=6)
        return p.finish()

    def _hub_rows(self, p, c):
        """The unlit segments under a glass hub, a row for each (count, inner
        and outer share of the radius, how much of its pitch a segment fills)."""
        cx, cy, r = c.at
        for row in c.hub_rows:
            for i in range(int(row[0])):
                self._segment(p.d, p, (cx, cy, r), row, i, UNLIT_SEGMENT)

    @staticmethod
    def _segment(d, p, at, row, i, ink):
        cx, cy, r = at
        n, lo, hi, fill = row
        pitch = 360 / n
        # The row of 36 has a segment at the top, the others a gap.
        mid = -90 + i * pitch + (0 if n == HUB_STEPS else pitch / 2)
        d.arc(p.c(cx, cy, r * hi), mid - pitch * fill / 2, mid + pitch * fill / 2, fill=ink, width=p.w(r * (hi - lo)))

    @staticmethod
    def _rim_tone(c, degrees):
        at = degrees % 360 / 30
        i = int(at)
        return DEEP_RUBBER[i % 12] + (DEEP_RUBBER[(i + 1) % 12] - DEEP_RUBBER[i % 12]) * (at - i)

    # -- the chassis --------------------------------------------------------------

    def _rail(self, p, quad):
        """A rounded front edge between a top line and a foot line, `quad` its
        corners clockwise from the top left."""
        (ax, ay), (bx, by), (cx, cy), (dx, dy) = quad
        steps = (len(RAIL) - 1) * 4

        def at(t):
            return p.p(ax + (dx - ax) * t, ay + (dy - ay) * t), p.p(bx + (cx - bx) * t, by + (cy - by) * t)
        for i in range(steps):
            j, part = i // 4, i % 4 / 4
            tone = round(RAIL[j] + (RAIL[j + 1] - RAIL[j]) * part)
            (l0, r0), (l1, r1) = at(i / steps), at(min(1, (i + 1.5) / steps))
            p.d.polygon([l0, r0, r1, l1], fill=(tone,) * 3)

    def _bare_glass(self, p):
        """A front glass the bezel's width out from the panel on each side, level with the housing round it."""
        x0, y0, x1, y1 = self.face.screen
        left, top, right, bottom = self.face.bezel
        box = (x0 - left, y0 - top, x1 + right, y1 + bottom)
        p.rrect((box[0] - 0.8, box[1] - 0.8, box[2] + 0.8, box[3] + 0.8), 1.4, fill=(54, 54, 55))
        p.rrect(box, 1, fill=(2, 2, 3))
        p.rrect((x0 - 1, y0 - 1, x1 + 1, y1 + 1), 1, outline=(24, 24, 26), width=0.8)

    @staticmethod
    def _port_flap(p, box):
        """A USB port's closed flap, a thumb's hollow at its foot."""
        x0, y0, x1, y1 = box
        p.rrect((x0 - 0.8, y0 - 0.8, x1 + 0.8, y1 + 1), 1.4, fill=(44, 44, 46))
        p.rrect(box, 1, fill=(3, 3, 4))
        lid = (x0 + 1.6, y0 + 3.4, x1 - 1.6, y1 - 4)
        p.gradient(lid, (36, 36, 37), (28, 28, 29), radius=0.8)
        p.gradient((x0 + 1, y1 - 3, x1 - 1, y1 - 0.8), (30, 30, 31), (22, 22, 23), radius=0.6)
        cx, wide = (x0 + x1) / 2, (x1 - x0) * 0.24
        p.d.pieslice(p.b((cx - wide, lid[3] - 5.5, cx + wide, lid[3] + 5.5)), 180, 360, fill=(9, 9, 10))
