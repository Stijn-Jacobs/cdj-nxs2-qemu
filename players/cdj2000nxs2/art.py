# SPDX-License-Identifier: GPL-2.0-or-later
"""The CDJ-2000NXS2's own parts, over the drawing the other one-deck faces share."""

import dataclasses
import math

from PIL import Image, ImageDraw

from app import painter as ART
from app.art import REF_SCALE, Art, _stored
from app.deck_art import DeckArt
from app.painter import Painter

PX = 320 * 3 / 1612                     # face units a pixel of the view the places were read from

# The jog's greys, the same all the way round: no light is drawn on it.
EDGE, RUBBER, TOP = 118, 42, 19


def at(*v):
    return tuple(x * PX for x in v)


class NXS2Art(DeckArt):
    KNOB_REST = 0                       # what the panel reports until a knob is turned
    KNOB_TURN = 298

    def __init__(self, scale, face, deck_label):
        super().__init__(scale, face, deck_label)
        # The lever's two throws are drawn in the one slot.
        up, down = self.keys["slip_reverse"], self.keys["reverse"]
        slot = up.box[:2] + down.box[2:]
        self.keys["slip_reverse"] = dataclasses.replace(up, box=slot)
        self.keys["reverse"] = dataclasses.replace(down, box=slot)

    @staticmethod
    def _layout_key(k):
        key = DeckArt._layout_key(k)
        return dataclasses.replace(key, dot=key.color if k.color else None)

    def _body_key(self, p, k):
        if k.kind in ("vinyl", "jog_adjust"):
            self._knob(p, k.kind, *k.circle)
        elif k.name != "slip_reverse":
            self._key(p, self.keys[k.name], "live")

    def _plate(self, p, box, material, radius, light=()):
        x0, y0, x1, y1 = box
        if material == "wing":
            p.rrect((x0 - 1, y0 - 1, x1 + 1, y1 + 1), radius + 1, fill=(58, 59, 61))
            p.lit(box, (27, 27, 28), 42, (x0 + (x1 - x0) * 0.4, y0 + 260, 500, 560), radius=radius, grain=3)
        elif material == "lip":
            p.gradient((x0, y0, x1, y0 + 24 * PX), (6, 6, 7), (13, 13, 14))
            p.gradient((x0, y0 + 24 * PX, x1, y0 + 42 * PX), (26, 26, 28), (44, 44, 46))
            p.gradient((x0, y0 + 42 * PX, x1, y1), (13, 13, 14), (8, 8, 9))
            p.line([(x0, y0 + 40 * PX), (x1, y0 + 40 * PX)], (170, 171, 174), 1.4)
        elif material == "sill":
            p.gradient(box, (58, 59, 61), (40, 41, 43), radius=radius)
            p.line([(x0 + 4, y0), (x1 - 4, y0)], (96, 97, 100), 0.8)
        elif material == "tower":
            self._tower(p, box)
        else:
            super()._plate(p, box, material, radius, light)

    def _tower(self, p, box):
        x0, y0, x1, y1 = box
        p.rrect((x0 - 1.5, y0, x1 + 1.5, y1), 2, fill=(1, 1, 2))
        p.gradient((x0, y0, x1, y0 + 39 * PX), (44, 44, 46), (16, 16, 17), radius=2)
        p.gradient((x0, y0 + 42 * PX, x1, y1), (20, 20, 21), (7, 7, 8))
        p.line([(x0, y0 + 41 * PX), (x1, y0 + 41 * PX)], (124, 125, 128), 1.2)
        p.line([(x0 + 1, y0 + 42 * PX), (x0 + 1, y1)], (84, 85, 88), 0.9)
        self._pod(p)

    def _pod(self, p):
        """The selector's housing: two columns of keys, bulging out past the
        panel's right edge round the dish."""
        edge = [at(*v) for v in ((1219, 162), (1384, 162), (1418, 246), (1418, 408), (1384, 492), (1219, 492))]
        p.d.polygon([p.p(*v) for v in edge], fill=(9, 9, 10))
        p.line(edge[1:5], (92, 93, 96), 1.2)
        inner = [at(*v) for v in ((1384, 174), (1408, 250), (1408, 404), (1384, 480))]
        p.line(inner, (46, 47, 49), 1.0)
        p.line([at(1216, 162), at(1216, 653)], (54, 55, 57), 0.9)
        p.line([at(1216, 162), at(1384, 162)], (54, 55, 57), 0.9)

    STUD = (1.15, 4)

    @staticmethod
    def _rubber(c):
        return (RUBBER,)

    def _platter_top(self, p, c, top):
        if c.platter_finish != "grooved black":
            return super()._platter_top(p, c, top)
        cx, cy, _ = c.at
        p.circle(cx, cy, c.at[2] * 0.797, fill=(EDGE,) * 3)
        p.circle(cx, cy, top + 0.8, fill=(6, 6, 7))
        p.circle(cx, cy, top, fill=(TOP,) * 3)
        grooves = Image.new("RGBA", p.img.size)
        d = ImageDraw.Draw(grooves)
        for i in range(1, int(top * 0.55 / 1.6)):
            d.ellipse(p.c(cx, cy, top - i * 1.6), outline=(0, 0, 0, 70), width=p.w(0.6))
        p.img.alpha_composite(grooves)
        p.circle(cx, cy, c.at[2] * (c.hub + 0.0035), fill=(150, 151, 154))

    def _k_arc(self, p, key, lit, down):
        """One of the four keys round the selector, hollowed for its dish."""
        x0, y0, x1, y1 = key.box
        cx, cy, _ = self.selector.at
        upper, left = key.label[0] == "n", key.label[1] == "w"
        q = Painter((x0 - 1, y0 - 1, x1 + 1, y1 + 1), self.scale, self.narrow)
        q.rrect((x0 - 0.7, y0 - 0.7, x1 + 0.7, y1 + 0.7), 5, fill=(88, 89, 92))
        q.rrect(key.box, 4.6, fill=(3, 3, 4))
        light, dark = ((34, 34, 36) if down else (66, 67, 70)), (18, 18, 19)
        q.gradient((x0 + 1, y0 + 1, x1 - 1, y1 - 1), light if upper else dark, dark if upper else light, radius=4)
        # The step the finger finds, along the key's outer third.
        y = y0 + (y1 - y0) * (0.22 if upper else 0.78)
        bend = (y1 - y0) * 0.06 * (1 if upper else -1)
        q.line([(x0 + 1, y + (bend if left else 0)), (x1 - 1, y + (0 if left else bend))], (8, 8, 9), 2)
        q.line([(x0 + 1, y + 1.4 + (bend if left else 0)), (x1 - 1, y + 1.4 + (0 if left else bend))], (84, 85, 88), 0.9)
        if upper and left:
            q.line([at(1242, 186), at(1286, 186)], (120, 121, 124), 1.2)
        # The dish covers the keys' inner ends, pressed or not.
        q.d.ellipse(q.c(cx, cy, self.selector.dish), fill=(0, 0, 0, 0))
        p.img.alpha_composite(q.img, tuple(round((q.px[i] - p.px[i]) * ART.SS) for i in (0, 1)))

    def _k_bead(self, p, key, lit, down, tint=None):
        """A small glossy black dome, its LED or icon on it."""
        if tint is not None:
            return super()._k_bead(p, key, lit, down, tint)
        cx, cy, r = key.circle
        p.circle(cx, cy, r, fill=(3, 3, 4))
        p.circle(cx, cy, r - 0.5, outline=(46, 47, 50), width=0.6)
        p.dome(cx, cy, r * 0.86, (5, 5, 6) if down else (10, 10, 11))
        if key.symbol:
            self._symbol(p, key.symbol, cx, cy, r * 0.42, key.color)
        elif key.dot:
            self._led(p, cx, cy, r * 0.32, key.dot, lit)

    def _k_bright_bead(self, p, key, lit, down):
        self._k_bead(p, key, lit, down, tint=-62)

    def _k_loop(self, p, key, lit, down):
        """A translucent key glowing from its middle, in a metal collar."""
        cx, cy, r = key.circle
        p.circle(cx, cy, r + 5, fill=(3, 3, 4))
        p.chrome(cx, cy, r + 4, tint=(-96, -96, -95), lobes=1, spin=-60)
        p.circle(cx, cy, r + 1.6, fill=(6, 6, 7))
        base = (255, 138, 44) if lit else (118, 66, 26)
        p.circle(cx, cy, r, fill=ART._dim(base, 0.85) if down else base)
        p.glow((cx - r, cy - r, cx + r, cy + r), lambda d, c: d.ellipse(p.c(cx, cy - r * 0.1, r * 0.74), fill=c),
               (255, 222, 110), r * 0.26, 1.0 if lit else 0.2, over=True)

    def _k_big(self, p, key, lit, down):
        super()._k_big(p, dataclasses.replace(key, symbol=""), lit, down, shade=-20)
        if key.symbol:
            cx, cy, r = key.circle
            self._symbol(p, key.symbol, cx, cy, r * 0.13, (10, 10, 11))

    def _knob(self, p, style, cx, cy, r):
        if style == "vinyl":
            for i in range(11):
                a = math.radians(135 + i * 27)
                p.line([(cx + rr * math.cos(a), cy + rr * math.sin(a)) for rr in (r + 3, r + 8)], self.ink, 1)
            p.circle(cx + 1, cy + 2, r + 1, fill=(0, 0, 0, 150))
            self._dial(p, cx, cy, r, 0)
            return
        super()._knob(p, style, cx, cy, r)
        p.chrome(cx, cy, r * 0.82, tint=(-70, -70, -69), lobes=3, spin=10)
        p.line([(cx, cy - r * 0.1), (cx, cy - r * 0.95)], ART.PRINT, 2.4)

    @staticmethod
    def _dial(p, cx, cy, r, level):
        """A VINYL SPEED ADJUST knob, from its left stop at 0 to its right one at 255."""
        p.circle(cx, cy, r, fill=(12, 12, 13))
        turn = math.radians(121 + level * NXS2Art.KNOB_TURN / 255)
        for i in range(30):
            a = turn + math.radians(i * 12)
            p.line([(cx + rr * math.cos(a), cy + rr * math.sin(a)) for rr in (r * 0.86, r)], (46, 46, 48), 1)
        p.gradient((cx - r * 0.84, cy - r * 0.84, cx + r * 0.84, cy + r * 0.84), (52, 52, 54), (34, 34, 36), ellipse=True)
        p.line([(cx + rr * math.cos(turn), cy + rr * math.sin(turn)) for rr in (0, r * 0.8)], ART.PRINT, 2.4)

    def level_sprite(self, key, level):
        cx, cy, r = key.circle
        p = Painter((cx - r, cy - r, cx + r, cy + r), self.scale, self.narrow)
        self._dial(p, cx, cy, r, level)
        return p.finish(), p.px

    def _turn_arrows(self, p):
        cx, cy, r = self.jog.at
        r *= 1.046
        for side in (-1, 1):
            def on(deg, rr=r):
                a = math.radians(deg)
                return cx + side * rr * math.cos(a), cy + rr * math.sin(a)
            p.line([on(deg / 2) for deg in range(80, 108)], self.ink, 1.1)
            p.d.polygon([p.p(*on(54.2)), p.p(*on(51)), p.p(*on(51.6, r + 3.6))], fill=self.ink)

    def ring_sprite(self, white, red):
        """The jog's light is its outer band here."""
        cx, cy, r = self.jog.at
        edge = r * self.jog.edge
        p = Painter((cx - r - 12, cy - r - 12, cx + r + 12, cy + r + 12), self.scale, self.narrow)
        for color, level in (((235, 240, 255), white), ((255, 30, 30), red)):
            if level:
                p.glow((cx - r, cy - r, cx + r, cy + r), lambda d, c: d.ellipse(p.c(cx, cy, r), outline=c, width=p.w(edge)),
                       color, 4, level / 3)
                p.circle(cx, cy, r, outline=color + (round(255 * level / 3),), width=edge)
        return p.finish(), p.px

    def _k_pad(self, p, key, lit, down):
        x0, y0, x1, y1 = key.box
        p.rrect((x0 - 1.4, y0 - 1.4, x1 + 1.4, y1 + 1.8), 3, fill=(58, 59, 61))
        p.rrect((x0 - 0.6, y0 - 0.6, x1 + 0.6, y1 + 0.6), 2.6, fill=(3, 3, 4))
        p.gradient((x0 + 2, y0 + 2, x1 - 2, y1 - 2), (26, 26, 28) if down else (40, 41, 43), (24, 24, 26), radius=2)
        inner = (x0 + 5.5, y0 + 5, x1 - 5.5, y1 - 5)
        p.gradient(inner, ART._mix((62, 63, 66), key.color, 0.06 if lit else 0), (52, 53, 56))
        self._led_outline(p, inner, 1, key.color, lit, 1.5)

    def _led(self, p, cx, cy, r, color, lit):
        if lit:
            p.glow((cx - r, cy - r, cx + r, cy + r), lambda d, c: d.ellipse(p.c(cx, cy, r * 1.3), fill=c), color, r * 0.6, 0.6)
        p.circle(cx, cy, r, fill=color if lit else ART._dim(color, 0.4))

    def _k_halo(self, p, key, lit, down):
        cx, cy, r = key.circle
        p.circle(cx, cy, r + 0.8, fill=(2, 2, 3))
        p.gradient((cx - r, cy - r, cx + r, cy + r), (92, 93, 96), (40, 41, 43), ellipse=True)
        p.circle(cx, cy, r * 0.87, fill=(26, 26, 27))
        self._k_bead(p, dataclasses.replace(key, circle=(cx, cy, r * 0.62)), lit, down)

    def _k_chrome(self, p, key, lit, down):
        """The search keys: a spun cap in a black collar, its arrows amber."""
        cx, cy, r = key.circle
        p.circle(cx, cy, r, fill=(3, 3, 4))
        p.chrome(cx, cy, r * 0.94, tint=(-120, -120, -119), lobes=1, spin=-60)
        p.circle(cx, cy, r * 0.88, fill=(3, 3, 4))
        dim = -86 if down else -44
        p.chrome(cx, cy, r * 0.82, tint=(dim, dim, dim + 1), lobes=3, spin=-28)
        self._symbol(p, key.symbol, cx, cy, r * 0.3, (255, 160, 20))

    def _k_rect(self, p, key, lit, down):
        x0, y0, x1, y1 = key.box
        p.rrect((x0 - 2.5, y0 - 2.5, x1 + 2.5, y1 + 2.5), 2, fill=(3, 3, 4))
        self._spun_box(p, key.box, down, -122)
        p.rrect(key.box, 1, outline=(70, 71, 74), width=0.8)
        p.text((x0 + x1) / 2, (y0 + y1) / 2, key.label, key.font, ART._mix(ART.PRINT, (60, 60, 60), 0.25))

    def _k_lever(self, p, key, lit, down):
        x0, y0, x1, y1 = key.box
        w, h = x1 - x0, y1 - y0
        p.rrect(key.box, 1, fill=(5, 5, 6))
        p.gradient((x0 + 1, y0 + 1, x1 - 1, y0 + h * 0.3), (12, 12, 13), (30, 30, 31))
        top = y0 + h * (0.33 if not down else 0.2 if key.name == "slip_reverse" else 0.46)
        p.gradient((x0 + w * 0.05, top, x1 - w * 0.06, top + h * 0.09), (104, 104, 104), (66, 66, 66))
        p.gradient((x0 + w * 0.1, top + h * 0.09, x1 - w * 0.14, top + h * 0.29), (62, 62, 62), (84, 84, 84), radius=1)
        p.gradient((x0 + w * 0.08, top + h * 0.29, x1 - w * 0.16, top + h * 0.34), (44, 44, 44), (20, 20, 20))

    def _body(self):
        img = super()._body().convert("RGBA")
        p = Painter((0, 0, *self.deck.size), self.scale, self.narrow)
        self._sd_door(p)
        for k in self.deck.keys:
            if k.kind == "sd_lamp":
                self._k_sd_lamp(p, self.keys[k.name], False, False)
        x0, x1, y = self.face.foot
        p.gradient((x0 + 2, y + 1.5, x1 - 2, y + 24 * PX), (36, 36, 38), (12, 12, 13), radius=2)
        img.alpha_composite(p.finish())
        return img.convert("RGB")

    def _sd_door(self, p):
        x0, y0, x1, y1 = at(28, 311, 204, 411)
        p.rrect((x0 - 1, y0 - 1, x1 + 1, y1 + 1), 2, fill=(62, 63, 65))
        p.rrect((x0, y0, x1, y1), 1.5, fill=(8, 8, 9))
        p.gradient((x0 + 2, y0 + 3, x1 - 2, y1 - 11), (44, 45, 47), (60, 61, 63), radius=1.5)
        p.gradient((x0 + 1, y1 - 10, x1 - 1, y1), (16, 16, 17), (50, 51, 53), radius=1)

    # -- the lamps that are not keys ---------------------------------------------

    UNLIT = (74, 78, 80)                # a clear lens with its lamp off

    def _k_port(self, p, key, lit, down):
        """The USB port's door, in the frame its lamp lights."""
        x0, y0, x1, y1 = key.box
        light = key.color if lit else self.UNLIT
        if lit:
            p.glow(key.box, lambda d, c: d.rectangle(p.b(key.box), fill=c), light, 3, 0.5)
        p.rrect(key.box, 1.5, fill=light)
        p.rrect((x0 + 4, y0 + 4, x1 - 4, y1 - 6), 1, fill=(16, 17, 18))
        p.gradient((x0 + 6, y0 + 6, x1 - 6, y1 - 8), (70, 71, 73), (44, 45, 47), radius=1)
        cx = (x0 + x1) / 2
        p.d.pieslice(p.b((cx - 13, y1 - 19, cx + 13, y1 + 2)), 180, 360, fill=(22, 22, 23))
        p.rrect((x0 + 4, y1 - 7, x1 - 4, y1 - 3), 0, fill=light)

    def _k_sd_lamp(self, p, key, lit, down):
        light = key.color if lit else self.UNLIT
        if lit:
            p.glow(key.box, lambda d, c: d.rectangle(p.b(key.box), fill=c), light, 2, 0.6)
        p.rrect(key.box, 0.5, fill=light)

    def _k_badge(self, p, key, lit, down):
        x0, y0, x1, y1 = key.box
        self._badge(p, (x0 + x1) / 2, (y0 + y1) / 2, key.label, key.color, lit)

    # -- the jog's display -------------------------------------------------------

    def centre_pointer(self, turns):
        """The pointer at `turns`, in canvas pixels: the black gap it clears in
        the ticks (a polygon) and its two red marks (lines)."""
        cx, cy = (v * self.scale for v in self.jog.at[:2])
        s = self._disc().scale
        inner, outer = Art.CENTRE_R[0] * s - 0.5, Art.CENTRE_R[1] * s + 1

        def on(degrees, r):
            a = math.radians(turns * 360 - 90 + degrees)
            return cx + r * math.cos(a), cy + r * math.sin(a)
        arc = [Art.CENTRE_GAP * i / 8 for i in range(9)]
        gap = [on(d, outer) for d in arc] + [on(d, inner) for d in reversed(arc)]
        return gap, [[on(d, inner + 1.5 * s), on(d, inner + 11 * s)] for d in (-1.2, 1.2)]


