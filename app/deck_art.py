# SPDX-License-Identifier: GPL-2.0-or-later
"""A one-deck face drawn from its file's `look`: the console faces' plates,
print, wheel, slider and selector under the player's own keys."""

import dataclasses
import hashlib
import inspect
import math
import os

from PIL import Image, ImageDraw

from app import keys as K, painter as ART
from app.art import Art, _stored
from app.console_art import ConsoleArt
from app.face_art import _colour
from app.painter import Painter


class DeckArt(ConsoleArt):
    KNOB_REST = 128
    KNOB_TURN = 270                     # degrees from a knob's 0 to its 255

    def __init__(self, scale, face, deck_label):
        self.jog, self.tempo, self.selector = face.look.controls
        super().__init__(scale, face.look, {c.name: "live" for c in face.look.controls})
        self.deck, self.deck_label = face, deck_label
        self.keys = {k.name: self._layout_key(k) for k in face.keys}

    def _digest(self, *what):
        """What names a stored image: the face, the files that draw it, and `what`."""
        h = hashlib.sha1(repr((self.scale, self.deck, *what)).encode())
        here = os.path.dirname(os.path.abspath(__file__))
        for path in (*(os.path.join(here, name) for name in ("deck_art.py", "console_art.py", "face_art.py", "finish_art.py")),
                     inspect.getfile(type(self))):
            with open(path, "rb") as fh:
                h.update(fh.read())
        return h.hexdigest()[:16]

    def body(self):
        return _stored("deck-" + self._digest(self.deck_label), self._body)

    def _body(self):
        deck = self.deck
        img = super()._body().convert("RGBA")
        p = Painter((0, 0, *deck.size), self.scale, self.narrow)
        if self.face.foot:
            x0, x1, y = self.face.foot
            h = deck.size[1]
            edge = [(x0 - 18, h), (x0 - 12, y + 6), (x0, y), (x1, y), (x1 + 12, y + 6), (x1 + 18, h)]
            p.d.polygon([p.p(*at) for at in edge], fill=(2, 2, 3))
            p.line(edge, (84, 85, 89), 1.2)
        for box in deck.slots:
            self._door(p, box)
        if deck.needle:
            self._needle_search(p, deck.needle)
        if deck.standby:
            p.circle(*deck.standby, 2.2, fill=(200, 20, 20))
        if deck.has_key("JOG MODE") and deck.badges:
            self._well(p, deck.jog_mode_box, "pod")
        for x, y, text, color, lamp in deck.badges:
            self._badge(p, x, y, text, _colour(color), lit=False)
        for k in deck.keys:
            self._body_key(p, k)
        self._turn_arrows(p)
        x, y, size = self.face.deck_label
        p.text(x, y, self.deck_label, size, (150, 154, 160), bold=True)
        img.alpha_composite(p.finish())
        if deck.slider_off is None:
            img.alpha_composite(*self.cap_sprite(self.tempo, 0.5))
        return img.convert("RGB")

    @staticmethod
    def _door(p, box):
        """The spring door of the USB port or the SD slot, shut: the panel's
        own colour, a little lighter."""
        x0, y0, x1, y1 = box
        p.rrect((x0 - 0.8, y0 - 0.8, x1 + 0.8, y1 + 1.4), 3, fill=(70, 70, 72))
        p.rrect(box, 2.5, fill=(3, 3, 4))
        p.rrect((x0 + 1.5, y0 + 1.5, x1 - 1.5, y1 - 3), 2, fill=(255, 255, 250, 46))

    @staticmethod
    def _needle_search(p, box):
        """The touch strip in its oval recess in the panel's front bevel."""
        x0, y0, x1, y1 = box
        r, mid = (y1 - y0) / 2, (y0 + y1) / 2
        p.rrect((x0 - 1.5, y0 - 1.5, x1 + 1.5, y1 + 1.5), r + 1.5, fill=(120, 121, 124))
        p.gradient(box, (24, 24, 26), (74, 75, 78), radius=r)
        for i in range(37):
            x = x0 + 53 + i * (x1 - x0 - 106) / 36
            p.line([(x, mid - 5), (x, mid + 5)], ART.PRINT, 0.9)
        for x in (x0 + 36, x1 - 36):
            p.d.polygon([p.p(x, mid - 7.5), p.p(x - 4, mid + 7.5), p.p(x + 4, mid + 7.5)], fill=ART.PRINT)

    def badge_sprite(self, x, y, text, color, lit=True):
        if text:
            return super().badge_sprite(x, y, text, color)
        p = Painter((x - 12, y - 8, x + 12, y + 8), self.scale, self.narrow)
        p.glow((x - 6, y - 2, x + 6, y + 2), lambda d, c: d.rectangle(p.b((x - 6, y - 2, x + 6, y + 2)), fill=c),
               _colour(color), 1.5, 0.4)
        self._badge(p, x, y, text, _colour(color))
        return p.finish(), p.px

    def _badge(self, p, x, y, text, col, lit=True):
        if not text:
            p.rrect((x - 6, y - 2, x + 6, y + 2), 0.8, fill=col if lit else ART._dim(col, 0.3))
            return
        half = p.width(text, 9.5) / 2 + 4
        p.rrect((x - half, y - 7.2, x + half, y + 7.2), 1.5, fill=col if lit else ART._mix((34, 35, 39), col, 0.22))
        p.text(x, y, text, 9.5, (20, 20, 24) if lit else (112, 114, 120), bold=True)

    def _turn_arrows(self, p):
        """REV and FWD: a line along the jog's lower edge, a wedge at its foot."""
        cx, cy, r = self.jog.at
        r *= 1.045
        for side in (-1, 1):
            def at(deg, rr=r):
                a = math.radians(deg)
                return cx + side * rr * math.cos(a), cy + rr * math.sin(a)
            p.line([at(deg) for deg in range(39, 54)], self.ink, 1.3)
            p.d.polygon([p.p(*at(54)), p.p(*at(49)), p.p(*at(49, r + 5))], fill=self.ink)

    # -- the keys ------------------------------------------------------------------

    def _spun_box(self, p, box, down, shade=-104):
        """A rectangular cap of dark spun metal."""
        p._paste(lambda w, h: ART._conic(2, 122 if down else 112, (shade, shade, shade + 1)).resize((w, h)).convert("RGBA"),
                 box, 1)

    def _k_src(self, p, key, lit, down):
        """A source key: its outline and its name light in its colour."""
        x0, y0, x1, y1 = key.box
        p.rrect((x0 - 1, y0 - 1, x1 + 1, y1 + 2), 3, fill=(0, 0, 0))
        p.gradient(key.box, (16, 16, 17) if down else (30, 30, 32), (8, 8, 9), radius=3)
        self._led_outline(p, key.box, 3, key.color, lit, 2)
        p.text((x0 + x1) / 2, (y0 + y1) / 2, key.label, key.font,
               key.color if lit else ART._mix((150, 151, 154), key.color, 0.25), bold=True)

    _k_top = _k_src

    def _k_engraved(self, p, key, lit, down):
        """A HOT CUE key: dark spun metal, its letter lit through it."""
        x0, y0, x1, y1 = key.box
        p.rrect((x0 - 3, y0 - 3, x1 + 3, y1 + 3), 2.5, fill=(8, 8, 9))
        self._spun_box(p, key.box, down)
        p.line([(x0 + 1, y0 + 0.8), (x1 - 1, y0 + 0.8)], (206, 207, 210), 1.2)
        at = (x0 + x1) / 2, (y0 + y1) / 2
        if lit:
            half = key.font * 0.5
            p.glow((at[0] - half, at[1] - half, at[0] + half, at[1] + half),
                   lambda d, c: d.ellipse(p.c(*at, half), fill=c), key.color, 5, 0.6, over=True)
        p.text(*at, key.label, key.font, ART._mix(key.color, (255, 255, 255), 0.2) if lit else ART._dim(key.color, 0.75),
               bold=True)

    def _k_pit(self, p, key, lit, down):
        """A small square key at the bottom of a rectangular recess."""
        x0, y0, x1, y1 = key.box
        p.rrect(key.box, 2, fill=(3, 3, 4))
        p.gradient((x0 + 2, y0 + 3, x1 - 1, y1 - 1), (18, 18, 18), (38, 38, 37), radius=1.5)
        cx, cy, half = (x0 + x1) / 2, (y0 + y1) / 2, (y1 - y0) * 0.3
        p.rrect((cx - half - 2, cy - half - 2, cx + half + 2, cy + half + 2), 2, fill=(2, 2, 3))
        self._spun_box(p, (cx - half, cy - half, cx + half, cy + half), down, -70)

    def _k_bead(self, p, key, lit, down, tint=-112):
        """A small metal button in a black collar, its LED or icon on it."""
        cx, cy, r = key.circle
        p.circle(cx, cy, r, fill=(4, 4, 5))
        p.circle(cx, cy, r - 0.6, outline=(56, 57, 60), width=0.7)
        p.chrome(cx, cy, r * 0.82, tint=(tint, tint, tint + 1), lobes=1, spin=-60 if not down else -30)
        if key.dot:
            self._led(p, cx, cy, r * 0.32, key.dot, lit)
        if key.symbol:
            self._symbol(p, key.symbol, cx, cy, r * 0.42, ART.PRINT)

    def _k_bright_bead(self, p, key, lit, down):
        self._k_bead(p, key, lit, down, tint=-50)

    def _k_halo(self, p, key, lit, down):
        """A small button in a wide collar with a metal rim."""
        cx, cy, r = key.circle
        p.circle(cx, cy, r, fill=(3, 3, 4))
        p.chrome(cx, cy, r - 0.8, tint=(-66, -66, -65), lobes=1, spin=-60)
        p.circle(cx, cy, r * 0.84, fill=(20, 20, 21))
        self._k_bead(p, dataclasses.replace(key, circle=(cx, cy, r * 0.66)), lit, down)

    def _k_collar(self, p, key, lit, down):
        """The same without an LED: its lamp is elsewhere on the panel."""
        self._k_halo(p, dataclasses.replace(key, dot=None), lit, down)

    def _k_big(self, p, key, lit, down, shade=0, ink=(10, 10, 11)):
        """CUE and PLAY: a bright spun cap with a black legend in its ring of light."""
        cx, cy, r = key.circle
        p.circle(cx, cy, r + 2, fill=(4, 4, 5))
        if lit:
            p.glow((cx - r, cy - r, cx + r, cy + r), lambda d, c: d.ellipse(p.c(cx, cy, r + 1), fill=c), key.color, 7, 0.9)
        p.circle(cx, cy, r, fill=ART._mix(key.color, (255, 255, 255), 0.15) if lit else ART._dim(key.color, 0.36))
        p.circle(cx, cy, r * 0.83, fill=(4, 4, 5))
        p.chrome(cx, cy, r * 0.79, tint=(6 - shade, 6 - shade, 4 - shade), lobes=3, spin=70)
        dim = -shade - (60 if down else 34)
        p.chrome(cx, cy, r * 0.75, tint=(dim, dim, dim - 1), lobes=2 if shade else 4, spin=24)
        if key.symbol:
            self._symbol(p, key.symbol, cx, cy, r * 0.2, ink)
        p.text(cx, cy, key.label, key.font, ink, bold=True)

    def _k_dark_big(self, p, key, lit, down):
        self._k_big(p, key, lit, down, shade=92, ink=ART.PRINT)

    def _k_latch(self, p, key, lit, down):
        """A slide switch, at its left stop until it is flipped."""
        self._k_slide(p, dataclasses.replace(key, thumb=(int(down), 2)), lit, down)

    def _k_eject(self, p, key, lit, down):
        """DISC EJECT: a dark cap in a bevelled dish, its icon lit."""
        cx, cy, r = key.circle
        p.circle(cx, cy, r, fill=(12, 12, 13))
        p.chrome(cx, cy, r * 0.95, tint=(-104, -104, -103), lobes=1, spin=-60)
        p.circle(cx, cy, r * 0.82, fill=(26, 26, 27))
        p.circle(cx, cy, r * 0.74, fill=(2, 2, 3))
        p.chrome(cx, cy, r * 0.6, tint=(-96, -96, -95), spin=8 if down else 0)
        self._symbol(p, "eject", cx, cy, r * 0.17,
                     key.color if lit or not key.lamp else ART._dim(key.color, 0.35))

    def _k_ring_eject(self, p, key, lit, down):
        """The same with a lit ring round its cap."""
        cx, cy, r = key.circle
        p.circle(cx, cy, r, fill=(12, 12, 13))
        p.chrome(cx, cy, r * 0.95, tint=(-104, -104, -103), lobes=1, spin=-60)
        p.circle(cx, cy, r * 0.8, fill=(4, 4, 5))
        self._k_button(p, dataclasses.replace(key, circle=(cx, cy, r * 0.62)), lit or not key.lamp, down)

    def _k_ringed(self, p, key, lit, down):
        """A small metal button in a printed white ring."""
        cx, cy, r = key.circle
        p.circle(cx, cy, r, fill=(6, 6, 7), outline=ART.PRINT, width=1.8)
        self._k_bead(p, dataclasses.replace(key, circle=(cx, cy, r * 0.78)), lit, down)

    def _k_printed(self, p, key, lit, down):
        """A round backlit key in a printed white ring."""
        cx, cy, r = key.circle
        p.circle(cx, cy, r, fill=(6, 6, 7), outline=ART.PRINT, width=1.2)
        self._k_button(p, dataclasses.replace(key, circle=(cx, cy, r * 0.82)), lit, down)

    def _k_printed_spun(self, p, key, lit, down):
        """CUE and PLAY as a dark metal cap in a printed white ring."""
        cx, cy, r = key.circle
        p.circle(cx, cy, r, fill=(6, 6, 7), outline=ART.PRINT, width=1.8)
        self._k_spun(p, dataclasses.replace(key, circle=(cx, cy, r * 0.88)), lit, down, tint=(-96, -96, -95))

    def _k_numbered(self, p, key, lit, down):
        """A dark rubber dome, its number lit through it."""
        cx, cy, r = key.circle
        p.circle(cx, cy + 0.6, r + 0.6, fill=(2, 2, 3))
        p.gradient((cx - r * 0.94, cy - r * 0.94, cx + r * 0.94, cy + r * 0.94), (30, 30, 32) if down else (74, 74, 77),
                   (16, 16, 17), ellipse=True)
        p.dome(cx, cy, r * 0.84, (16, 16, 17) if down else (32, 32, 34))
        p.text(cx, cy, key.label, key.font, ART._mix(key.color, (255, 255, 255), 0.15) if lit else ART._dim(key.color, 0.5),
               bold=True)

    def _k_bar(self, p, key, lit, down):
        """A dark key beside the screen, which names it: only a white bar on it."""
        x0, y0, x1, y1 = key.box
        p.rrect((x0 - 1.5, y0 - 1.5, x1 + 1.5, y1 + 2), 1.5, fill=(2, 2, 3))
        p.gradient(key.box, (20, 20, 21) if down else (44, 44, 46), (20, 20, 21), radius=1)
        p.line([(x0 + 1, y1 - 0.6), (x1 - 1, y1 - 0.6)], (120, 121, 124), 0.8)
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        p.rrect((cx - 6.5, cy - 2, cx + 6.5, cy + 2), 0.8, fill=ART.PRINT)

    def _k_oval(self, p, key, lit, down):
        """A long button inside its printed oval outline."""
        x0, y0, x1, y1 = key.box
        half, m = (y1 - y0) / 2, (y1 - y0) * 0.22
        p.rrect(key.box, half, fill=(5, 5, 6), outline=(176, 178, 182), width=1.2)
        p.gradient((x0 + m, y0 + m, x1 - m, y1 - m), (20, 20, 21) if down else (62, 63, 66), (14, 14, 15), radius=half - m)

    def _k_wedge(self, p, key, lit, down):
        """The DIRECTION lever: a wedge that tips over in its slot."""
        x0, y0, x1, y1 = key.box
        w, h = x1 - x0, y1 - y0
        p.rrect(key.box, 1, fill=(5, 5, 6))
        p.gradient((x0 + 1, y0 + 1, x1 - 1, y0 + h * 0.36), (14, 14, 14), (38, 38, 37))
        lean = h * (0.16 if down else 0.36)
        p.d.polygon([p.p(x0 + w * 0.12, y0 + lean), p.p(x1, y0 + lean), p.p(x0 + w * 0.72, y1 - h * 0.24),
                     p.p(x0, y1 - h * 0.24)], fill=(58, 58, 56))
        p.gradient((x0, y1 - h * 0.24, x0 + w * 0.72, y1), (82, 82, 80), (52, 52, 50))
        p.line([(x0, y1 - h * 0.24), (x0 + w * 0.72, y1 - h * 0.24)], (196, 196, 192), 1)

    def _k_rect(self, p, key, lit, down):
        """JOG MODE: a spun-metal key with a white legend."""
        x0, y0, x1, y1 = key.box
        p.rrect((x0 - 2.5, y0 - 2.5, x1 + 2.5, y1 + 2.5), 2, fill=(3, 3, 4))
        self._spun_box(p, key.box, down, -128)
        p.text((x0 + x1) / 2, (y0 + y1) / 2, key.label, key.font, ART.PRINT, bold=True)

    def _k_chrome(self, p, key, lit, down):
        self._k_seek(p, key, lit, down, ink=K.AMBER)

    def _knob(self, p, style, cx, cy, r):
        """A small dial at twelve o'clock."""
        for i in range(11):
            a = math.radians(135 + i * 27)
            if style == "vinyl":
                p.line([(cx + rr * math.cos(a), cy + rr * math.sin(a)) for rr in (r + 2.5, r + 8)], self.ink_dim, 1.1)
            else:
                p.circle(cx + (r + 5.5) * math.cos(a), cy + (r + 5.5) * math.sin(a), 1.6 if i == 5 else 0.9, fill=self.ink)
        if style != "vinyl":
            for deg in (121, 59):
                a = math.radians(deg)
                p.line([(cx + rr * math.cos(a), cy + rr * math.sin(a)) for rr in (r + 3, r + 9)], self.ink, 1.2)
        p.circle(cx + 1, cy + 2, r + 1, fill=(0, 0, 0, 150))
        self._knob_rim(p, cx, cy, r)
        if style == "vinyl":
            self._vinyl_cap(p, cx, cy, r, self.KNOB_REST)
        else:
            p.chrome(cx, cy, r * 0.84, tint=(-116, -116, -115), lobes=2, spin=20)
            p.line([(cx, cy - r * 0.2), (cx, cy - r * 0.84)], ART.PRINT, 2.6)

    def _knob_rim(self, p, cx, cy, r):
        p.circle(cx, cy, r, fill=(14, 14, 15))
        for i in range(30):
            a = math.radians(i * 12)
            p.line([(cx + rr * math.cos(a), cy + rr * math.sin(a)) for rr in (r * 0.86, r)], (52, 52, 54), 1)

    def _vinyl_cap(self, p, cx, cy, r, value):
        p.gradient((cx - r * 0.84, cy - r * 0.84, cx + r * 0.84, cy + r * 0.84), (70, 70, 72), (50, 50, 52), ellipse=True)
        # KNOB_REST is at the top of the scale's ticks.
        a = math.radians((value - self.KNOB_REST) * self.KNOB_TURN / 255)
        p.line([(cx + rr * math.sin(a), cy - rr * math.cos(a)) for rr in (r * 0.2, r * 0.84)], ART.PRINT, 2.6)

    def level_sprite(self, key, value):
        cx, cy, r = key.circle
        p = ART.Painter((cx - r, cy - r, cx + r, cy + r), self.scale)
        self._knob_rim(p, cx, cy, r)
        self._vinyl_cap(p, cx, cy, r, value)
        return p.finish(), p.px

    # -- what moves ---------------------------------------------------------------

    def jog_sprite(self, phase):
        return self.platter_sprite(self.jog, phase)

    def _platter_top(self, p, c, top):
        if c.platter_finish != "grooved":
            return super()._platter_top(p, c, top)
        cx, cy, _ = c.at
        p.circle(cx, cy, top, fill=(71, 71, 71))
        grooves = Image.new("RGBA", p.img.size)
        d = ImageDraw.Draw(grooves)
        for i in range(1, int(top / 2.5)):
            d.ellipse(p.c(cx, cy, top - i * 2.5), outline=(0, 0, 0, 44), width=p.w(0.9))
        p.img.alpha_composite(grooves)
        p.circle(cx, cy, top, outline=(104, 104, 106), width=0.9)

    def ring_sprite(self, white, red):
        return self.ring_light_sprite(self.jog, white, red)

    def select_sprite(self, phase, down):
        return self.encoder_sprite(self.selector, phase, down)

    def slider_cap(self):
        return self.cap_sprite(self.tempo, 0)[0]

    def _ruled_cap(self, w, h):
        if self.tempo.color != "silver":
            return super()._ruled_cap(w, h)
        p = Painter((-w / 2 - 4, -h / 2 - 4, w / 2 + 4, h / 2 + 4), self.scale, self.narrow)
        p.rrect((-w / 2 + 1, -h / 2 + 2, w / 2 + 2, h / 2 + 3.5), 2, fill=(0, 0, 0, 170))
        p.gradient((-w / 2, -h / 2, w / 2, 0), (210, 210, 212), (84, 84, 86), radius=1.5)
        p.gradient((-w / 2, 0, w / 2, h / 2), (70, 70, 72), (36, 36, 38), radius=1.5)
        p.gradient((-w / 2, -h * 0.17, w / 2, h * 0.15), (150, 150, 152), (104, 104, 106))
        p.line([(-w / 2 + 2, 0), (w / 2 - 2, 0)], (252, 252, 254), 2.2)
        return p.finish()

    def cap_pos(self, pos):
        return self.cap_sprite(self.tempo, pos)[1]

    # The tick disc is the NXS2's, its ticks reaching `screen` of the jog's
    # radius, cut to the platter's black hub.

    def centre_sprite(self, live):
        if not self.deck.jog_display:
            return Image.new("RGBA", (1, 1)), (0, 0)
        return self._in_hub(self._disc().centre_sprite(live)[0])

    def jog_display_sprite(self, display):
        return self._in_hub(self._disc().jog_display_sprite(display)[0])

    def _disc(self):
        return self._nxs2(self.jog.at[2] * self.jog.screen, Art.CENTRE_R[1])

    def _in_hub(self, disc):
        half = self.jog.at[2] * self.jog.hub * self.scale
        size = round(2 * half)
        mask = Image.new("L", (size * ART.SS,) * 2)
        ImageDraw.Draw(mask).ellipse((0, 0, size * ART.SS - 1, size * ART.SS - 1), fill=255)
        img = Image.new("RGBA", (size, size))
        img.paste(disc, ((size - disc.width) // 2, (size - disc.height) // 2))
        img.putalpha(mask.resize((size, size), Image.BOX))
        return self._placed(img, *self.jog.at[:2])