class ScaledArt(NXS2Art):
    """The face below REF_SCALE. Drawing is slow and a window resize needs
    every image again, so what takes longest -- the body, the platter, the ring
    light and the keys -- is drawn once at that scale, kept on disk, and scaled
    down from there."""

    def __init__(self, scale, face, deck_label):
        super().__init__(scale, face, deck_label)
        self.ref = NXS2Art(REF_SCALE, face, deck_label)
        self.drawn_from = self.ref._digest()

    def _fit(self, name, render, box=None):
        """(image, pixel position) of the reference's `name` at this scale, on
        `box` (face units), or centred on the jog."""
        if name not in self._sprites:
            img = _stored(f"nxs2-{self.drawn_from}-{name}", render)
            if not box:
                cx, cy, _ = self.jog.at
                half = img.width / 2 / REF_SCALE
                box = cx - half, cy - half, cx + half, cy + half
            x0, y0, x1, y1 = (round(v * self.scale) for v in box)
            self._sprites[name] = (img.resize((max(1, x1 - x0), max(1, y1 - y0)), Image.LANCZOS), (x0, y0))
        return self._sprites[name]

    def body(self):
        return self.ref.body().resize(self.size, Image.LANCZOS)

    def key_sprite(self, key, lit, down, look):
        return self._fit(f"key-{key.name}-{lit:d}{down:d}",
                         lambda: self.ref.key_sprite(key, lit, down, look)[0], self.key_box(self.keys[key.name]))

    def rgb_sprite(self, key, rgb, down):
        return self._fit("key-%s-%d-%02x%02x%02x" % (key.name, down, *rgb),
                         lambda: self.ref.rgb_sprite(key, rgb, down)[0], self.key_box(self.keys[key.name]))

    def jog_sprite(self, phase):
        phase = int(phase) % self.JOG_PHASES
        return self._fit(f"jog-{phase}", lambda: self.ref.jog_sprite(phase)[0])

    def ring_sprite(self, white, red):
        return self._fit(f"ring-{white}{red}", lambda: self.ref.ring_sprite(white, red)[0])


def make_art(scale, face, deck_label):
    """The face's art at `scale`: downscaled from the reference where that is
    larger, else drawn directly."""
    return (ScaledArt if scale < REF_SCALE else NXS2Art)(scale, face, deck_label)
