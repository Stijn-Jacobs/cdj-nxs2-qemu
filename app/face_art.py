# SPDX-License-Identifier: GPL-2.0-or-later
"""The drawing of a face file (face.py), in art.py's materials.

Art's key drawers and print helpers do the work: each face key names the kind
of key it is (art.py's `_k_<kind>`), and the printed labels, plates and rules
come from the face file in millimetres. The greys, the metal and the lamp
colours are sampled from a straight-down product photo of the player. The
manufacturer's logos and names are not drawn.
"""

import dataclasses
import hashlib
import math
from functools import lru_cache

from PIL import Image, ImageChops, ImageDraw, ImageEnhance

import art as ART
import face as F
import finish_art
import layout as L
from art import Painter

LEFT_PLATE = (46, 46, 47)
RIGHT_PLATE = (32, 32, 33)
LOWER_PLATE = (8, 8, 9)
DIM = 0.8                               # how much of its brightness a dark key keeps
PRINT_RED = (226, 44, 44)               # red panel print, as REV


class FaceArt(ART.Art):
    # What an art class drawing more of the frame than the common face says
    # (players/cdj400/art.py): CENTRE_PHASES > 1, the centre turns with the
    # platter, centre_sprite(live, angle); JOG_RING_SLICE (lo, hi), the bytes
    # of MAIN's frame jog_ring_sprite(ring bytes) draws the jog's LED ring
    # from; INDICATORS {name: (byte, mask, ...)}, lamps that are not keys,
    # drawn lit by indicator_sprite(name) while the frame sets the bit.
    CENTRE_PHASES = 1
    JOG_RING_SLICE = None
    INDICATORS = {}

    def __init__(self, scale, face, deck_label):
        super().__init__(scale, deck_label)
        self.face = face
        self.size = (round(face.size[0] * scale), round(face.size[1] * scale))
        self.keys = {k.name: self._layout_key(k) for k in face.keys}
        self._arts = {}
        # The measured jog circle is the surround's edge; the NXS2's jog sprite
        # sits 10 units inside its own surround.
        self.jog = face.jog[:2] + (face.jog[2] - 10,)

    @staticmethod
    def _layout_key(k):
        color = _colour(k.color) if k.color else L.LIME
        # A dome or ring key shows its lamp as the centre LED art.py draws for a dot.
        return L.Key(k.name, k.kind, None, box=k.rect, circle=k.circle, label=k.label,
                     color=color, symbol=k.symbol, font=k.font, lamp=k.name if k.lamp else None,
                     dot=color if k.lamp or getattr(k, "led", False) else None, legend=getattr(k, "legend", ""),
                     thumb=(round(k.rest * (k.positions - 1)), k.positions) if getattr(k, "positions", 0) else (),
                     arch=getattr(k, "arch", ()), top=getattr(k, "top", ()))

    def key_sprite(self, key, lit, down, look):
        return super().key_sprite(self.keys[key.name], lit, down, look)

    def _ink(self, x, y):
        return ART.PRINT

    # -- the body ---------------------------------------------------------------

    def body(self, keys_rest=None):
        w, h = self.face.size
        p = Painter((0, 0, w, h), self.scale, self.narrow)
        self._plates(p)
        self._panel(p)
        if self.face.needle:
            self._needle(p)
        self._usb(p, self.face.slots[0])
        if len(self.face.slots) > 1:
            self._sd(p, self.face.slots[1])
        if self.face.standby:
            self._standby(p)
        self._jog_surround(p, self.jog)
        self._slider_face(p)
        if self.face.has_key("JOG MODE"):
            self._jog_mode_panel(p)
        for x, y, text, size in self.face.printed:
            p.text(x, y, text, size, self._ink(x, y))
        for x, y, text in self.face.pills:
            self._pill(p, x, y, text)
        for x, y, text, color, lamp in self.face.badges:
            self._badge(p, x, y, text, _colour(color), lit=lamp is None)
        for x, y, text in self.face.frames:
            self._frame(p, x, y, text)
        for pts in self.face.rules:
            p.line(pts, self._ink(*pts[0]), 1.2)
        for k in self.face.keys:
            self._body_key(p, k)
        self._names(p)
        body = p.finish()
        if self.face.slider_off is None:
            body.alpha_composite(self.slider_cap(), self.cap_pos(0.5))
        return body.convert("RGB")

    def cap_pos(self, pos):
        """Where the slider cap's sprite goes with the fader `pos` of the way down."""
        x, top, bottom = self.face.slider[:3]
        cap_w, cap_h = self.SLIDER_CAP
        return (round((x - cap_w / 2 - 4) * self.scale),
                round((top + (bottom - top) * pos - cap_h / 2 - 4) * self.scale))

    def _plates(self, p):
        w, h = self.face.size
        x0, y0, x1, y1 = self.face.panel
        p.rrect((0, 0, w, h), 10, fill=(4, 4, 5))
        if x0 > 20:
            p.lit((2, y0, x0 - 2, h - 2), LEFT_PLATE, 40, (0, 150, 400, 700), radius=8)
            p.lit((x1 + 2, y0, w - 2, h - 2), RIGHT_PLATE, 14, (x1, 150, 300, 900), radius=8)
        p.lit((x0 + 2, y1 + 4, x1 - 2, h - 2), LOWER_PLATE, 150, (x0, y1 + 8, 300, 190), brushed=True)
        p.line([(x0, y1), (x0, h)], (8, 8, 9), 2)
        p.line([(x1, y1), (x1, h)], (8, 8, 9), 2)
        p.rrect((x0 + 20, h - 14, x1 - 20, h + 4), 8, fill=(18, 18, 20), outline=(60, 62, 66), width=1)

    def _panel(self, p):
        x0, y0, x1, y1 = self.face.panel
        p.rrect((x0, y0, x1, y1 + 4), 8, fill=(4, 4, 5))
        p.gradient((x0 + 2, y0 + 2, x1 - 2, y1), (22, 22, 24), ART.GLOSS, radius=7)
        p.gradient((x0 + 4, y0 + 2, x1 - 4, y0 + 22), (48, 49, 52), (14, 14, 15), radius=5)
        p.line([(x0 + 6, y0 + 23), (x1 - 6, y0 + 23)], (70, 72, 76), 1)
        p.gradient((x0, y1 - 3, x1, y1 + 5), (170, 172, 178), (40, 41, 44))
        lx0, ly0, lx1, ly1 = self.face.screen
        p.rrect((lx0 - 10, ly0 - 12, lx1 + 10, ly1 + 10), 4, fill=(2, 2, 3), outline=(44, 45, 48), width=1)
        sx, sy, r = self.face.rotary + (self.face.rotary_radius,)
        p.rrect((sx - r - 12, sy - r - 12, sx + r + 12, sy + r + 12), 10, fill=(24, 25, 27),
                outline=(60, 62, 66), width=1)

    def _needle(self, p):
        self._strip(p, self.face.needle)

    def _strip(self, p, box):
        """A touch strip: a dark stadium with a scale and an arrow at each end."""
        x0, y0, x1, y1 = box
        mid = (y0 + y1) / 2
        p.rrect((x0 - 2, y0 - 2, x1 + 2, y1 + 3), (y1 - y0) / 2 + 2, fill=(6, 6, 7))
        p.gradient((x0, y0, x1, y1), (22, 22, 24), (8, 8, 9), radius=(y1 - y0) / 2)
        p.rrect((x0, y0, x1, y1), (y1 - y0) / 2, outline=(70, 72, 76), width=1)
        n = 41
        for i in range(n):
            x = x0 + 24 + i * (x1 - x0 - 48) / (n - 1)
            half = 7 if i % 5 == 0 else 4
            p.line([(x, mid - half), (x, mid + half)], ART.PRINT_DIM, 1)
        for x, d in ((x0 + 14, 1), (x1 - 14, -1)):
            p.d.polygon([p.p(x, mid - 9), p.p(x - d * 5, mid + 9), p.p(x + d * 5, mid + 9)], fill=ART.PRINT)

    # The USB port and the SD slot are drawn as the NXS2's are, from the box
    # their recess occupies on the face.

    def _usb(self, p, box):
        x0, y0, x1, y1 = box
        self._socket(p, box)
        cx = (x0 + x1) / 2
        if self.face.usb_label:
            p.text(cx, self.face.usb_label[1], self.face.usb_label[0], 7, ART.PRINT)
            return
        p.text(cx, y1 + 12, "5V = 2.1A", 7, ART.PRINT)
        p.line([(cx - 8, y1 + 24), (cx + 8, y1 + 24)], ART.PRINT, 1)
        if self.face.has_key("USB STOP"):
            key = self.face.key_named("USB STOP")
            sx, sy = key.circle[0] - 4, key.circle[1] - 69
            p.rrect((sx, sy, sx + 14, sy + 10), 1, outline=ART.PRINT, width=1)
            p.line([(sx - 3, sy + 12), (sx + 17, sy + 12)], ART.PRINT, 1)

    @staticmethod
    def _socket(p, box):
        """A USB-A socket in its chrome frame."""
        x0, y0, x1, y1 = box
        p.rrect(box, 5, fill=(10, 10, 11))
        p.gradient((x0 + 2, y0 + 2, x1 - 2, y1 - 2), (200, 202, 208), (110, 112, 118), radius=4)
        p.rrect((x0 + 9, y0 + 10, x1 - 9, y1 - 16), 3, fill=(14, 14, 15))
        p.rrect((x0 + 15, y0 + 16, x1 - 15, y0 + 26), 1, fill=(62, 64, 68))

    def _sd(self, p, box):
        x0, y0, x1, y1 = box
        p.rrect(box, 4, fill=(8, 8, 9), outline=(70, 72, 76), width=1)
        p.rrect((x0 + 8, y0 + 8, x1 - 8, y1 - 18), 2, fill=(20, 20, 22))
        p.rrect((x0 + 12, y1 - 9, x1 - 12, y1 - 5), 1, fill=(50, 52, 56))
        sd = next(t for t in self.face.printed if t[2] == "SD")
        p.rrect((sd[0] - 22, sd[1] - 6, sd[0] - 14, sd[1] + 6), 1, outline=ART.PRINT, width=1)

    def _standby(self, p):
        x, y = self.face.standby
        ix, iy = x + self.face.standby_icon[0], y + self.face.standby_icon[1]
        p.circle(x, y, 2.5, fill=(200, 20, 20))
        p.d.arc(p.c(ix, iy, 6), 300, 240, fill=ART.PRINT, width=p.w(1.3))
        p.line([(ix, iy - 8), (ix, iy)], ART.PRINT, 1.3)

    def _jog_mode_panel(self, p):
        p.rrect(self.face.jog_mode_box, 4, fill=(16, 16, 17), outline=(70, 72, 76), width=1)

    def _names(self, p):
        """The deck's number under the jog, and the model's name in the
        right column where the NXS2 has its own."""
        cx, cy, r = self.face.jog
        p.text(cx, min(cy + r + 50, self.face.size[1] - 22), self.deck_label, 16, (150, 154, 160), bold=True)
        w, h = self.face.size
        name = self.face.title + " VIRTUAL DECK"
        size = 11
        if self.face.name_at:
            x, y, room = self.face.name_at
            above, below = y - 7, y + 8
        else:
            x = self.face.standby[0] if self.face.standby else (w + self.face.panel[2]) / 2
            above, below, room = h - 30, h - 15, w - self.face.panel[2] - 24
        while ART.text_width(name, size) > room:
            size -= 0.5
        p.text(x, above, "MULTI PLAYER", 8, ART.PRINT)
        p.text(x, below, name, size, ART.PRINT)

    # The jog and the rotary selector are the NXS2's own sprites (art.py),
    # drawn at the scale that fits this model's measured size and centred on
    # its jog and selector.

    def _nxs2(self, radius, nxs2_radius):
        k = radius / nxs2_radius
        if k not in self._arts:
            self._arts[k] = ART.Art(self.scale * k, self.deck_label)
        return self._arts[k]

    def _centred(self, sprite, cx, cy):
        img, _ = sprite
        return img, (round(cx * self.scale - img.size[0] / 2), round(cy * self.scale - img.size[1] / 2))

    def jog_sprite(self, phase):
        return self._centred(self._nxs2(self.jog[2], L.JOG[2]).jog_sprite(phase), *self.jog[:2])

    def centre_sprite(self, live):
        if self.face.jog_display:
            return self._centred(self._nxs2(self.jog[2], L.JOG[2]).centre_sprite(live),
                                 *self.jog[:2])
        # No display in the jog: a flat grey top with a fine mesh over the
        # NXS2 jog's centre.
        cx, cy = self.jog[:2]
        r = L.JOG_DISPLAY * self.jog[2] / L.JOG[2]
        p = Painter((cx - r - 1, cy - r - 1, cx + r + 1, cy + r + 1), self.scale, self.narrow)
        p.gradient((cx - r, cy - r, cx + r, cy + r), (75, 75, 77), (59, 59, 61), ellipse=True)
        for rr in range(4, int(r), 3):
            p.circle(cx, cy, rr, outline=(56, 56, 58), width=0.4)
        p.circle(cx, cy, r, outline=(30, 30, 32), width=1.2)
        return p.finish(), p.px

    def jog_display_sprite(self, display):
        return self._centred(self._nxs2(self.jog[2], L.JOG[2]).jog_display_sprite(display),
                             *self.jog[:2])

    def ring_sprite(self, white, red):
        return self._centred(self._nxs2(self.jog[2], L.JOG[2]).ring_sprite(white, red), *self.jog[:2])

    def badge_sprite(self, x, y, text, color):
        """(image, pixel position) of a badge that is a lamp, lit."""
        col = _colour(color)
        p = Painter((x - 25, y - 13, x + 25, y + 13), self.scale, self.narrow)
        p.glow((x - 19, y - 7, x + 19, y + 7),
               lambda d, c: d.rounded_rectangle(p.b((x - 19, y - 7, x + 19, y + 7)), radius=p.n(2), fill=c), col, 2.0, 0.8)
        self._badge(p, x, y, text, col)
        return p.finish(), p.px

    def select_sprite(self, phase, down):
        return self._centred(self._nxs2(self.face.rotary_radius, L.SELECT[2]).select_sprite(phase, down),
                             *self.face.rotary)

    # -- the tempo slider ---------------------------------------------------------

    def _slider_face(self, p):
        x, top, bottom = self.face.slider[:3]
        self._slider_plate(p, x, top, bottom, self.face.slider_pad or (41, 42), self.face.zero_mark)

    @staticmethod
    def _slider_plate(p, x, top, bottom, pad, zero_mark):
        """The tempo slider's plate round its travel from top to bottom, pad
        (above, below) beyond it, and the dots of its scale beside it."""
        above, below = pad
        x0, y0, x1, y1 = x - 32, top - above, x + 32, bottom + below
        p.rrect((x0, y0, x1, y1), 5, fill=(8, 8, 9), outline=(64, 66, 70), width=1)
        p.rrect((x0 + 5, y0 + 6, x1 - 5, y1 - 22), 3, fill=(20, 21, 23))
        for i in range(24):
            y = y0 + 16 + i * (y1 - y0 - 44) / 23
            p.line([(x0 + 8, y), (x1 - 8, y)], (44, 45, 48), 1.2)
        p.rrect((x - 3, y0 + 12, x + 3, y1 - 28), 3, fill=(0, 0, 0))
        for i in range(28):
            p.circle(x - 43, top + i * (bottom - top) / 27, 1, fill=ART.PRINT_DIM)
        if zero_mark:
            mid = (top + bottom) / 2
            p.rrect((x - 62, mid - 2.5, x - 50, mid + 2.5), 1, fill=(200, 230, 40))

    def _body_key(self, p, k):
        key = self.keys[k.name]
        if k.kind in ("vinyl", "jog_adjust"):
            self._knob(p, k.kind, *k.circle)
        elif k.name == "ROTARY PUSH":
            return
        elif k.wired or k.lamp:
            self._key(p, key, "live")
        else:
            self._dark_key(p, key)

    def _dark_key(self, p, key):
        """The key as drawn for the others, at DIM of its brightness: no
        signal is known for it."""
        layer = Painter(self.key_box(key), self.scale, self.narrow)
        self._key(layer, key, "inert")
        red, green, blue, alpha = layer.img.split()
        rgb = ImageEnhance.Brightness(Image.merge("RGB", (red, green, blue))).enhance(DIM)
        layer.img = Image.merge("RGBA", (*rgb.split(), alpha))
        offset = ((layer.px[0] - p.px[0]) * ART.SS, (layer.px[1] - p.px[1]) * ART.SS)
        p.img.alpha_composite(layer.img, (round(offset[0]), round(offset[1])))


    # -- the keys of a panel with backlit rubber keys ------------------------------

    def _k_soft(self, p, key, lit, down):
        """A backlit rubber key: dark, its legend and its edge in its light.
        Lit, the edge is a broad band whose light bleeds into the rubber."""
        x0, y0, x1, y1 = key.box
        r = min(3, (y1 - y0) / 4)
        edge = (x0 + 0.6, y0 + 0.6, x1 - 0.6, y1 - 0.6)
        p.rrect((x0 - 1, y0 - 1, x1 + 1, y1 + 2), r + 1, fill=self._gap(key.color, lit))
        top, bottom = (46, 47, 50) if not down else (20, 20, 22), (16, 16, 18)
        if lit:
            top, bottom = ART._mix((30, 31, 34), key.color, 0.1), ART._mix(bottom, key.color, 0.12)
        p.gradient(key.box, top, bottom, radius=r)
        if lit:
            band = lambda d, c: d.rounded_rectangle(p.b(edge), radius=p.n(r), outline=c, width=p.w(3))
            p.glow(edge, band, key.color, 2, 1.0)
            p.glow(edge, band, key.color, 1.8, 0.8, over=True)
        self._led_outline(p, edge, r, key.color, lit, 2.6 if lit else 1.2)
        self._legend(p, key, (x0 + x1) / 2, (y0 + y1) / 2 + (0.6 if down else 0), lit)

    def _k_flat(self, p, key, lit, down):
        """A dark rubber key with a plain printed legend and no lamp."""
        x0, y0, x1, y1 = key.box
        p.rrect((x0 - 1, y0 - 1, x1 + 1, y1 + 1.6), 2, fill=(2, 2, 3))
        p.gradient(key.box, (44, 44, 46) if not down else (24, 24, 26), (26, 26, 28), radius=1.4)
        p.line([(x0 + 2, y0 + 0.6), (x1 - 2, y0 + 0.6)], (76, 77, 80), 0.7)
        self._legend(p, key, (x0 + x1) / 2, (y0 + y1) / 2, False)

    @staticmethod
    def _gap(color, lit):
        """The gap round a key in the panel: black, or with the key lit, its
        light coming through."""
        return ART._mix((0, 0, 0), color, 0.4) if lit else (0, 0, 0)

    def _k_slide(self, p, key, lit, down):
        """A slide switch: a dark slot along its long side, the thumb at its stop."""
        x0, y0, x1, y1 = key.box
        stop, stops = key.thumb or (0, 2)
        across = x1 - x0 > y1 - y0
        p.rrect((x0 - 0.8, y0 - 0.8, x1 + 0.8, y1 + 1.4), 2, fill=(70, 71, 75))
        p.rrect(key.box, 1.6, fill=(3, 3, 4))
        length = (x1 - x0) if across else (y1 - y0)
        size = length * 0.36
        at = (x0 if across else y0) + (length - size) * stop / max(1, stops - 1)
        thumb = ((at + 1, y0 + 1, at + size - 1, y1 - 1) if across else (x0 + 1, at + 1, x1 - 1, at + size - 1))
        p.rrect((thumb[0], thumb[1] + 0.6, thumb[2], thumb[3] + 1.2), 1.4, fill=(0, 0, 0, 180))
        p.gradient(thumb, (72, 73, 76), (30, 30, 32), radius=1.4)
        for i in (-1, 0, 1):
            if across:
                gx = (thumb[0] + thumb[2]) / 2 + i * size * 0.14
                p.line([(gx, thumb[1] + 1.5), (gx, thumb[3] - 1.5)], (12, 12, 13) if i else (128, 130, 134), 0.8)
            else:
                gy = (thumb[1] + thumb[3]) / 2 + i * size * 0.14
                p.line([(thumb[0] + 1.5, gy), (thumb[2] - 1.5, gy)], (12, 12, 13) if i else (128, 130, 134), 0.8)

    def _k_lens(self, p, key, lit, down):
        """A translucent key lit through its whole face (the mixer's CUE):
        glowing in its colour with a dark legend, or dark with the colour
        faint in it."""
        x0, y0, x1, y1 = key.box
        r = min(2.4, (y1 - y0) / 4)
        p.rrect((x0 - 1, y0 - 1, x1 + 1, y1 + 2), r + 1, fill=self._gap(key.color, lit))
        if lit:
            # Saturated through and through, deepest at its edges, and
            # spilling its colour round it.
            p.glow(key.box, lambda d, c: d.rounded_rectangle(p.b(key.box), radius=p.n(r), fill=c),
                   ART._mix(key.color, (255, 60, 0), 0.3), 3, 1.0)
            p.rrect(key.box, r, fill=ART._mix(key.color, (160, 40, 0), 0.3))
            inner = (x0 + 2.2, y0 + 1.8, x1 - 2.2, y1 - 1.8)
            p.glow(inner, lambda d, c: d.rounded_rectangle(p.b(inner), radius=p.n(r), fill=c),
                   key.color, 1.5, 1.0, over=True)
            ink = ART._mix(key.color, (0, 0, 0), 0.75)
        else:
            p.gradient(key.box, ART._dim(key.color, 0.3 if not down else 0.18), ART._dim(key.color, 0.14), radius=r)
            ink = ART._mix(key.color, (255, 255, 255), 0.2)
        p.rrect((x0 + 0.5, y0 + 0.5, x1 - 0.5, y1 - 0.5), r, outline=ART._mix(key.color, (0, 0, 0), 0.4), width=0.8)
        p.text((x0 + x1) / 2, (y0 + y1) / 2 + (0.6 if down else 0), key.label, key.font, ink, bold=True)

    def _k_backlit(self, p, key, lit, down):
        """A rubber key whose edge and legend are always lit, in the colour
        that says which deck it stands for."""
        self._k_soft(p, key, True, down)

    def _k_button(self, p, key, lit, down):
        """A round backlit rubber key: a lit ring round a dark top."""
        cx, cy, r = key.circle
        p.circle(cx, cy, r + 2, fill=(2, 2, 3))
        if lit:
            p.glow((cx - r, cy - r, cx + r, cy + r), lambda d, c: d.ellipse(p.c(cx, cy, r + 1), fill=c),
                   key.color, 3, 0.8)
        ring = max(2.0, r * 0.2)
        p.circle(cx, cy, r + 0.8, fill=ART._mix(key.color, (255, 255, 255), 0.2) if lit else ART._dim(key.color, 0.45))
        p.circle(cx, cy, r + 0.8 - ring, fill=(4, 4, 5))
        p.dome(cx, cy, r + 0.2 - ring, (10, 10, 11) if down else (26, 26, 28))
        self._legend(p, key, cx, cy, lit)

    def _k_bezel(self, p, key, lit, down):
        """A round dark key in a raised grey bezel whose lamp lights only its
        legend, in its colour (the CDJ-1500X's CUE and PLAY)."""
        cx, cy, r = key.circle
        p.circle(cx, cy + 0.6, r + 0.9, fill=(2, 2, 3))
        p.gradient((cx - r, cy - r, cx + r, cy + r), (96, 96, 100), (40, 40, 42), ellipse=True)
        p.circle(cx, cy, r - 0.7, fill=(8, 8, 9))
        p.dome(cx, cy, r - 1.1, (22, 22, 24) if down else (40, 40, 43))
        ink = ART._mix(key.color, (255, 255, 255), 0.12) if lit else ART._dim(key.color, 0.6)
        if key.symbol:
            self._symbol(p, key.symbol, cx, cy, key.font * 0.45, ink)
        else:
            p.text(cx, cy, key.label, key.font, ink, bold=True)

    def _k_cap(self, p, key, lit, down):
        """A round grey rubber key with its legend on it, no lamp."""
        cx, cy, r = key.circle
        p.circle(cx, cy + 0.8, r + 1.2, fill=(2, 2, 3))
        p.gradient((cx - r, cy - r, cx + r, cy + r), (88, 88, 91) if not down else (50, 50, 52), (46, 46, 48),
                   ellipse=True)
        p.dome(cx, cy, r * 0.86, (40, 40, 42) if down else (56, 56, 58))
        self._legend(p, key, cx, cy, lit)

    def _k_digit(self, p, key, lit, down):
        """A round black rubber key with its legend printed in its colour."""
        cx, cy, r = key.circle
        p.circle(cx, cy + 0.8, r + 1.2, fill=(2, 2, 3))
        p.dome(cx, cy, r, (10, 10, 11) if down else (22, 22, 24))
        p.text(cx, cy, key.label, key.font, key.color, bold=True)

    def _k_search(self, p, key, lit, down):
        """A round search key: a dark rubber dome in a thin chrome rim, its
        white icon on it."""
        cx, cy, r = key.circle
        p.circle(cx, cy, r + 1.6, fill=(3, 3, 4))
        p.chrome(cx, cy, r + 0.6, tint=(-60, -60, -58), spin=20)
        p.circle(cx, cy, r - 0.4, fill=(4, 4, 5))
        p.dome(cx, cy, r - 1, (12, 12, 13) if down else (30, 30, 32))
        self._symbol(p, key.symbol, cx, cy, r * 0.42, (236, 238, 242))

    def _k_amber_seek(self, p, key, lit, down):
        self._k_seek(p, key, lit, down, ink=L.AMBER)

    def _k_name(self, p, key, lit, down):
        """A dark rubber key whose lamp lights only its legend."""
        x0, y0, x1, y1 = key.box
        p.rrect((x0 - 1.4, y0 - 1.4, x1 + 1.4, y1 + 2), 2.6, fill=(2, 2, 3))
        p.gradient(key.box, (50, 51, 53) if not down else (24, 24, 26), (32, 32, 34), radius=2)
        p.line([(x0 + 2, y0 + 0.6), (x1 - 2, y0 + 0.6)], (88, 89, 92), 0.7)
        at = (x0 + x1) / 2, (y0 + y1) / 2
        ink = ART._mix(key.color, (255, 255, 255), 0.12) if lit else ART._mix((70, 71, 74), key.color, 0.4)
        if lit:
            half = p.width(key.label.split("\n")[0], key.font) / 2, key.font * 0.4
            glow = (at[0] - half[0], at[1] - half[1], at[0] + half[0], at[1] + half[1])
            p.glow(glow, lambda d, c: d.rectangle(p.b(glow), fill=c), key.color, 4, 0.22, over=True)
        p.text(*at, key.label, key.font, ink, bold=True)

    def _k_metal(self, p, key, lit, down):
        """A small rectangular key of spun metal in a black frame."""
        x0, y0, x1, y1 = key.box
        p.rrect((x0 - 2, y0 - 2, x1 + 2, y1 + 2), 2, fill=(22, 22, 23), outline=(60, 61, 64), width=0.6)
        p._paste(lambda w, h: ART._conic(2, 60 if down else 50, (-70, -70, -68)).resize((w, h)).convert("RGBA"),
                 key.box, 1)

    def _k_jogmode(self, p, key, lit, down):
        """The JOG MODE key and the VINYL/CDJ window at its left: the window
        lights VINYL in the key's colour while the lamp is on, CDJ while it
        is off."""
        x0, y0, x1, y1 = key.box
        split = x0 + (x1 - x0) * 0.52
        p.rrect((x0, y0, split - 0.8, y1), 1.5, fill=(2, 2, 3), outline=(60, 61, 64), width=0.6)
        mid = (y0 + y1) / 2
        vinyl, cdj = ((ART._mix(key.color, (255, 255, 255), 0.25), (40, 52, 18)) if lit
                      else (ART._dim(key.color, 0.35), (183, 209, 38)))
        p.text((x0 + split) / 2, (y0 + mid) / 2 + 0.3, "VINYL", key.font * 0.95, vinyl, bold=True)
        p.text((x0 + split) / 2, (mid + y1) / 2 - 0.3, "CDJ", key.font * 0.95, cdj, bold=True)
        self._k_soft(p, dataclasses.replace(key, box=(split + 0.8, y0, x1, y1), color=(214, 216, 220)), False, down)

    def _k_hotcue(self, p, key, lit, down):
        """A flat HOT CUE key: dark, bevelled, its letter at its top left
        and an LED bar along its bottom edge lit in the cue's colour."""
        x0, y0, x1, y1 = key.box
        w, h = x1 - x0, y1 - y0
        p.rrect((x0 - 1, y0 - 1, x1 + 1, y1 + 2), 2.4, fill=(2, 2, 3))
        p.gradient(key.box, (52, 52, 54) if not down else (26, 26, 28), (36, 36, 38), radius=2)
        p.gradient((x0 + 1.4, y0 + 1.4, x1 - 1.4, y1 - 1.4), (44, 44, 46) if not down else (24, 24, 26),
                   (40, 40, 42), radius=1.4)
        bar = (x0 + w * 0.12, y1 - h * 0.26, x1 - w * 0.12, y1 - h * 0.26 + max(1.6, h * 0.07))
        if lit:
            p.glow(bar, lambda d, c: d.rounded_rectangle(p.b(bar), radius=p.n(0.8), fill=c), key.color, 2.4, 0.9)
        p.rrect(bar, 0.8, fill=ART._mix(key.color, (255, 255, 255), 0.25) if lit else (14, 14, 15))
        p.text(x0 + w * 0.12, y0 + h * 0.2, key.label, key.font, key.color if lit else (200, 202, 206), anchor="lt",
               bold=True)

    def _legend(self, p, key, cx, cy, lit):
        ink = ART._mix(key.color, (255, 255, 255), 0.35) if lit else (214, 216, 220)
        if key.symbol == "rec" and not lit:
            # The dot is the lamp's, not print.
            ink = ART._dim(key.color, 0.6)
        if key.symbol:
            self._symbol(p, key.symbol, cx, cy, key.font * 0.45, ink)
            return
        if key.legend == "plate":
            half = p.width(key.label, key.font) / 2 + key.font * 0.45
            p.rrect((cx - half, cy - key.font * 0.72, cx + half, cy + key.font * 0.72), 0.6, fill=(206, 207, 212))
            ink = (26, 26, 28)
        p.text(cx, cy, key.label, key.font, ink, bold=True)
        if key.legend == "box":
            half = p.width(key.label, key.font) / 2 + key.font * 0.3
            p.rrect((cx - half, cy - key.font * 0.62, cx + half, cy + key.font * 0.62), key.font * 0.15,
                    outline=ink, width=max(0.9, key.font * 0.1))

    def _k_silicone(self, p, key, lit, down):
        """A translucent pad lit through its whole face, brightest where its
        LED is, in the middle; milky grey while that is off."""
        x0, y0, x1, y1 = key.box
        r = (x1 - x0) * 0.05
        p.rrect((x0 - 2, y0 - 2, x1 + 2, y1 + 2.4), r + 2, fill=(2, 2, 3))
        if lit:
            edge, middle = ART._mix(key.color, (0, 0, 0), 0.04), ART._mix(key.color, (255, 255, 255), 0.5)
            rim = ART._mix(key.color, (0, 0, 0), 0.2)
        else:
            edge, middle, rim = (50, 50, 53), (68, 68, 71), (78, 78, 82)
        if down:
            edge, middle = ART._mix(edge, (0, 0, 0), 0.25), ART._mix(middle, (0, 0, 0), 0.2)

        def fill(w, h):
            spot = Image.radial_gradient("L").resize((w, h), Image.BICUBIC).point(lambda v: min(255, round(v * 1.45)))
            return Image.composite(Image.new("RGB", (w, h), edge), Image.new("RGB", (w, h), middle), spot).convert("RGBA")
        p._paste(fill, key.box, r)
        p.rrect((x0 + 0.3, y0 + 0.3, x1 - 0.3, y1 - 0.3), r, outline=rim, width=1)

    def _k_framed(self, p, key, lit, down):
        """A black window with its legend, in a translucent frame that lights."""
        x0, y0, x1, y1 = key.box
        wide = (y1 - y0) * 0.16
        p.rrect((x0 - 1, y0 - 1, x1 + 1, y1 + 1.6), 3, fill=self._gap(key.color, lit))
        if lit:
            light = ART._mix(key.color, (255, 255, 255), 0.15)
            p.glow(key.box, lambda d, c: d.rounded_rectangle(p.b(key.box), radius=p.n(2.4), outline=c, width=p.w(wide)),
                   key.color, 2.4, 0.7)
            p.gradient(key.box, light, ART._mix(light, (0, 0, 0), 0.16), radius=2.4)
        else:
            p.gradient(key.box, (98, 98, 102), (58, 58, 61), radius=2.4)
        p.rrect((x0 + wide, y0 + wide, x1 - wide, y1 - wide), 0.6, fill=(4, 4, 5) if down else (13, 13, 14))
        self._legend(p, key, (x0 + x1) / 2, (y0 + y1) / 2, lit)

    def _k_capsule(self, p, key, lit, down):
        """A small black oblong dome in its well, a raised line along it."""
        x0, y0, x1, y1 = key.box
        r, cy = (y1 - y0) / 2, (y0 + y1) / 2
        p.rrect((x0 - 1.4, y0 - 1.4, x1 + 1.4, y1 + 1.4), r + 1.4, fill=(4, 4, 5), outline=(48, 49, 52), width=0.6)
        p.gradient(key.box, (62, 62, 65) if not down else (30, 30, 32), (10, 10, 11), radius=r)
        p.gradient((x0 + 1.6, y0 + 2.6, x1 - 1.6, y1 - 1), (24, 24, 26), (14, 14, 15), radius=r - 1.8)
        p.line([(x0 + r * 1.1, cy), (x1 - r * 1.1, cy)], (112, 113, 118), 1)

    def _k_rubber(self, p, key, lit, down):
        """A performance pad: a dark rubber top whose edge its LED lights in
        the pad's colour; dark all over while the LED is off."""
        x0, y0, x1, y1 = key.box
        r = (x1 - x0) * 0.08
        p.rrect((x0 - 2, y0 - 2, x1 + 2, y1 + 3), r + 2, fill=(2, 2, 3))
        if lit:
            p.glow(key.box, lambda d, c: d.rounded_rectangle(p.b(key.box), radius=p.n(r), outline=c,
                                                             width=round(p.n(2.4))), key.color, 4, 0.8)
            p.gradient(key.box, (30, 30, 33) if not down else (16, 16, 18), (14, 14, 16), radius=r)
            p.rrect((x0 + 0.6, y0 + 0.6, x1 - 0.6, y1 - 0.6), r, outline=key.color, width=2.4)
        else:
            p.gradient(key.box, (38, 38, 41) if not down else (18, 18, 20), (17, 17, 19), radius=r)
            p.rrect((x0 + 1.5, y0 + 1.5, x1 - 1.5, y1 - 1.5), r, outline=(44, 44, 48), width=1.6)
        sheen = (x0 + 3, y0 + 2, x1 - 3, y0 + (y1 - y0) * 0.35)
        p.glow(key.box, lambda d, c: d.rounded_rectangle(p.b(sheen), radius=p.n(r), fill=c),
               (255, 255, 255), (y1 - y0) * 0.12, 0.10, over=True)
        if key.label:
            p.text((x0 + x1) / 2, (y0 + y1) / 2, key.label, key.font, (230, 232, 236) if lit else (150, 154, 160),
                   bold=True)


def _led_shade(rgb):
    """The screen colour of an LED the player drives at `rgb` (PWM duty, 0-255
    a channel). Duty is linear light and screen values are sRGB, so a dim LED
    shows brighter than its bytes: the XDJ-AZ's empty pads at (8, 11, 4), about
    4% duty, glow as a faint border instead of black. The hue is kept by
    scaling all three channels by the brightest one's correction."""
    peak = max(rgb) / 255
    shown = 12.92 * peak if peak <= 0.0031308 else 1.055 * peak ** (1 / 2.4) - 0.055
    return tuple(min(255, round(v * shown / peak)) for v in rgb)


def _colour(c):
    """A layout.py colour name, or [r, g, b]."""
    return tuple(c) if isinstance(c, (list, tuple)) else getattr(L, c.upper())


# The console's plates: base colour, the light's peak over it, brushed, and
# the speckle of a matte finish.
MATERIALS = {
    "matte": ((18, 18, 19), 26, False, 0),
    # The AlphaTheta-era players' panel: a lighter, finely grained matte black.
    "charcoal": ((26, 26, 28), 8, False, 2),
    # The same, evenly smooth, or under a wide soft light from its corner.
    "smooth": ((29, 29, 30), 5, False, 0),
    "soft lit": ((25, 25, 25), 67, False, 3),
    # The same panel where a bright reflection lies across part of it.
    "satin": ((27, 27, 29), 52, False, 3),
    # The XDJ-AZ's deck bays: as satin, nearer black, the reflection fainter.
    "black satin": ((22, 22, 24), 42, False, 3),
    # The frame round a front glass in it, and the frame's outer edge.
    "frame": ((38, 38, 38), 42, False, 0),
    "frame edge": ((62, 62, 62), 60, False, 0),
    "gunmetal": ((36, 37, 39), 30, False, 0),
    # A smooth dark grey moulding, matte and even.
    "moulded": ((43, 43, 43), 17, False, 0),
    # The grained black side panels of the CDJs before the NXS2.
    "leather": ((22, 22, 23), 70, False, 7),
    "brushed": ((11, 11, 12), 64, True, 0),
    "fine brushed": ((8, 8, 9), 126, True, 0),
    "hairline": ((20, 20, 21), 40, "across", 0),
    # Brushed black metal with a hard light at its corner.
    "bright brushed": ((11, 11, 12), 118, True, 9),
    "bright hairline": ((11, 11, 12), 118, "across", 9),
    # Black metal, its brushed lines plain to see.
    "black brushed": ((9, 9, 10), 84, True, 9),
    "black hairline": ((9, 9, 10), 84, "across", 9),
    "pale brushed": ((26, 26, 28), 56, True, 0),
    "pale hairline": ((30, 30, 32), 44, "across", 0),
    # A front edge turned to the light, its brushed lines plain to see.
    "front hairline": ((36, 36, 39), 40, "across", 14),
    # Polished bright metal: the DJS-1000's frame round its pads.
    "silver": ((150, 151, 154), 96, False, 0),
    # A perforated grille: dark, with a fine grid of raised dots.
    "dotted": ((20, 20, 22), 10, False, 0),
}


# The light on a jog's turned parts, read off the makers' top views: greys
# clockwise from the top, evenly spaced.
WELL = (25, 15, 15, 62, 190, 200, 80, 15, 10, 9, 22, 36)
SILVER = (112, 132, 160, 182, 206, 206, 182, 168, 150, 114, 98, 97)
RUBBER = (52, 28, 28, 36, 46, 48, 44, 32, 32, 48, 92, 102)
EVEN_RUBBER = (36, 33, 32, 33, 35, 36, 36, 37, 38, 44, 48, 44)
PALE_RUBBER = (160, 165, 92, 52, 70, 124, 118, 68, 48, 38, 46, 86)
COLLAR = (82, 82, 82)
BEVEL = (112, 112, 114)
# A satin platter's: two broad soft lobes.
SATIN = (40, 32, 30, 30, 36, 37, 35, 32, 30, 40, 58, 56)
# A platter top's grey, the same all over unless its `platter_light` says.
PLATTERS = {"vinyl": 34, "matte": 32, "spun": 45, "graphite": 66, "silver": 88,
            "pale": 153, "slate": 82, "steel": 101, "gloss": 10, "flat": 62, "smooth": 50, "satin": 38}


def _round(levels, degrees):
    """The level at `degrees` clockwise from the top."""
    at = degrees % 360 * len(levels) / 360
    i = int(at)
    return levels[i % len(levels)] + (levels[(i + 1) % len(levels)] - levels[i % len(levels)]) * (at - i)


@lru_cache(maxsize=32)
def _turned(levels):
    """A disc's fill in `levels`, small: it is smooth, so it scales up cleanly."""
    n = 128
    img = Image.new("L", (n, n))
    img.putdata([round(_round(levels, math.degrees(math.atan2(x - n / 2 + 0.5, n / 2 - 0.5 - y))))
                 for y in range(n) for x in range(n)])
    return img


def _turned_disc(p, cx, cy, r, levels, gain=1.0):
    def fill(w, h):
        grey = _turned(levels).point(lambda v: round(v * gain)).resize((w, h), Image.BICUBIC)
        return Image.merge("RGB", [grey] * 3).convert("RGBA")
    p._paste(fill, (cx - r, cy - r, cx + r, cy + r), ellipse=True)


class ConsoleArt(finish_art.Finishes, FaceArt):
    """A console face (face.Console): its plates under one light from the top
    left, the screen in a gloss bezel, the print, and each control by its
    shape; the keys, the jogs and the encoders as a one-deck face draws them,
    the knobs and faders as a mixer's."""

    KNOB_SWEEP = 300                    # degrees from a knob's 0 to its full turn
    KNOB_STEPS = 49                     # odd, so a centred knob points straight up

    def __init__(self, scale, face, looks):
        ART.Art.__init__(self, scale, "")
        self.face = face
        self.narrow = face.font if face.font in (ART.PLAIN, ART.HEROS, ART.MEDIUM) else face.font == "narrow"
        self.ink = face.ink or ART.PRINT
        self.ink_dim = ART._mix(self.ink, (10, 10, 11), 0.3)
        self.looks = looks              # control name -> controls.look_for's look
        self.size = (round(face.size[0] * scale), round(face.size[1] * scale))
        self.keys = {c.name: self._layout_key(c) for c in face.controls
                     if c.shape in (F.Shape.RECT, F.Shape.CIRCLE)}
        self._arts = {}
        w, h = face.size
        self.light = face.light or (w * 0.3, -h * 0.3, w * 0.7, h * 1.2)
        rims = [c for c in face.controls if c.shape == F.Shape.JOG and self._rimmed(c)]
        if rims:
            # The rim repeats once a dome; one platter sprite per degree of that.
            self.JOG_PHASES = 360 // self._domes(rims[0])

    def body(self):
        """The face at rest, kept on disk with the NXS2's reference images: a
        console's plates take seconds to light at a Retina scale."""
        h = hashlib.sha1()
        for source in (__file__, finish_art.__file__):
            with open(source, "rb") as fh:
                h.update(fh.read())
        h.update(repr((self.scale, self.face, sorted(self.looks.items()))).encode())
        return ART._stored("console-" + h.hexdigest()[:16], self._body)

    def _body(self):
        f = self.face
        w, h = f.size
        p = Painter((0, 0, w, h), self.scale, self.narrow)
        p.rrect((0, 0, w, h), 10, fill=(4, 4, 5))
        for plate in f.plates:
            self._plate(p, *plate)
        for outline, material in f.shapes:
            self._shape(p, outline, material)
        for quad in f.rails:
            self._rail(p, quad)
        for outline in f.cuts:
            p.d.polygon([p.p(*at) for at in outline], fill=(4, 4, 5))
        if f.glass == "bare":
            self._bare_glass(p)
        elif f.glass and isinstance(f.bezel, tuple):
            self._framed_glass(p, f.screen, f.bezel)
        elif f.glass:
            self._front_glass(p, f.screen, f.bezel)
        elif isinstance(f.bezel, tuple):
            self._sunk_screen(p, f.screen, f.bezel)
        else:
            ART.bezel(p, f.screen, f.bezel)
        for box, kind in f.recesses:
            self._well(p, box, kind)
        for box, title, size, kind in f.sections:
            self._section(p, box, title, size, kind)
        for m in f.meters:
            self._meter(p, m)
        legends = [led for led in f.leds if led.text or led.symbol]
        for led in f.leds:
            if led not in legends:
                self._status_led(p, led, led.rest)
        for port in f.ports:
            self._port(p, port)
        for box in f.strips:
            self._touch_strip(p, box)
        if f.name:
            x, y, size = f.name
            p.text(x, y, f.title, size, (196, 198, 204), bold=True)
        for pts, width in f.rules:
            p.line(pts, self.ink if width > 1 else self.ink_dim, width)
        for pts in f.arrows:
            p.d.polygon([p.p(x, y) for x, y in pts], fill=self.ink)
        for x, y, text, size in f.pills:
            self._label(p, x, y, text, size, "pill")
        for x, y, text, size in f.frames:
            self._label(p, x, y, text, size, "box")
        for c in f.controls:
            self._fixed(p, c, self.looks[c.name] == "inert")
        for c in f.parts:
            self._fixed(p, c, True)
        # A legend can be that of a key that is only drawn.
        for led in legends:
            self._status_led(p, led, led.rest)
        # Over the controls' fixed parts: some print sits on a slider's plate.
        for x, y, text, size, style in f.printed:
            self._label(p, x, y, text, size, style)
        img = p.finish()
        for c in f.parts:
            sprite = self._resting(c)
            if sprite:
                img.alpha_composite(*sprite)
        return img.convert("RGB")

    def _plate(self, p, box, material, radius, light=()):
        x0, y0, x1, y1 = box
        sx0, sy0, sx1, sy1 = self.face.screen
        # No reflection on the glass a screen sits in.
        plain = not self.face.glare or x0 < (sx0 + sx1) / 2 < x1 and y0 < (sy0 + sy1) / 2 < y1
        if material == "canted":
            self._canted_plate(p, box)
            return
        if material == "glass":
            p.rrect(box, radius, fill=(2, 2, 3), outline=(40, 40, 42), width=0.9)
            return
        if material == "window":
            p.rrect(box, radius, outline=(40, 40, 42), width=0.9)
            return
        if material == "dot frame":
            self._dots(p, box, self.ink, 2)
            return
        if material == "trough":
            self._trough(p, box)
            return
        if material != "dotted":
            p.rrect((x0 - 1.5, y0 - 1.5, x1 + 1.5, y1 + 3), radius + 1.5, fill=(1, 1, 2))
        if material == "gloss":
            p.gradient(box, (26, 26, 28), ART.GLOSS, radius=radius)
            reach = (y1 - y0) * 0.9
            if not plain:
                p.glow(box, lambda d, c: d.polygon([p.p(x0, y1), p.p(x0, y0), p.p(x0 + reach, y0),
                                                    p.p(x0 + reach * 0.35, y1)], fill=c),
                       (255, 255, 255), 30, 0.09, over=True)
        elif material == "mirror":
            p.gradient(box, (14, 14, 15), (4, 4, 5), radius=radius)
            w = x1 - x0
            if not plain:
                p.glow(box, lambda d, c: d.polygon([p.p(x0, y1), p.p(x0, y0), p.p(x0 + w * 0.52, y0),
                                                    p.p(x0 + w * 0.3, y1)], fill=c),
                       (255, 255, 255), 0.6, 0.12, over=True)
        else:
            base, peak, brushed, grain = MATERIALS[material]
            p.lit(box, base, peak, light or self.light, radius=radius, brushed=brushed, grain=grain)
        if material == "dotted":
            self._dots(p, box, (62, 62, 66))
            return
        # Its top edge catches the light.
        p.line([(x0 + radius, y0 + 0.8), (x1 - radius, y0 + 0.8)], (74, 76, 80), 0.8)

    def _shape(self, p, outline, material):
        """A plate cut to an outline, a fine edge of light round it."""
        xs, ys = zip(*outline)
        layer = Painter((0, 0) + self.face.size, self.scale, self.narrow)
        self._plate(layer, (min(xs), min(ys), max(xs), max(ys)), material, 0)
        mask = Image.new("L", layer.img.size, 0)
        ImageDraw.Draw(mask).polygon([layer.p(*at) for at in outline], fill=255)
        p.img.paste(layer.img, (0, 0), ImageChops.multiply(mask, layer.img.getchannel("A")))
        p.line([*outline, outline[0]], (58, 59, 62), 0.8)

    def _trough(self, p, box):
        """A touch strip: a bevel facing the light at its right and foot, and
        a grained black floor."""
        x0, y0, x1, y1 = box
        slope = 2.1 * F.UNITS_PER_MM
        floor = (x0 + slope, y0 + slope, x1 - slope, y1 - slope)
        p.rrect((x0 - 1.4, y0 - 1.4, x1 + 1.4, y1 + 1.4), 2.4, fill=(3, 3, 4))
        self._slopes(p, box, floor, ((30, 30, 32), (22, 22, 24), (92, 92, 96), (128, 128, 132)))
        p.line([(x0 + 1, y1 - 0.4), (x1 - 0.4, y1 - 0.4), (x1 - 0.4, y1 - 3 * slope)], (206, 207, 211), 0.8)
        base, peak, brushed, grain = MATERIALS["leather"]
        p.lit(floor, base, peak // 3, self.light, brushed=brushed, grain=grain)

    @staticmethod
    def _slopes(p, outer, inner, inks):
        """The four sides of a bevel from `outer` down to `inner`: top, left,
        right and bottom, each in its ink."""
        ox0, oy0, ox1, oy1 = outer
        x0, y0, x1, y1 = inner
        for pts, ink in zip(((ox0, oy0, ox1, oy0, x1, y0, x0, y0), (ox0, oy0, x0, y0, x0, y1, ox0, oy1),
                             (ox1, oy0, x1, y0, x1, y1, ox1, oy1), (ox0, oy1, x0, y1, x1, y1, ox1, oy1)), inks):
            p.d.polygon([p.p(*pts[i:i + 2]) for i in range(0, 8, 2)], fill=ink)

    @staticmethod
    def _dots(p, box, ink, deep=0):
        """A grille of fine dots, or `deep` dots of it along the edge."""
        x0, y0, x1, y1 = box
        pitch = 0.85 * F.UNITS_PER_MM
        across, down = int((x1 - x0) / pitch), int((y1 - y0) / pitch)
        for j in range(down):
            for i in range(across):
                if not deep or min(i, j, across - 1 - i, down - 1 - j) < deep:
                    p.circle(x0 + (i + 0.5) * pitch, y0 + (j + 0.5) * pitch, pitch * 0.24, fill=ink)

    @staticmethod
    def _canted_plate(p, box):
        """A housing whose top and foot slope in toward its right side, a
        lighter chamfer along the top."""
        x0, y0, x1, y1 = box
        fall, face = (x1 - x0) * 0.16, (x1 - x0) * 0.23
        outline = [(x0, y0), (x1, y0 + fall), (x1, y1 - fall), (x0, y1)]
        p.d.polygon([p.p(*at) for at in outline], fill=(17, 17, 18))
        p.d.polygon([p.p(*at) for at in ((x0, y0), (x1, y0 + fall), (x1, y0 + fall + face), (x0, y0 + face))],
                    fill=(44, 44, 47))
        p.line(outline, (70, 71, 75), 0.9)

    def _front_glass(self, p, glass, B):
        """A touch screen's front glass, B wide round the panel: black to its
        edge in a thin metal frame."""
        x0, y0, x1, y1 = glass
        outer = (x0 - B, y0 - B, x1 + B, y1 + B)
        p.rrect((outer[0] - 3, outer[1] - 3, outer[2] + 3, outer[3] + 5), 8, fill=(2, 2, 3))
        p.gradient((outer[0] - 1.6, outer[1] - 1.6, outer[2] + 1.6, outer[3] + 1.6),
                   (96, 97, 101), (40, 41, 44), radius=7)
        p.rrect(outer, 6, fill=(5, 5, 6))
        p.rrect((x0 - 1, y0 - 1, x1 + 1, y1 + 1), 2, outline=(26, 26, 28), width=1)

    def _framed_glass(self, p, glass, reach):
        """A front glass `reach` wide at the panel's left, top, right and
        bottom, in a moulded frame round its top and sides that ends level
        with its foot."""
        x0, y0, x1, y1 = glass
        left, top, right, bottom = reach
        gx0, gy0, gx1, gy1 = x0 - left, y0 - top, x1 + right, y1 + bottom
        fx0, fy0, fx1 = gx0 - 8, gy0 - 8, gx1 + 7
        above = (True, True, False, False)
        p.d.rounded_rectangle(p.b((fx0 - 1, fy0 - 1.6, fx1 + 1, gy1)), radius=p.n(5), fill=(30, 30, 30), corners=above)
        for inset, material in ((0, "frame edge"), (0.9, "frame")):
            base, peak, _, _ = MATERIALS[material]
            p.lit((fx0 + inset, fy0 + inset, fx1 - inset, gy1), base, peak, self.light, radius=4)
            p.lit((fx0 + inset, (y0 + y1) / 2, fx1 - inset, gy1), base, peak, self.light)
        p.rrect((gx0 - 0.8, gy0 - 0.8, gx1 + 0.8, gy1 + 0.6), 2.4, fill=(2, 2, 2))
        p.rrect((gx0 + 1.2, gy0 + 0.6, gx1, gy1), 1.6, fill=(98, 98, 98))
        p.rrect((gx0 + 2, gy0 + 1.4, gx1 - 0.8, gy1), 1.2, fill=(1, 1, 1))

    def _sunk_screen(self, p, glass, reach):
        """A screen at the foot of a bevel, `reach` wide at its left, top,
        right and bottom: the lower slope faces the light."""
        x0, y0, x1, y1 = glass
        left, top, right, bottom = reach
        ox0, oy0, ox1, oy1 = x0 - left, y0 - top, x1 + right, y1 + bottom
        p.rrect((ox0 - 1, oy0 - 1, ox1 + 1, oy1 + 1), 1, fill=(62, 63, 66))
        self._slopes(p, (ox0, oy0, ox1, oy1), glass, ((5, 5, 6), (24, 24, 26), (14, 14, 15), (54, 55, 58)))
        p.rrect((x0 - 1, y0 - 1, x1 + 1, y1 + 1), 0.5, fill=(1, 1, 2))

    def _well(self, p, box, kind):
        """A recess keys sit in, sunk into the plate: its rim in shadow along
        the top and catching the light along the bottom, a dark floor."""
        x0, y0, x1, y1 = box
        r = (y1 - y0) / 2 if kind == "stadium" else min(6.0, (y1 - y0) / 6)
        dish = self._dish_in(box) if kind == "canted" else None
        if dish:
            # Waisted round the selector's dish: a key block above it and one
            # below, the dish's own round edge between them.
            cx, cy, d = dish
            blocks = [(x0, y0, x1, cy - d * 0.55), (x0, cy + d * 0.55, x1, y1)]
            for bx0, by0, bx1, by1 in blocks:
                p.rrect((bx0 - 0.8, by0 - 0.8, bx1 + 0.8, by1 + 1.4), r + 0.8, fill=(70, 71, 75))
            p.circle(cx, cy + 0.3, d + 2.8, fill=(70, 71, 75))
            for block in blocks:
                p.rrect(block, r, fill=(1, 1, 2))
            p.circle(cx, cy, d + 2, fill=(1, 1, 2))
            for bx0, by0, bx1, by1 in blocks:
                p.gradient((bx0 + 1, by0 + 1.6, bx1 - 1, by1 - 0.6), (12, 12, 13), (30, 30, 32),
                           radius=max(0.5, r - 1))
        else:
            p.rrect((x0 - 0.8, y0 - 0.8, x1 + 0.8, y1 + 1.4), r + 0.8, fill=(70, 71, 75))
            p.rrect(box, r, fill=(1, 1, 2))
            p.gradient((x0 + 1, y0 + 1.6, x1 - 1, y1 - 0.6), (12, 12, 13), (30, 30, 32), radius=max(0.5, r - 1))
        if kind == "canted":
            p.gradient((x0 - 0.8, y0 - 0.8, x1 + 0.8, y0 + 4), (196, 198, 204), (92, 94, 99), radius=r + 0.8)

    def _dish_in(self, box):
        """The centre and dish radius of a rotary selector inside `box`, if one is."""
        x0, y0, x1, y1 = box
        for c in self.face.controls:
            if c.shape == F.Shape.ENCODER and c.kind not in ("black", "plain", "skirted")                     and x0 < c.at[0] < x1 and y0 < c.at[1] < y1:
                return c.at[0], c.at[1], c.dish or c.at[2] * self.SELECT_DISH
        return None

    def _label(self, p, x, y, text, size, style):
        """Print centred on (x, y) in its style (face.py lists the words)."""
        words = dict((w.split(":") + [""])[:2] for w in style.split())
        ink = PRINT_RED if "red" in words else self.ink_dim if "dim" in words else self.ink
        if "symbol" in words:
            self._symbol(p, text, x, y, size * 0.5, ink)
            return
        if "wide" in words:
            wide = float(words["wide"]) * F.UNITS_PER_MM
            gap = (wide - sum(p.width(ch, size) for ch in text)) / (len(text) - 1)
            at = x - wide / 2
            for ch in text:
                p.text(at + p.width(ch, size) / 2, y, ch, size, ink)
                at += p.width(ch, size) + gap
            return
        bold = "bold" in words or "box" in words or "pill" in words or "stadium" in words or self.face.font in ("narrow", "bold")
        lines = text.split("\n")
        tw = max(p.width(line, size, bold) for line in lines)
        h = size * 1.12 * len(lines)
        for frame in ("box", "pill"):
            if frame in words:
                w = float(words[frame]) * F.UNITS_PER_MM / 2 if words[frame] else tw / 2 + size * 0.5
                box = (x - w, y - h * 0.62, x + w, y + h * 0.62)
                if frame == "pill":
                    plate = ART._mix(self.ink, (160, 160, 160), 0.6)
                    p.rrect(box, size * 0.35, fill=plate)
                    ink = ART._mix(plate, (0, 0, 0), 0.6)
                else:
                    p.rrect(box, size * 0.25, outline=ink, width=max(0.9, size * 0.12))
        if "stadium" in words:
            w, r = float(words["stadium"]) * F.UNITS_PER_MM / 2, size * 0.8
            p.rrect((x - w, y - r, x + w, y + r), r, outline=ink, width=max(0.9, size * 0.12))
        if "overline" in words:
            p.line([(x - tw / 2, y - h * 0.62), (x + tw / 2, y - h * 0.62)], ink, max(0.9, size * 0.12))
        if "underline" in words:
            p.line([(x - tw / 2, y + h * 0.62), (x + tw / 2, y + h * 0.62)], ink, max(0.9, size * 0.12))
        for side, sign in (("left", -1), ("right", 1)):
            if side in words:
                start = x + sign * (tw / 2 + size * 0.5)
                p.line([(start, y), (start + sign * float(words[side]) * F.UNITS_PER_MM, y)], self.ink_dim,
                       max(1.0, size * 0.14))
        if "corner" in words:
            # A small corner bracket, then a dash, before the word.
            x0, s = x - tw / 2 - size * 1.9, size * 0.5
            turn = 1 if words["corner"] == "low" else -1
            p.line([(x0, y - turn * s * 0.6), (x0, y + turn * s * 0.6), (x0 + s * 0.9, y + turn * s * 0.6)], ink,
                   max(1.0, size * 0.16))
            p.line([(x0 + s * 1.5, y), (x0 + s * 3.1, y)], ink, max(1.2, size * 0.2))
        p.text(x, y, text, size, ink, bold=bold)

    def _section(self, p, box, title, size, kind):
        """A printed outline with its title in a gap in the top line, or a
        tab: a rule along the top and down the right, its title inside."""
        x0, y0, x1, y1 = box
        if kind == "tab":
            r = 2 * F.UNITS_PER_MM
            p.line([(x0, y0), (x1 - r, y0)], self.ink_dim, 1.2)
            p.d.arc(p.c(x1 - r, y0 + r, r), 270, 360, fill=self.ink_dim, width=p.w(1.2))
            p.line([(x1, y0 + r), (x1, y1)], self.ink_dim, 1.2)
            p.text(x0 + size * 0.3, y0 + size * 1.3, title, size, self.ink, anchor="lm", bold=True)
            return
        if not title:
            p.line([(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)], self.ink_dim, 1)
            return
        half = p.width(title, size) / 2 + 5
        cx = (x0 + x1) / 2
        p.line([(cx - half, y0), (x0, y0), (x0, y1), (x1, y1), (x1, y0), (cx + half, y0)], self.ink_dim, 1)
        p.text(cx, y0, title, size, self.ink, bold=True)

    def _port(self, p, port):
        """A USB socket, in its chrome frame or a dark well, and the lamp bar
        under it."""
        x0, y0, x1, y1 = port.box
        w, h = x1 - x0, y1 - y0
        if port.kind == "a":
            self._socket(p, port.box)
        elif port.kind == "flap":
            self._port_flap(p, port.box)
        else:
            p.rrect((x0 - 0.8, y0 - 0.8, x1 + 0.8, y1 + 1.4), 2.4, fill=(64, 65, 69))
            p.rrect(port.box, 2, fill=(5, 5, 6))
            p.gradient((x0 + 1.2, y0 + 1.6, x1 - 1.2, y1 - 1), (12, 12, 13), (30, 30, 32), radius=1.5)
            if port.kind == "c":
                cx, cy, half = (x0 + x1) / 2, (y0 + y1) / 2, min(w, h) * 0.16
                p.rrect((cx - w * 0.3, cy - half, cx + w * 0.3, cy + half), half, fill=(2, 2, 3),
                        outline=(78, 80, 84), width=0.8)
                p.rrect((cx - w * 0.2, cy - half * 0.25, cx + w * 0.2, cy + half * 0.25), half * 0.25,
                        fill=(46, 47, 50))
            elif port.kind == "cover":
                cover = (x0 + w * 0.08, y0 + h * 0.07, x1 - w * 0.08, y0 + h * 0.62)
                p.gradient(cover, (52, 53, 56), (24, 24, 26), radius=1)
                p.line([(cover[0], cover[1] + h * 0.08), (cover[2], cover[1] + h * 0.08)], (8, 8, 9), 1)
                mid = (x0 + x1) / 2
                p.d.pieslice(p.b((mid - w * 0.22, cover[3] - h * 0.1, mid + w * 0.22, cover[3] + h * 0.1)), 180, 360,
                             fill=(10, 10, 11))
                p.line([(cover[0], cover[3]), (cover[2], cover[3])], (92, 93, 97), 0.8)
            else:
                p.rrect((x0 + w * 0.16, y0 + h * 0.28, x1 - w * 0.16, y0 + h * 0.52), 1, fill=(2, 2, 3))
                p.rrect((x0 + w * 0.22, y0 + h * 0.3, x1 - w * 0.22, y0 + h * 0.38), 0.6, fill=(54, 55, 58))
        if port.led:
            cx, top = (x0 + x1) / 2, y1 + h * 0.22
            if port.kind == "cover":
                p.rrect((cx - w * 0.26, y0 + h * 0.76, cx + w * 0.26, y0 + h * 0.85), 0.6,
                        fill=ART._dim(_colour(port.led), 0.55), outline=(2, 2, 3), width=0.6)
                return
            p.rrect((cx - w * 0.22, top, cx + w * 0.22, top + 3.6), 1.8, fill=ART._dim(_colour(port.led), 0.55),
                    outline=(2, 2, 3), width=0.6)

    def _touch_strip(self, p, box):
        """The X-PAD: dark rubber sunk in the panel, a row of blue LED dots
        along its top, six drops under them and a notched lip at its foot."""
        x0, y0, x1, y1 = box
        lip = y1 - (y1 - y0) * 0.2
        p.rrect((x0 - 1.5, y0 - 2, x1 + 1.5, y1 + 1), 1.5, fill=(8, 8, 9))
        p.gradient((x0, y0, x1, lip), (26, 26, 28), (34, 34, 36), radius=0.5)
        p.gradient((x0 - 1, lip, x1 + 1, y1), (20, 20, 22), (46, 47, 50), radius=0.5)
        p.line([(x0, lip), (x1, lip)], (66, 67, 71), 0.8)
        mid, span = (x0 + x1) / 2, (x1 - x0) * 0.142
        p.line([(mid, lip + 1), (mid, y1 - 1)], (6, 6, 7), 1.2)
        for i in range(6):
            x = mid + (i - 2.5) * span
            for dot in range(12):
                p.circle(x + (dot - 5.5) * span / 13, y0 + 3.6, 0.7, fill=(48, 74, 160))
            p.d.polygon([p.p(x, y0 + 10.5), p.p(x - 1.2, y0 + 15), p.p(x + 1.2, y0 + 15)], fill=(5, 5, 6))
            p.circle(x, y0 + 15.4, 1.3, fill=(5, 5, 6))

    @staticmethod
    def _segments(m):
        """A meter's LEDs from the 0 end: (box, colour), green, then orange,
        red at the top, as its split says, or by share of the scale; each a
        short bar with a gap to the next."""
        x0, y0, x1, y1 = m.box
        n = m.segments
        upright = y1 - y0 > x1 - x0
        step = ((y1 - y0) if upright else (x1 - x0)) / n
        gap = max(0.8, step * (m.gap or 0.18))
        for i in range(n):
            if m.split:
                green, amber = m.split[0], m.split[0] + m.split[1]
                low, mid, high = (_colour(c) for c in m.colors or ("green", "orange", "red"))
                color = low if i < green else mid if i < amber else high
            else:
                share = i / max(1, n - 1)
                color = L.RED if share > 0.86 else L.ORANGE if share > 0.62 else L.GREEN
            if upright:
                yield (x0 + 0.4, y1 - (i + 1) * step + gap, x1 - 0.4, y1 - i * step - gap), color
            else:
                yield (x0 + i * step + gap, y0 + 0.4, x0 + (i + 1) * step - gap, y1 - 0.4), color

    def _meter(self, p, m):
        """A level meter, unlit, in its black window."""
        x0, y0, x1, y1 = m.box
        across, along = m.window or (1.4, 1.4)
        p.rrect((x0 - across, y0 - along, x1 + across, y1 + along), 1, fill=(1, 1, 2), outline=(44, 45, 48), width=0.6)
        for seg, color in self._segments(m):
            p.rrect(seg, 0.4, fill=ART._dim(color, 0.16))

    def meter_sprite(self, m, share):
        """(image, pixel position) of a meter's lit LEDs, `share` of full scale."""
        lit = round(max(0.0, min(1.0, share)) * m.segments)
        k = ("meter", m.box, lit)
        if k not in self._sprites:
            x0, y0, x1, y1 = m.box
            p = Painter((x0 - 2, y0 - 2, x1 + 2, y1 + 2), self.scale, self.narrow)
            for i, (seg, color) in enumerate(self._segments(m)):
                if i < lit:
                    p.rrect(seg, 0.4, fill=ART._mix(color, (255, 255, 255), 0.15))
            self._sprites[k] = (p.finish(), p.px)
        return self._sprites[k]

    # -- status lights ------------------------------------------------------------

    @staticmethod
    def _led_box(led):
        if len(led.at) == 3:
            cx, cy, r = led.at
            r += led.halo
            return cx - r, cy - r, cx + r, cy + r
        x0, y0, x1, y1 = led.at
        return x0 - led.halo, y0 - led.halo, x1 + led.halo, y1 + led.halo

    def _status_led(self, p, led, level):
        """A status light at an off/dim/lit level, in its colour."""
        color = _colour(led.color)
        face = (ART._dim(color, 0.22), ART._dim(color, 0.6), ART._mix(color, (255, 255, 255), 0.3))[level]
        if led.text or led.symbol:
            x0, y0, x1, y1 = led.at
            if level == F.LampLevel.LIT:
                p.glow(led.at, lambda d, c: d.rectangle(p.b(led.at), fill=c), color, 3, 0.12, over=True)
            if led.symbol:
                self._symbol(p, led.symbol, (x0 + x1) / 2, (y0 + y1) / 2, led.size * 0.45, face)
            else:
                p.text((x0 + x1) / 2, (y0 + y1) / 2, led.text, led.size, face, bold=True)
            return
        if len(led.at) == 3:
            cx, cy, r = led.at
            if level == F.LampLevel.LIT:
                p.glow((cx - r, cy - r, cx + r, cy + r), lambda d, c: d.ellipse(p.c(cx, cy, r * 1.6), fill=c),
                       color, r, 0.9)
            p.circle(cx, cy, r + 0.6, fill=(2, 2, 3))
            p.circle(cx, cy, r, fill=face)
        else:
            if level == F.LampLevel.LIT:
                p.glow(led.at, lambda d, c: d.rounded_rectangle(p.b(led.at), radius=p.n(1), fill=c), color, 2, 0.9)
            x0, y0, x1, y1 = led.at
            p.rrect((x0 - 0.6, y0 - 0.6, x1 + 0.6, y1 + 0.6), 1, fill=(2, 2, 3))
            p.rrect(led.at, 1, fill=face)

    def led_sprite(self, led, level):
        """(image, pixel position) of a status light at `level`."""
        k = ("led", led.at, level)
        if k not in self._sprites:
            p = Painter(self._led_box(led), self.scale, self.narrow)
            self._status_led(p, led, level)
            self._sprites[k] = (p.finish(), p.px)
        return self._sprites[k]

    # -- keys lit in the player's colour ---------------------------------------------

    def rgb_sprite(self, c, rgb, down):
        """(image, pixel position) of a key lit in the colour the player sends
        for it; black is unlit."""
        rgb = tuple(rgb)
        k = (c.name, rgb, down)
        if k not in self._sprites:
            key = dataclasses.replace(self.keys[c.name], color=_led_shade(rgb) if any(rgb) else _colour(c.color or "white"))
            p = Painter(self.key_box(key), self.scale, self.narrow)
            self._key(p, key, "live", any(rgb), down)
            self._sprites[k] = (p.finish(), p.px)
        return self._sprites[k]

    def _k_flush(self, p, key, lit, down, ends=(False, False)):
        """A key of the chassis' own moulding in a black gap, its upper left
        edge catching the light; its lamp lights only its legend. `ends` says
        which of its left and right ends are round."""
        x0, y0, x1, y1 = key.bounds()
        round_end = (y1 - y0) / 2
        ends = (True, True) if key.circle else ends
        corners = [(ends[i], (x0, x1)[i]) for i in (0, 1)]

        def shape(inset, fill):
            left, top, right, bottom = inset
            box = (x0 + left, y0 + top, x1 - right, y1 - bottom)
            r = (box[3] - box[1]) / 2 if any(ends) else max(1.0, 2.4 - top)
            fill(box, r)
            for is_round, at in corners:
                if any(ends) and not is_round:
                    # A square end: over the round one, to the middle.
                    mid = (box[0] + box[2]) / 2
                    fill((box[0], box[1], mid, box[3]) if at == x0 else (mid, box[1], box[2], box[3]), 1)

        base, peak, _, _ = MATERIALS["moulded"]
        if down:
            base = tuple(v - 14 for v in base)
        shape((-1.9, -1.9, -1.9, -2.1), lambda box, r: p.rrect(box, r, fill=(3, 3, 3)))
        shape((0, 0, 0, 0), lambda box, r: p.lit(box, (70, 70, 70), 56 if not down else 10, self.light, radius=r))
        shape((1.1, 1.1, 0.2, 0.2), lambda box, r: p.lit(box, base, peak, self.light, radius=r))
        ink = key.color if lit else ART._mix(base, key.color, 0.45) if key.lamp else (205, 205, 205)
        words = dict((w.split(":", 1) + [""])[:2] for w in key.legend.split())
        if key.top:
            shape((1.1, 1.1, 0.2, 0.2), lambda box, r: p.gradient(box, key.top, key.top, radius=r))
            ink = ink if key.lamp else (238, 238, 240)
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2 + (0.5 if down else 0)
        if "raised" in words:
            # A short bar moulded on the key, to be found by touch.
            bar = x0 + (x1 - x0) * 0.2, cy - 0.8, x0 + (x1 - x0) * 0.44, cy + 0.8
            p.rrect(bar, 0.8, fill=(76, 76, 76))
            p.rrect((bar[0] + 0.5, bar[1] + 0.6, bar[2] + 0.4, bar[3] + 0.5), 0.8, fill=(38, 38, 38))
        if "stadium" in words:
            inset = (y1 - y0) * 0.16
            p.rrect((x0 + inset, y0 + inset, x1 - inset, y1 - inset), round_end - inset, outline=ink, width=1)
        if "under" in words:
            # A second function's sign in its printed outline.
            sign, _, below = words["under"].partition(":")
            half = (x1 - x0) * 0.1
            at = cy + (y1 - y0) * float(below or 0.275)
            p.rrect((cx - half, at - half * 0.5, cx + half, at + half * 0.5), half * 0.5, outline=(190, 190, 190), width=0.9)
            self._symbol(p, sign, cx, at, half * 0.27, (190, 190, 190))
        if key.symbol:
            self._symbol(p, key.symbol, cx, cy, key.font * 0.45, ink)
        elif "corner" in words:
            inset = float(words["corner"] or 6)
            p.text(x0 + inset, y0 + inset * 1.1, key.label, key.font, ink, anchor="lt", bold=True)
        else:
            p.text(cx, cy, key.label, key.font, ink, bold=True)

    def _k_flush_left(self, p, key, lit, down):
        self._k_flush(p, key, lit, down, ends=(True, False))

    def _k_flush_right(self, p, key, lit, down):
        self._k_flush(p, key, lit, down, ends=(False, True))

    def _k_flush_pill(self, p, key, lit, down):
        self._k_flush(p, key, lit, down, ends=(True, True))

    def _k_loop(self, p, key, lit, down):
        """LOOP IN and OUT: a dome lit through in its colour, deep in a black well."""
        cx, cy, r = key.circle
        p.circle(cx, cy, r * 1.42, fill=(46, 47, 50))
        p.circle(cx, cy, r * 1.36, fill=(5, 5, 6))
        dome = (cx - r, cy - r, cx + r, cy + r)
        if lit:
            p.glow(dome, lambda d, c: d.ellipse(p.b(dome), fill=c), key.color, 3, 0.7)
        top, bottom = ((ART._mix(key.color, (255, 255, 255), 0.2), key.color) if lit
                       else (ART._dim(key.color, 0.5), ART._dim(key.color, 0.3)))
        p.gradient(dome, top, bottom, ellipse=True)
        p.glow(dome, lambda d, c: d.ellipse(p.c(cx - r * 0.15, cy - r * 0.45, r * 0.45), fill=c),
               (255, 255, 255), r * 0.3, 0.3, over=True)

    def _k_bright(self, p, key, lit, down):
        """CUE and PLAY with a polished chrome cap, the label in its colour."""
        self._k_big(p, key, lit, down, polished=True)

    def _k_big(self, p, key, lit, down, polished=False):
        """CUE and PLAY: a grey spun-metal cap, a black gap and its lit ring."""
        cx, cy, r = key.circle
        ring = r * 0.13
        p.circle(cx, cy, r + 2, fill=(4, 4, 5))
        if lit:
            p.glow((cx - r, cy - r, cx + r, cy + r), lambda d, c: d.ellipse(p.c(cx, cy, r + 1), fill=c), key.color, 9, 1.0)
        p.circle(cx, cy, r, fill=ART._mix(key.color, (255, 255, 255), 0.15) if lit else ART._dim(key.color, 0.42))
        p.circle(cx, cy, r - ring, fill=(4, 4, 5))
        cap = r - ring - 3
        if polished:
            p.chrome(cx, cy, cap, tint=(-6, -6, -4), lobes=4, spin=10 if down else 0)
            ink = ART._dim(key.color, 0.9)
        else:
            p.chrome(cx, cy, cap, tint=(-40, -40, -38), lobes=4, spin=10 if down else 0)
            p.glow((cx - cap, cy - cap, cx + cap, cy + cap), lambda d, c: d.ellipse(p.c(cx, cy, cap), fill=c),
                   (30, 30, 32), 0.3, 0.55, over=True)
            ink = (150, 151, 154)
        if key.symbol:
            self._symbol(p, key.symbol, cx, cy, r * 0.16, ink)
        p.text(cx, cy, key.label, key.font, ink, bold=True)

    def _fixed(self, p, c, inert):
        """The part of a control that does not move, into the body."""
        if c.shape == F.Shape.STRIP:
            return
        drawer = {F.Shape.FADER: self._fader_slot, F.Shape.KNOB: self._knob_scale,
                  F.Shape.JOG: self._jog_well, F.Shape.ENCODER: self._encoder_well}.get(c.shape)
        if drawer:
            drawer(p, c)
        else:
            self._fixed_key(p, c, inert)

    def _encoder_well(self, p, c):
        """An endless knob's collar; the rotary selector's dish is its own sprite."""
        cx, cy, r = c.at
        if isinstance(c.dish, tuple):
            self._pad_dish(p, c)
        elif c.kind == "black":
            p.circle(cx, cy, r + 9, fill=(6, 6, 7), outline=(58, 60, 64), width=1)
        elif c.kind == "machined":
            # A tall knob: its shadow falls away from the light.
            box = (cx - r, cy - r, cx + r * 1.8, cy + r * 1.8)
            p.glow(box, lambda d, col: d.ellipse(p.c(cx + r * 0.34, cy + r * 0.34, r * 0.98), fill=col), (0, 0, 0), r * 0.22,
                   0.75, over=True)

    def _fixed_key(self, p, c, inert):
        key = self.keys[c.name] if c.action else self._layout_key(c)
        if inert and not self.face.undimmed:
            self._dark_key(p, key)
        else:
            self._key(p, key, "live")
        if c.sub:
            text, style, size, gap = c.sub
            x0, _, x1, y1 = F.extent(c)
            h = size * 1.12 * (text.count("\n") + 1)
            width = f":{(x1 - x0) / F.UNITS_PER_MM:.2f}"
            style = " ".join(w + width if w in ("box", "pill") else w for w in style.split())
            self._label(p, (x0 + x1) / 2, y1 + gap + h * 0.62, text, size, style)

    def _resting(self, c):
        """(image, pixel position) of a part's moving piece where it rests."""
        sprite = {F.Shape.KNOB: lambda: self.knob_sprite(c, c.rest),
                  F.Shape.FADER: lambda: self.cap_sprite(c, c.rest),
                  F.Shape.ENCODER: lambda: self.encoder_sprite(c, 0, False),
                  F.Shape.JOG: lambda: self.platter_sprite(c, 0)}.get(c.shape)
        return sprite() if sprite else None

    @staticmethod
    def _platter(c):
        """The platter inside a jog's surround, as FaceArt measures it."""
        cx, cy, r = c.at
        return cx, cy, r - 10

    def _jog_well(self, p, c):
        """The jog's surround: a dark well and its ring of light ports, or for
        the newer rim, whose sprite draws its own, the gap round it."""
        cx, cy, r = c.at
        if self._rimmed(c):
            p.circle(cx, cy, r * 1.006, fill=(2, 2, 3))
            return
        p.circle(cx, cy, r + 4, fill=(2, 2, 3))
        p.circle(cx, cy, r, fill=(12, 12, 13), outline=(84, 86, 92), width=1)
        for i in range(60):
            a = math.radians(i * 6)
            p.circle(cx + (r - 5) * math.cos(a), cy + (r - 5) * math.sin(a), 1.4, fill=(30, 31, 34))

    # -- knobs ------------------------------------------------------------------------

    def _knob_angle(self, share, sweep=()):
        lo, hi = sweep or (-self.KNOB_SWEEP / 2, self.KNOB_SWEEP / 2)
        return math.radians(270 + lo + share * (hi - lo))

    def _knob_scale(self, p, c):
        """The print round a knob: a dot a tenth of its sweep, a short line
        at each end stop, the middle dot set out on a knob with a detent;
        round a COLOR knob a printed arc instead."""
        if c.marks:
            self._knob_marks(p, c)
            return
        cx, cy, r = c.at

        def at(a, d):
            return cx + d * math.cos(a), cy + d * math.sin(a)

        if c.kind == "color":
            span = math.degrees(self._knob_angle(0)), math.degrees(self._knob_angle(1))
            for lo, hi in ((span[0], 262), (278, span[1])):
                p.d.arc(p.c(cx, cy, r + 7.5), lo, hi, fill=self.ink_dim, width=p.w(2.2))
            return
        if c.kind == "selector" or not c.scale:
            return
        dots = c.reach or r + 5.5
        for i in range(11):
            a = self._knob_angle(i / 10)
            if i in (0, 10):
                p.line([at(a, dots - 2), at(a, dots + 3)], self.ink, 1.4)
            elif i == 5 and c.center:
                p.circle(*at(a, dots + 1), 1.3, fill=self.ink)
            else:
                p.circle(*at(a, dots), 1.05, fill=self.ink_dim)

    def slide_sprite(self, c, pos):
        """A slide switch with its thumb at the stop nearest `pos`."""
        stops = c.positions
        k = ("slide", c.at, stops, round(pos * (stops - 1)))
        if k not in self._sprites:
            x0, y0, x1, y1 = c.at
            p = Painter((x0 - 1, y0 - 1, x1 + 1, y1 + 2), self.scale, self.narrow)
            self._k_slide(p, L.Key(c.name, "slide", None, box=c.at, thumb=(k[3], stops)), False, False)
            self._sprites[k] = (p.finish(), p.px)
        return self._sprites[k]

    def knob_sprite(self, c, pos):
        """(image, pixel position) of a knob turned to `pos` of its sweep."""
        step = round(pos * (self.KNOB_STEPS - 1))
        k = ("knob", c.at[2], c.kind, c.sweep, step)
        if k not in self._sprites:
            r, angle = c.at[2], self._knob_angle(step / (self.KNOB_STEPS - 1), c.sweep)
            if c.kind in self.CAPS:
                self._sprites[k] = self._cap_sprite(r, angle, c.kind)
            else:
                p = Painter((-r - 4, -r - 4, r + 4, r + 4), self.scale, self.narrow)
                self._knob_cap(p, r, angle, c.kind)
                self._sprites[k] = p.finish()
        return self._placed(self._sprites[k], c.at[0], c.at[1])

    def _knob_cap(self, p, r, a, kind):
        """A mixer knob and the white line it points with: a knurled rubber
        skirt round a smooth top; `skirt` a black top in a bright silver
        skirt, `grey` a grey cap, `color` and `chrome` knurled spun chrome."""
        p.circle(0, 1.5, r + 1, fill=(0, 0, 0, 150))

        def knurl(r0, r1, n, ink, width=0.8):
            for i in range(n):
                b = a + math.radians(i * 360 / n)
                p.line([(r0 * math.cos(b), r0 * math.sin(b)), (r1 * math.cos(b), r1 * math.sin(b))], ink, width)

        def scallops(rr, n, ink):
            """The grip's broad flutes round a cap's edge, turning with it."""
            for i in range(n):
                b = a + math.radians((i + 0.5) * 360 / n)
                p.circle(rr * math.cos(b), rr * math.sin(b), rr * 0.08, fill=ink)

        def sheen(rr):
            p.glow((-rr, -rr, rr, rr), lambda d, col: d.ellipse(p.c(-rr * 0.3, -rr * 0.38, rr * 0.5), fill=col),
                   (255, 255, 255), rr * 0.3, 0.22, over=True)

        reach = 0.96
        if kind == "skirt":
            p.circle(0, 0, r, fill=(6, 6, 7))
            p.chrome(0, 0, r - 0.4, tint=(14, 14, 16), lobes=2, spin=-30)
            top = r * 0.8
            p.circle(0, 0, top + 0.6, fill=(4, 4, 5))
            p.gradient((-top, -top, top, top), (80, 80, 84), (32, 32, 34), ellipse=True)
            scallops(top * 0.93, 16, (30, 30, 32, 150))
            sheen(top)
            reach = 0.8
        elif kind == "grey":
            p.circle(0, 0, r, fill=(30, 30, 32))
            p.gradient((-r + 0.6, -r + 0.6, r - 0.6, r - 0.6), (158, 158, 161), (70, 70, 73), ellipse=True)
            scallops(r * 0.9, 14, (70, 70, 73, 140))
            sheen(r * 0.9)
        elif kind in ("flat", "capped"):
            # A black scalloped cap, or one under a spun-metal top.
            p.circle(0, 0, r, fill=(14, 14, 15))
            p.gradient((-r + 0.8, -r + 0.8, r - 0.8, r - 0.8), (58, 58, 60), (24, 24, 25), ellipse=True)
            top = r * 0.8
            if kind == "capped":
                p.circle(0, 0, top + 0.8, fill=(4, 4, 5))
                p.chrome(0, 0, top, tint=self.DARK_CHROME, lobes=2, spin=20)
                scallops(top * 1.03, 14, (8, 8, 9))
            else:
                scallops(r * 0.9, 18, (20, 20, 21))
                p.gradient((-top, -top, top, top), (52, 52, 54), (38, 38, 40), ellipse=True)
        elif kind == "selector":
            # A rotary switch: a bar across a black dish, its line to one end.
            p.circle(0, 0, r, fill=(44, 45, 47))
            p.gradient((-r + 0.8, -r + 0.8, r - 0.8, r - 0.8), (30, 30, 32), (12, 12, 13), ellipse=True)
            ux, uy = math.cos(a), math.sin(a)
            wide, end = r * 0.4, r * 0.95
            for grow, ink in ((0.8, (4, 4, 5)), (0, (46, 46, 48))):
                p.d.polygon([p.p(u * ux * (end + grow) - v * uy * (wide + grow), u * uy * (end + grow) + v * ux * (wide + grow))
                             for u, v in ((-1, -1), (1, -1), (1, 1), (-1, 1))], fill=ink)
        elif kind in ("color", "chrome"):
            p.circle(0, 0, r, fill=(8, 8, 9))
            p.chrome(0, 0, r - 0.5, tint=self.DARK_CHROME, lobes=2, spin=-20)
            for i in range(30):
                b = a + math.radians(i * 12 + 6)
                p.circle(r * 1.01 * math.cos(b), r * 1.01 * math.sin(b), r * 0.07, fill=(8, 8, 9))
            top = r * 0.7
            p.circle(0, 0, top + 0.8, fill=(12, 12, 13))
            p.chrome(0, 0, top, tint=self.DARK_CHROME, lobes=3, spin=math.degrees(a))
        else:
            p.circle(0, 0, r, fill=(5, 5, 6))
            p.gradient((-r + 0.6, -r + 0.6, r - 0.6, r - 0.6), (64, 65, 69), (20, 20, 22), ellipse=True)
            knurl(r * 0.8, r * 0.97, 40, (8, 8, 9))
            top = r * 0.68
            p.circle(0, 0, top + 0.8, fill=(6, 6, 7))
            p.dome(0, 0, top, (30, 30, 33))
        # Rounded, so that a line straight up has both ends on one pixel column.
        ux, uy = round(math.cos(a), 6), round(math.sin(a), 6)
        p.line([(r * 0.05 * ux, r * 0.05 * uy), (r * reach * ux, r * reach * uy)], (246, 246, 250), max(1.2, r * 0.12))

    # -- faders -------------------------------------------------------------------------

    def _fader_slot(self, p, c):
        x0, y0, x1, y1 = c.at
        if c.kind == "tempo":
            along = c.cap[1]
            self._slider_plate(p, x0, min(y0, y1), max(y0, y1), (along * 0.73, along * 0.75), True)
            return
        if c.kind == "pitch":
            self._pitch_plate(p, c)
            return
        if c.kind == "ruled":
            self._ruled_plate(p, c)
            return
        if c.kind in ("bar", "pebble"):
            self._square_slot(p, c)
            return
        if c.kind == "sunk":
            self._sunk_plate(p, c)
            return
        across = c.cap[0] / 2
        reach_out = c.reach or across * 1.45
        level = abs(x1 - x0) > abs(y1 - y0)
        for i in range(c.ticks):
            share = i / (c.ticks - 1)
            x, y = x0 + (x1 - x0) * share, y0 + (y1 - y0) * share
            # Each a line out from just beside the slot to past the cap's edge.
            for sign in (-1, 1):
                near, far = sign * 4.5, sign * reach_out
                if level:
                    p.line([(x, y + near), (x, y + far)], self.ink_dim, 1.1)
                else:
                    p.line([(x + near, y), (x + far, y)], self.ink_dim, 1.1)
            if i < len(c.numbers):
                side = -1 if c.scale_side == "left" else 1
                at = (x, y + side * (across + 10)) if level else (x + side * (reach_out + (8 if c.reach else 5)), y)
                p.text(*at, c.numbers[i], 7.4 if c.kind == "broad" else 6, self.ink)
        reach = c.cap[1] / 2
        half = max(2.2, c.cap[0] * 0.07)
        lx0, lx1 = sorted((x0, x1))
        ly0, ly1 = sorted((y0, y1))
        slot = (lx0 - reach, ly0 - half, lx1 + reach, ly1 + half) if level else (lx0 - half, ly0 - reach, lx1 + half, ly1 + reach)
        p.rrect((slot[0] - 1.2, slot[1] - 1.2, slot[2] + 1.2, slot[3] + 1.6), half + 1.2, fill=(52, 53, 56))
        p.rrect(slot, half, fill=(6, 6, 7))
        p.gradient((slot[0] + 0.6, slot[1] + 0.6, slot[2] - 0.6, slot[3] - 0.6), (0, 0, 0), (16, 16, 17),
                   radius=half - 0.6)

    def _pitch_plate(self, p, c):
        """A long tempo slider: a dark plate in a bevelled rim round its cap's
        travel, a thin slot, and at its left a dotted scale from "−" at the
        top to "+" at the bottom with "0" at its centre."""
        x, top, _, bottom = c.at
        top, bottom = min(top, bottom), max(top, bottom)
        half, reach = c.plate / 2 or c.cap[0] * 0.68, c.cap[1] / 2 + 4
        plate = (x - half, top - reach, x + half, bottom + reach)
        p.rrect((plate[0] - 1.5, plate[1] - 1.5, plate[2] + 1.5, plate[3] + 2.5), 6, fill=(2, 2, 3))
        p.rrect((plate[0] - 0.8, plate[1] - 0.8, plate[2] + 0.8, plate[3] + 0.8), 5.5, fill=(58, 59, 63))
        p.gradient(plate, (22, 22, 24), (12, 12, 13), radius=5)
        p.rrect((x - 2.2, top - 4, x + 2.2, bottom + 4), 2.2, fill=(0, 0, 0))
        n = max(c.ticks, 3)
        left, mid, span = x - half - 7, (top + bottom) / 2, (bottom - top) * 0.87
        for i in range(n):
            y = mid - span / 2 + i * span / (n - 1)
            if i == (n - 1) // 2:
                p.text(left, y, "0", 8.5, self.ink, bold=True)
            else:
                p.circle(left, y, 0.75, fill=self.ink_dim)
        p.text(left, mid - span / 2 - 7, "−", 12, self.ink, bold=True)
        p.text(left, mid + span / 2 + 7, "+", 12, self.ink, bold=True)

    def _ruled_plate(self, p, c):
        """A tempo slider in a sunk plate ruled like a scale, a long line at
        every fifth, and at the plate's left dots from "−" to "+"."""
        x, y0, _, y1 = c.at
        top, bottom = min(y0, y1), max(y0, y1)
        width, above, below = c.plate
        half = width / 2
        plate = (x - half, top - above, x + half, bottom + below)
        p.rrect((plate[0] - 1, plate[1] - 1, plate[2] + 1, plate[3] + 1), 5, fill=(66, 67, 70))
        p.rrect(plate, 4.5, fill=(10, 10, 11))
        p.gradient((plate[0] + 3, plate[1] + 3, plate[2] - 3, plate[3] - 3), *(((30, 30, 30), (22, 22, 22)) if c.numbers else ((26, 26, 28), (18, 18, 19))), radius=3)
        reach = half * 0.74
        for i in range(c.ticks):
            y = top + i * (bottom - top) / (c.ticks - 1)
            for side in (-1, 1):
                far = reach if i % 5 == 0 else reach * 0.9
                p.line([(x + side * reach * 0.16, y), (x + side * far, y)], self.ink if i % 5 == 0 else self.ink_dim,
                       0.9 if i % 5 == 0 else 0.7)
        p.rrect((x - 2, top - 9, x + 2, bottom + 9), 1, fill=(0, 0, 0))
        if c.numbers:
            self._tempo_marks(p, c)
            return
        left = x - half - 9
        for i in range(1, 40):
            if abs(i - 20) > 1:
                p.circle(left, top + i * (bottom - top) / 40, 0.75, fill=self.ink)
        for y, mark in ((top, "−"), ((top + bottom) / 2, "0"), (bottom, "+")):
            p.text(left, y, mark, 8.5, self.ink, bold=True)

    def _sunk_plate(self, p, c):
        """A tempo slider in a trough of the chassis' own moulding, its left
        wall in shadow, and at its left the printed dots from "−" to "+"."""
        x, y0, _, y1 = c.at
        top, bottom = min(y0, y1), max(y0, y1)
        width, above, below = c.plate
        plate = (x - width / 2, top - above, x + width / 2, bottom + below)
        base, peak, _, _ = MATERIALS["moulded"]
        p.rrect((plate[0] - 0.4, plate[1] - 0.4, plate[2] + 0.8, plate[3] + 0.8), 5, fill=(56, 56, 56))
        p.rrect(plate, 4.6, fill=(14, 14, 14))
        p.gradient((plate[0] + 1.2, plate[1] + 1.2, plate[2] - 0.5, plate[3] - 0.5), (31, 31, 31), (41, 41, 41), radius=4)
        p.lit((plate[0] + 3.4, plate[1] + 3, plate[2] - 0.8, plate[3] - 0.8), tuple(v - 3 for v in base), peak, self.light,
              radius=3)
        slot = (x - 3.7, top - 10.5, x + 3.7, bottom + 10.5)
        p.rrect(slot, 0.8, fill=(12, 12, 12))
        p.rrect((slot[0] + 1.6, slot[1] + 2, slot[2], slot[3]), 0.6, fill=(23, 23, 23))
        left, mid, half = plate[0] - 12.6, (top + bottom) / 2, (bottom - top) / 2
        for i in range(c.ticks):
            for side in (-1, 1):
                p.circle(left, mid + side * half * (0.08 + 0.0562 * i), 1, fill=self.ink)
        p.text(left, mid, "0", 11, self.ink, bold=True)
        for y in (top, bottom):
            p.line([(left - 3.6, y), (left + 3.6, y)], self.ink, 1.3)
        p.line([(left, bottom - 3.6), (left, bottom + 3.6)], self.ink, 1.3)

    def _ruled_cap(self, w, h):
        """The cap of such a slider: black, waisted to a ridge with the white line."""
        p = Painter((-w / 2 - 4, -h / 2 - 4, w / 2 + 4, h / 2 + 4), self.scale, self.narrow)
        p.rrect((-w / 2 + 1, -h / 2 + 2, w / 2 + 2, h / 2 + 3.5), 2, fill=(0, 0, 0, 170))
        p.rrect((-w / 2, -h / 2, w / 2, h / 2), 1.5, fill=(8, 8, 9))
        ridge = h * 0.17
        p.gradient((-w / 2 + 1, -h / 2 + 1, w / 2 - 1, -ridge), (84, 85, 88), (24, 24, 26), radius=1)
        p.gradient((-w / 2 + 1, ridge, w / 2 - 1, h / 2 - 1), (16, 16, 17), (50, 51, 53), radius=1)
        p.gradient((-w / 2 + 1, -ridge, w / 2 - 1, ridge), (58, 59, 62), (34, 34, 36))
        p.line([(-w / 2 + 2, 0), (w / 2 - 2, 0)], (248, 249, 252), 1.8)
        return p.finish()

    def _sunk_cap(self, w, h):
        """The cap of a slider in a trough: a ridge with the white line, a
        rounded shoulder above it and a lower one below a dark step."""
        x, y = w / 2, h / 2
        p = Painter((-x - 6, -y - 6, x + 6, y + 6), self.scale, self.narrow)
        p.glow((-x, -y, x, y), lambda d, c: d.rounded_rectangle(p.b((-x + 2, -y + 2, x + 2, y + 1.5)), radius=p.n(2), fill=c),
               (0, 0, 0), 1.3, 0.9)
        p.rrect((-x, -y, x, y), 1.6, fill=(14, 14, 14))
        p.gradient((-x + 0.6, -y + 0.5, x - 0.6, -y * 0.55), (72, 72, 72), (40, 40, 40), radius=1.2)
        p.gradient((-x + 0.6, -y * 0.6, x - 0.6, -y * 0.33), (46, 46, 46), (20, 20, 20))
        p.gradient((-x, -y * 0.33, x, y * 0.34), (66, 66, 66), (46, 46, 46), radius=0.5)
        p.gradient((-x + 0.6, y * 0.52, x - 0.6, y - 0.5), (46, 46, 46), (33, 33, 33), radius=1)
        p.line([(-x + 1.2, 0), (x - 1.2, 0)], (226, 226, 226), 2.6)
        return p.finish()

    def cap_sprite(self, c, pos):
        """(image, pixel position) of a fader's cap at `pos` of its travel."""
        x0, y0, x1, y1 = c.at
        cx, cy = x0 + (x1 - x0) * pos, y0 + (y1 - y0) * pos
        if c.kind == "tempo":
            return self._placed(self._nxs2(c.cap[1], self.SLIDER_CAP[1]).slider_cap(), cx, cy)
        if c.kind in ("ruled", "sunk"):
            k = (c.kind + " cap", c.cap)
            if k not in self._sprites:
                self._sprites[k] = (self._ruled_cap if c.kind == "ruled" else self._sunk_cap)(*c.cap)
            return self._placed(self._sprites[k], cx, cy)
        across, along = c.cap
        level = abs(x1 - x0) > abs(y1 - y0)
        w, h = (along, across) if level else (across, along)
        if c.kind in ("bar", "pebble"):
            k = ("cap", w, h, c.kind)
            if k not in self._sprites:
                self._sprites[k] = self._moulded_cap(w, h, level, c.kind)
            return self._placed(self._sprites[k], cx, cy)
        line = 3.4 if c.kind == "broad" else 1.4
        k = ("cap", w, h, line)
        if k not in self._sprites:
            # A black cap, its top face catching the light, a dark skirt at
            # each end and the white line it reads by across its middle.
            p = Painter((-w / 2 - 4, -h / 2 - 4, w / 2 + 4, h / 2 + 4), self.scale, self.narrow)
            p.glow((-w / 2, -h / 2, w / 2, h / 2), lambda d, c: d.rounded_rectangle(
                p.b((-w / 2, -h / 2 + 2, w / 2, h / 2 + 2.5)), radius=p.n(2), fill=c), (0, 0, 0), 1.2, 0.8)
            p.rrect((-w / 2, -h / 2, w / 2, h / 2), 2, fill=(3, 3, 4))
            p.gradient((-w / 2 + 0.6, -h / 2 + 0.6, w / 2 - 0.6, h / 2 - 0.6), (40, 40, 43), (12, 12, 13), radius=1.6)
            inset = 0.22
            face = ((-w / 2 + w * inset, -h / 2 + 1, w / 2 - w * inset, h / 2 - 1) if level
                    else (-w / 2 + 1, -h / 2 + h * inset, w / 2 - 1, h / 2 - h * inset))
            p.gradient(face, (62, 63, 67), (26, 26, 28), radius=1)
            if level:
                p.line([(0, -h / 2 + 1), (0, h / 2 - 1)], (245, 246, 250), line)
            else:
                p.line([(-w / 2 + 1, 0), (w / 2 - 1, 0)], (245, 246, 250), line)
            self._sprites[k] = p.finish()
        return self._placed(self._sprites[k], cx, cy)

    def _placed(self, img, cx, cy):
        return img, (round(cx * self.scale - img.size[0] / 2), round(cy * self.scale - img.size[1] / 2))

    RING = {"white": (2, 0), "red": (0, 2)}     # levels of the NXS2's ring light, 0-3

    # -- the newer jog: a rubber rim of oval hollows with studs between them, a
    # platter inside it with the ring light at its edge, and round the outside
    # a silver band or a dark well. Shares of the jog's outer radius, measured
    # on the CDJ-3000's and the CDJ-3000X's top views, whose wheels are the same.

    RIM_IN = 0.787                      # the rubber rim's inner edge
    PLATTER = 0.75                      # the platter's edge
    WELL_WIDTH = 0.062                  # the dark well
    SCREEN = 0.325                      # the on-jog display
    RING_OFF = (34, 34, 36)              # its ring light unlit, a translucent band

    @staticmethod
    def _rimmed(c):
        return bool(c.dimples) or c.display == "screen" or c.knurl

    def platter_edge(self, c):
        """A rimmed jog's platter edge and the rim's inner edge, as shares of its radius."""
        top = c.platter or self.PLATTER
        return top, c.rim or top + self.RIM_IN - self.PLATTER

    def _light_band(self, c):
        """The inner and outer edge of a rimmed jog's ring light, as shares of its radius."""
        top, inner = self.platter_edge(c)
        return top + 0.004, inner - 0.012

    @staticmethod
    def _rubber(c):
        return {"pale": PALE_RUBBER, "even": EVEN_RUBBER, "deep": finish_art.DEEP_RUBBER,
                "dim": finish_art.DIM_RUBBER}.get(c.color, RUBBER)

    def _rubber_edge(self, c):
        """The outer edge of a rimmed jog's rubber, a share of its radius."""
        return 0.994 - (c.edge or c.gap or self.WELL_WIDTH)

    @staticmethod
    def _domes(c):
        return c.dimples or 24

    def _rim_jog(self, c, phase):
        """The newer jog turned by `phase` degrees: its rim, the platter and,
        on a screen jog, the display's still part."""
        phase = int(phase) % self.JOG_PHASES
        # Drawn about the origin, so the decks' jogs of one size share it.
        local = dataclasses.replace(c, at=(0, 0, c.at[2]), action="", deck=0)
        k = ("rim jog", repr(local), phase)
        if k not in self._sprites:
            img = self._wheel(local).copy()
            rim = self._swirl if c.knurl == "swirl" else self._knurl if c.knurl else self._hollows
            img.alpha_composite(rim(local, phase))
            if c.display == "screen":
                glass, _ = self._jog_glass(c)
                img.alpha_composite(glass, ((img.width - glass.width) // 2, (img.height - glass.height) // 2))
            self._sprites[k] = img
        return self._placed(self._sprites[k], *c.at[:2])

    def _wheel(self, c):
        """What looks the same at any angle: the outer band or well, the
        rubber, the platter."""
        k = ("wheel", repr(c))
        if k not in self._sprites:
            cx, cy, r = c.at
            p = Painter((cx - r - 1, cy - r - 1, cx + r + 1, cy + r + 1), self.scale, self.narrow)
            levels, width = (SILVER, c.edge) if c.edge else (WELL, self.WELL_WIDTH)
            # Either slopes up to its outside, where it is brightest.
            inmost = 0.75 if c.edge else 0.1
            if c.surround:
                self._surround(p, c)
            elif c.gap:
                p.circle(cx, cy, r, fill=(3, 3, 3))
            else:
                for i in range(8):
                    _turned_disc(p, cx, cy, r * (1 - width * i / 8), levels, 1 - (1 - inmost) * i / 7)
                p.circle(cx, cy, r, outline=(128, 129, 132), width=0.8)
                p.circle(cx, cy, r * (1 - width), fill=(5, 5, 6))
            _turned_disc(p, cx, cy, r * self._rubber_edge(c), self._rubber(c))
            top, inner = self.platter_edge(c)
            if not c.gap:
                p.circle(cx, cy, r * (inner + 0.004), fill=(14, 14, 15))
            p.circle(cx, cy, r * inner, fill=(c.collar,) * 3 if c.collar else COLLAR)
            if c.ring:
                # The ring light, off: a dark translucent band.
                lo, hi = self._light_band(c)
                p.circle(cx, cy, r * (hi + 0.005), fill=(10, 10, 11))
                p.circle(cx, cy, r * hi, fill=self.RING_OFF)
            elif c.platter_finish in ("", "gloss", "spun", "steel"):
                # A polished bevel.
                p.circle(cx, cy, r * (inner - 0.007), fill=(10, 10, 11))
                p.circle(cx, cy, r * (inner - 0.012), fill=BEVEL)
            if not c.gap:
                p.circle(cx, cy, r * (top + 0.004), fill=(4, 4, 5))
            self._platter_top(p, c, r * top)
            if c.groove:
                p.circle(cx, cy, r * c.groove, outline=(28, 28, 28), width=0.7)
            if c.inlay:
                p.circle(cx, cy, r * c.inlay[1], fill=self._grey_or_rgb(c.inlay[2]) if len(c.inlay) > 2 else self.RING_OFF)
                self._platter_top(p, c, r * c.inlay[0])
            if c.hub:
                if c.hub_ring:
                    p.circle(cx, cy, r * (c.hub + 0.012), fill=BEVEL)
                p.circle(cx, cy, r * c.hub, fill=(3, 3, 4))
                if c.hub_segments:
                    self._hub_segments(p, c)
                if c.hub_rows:
                    self._hub_rows(p, c)
                for row in range(6 if c.hub_dots else 0):
                    at = r * (c.hub_dots[0] + (c.hub_dots[1] - c.hub_dots[0]) * row / 5)
                    for i in range(110):
                        a = math.radians(i * 360 / 110)
                        p.circle(cx + at * math.cos(a), cy + at * math.sin(a), r * 0.0048, fill=(168, 169, 172))
            self._sprites[k] = p.finish()
        return self._sprites[k]

    @staticmethod
    def _grey_or_rgb(c):
        return tuple(c) if isinstance(c, (list, tuple)) else (int(c),) * 3

    @staticmethod
    def _platter_top(p, c, top):
        cx, cy, r = c.at
        finish = c.platter_finish or "vinyl"
        if finish == "satin":
            _turned_disc(p, cx, cy, top, SATIN)
            return
        if c.platter_light:
            _turned_disc(p, cx, cy, top, c.platter_light)
        else:
            p.circle(cx, cy, top, fill=(PLATTERS[finish],) * 3)
        if finish in ("steel", "pale", "slate", "flat", "smooth"):
            return
        grooves = Image.new("RGBA", p.img.size, (0, 0, 0, 0))
        d = ImageDraw.Draw(grooves)
        # A record's are wide enough to see; a spun top's only a texture.
        pitch, ink = (r * 0.0095, (112, 113, 116, 60)) if finish == "gloss" else (max(1.0, 3 / p.scale), (0, 0, 0, 34))
        for i in range(int((top - r * 0.2) / pitch)):
            d.ellipse(p.c(cx, cy, top - (i + 1) * pitch), outline=ink, width=p.w(pitch * 0.3))
        p.img.alpha_composite(grooves)

    def _hollows(self, c, phase):
        """The rim's hollows and the studs between them, turned by `phase`."""
        cx, cy, r = c.at
        p = Painter((cx - r - 1, cy - r - 1, cx + r + 1, cy + r + 1), self.scale, self.narrow)
        n = self._domes(c)
        out, inner = r * self._rubber_edge(c), r * self.platter_edge(c)[1]
        mid, depth = (out + inner) / 2, out - inner
        half_len = depth * c.dome / 2
        for i in range(n):
            turn = i * 360 / n + phase
            a = math.radians(turn - 90)
            tone = _round(self._rubber(c), turn)
            dark, light = round(tone * 0.5), round(tone * 1.3 + 5)
            self._bump(p, cx + mid * math.cos(a), cy + mid * math.sin(a), a, half_len, half_len * c.dome_aspect,
                       (dark,) * 3, (light,) * 3, (0.6 * math.cos(a), 0.6 * math.sin(a)), steps=30)
            for j in range(c.studs):
                # Each gap's studs lie on a slant across the rubber.
                across = (j + 0.5) / c.studs - 0.5
                turn = (i + 0.5 + across * 0.28) * 360 / n + phase
                a, at = math.radians(turn - 90), mid + depth * across
                x, y, size, tone = cx + at * math.cos(a), cy + at * math.sin(a), r * 0.0105, _round(self._rubber(c), turn)
                p.circle(x + size * 0.2, y + size * 0.2, size * 1.1, fill=(round(tone * 0.45),) * 3)
                p.circle(x - size * 0.1, y - size * 0.1, size, fill=(round(tone * 1.5 + 12),) * 3)
                p.circle(x + size * 0.1, y + size * 0.1, size * 0.75, fill=(round(tone * 1.1),) * 3)
        return p.finish()

    def platter_sprite(self, c, phase):
        if self._rimmed(c):
            return self._rim_jog(c, phase)
        cx, cy, r = self._platter(c)
        art = self._nxs2(r, L.JOG[2])
        if c.display == "screen":
            # The on-jog LCD glass sits in the platter, so the screen is there
            # at rest and never an empty well; its pointer and its ring light
            # go over it as their own live layers.
            k = ("screen platter", c.at, int(phase) % self.JOG_PHASES)
            if k not in self._sprites:
                jog, _ = art.jog_sprite(phase)
                glass, _ = self._jog_glass(c)
                img = jog.copy()
                img.alpha_composite(glass, ((jog.width - glass.width) // 2,
                                            (jog.height - glass.height) // 2))
                self._sprites[k] = img
            return self._placed(self._sprites[k], cx, cy)
        if not (c.ring or c.display):
            return self._centred(art.jog_sprite(phase), cx, cy)
        k = ("platter", c.at, c.ring, c.display, int(phase) % self.JOG_PHASES)
        if k not in self._sprites:
            # The centre display and the ring light go with the platter: its
            # sprite is opaque over the display window.
            ring, at = art.ring_sprite(*self.RING.get(c.ring, (0, 0)))
            img = Image.new("RGBA", ring.size, (0, 0, 0, 0))
            for part, px in (art.jog_sprite(phase), art.centre_sprite(c.display), (ring, at)):
                img.alpha_composite(part, (px[0] - at[0], px[1] - at[1]))
            self._sprites[k] = img
        return self._placed(self._sprites[k], cx, cy)

    JOG_POINTER_STEPS = 120

    def ring_light_sprite(self, c, white, red=0):
        """(image, pixel position) of a jog's outer ring light at a white and
        a red level 0-3, centred on the platter: a screen jog draws its ring
        on its own, lit only while its deck is up."""
        cx, cy, r = c.at
        if self._rimmed(c):
            k = ("platter ring", c.at, white, red)
            if k not in self._sprites:
                lo, hi = (r * share for share in self._light_band(c))
                ring = (lo + hi) / 2
                p = Painter((cx - ring - 8, cy - ring - 8, cx + ring + 8, cy + ring + 8), self.scale, self.narrow)
                for glow, line, level in ((self.RING_WHITE, (255, 255, 255), white),
                                          (self.RING_RED, self.RING_RED, red)):
                    if level:
                        strength = level / 3
                        p.glow((cx - hi, cy - hi, cx + hi, cy + hi),
                               lambda d, col: d.ellipse(p.c(cx, cy, hi), outline=col, width=p.w(hi - lo)),
                               glow, 1.6, strength * 0.8)
                        p.circle(cx, cy, hi, outline=line + (round(255 * min(1.0, strength * 1.4)),), width=hi - lo)
                self._sprites[k] = p.finish()
            return self._placed(self._sprites[k], cx, cy)
        ring, _ = self._nxs2(r - 10, L.JOG[2]).ring_sprite(white, red)
        return self._placed(ring, cx, cy)

    def hub_row_sprite(self, c, index, segments, color):
        """(image, pixel position) of one of a jog's hub rows with these
        segments lit; in a row of pairs a segment is a pair, the first across
        the top."""
        k = ("hub row", c.at, index, segments, color)
        if k not in self._sprites:
            cx, cy, r = c.at
            row = c.hub_rows[index] if c.hub_rows else ()
            reach = r * c.hub
            box = (cx - reach, cy - reach, cx + reach, cy + reach)
            if row and row[0] == 2 * finish_art.HUB_STEPS:
                lit = [i for s in segments for i in ((2 * s - 1) % row[0], 2 * s)]
            else:
                lit = segments

            def light(d, ink):
                for i in lit:
                    if row:
                        self._segment(d, p, c.at, row, i, ink)
                    else:
                        self._segment_pair(d, p, c, i, ink)
            color = _led_shade(color)
            p = Painter(box, self.scale, self.narrow)
            p.glow(box, light, color, 1.6, 0.6)
            light(p.d, ART._mix(color, (255, 255, 255), 0.15))
            self._sprites[k] = (p.finish(), p.px)
        return self._sprites[k]

    def light_ring_sprite(self, c, color):
        """(image, pixel position) of the ring in a jog's surround, lit."""
        k = ("light ring", c.at, color)
        if k not in self._sprites:
            cx, cy, r = c.at
            lo, hi = (r * share for share in c.light_ring)
            box = (cx - r - 6, cy - r - 6, cx + r + 6, cy + r + 6)

            def light(d, ink):
                d.ellipse(p.c(cx, cy, hi), outline=ink, width=p.w(hi - lo))
            color = _led_shade(color)
            p = Painter(box, self.scale, self.narrow)
            p.glow(box, light, color, 2, 0.6)
            light(p.d, ART._mix(color, (255, 255, 255), 0.15))
            self._sprites[k] = (p.finish(), p.px)
        return self._sprites[k]

    def jog_display_sprite(self, c, turns, lit=frozenset(), picture=None):
        """(image, pixel position) of a jog's centre display, lit, its position
        `turns` of the way round: a colour on-jog display on a `"screen"` jog,
        its indicators whose roles are in `lit` lit, else the NXS2's tick disc
        with the pointer's gap and red marks drawn in.

        `picture` is what the player itself last put on that display, a PIL
        image: the jog's `picture` says whether it is the whole display
        (`"panel"`) or the artwork in its middle (`"art"`)."""
        if c.display == "screen" and picture is not None and c.picture == "panel":
            return self._jog_panel(c, picture)
        if c.display == "screen":
            return self._jog_screen(c, turns, frozenset(lit), picture)
        step = round(turns * self.JOG_POINTER_STEPS) % self.JOG_POINTER_STEPS
        if c.hub:
            return self._tick_disc(c, step, "jog_mode" in lit)
        k = ("jog display", c.at, step)
        if k not in self._sprites:
            cx, cy, r = self._platter(c)
            art = self._nxs2(r, L.JOG[2])
            base, _ = art.centre_sprite(True)
            scale = r / L.JOG[2]
            radius = (L.JOG_DISPLAY - 2) * scale
            r_in, r_out = (v * scale for v in ART.Art.CENTRE_R)
            p = Painter((cx - radius, cy - radius, cx + radius, cy + radius), self.scale, self.narrow)
            a0 = step * 360 / self.JOG_POINTER_STEPS - 90
            arc = [math.radians(a0 + ART.Art.CENTRE_GAP * i / 8) for i in range(9)]
            p.d.polygon([p.p(cx + (r_out + 1) * math.cos(a), cy + (r_out + 1) * math.sin(a)) for a in arc] +
                        [p.p(cx + (r_in - 0.5) * math.cos(a), cy + (r_in - 0.5) * math.sin(a)) for a in reversed(arc)],
                        fill=(0, 0, 0))
            for da in (-1.2, 1.2):
                a = math.radians(a0 + da)
                p.line([(cx + (r_in + 1.5 * scale) * math.cos(a), cy + (r_in + 1.5 * scale) * math.sin(a)),
                        (cx + (r_in + 11 * scale) * math.cos(a), cy + (r_in + 11 * scale) * math.sin(a))],
                       ART.Art.RING_RED, 1.2)
            pointer = p.finish()
            img = base.resize(pointer.size, Image.LANCZOS) if base.size != pointer.size else base.copy()
            img.alpha_composite(pointer)
            self._sprites[k] = (img, p.px)
        return self._sprites[k]

    def _tick_disc(self, c, step, vinyl):
        """The display in a black hub: forty ticks, missing where the pointer
        is, round the ring that lights blue in vinyl mode and the touch ring.
        Shares of the hub's radius."""
        k = ("tick disc", c.at, c.hub, step, vinyl)
        if k not in self._sprites:
            cx, cy, r = c.at[0], c.at[1], c.at[2] * c.hub
            p = Painter((cx - r, cy - r, cx + r, cy + r), self.scale, self.narrow)
            p.circle(cx, cy, r * 0.88, fill=(22, 22, 23))
            for i in range(40):
                off = (i * 9 - step * 360 / self.JOG_POINTER_STEPS + 180) % 360 - 180
                if abs(off) < 13:
                    continue
                a = math.radians(i * 9 - 90)
                ux, uy = math.cos(a), math.sin(a)
                cells = [(0.53, 0.645, -0.03, 0.03)] + [(lo, hi, side - 0.013, side + 0.013)
                                                        for lo, hi in ((0.66, 0.705), (0.72, 0.77)) for side in (-0.022, 0.022)]
                for lo, hi, left, right in cells:
                    p.d.polygon([p.p(cx + r * (u * ux - v * uy), cy + r * (u * uy + v * ux))
                                 for u, v in ((lo, left), (hi, left), (hi, right), (lo, right))], fill=(240, 241, 245))
            for out, width, ink in ((0.435, 0.028, (20, 126, 250) if vinyl else (22, 34, 54)), (0.315, 0.045, (84, 84, 87))):
                for i in range(8):
                    # A wider gap at each quarter than between its two halves.
                    lo, hi = i * 45 + (2 if i % 2 else 4) / 2, i * 45 + 45 - (4 if i % 2 else 2) / 2
                    p.d.arc(p.c(cx, cy, r * out), lo, hi, fill=ink, width=p.w(r * width))
            self._sprites[k] = (p.finish(), p.px)
        return self._sprites[k]

    def _screen_box(self, c):
        """The LCD's radius in units and the painter box over the platter's
        display window."""
        if self._rimmed(c):
            cx, cy, r = c.at
            radius = r * (c.screen or self.SCREEN)
        else:
            cx, cy, r = self._platter(c)
            radius = (L.JOG_DISPLAY - 2) * r / L.JOG[2]
        return cx, cy, radius, (cx - radius, cy - radius, cx + radius, cy + radius)

    # The on-jog display's printed ring, as on the real units: (label, angle
    # in degrees clockwise from the top, its colour unlit, lit, and the lamp
    # role that lights it).
    JOG_SCREEN_LABELS = (("MODE", 0, (156, 156, 156), None, ""),
                         ("VINYL", 48, (32, 54, 129), (60, 110, 240), "jog_mode"),
                         ("MASTER", 132, (129, 101, 22), (250, 170, 30), "master"),
                         ("BEAT SYNC", 180, (156, 156, 156), None, ""),
                         ("SYNC", 228, (84, 84, 84), (250, 250, 250), "sync"),
                         ("SLIP", 312, (144, 45, 60), (250, 40, 40), "slip"))
    JOG_SCREEN_ROLES = tuple(role for *_, role in JOG_SCREEN_LABELS if role)
    SCREEN_RED = (237, 0, 0)             # the ring round the artwork
    SCREEN_BLUE = (42, 99, 141)          # the side segments
    SCREEN_WHITE = (228, 228, 228)       # the ring the pointer runs on

    def _jog_glass(self, c):
        """A screen jog's display switched off, dark glass: what it shows
        until its deck is up, and until the player's first picture where the
        player draws the display itself."""
        k = ("jog glass", c.at)
        if k not in self._sprites:
            cx, cy, radius, box = self._screen_box(c)
            p = Painter(box, self.scale, self.narrow)
            p.circle(cx, cy, radius, fill=(12, 12, 14))
            self._sprites[k] = (p.finish(), p.px)
        return self._sprites[k]

    def _jog_screen_base(self, c):
        """The still part of a screen jog's on-jog display, laid out as the
        CDJ-3000X's and the XDJ-AZ's: the printed label ring, the blue side
        segments, the white ring the pointer runs on, and the red ring round
        the artwork tile (a dark disc here: no artwork reaches the face)."""
        k = ("jog screen base", c.at)
        if k not in self._sprites:
            cx, cy, radius, box = self._screen_box(c)
            p = Painter(box, self.scale, self.narrow)
            p.circle(cx, cy, radius, fill=(12, 12, 14))
            self._jog_label_arcs(p, c)
            # The blue segments are cut straight across above and below.
            br, top = radius * 0.97, 24
            for side in (-1, 1):
                rim = [math.radians(a) for a in range(-top, top + 1, 2)]
                p.d.polygon([p.p(cx + side * br * math.cos(a), cy + br * math.sin(a)) for a in rim]
                            + [p.p(cx, cy + br * math.sin(rim[-1])), p.p(cx, cy + br * math.sin(rim[0]))],
                            fill=self.SCREEN_BLUE)
            for name, deg, ink, _, _ in self.JOG_SCREEN_LABELS:
                self._jog_label(p, c, name, deg, ink)
            p.circle(cx, cy, radius * 0.6, fill=self.SCREEN_WHITE)
            p.circle(cx, cy, radius * 0.47, fill=self.SCREEN_RED)
            ar = radius * 0.41
            p.gradient((cx - ar, cy - ar, cx + ar, cy + ar), (44, 40, 52), (14, 12, 18), ellipse=True)
            self._sprites[k] = (p.finish(), p.px)
        return self._sprites[k]

    LABEL_RING = 0.86                    # the labels' circle, a share of the display's radius

    def _jog_label(self, p, c, name, deg, ink):
        """A label of the printed ring, following the ring."""
        cx, cy, radius, _ = self._screen_box(c)
        lr, size = radius * self.LABEL_RING, radius * 0.085
        # The lower labels read from left to right too, so they run the other
        # way round the ring.
        way = -1 if 90 < deg < 270 else 1
        at = -p.width(name, size) / 2
        for ch in name:
            w = p.width(ch, size)
            p.char(cx, cy, lr, deg + way * math.degrees((at + w / 2) / lr), ch, size, ink, flip=way < 0)
            at += w + ART.TRACKING * size

    def _jog_label_arcs(self, p, c):
        """The thin lines from MODE and BEAT SYNC to the labels beside them."""
        cx, cy, radius, _ = self._screen_box(c)
        for start, end in ((-76, -54), (-126, -104), (58, 72), (108, 122)):
            p.d.arc(p.c(cx, cy, radius * self.LABEL_RING), start, end, fill=(120, 122, 126), width=p.w(0.25))

    # The CDJ-3000X's LCD, a 4:3 picture, as a share of the display's radius:
    # on the unit its half-height is 0.91 of the label ring's radius and its
    # blue bands reach the display's edge.
    PANEL_HALF = (1.04, 0.78)

    # The glass over that LCD is printed black above and below the blue bands,
    # from just outside the white ring, with the labels left clear: the player
    # lights one by drawing a block of its colour behind it. PRINT is the
    # print's inner radius and half the height of the gap it leaves for the
    # bands, BACKLIGHT the radius to look for the blocks at.
    PRINT = (0.755, 0.445)
    BACKLIGHT = 0.93

    def _backlit(self, picture):
        """The roles of the labels `picture` has a light behind."""
        w, h = picture.size
        r = self.BACKLIGHT * h / 2 / self.PANEL_HALF[1]
        lit = set()
        for _, deg, _, _, role in self.JOG_SCREEN_LABELS:
            a = math.radians(deg)
            if role and max(picture.getpixel((round(w / 2 + r * math.sin(a)), round(h / 2 - r * math.cos(a))))[:3]) > 96:
                lit.add(role)
        return frozenset(lit)

    def _jog_print(self, c, box, lit):
        """The print on the glass over a player's LCD, the labels in `lit` lit."""
        k = ("jog panel print", c.at, lit)
        if k not in self._sprites:
            cx, cy, radius, _ = self._screen_box(c)
            p = Painter(box, self.scale, self.narrow)
            inner, gap = (radius * v for v in self.PRINT)
            # Past the glass's soft edge, which would let the LCD through.
            p.circle(cx, cy, radius * 1.02, fill=(0, 0, 0))
            p.circle(cx, cy, inner, fill=(0, 0, 0, 0))
            p.d.rectangle(p.b((box[0], cy - gap, box[2], cy + gap)), fill=(0, 0, 0, 0))
            self._jog_label_arcs(p, c)
            for name, deg, ink, lit_ink, role in self.JOG_SCREEN_LABELS:
                self._jog_label(p, c, name, deg, lit_ink if role in lit else ink)
            self._sprites[k] = p.finish()
        return self._sprites[k]

    def _jog_panel(self, c, picture):
        """The player's own picture of its LCD in the middle of the display,
        under the print on the glass (kept until the next picture). Only the
        print is drawn supersampled; a picture, up to one a flip, is scaled
        straight in under it."""
        if self._sprites.get(("jog panel", c.at), (None,))[0] is not picture:
            cx, cy, radius, _ = self._screen_box(c)
            hw, hh = (radius * v for v in self.PANEL_HALF)
            half = max(radius, hw)
            box = (cx - half, cy - radius, cx + half, cy + radius)
            window = ("jog panel window", c.at)
            if window not in self._sprites:
                p = Painter(box, self.scale, self.narrow)
                p.circle(cx, cy, radius, fill=(0, 0, 0))
                self._sprites[window] = (p.finish(), p.px)
            img, px = self._sprites[window]
            img = img.copy()
            x0, y0 = round((cx - hw) * self.scale), round((cy - hh) * self.scale)
            x1, y1 = round((cx + hw) * self.scale), round((cy + hh) * self.scale)
            # Through the round glass only: the LCD is wider than its window,
            # whose edge cuts off the blue bands on the unit.
            at = (x0 - px[0], y0 - px[1])
            glass = img.getchannel("A").crop((*at, at[0] + x1 - x0, at[1] + y1 - y0))
            img.paste(picture.resize((x1 - x0, y1 - y0), Image.BILINEAR), at, glass)
            img.alpha_composite(self._jog_print(c, box, self._backlit(picture)))
            img.putalpha(self._sprites[window][0].getchannel("A"))
            self._sprites[("jog panel", c.at)] = (picture, (img, px))
        return self._sprites[("jog panel", c.at)][1]

    def _jog_screen(self, c, turns, lit, art=None):
        """The on-jog display with its pointer, a dark notch in the white ring
        with an orange-red tab on its leading side, `turns` of the way round
        from the top, the indicators whose lamp roles are in `lit`, and the
        track's artwork in its middle when the player sent it (`art`, a PIL
        image; that sprite is not kept, the next picture replaces it)."""
        step = round(turns * self.JOG_POINTER_STEPS) % self.JOG_POINTER_STEPS
        k = ("jog screen", c.at, step, lit)
        if art is not None or k not in self._sprites:
            base, px = self._jog_screen_base(c)
            cx, cy, radius, box = self._screen_box(c)
            p = Painter(box, self.scale, self.narrow)
            if art is not None:
                ar = radius * 0.41
                p._paste(lambda w, h: art.convert("RGBA").resize((w, h), Image.LANCZOS),
                         (cx - ar, cy - ar, cx + ar, cy + ar), ellipse=True)
            for name, deg, ink, lit_ink, role in self.JOG_SCREEN_LABELS:
                if role in lit:
                    self._jog_label(p, c, name, deg, (12, 12, 14))
                    self._jog_label(p, c, name, deg, lit_ink)
            deg = step * 360 / self.JOG_POINTER_STEPS - 90
            wr, w = radius * 0.535, p.w(radius * 0.13)
            p.d.arc(p.c(cx, cy, wr), deg - 8, deg + 8, fill=(250, 250, 250), width=w)
            p.d.arc(p.c(cx, cy, wr), deg - 6, deg + 6, fill=(10, 10, 12), width=w)
            p.d.arc(p.c(cx, cy, wr), deg + 8, deg + 15, fill=(203, 43, 0), width=w)
            img = base.copy()
            img.alpha_composite(p.finish())
            if art is not None:
                return img, px
            self._sprites[k] = (img, px)
        return self._sprites[k]

    ENCODER_FLUTES = 14

    def encoder_sprite(self, c, phase, down):
        """The rotary selector (art.py's, as the NXS2 draws it, at this
        control's radius), or a `black` endless knob (`plain`: without its
        chrome top); a detent turns either a
        quarter of a flute, so four images cover every position."""
        cx, cy, r = c.at
        turn = int(phase) % 4
        k = ("encoder", r, c.kind, c.dish, turn, down)
        if k not in self._sprites:
            if c.kind in ("black", "plain"):
                p = Painter((-r - 3, -r - 3, r + 3, r + 3), self.scale, self.narrow)
                p.circle(0, 1.2, r + 0.8, fill=(0, 0, 0, 160))
                ART.fluted_knob(p, 0, 0, r, turn * 90 / self.ENCODER_FLUTES, down, self.ENCODER_FLUTES,
                                chrome=c.kind == "black")
            elif c.kind in ("copper", "tall copper", "spun", "scalloped"):
                self._sprites[k] = self._endless_sprite(r, c.kind, turn * 90 / self.TEETH, down)
                return self._placed(self._sprites[k], cx, cy)
            elif c.kind == "machined":
                p = Painter((-r - 1, -r - 1, r + 1, r + 1), self.scale, self.narrow)
                self._machined_knob(p, r, turn * 90 / self.KNURL_TEETH, down)
            elif c.kind == "skirted":
                p = Painter((-r - 3, -r - 3, r + 3, r + 3), self.scale, self.narrow)
                p.circle(0, 0, r + 0.8, fill=(2, 2, 3))
                p.gradient((-r, -r, r, r), (50, 50, 53), (22, 22, 24), ellipse=True)
                ART.fluted_knob(p, 0, 0, r * 0.64, turn * 90 / self.ENCODER_FLUTES, down, self.ENCODER_FLUTES,
                                chrome=False)
            elif c.kind == "rimmed":
                reach = c.dish + 3
                p = Painter((-reach, -reach, reach, reach), self.scale, self.narrow)
                self._rimmed_knob(p, c, turn * 90 / self.ENCODER_FLUTES, down)
            elif c.kind == "knurled":
                p = Painter((-r - 3, -r - 3, r + 3, r + 3), self.scale, self.narrow)
                self._knurled_knob(p, r, turn * 90 / self.KNURL_TEETH, down)
            else:
                dish = c.dish / r if c.dish else self.SELECT_DISH
                reach = r * dish + 3
                p = Painter((-reach, -reach, reach, reach), self.scale, self.narrow)
                ART.selector(p, 0, 0, r, turn * 90 / self.SELECT_FLUTES, down, self.SELECT_FLUTES, dish,
                             chrome=c.kind == "chrome", ring=c.kind not in ("dark", "dusk"), black=c.kind == "gloss",
                             dull=c.kind == "dusk")
            self._sprites[k] = p.finish()
        return self._placed(self._sprites[k], cx, cy)

    def _rimmed_knob(self, p, c, turn, down):
        """A rotary selector in a black dish: a bright metal rim with flutes
        cut in it round a black spun top."""
        r, dish = c.at[2], c.dish
        p.circle(0, 0, dish + 0.8, fill=(2, 2, 3))
        p.chrome(0, 0, dish, tint=(-122, -122, -121), lobes=2, spin=-25)
        p.circle(0, 0, r * 1.36, fill=(7, 7, 8))
        if c.ring:
            light = _colour(c.ring)
            p.glow((-r, -r, r, r), lambda d, ink: d.ellipse(p.c(0, 0, r * 1.26), outline=ink, width=p.w(r * 0.2)), light,
                   r * 0.05, 0.8)
            p.circle(0, 0, r * 1.26, outline=ART._mix(light, (255, 255, 255), 0.5), width=r * 0.18)
        p.circle(0, 0, r, fill=(4, 4, 5))
        p.chrome(0, 0, r - 0.6, tint=(-6, -6, -4), lobes=2, spin=-20)
        for i in range(self.ENCODER_FLUTES):
            a = math.radians(i * 360 / self.ENCODER_FLUTES + turn)
            p.circle(r * math.cos(a), r * math.sin(a), r * 0.1, fill=(6, 6, 7))
        top = r * 0.79
        p.circle(0, 0, top + 0.5, fill=(196, 197, 201))
        p.chrome(0, 0, top, tint=(-150, -150, -148) if down else (-112, -112, -110), lobes=2, spin=55)

    KNURL_TEETH = 72                    # the fine teeth round a knurled knob's skirt

    def _knurled_knob(self, p, r, turn, down):
        """An endless knob with a bright knurled metal skirt round a dark flat
        top (the CDJ-1500X's BEAT LOOP and BROWSE), turned `turn` degrees."""
        p.circle(0, 1.4, r + 1, fill=(0, 0, 0, 170))
        p.circle(0, 0, r, fill=(24, 24, 26))
        p.chrome(0, 0, r - 0.3, tint=(-6, -6, -4) if not down else (-50, -50, -48), lobes=2, spin=-30)
        for i in range(self.KNURL_TEETH):
            a = math.radians(i * 360 / self.KNURL_TEETH + turn)
            p.line([((r - 1.2) * math.cos(a), (r - 1.2) * math.sin(a)), (r * math.cos(a), r * math.sin(a))],
                   (20, 20, 22), 0.5)
        top = r * 0.8
        p.circle(0, 0, top + 0.5, fill=(6, 6, 7))
        p.gradient((-top, -top, top, top), (54, 54, 56) if not down else (34, 34, 36), (36, 36, 38), ellipse=True)

    def _machined_knob(self, p, r, turn, down):
        """An endless knob of dark metal seen from above: its fine teeth
        outside a turned collar, a bright edge and a sunk grey top."""
        light = (0.72 if down else 1)
        collar = (74, 72, 76, 70, 76, 92, 100, 96, 92, 108, 142, 112)
        _turned_disc(p, 0, 0, r, collar, 0.4 * light)
        for i in range(self.KNURL_TEETH):
            a = math.radians(i * 360 / self.KNURL_TEETH + turn)
            tone = round(_round(collar, i * 360 / self.KNURL_TEETH + turn + 90) * 1.4 * light)
            p.circle((r - 0.9) * math.cos(a), (r - 0.9) * math.sin(a), 0.55, fill=(tone, tone, tone + 3))
        _turned_disc(p, 0, 0, r * 0.92, collar, light)
        _turned_disc(p, 0, 0, r * 0.79, (150, 140, 128, 120, 132, 140, 128, 118, 120, 136, 160, 158), light)
        _turned_disc(p, 0, 0, r * 0.76, (74, 72, 70, 84, 128, 118, 84, 70, 66, 62, 62, 68), light)
        p.gradient((-r * 0.7, -r * 0.7, r * 0.7, r * 0.7), (50, 51, 52) if not down else (36, 36, 37), (43, 44, 45),
                   ellipse=True)

    def _knurl(self, c, phase):
        """A rim's band of diamond knurling, turned by `phase` degrees: two
        sets of fine slanted grooves crossing, lit from the top left."""
        cx, cy, r = c.at
        p = Painter((cx - r - 1, cy - r - 1, cx + r + 1, cy + r + 1), self.scale, self.narrow)
        out, inner = r * self._rubber_edge(c), r * self.platter_edge(c)[1]
        n = self._domes(c)
        if c.knurl == "pyramids":
            self._pyramids(p, c, phase, inner, out)
            return p.finish()
        slant = 360 / n * 2.6
        # "dark": finer grooves in a black band, catching less of the light.
        gain = 0.7 if c.knurl == "dark" else 1.6
        for i in range(n):
            for sign in (1, -1):
                a0 = math.radians(i * 360 / n + phase - 90)
                a1 = a0 + math.radians(sign * slant)
                tone = _round(self._rubber(c), i * 360 / n + phase)
                for shift, ink in ((0.25, min(255, round(tone * gain + 10))), (0, round(tone * 0.25))):
                    s0, s1 = a0 + math.radians(shift * 360 / n), a1 + math.radians(shift * 360 / n)
                    p.line([(cx + inner * math.cos(s0), cy + inner * math.sin(s0)),
                            (cx + out * math.cos(s1), cy + out * math.sin(s1))], (ink,) * 3 + (230,), 0.32)
        return p.finish()

    def _pyramids(self, p, c, phase, inner, out):
        """A band moulded in rows of small pyramids, each row half a step
        round from the last, their upper left faces lit."""
        cx, cy, _ = c.at
        n = self._domes(c)
        step = math.radians(360 / n)
        rows = max(2, round((out - inner) / (inner * step) * 2.1))
        deep = (out - inner) / rows
        for row in range(rows):
            at = inner + (row + 0.5) * deep
            for i in range(n):
                turn = (i + row % 2 / 2) * 360 / n + phase
                a = math.radians(turn - 90)
                tone = _round(self._rubber(c), turn)
                half, reach = at * step * 0.5, deep * 0.95
                ux, uy = math.cos(a), math.sin(a)
                x, y = cx + at * ux, cy + at * uy
                corners = [(x + reach * ux, y + reach * uy), (x - half * uy, y + half * ux),
                           (x - reach * ux, y - reach * uy), (x + half * uy, y - half * ux)]
                for j in range(4):
                    (ax, ay), (bx, by) = corners[j], corners[(j + 1) % 4]
                    # How far the face between these two corners turns to the light.
                    facing = -((ax + bx) / 2 - x) - ((ay + by) / 2 - y)
                    level = round(tone * (1 + 0.42 * max(-1, min(1, facing / half))))
                    p.d.polygon([p.p(ax, ay), p.p(bx, by), p.p(x, y)], fill=(level,) * 3)

    def _hub_segments(self, p, c):
        """The unlit light segments under a glass hub: n dim radial bars
        between two shares of the radius, or n / 2 pairs of parallel ones."""
        cx, cy, r = c.at
        n, lo, hi = c.hub_segments[:3]
        if len(c.hub_segments) > 3:
            for i in range(n // 2):
                self._segment_pair(p.d, p, c, i, (30, 30, 30))
            return
        for i in range(int(n)):
            a = math.radians(i * 360 / n - 90)
            p.line([(cx + r * lo * math.cos(a), cy + r * lo * math.sin(a)),
                    (cx + r * hi * math.cos(a), cy + r * hi * math.sin(a))], (30, 30, 32), r * 0.011)

    @staticmethod
    def _segment_pair(d, p, c, i, ink):
        """Pair i of a hub's light segments, 0 the top one and clockwise."""
        cx, cy, r = c.at
        n, lo, hi = c.hub_segments[:3]
        a = math.radians(i * 720 / n - 90)
        ux, uy = math.cos(a), math.sin(a)
        for side in (-0.0113 * r, 0.0113 * r):
            d.line([p.p(cx + r * at * ux - side * uy, cy + r * at * uy + side * ux) for at in (lo, hi)], fill=ink,
                   width=p.w(r * 0.0125))


def _tint_curves(tint):
    """What each grey becomes on a chassis of this colour, one table a
    channel: black stays black, the panel's own grey is the colour, its lit
    parts are lighter shades of it, and print is as neutral as it was."""
    panel, black, brightest, neutral = 30, 8, 60, 150

    def shade(grey, full):
        if grey <= panel:
            return round(grey * full / panel * max(0.25, min(1, (grey - black) / (panel - black))))
        shaded = full * (1 + 0.5 * (min(grey, brightest) - panel) / (brightest - panel))
        white = max(0, min(1, (grey - brightest) / (neutral - brightest)))
        return round(shaded + (grey - shaded) * white)
    return [[shade(grey, full) for grey in range(256)] for full in tint]


class TintedConsoleArt(ConsoleArt):
    """A console whose chassis is moulded in a colour (face.tint): drawn as
    the black one, then its greys dyed. What has a colour of its own, a light
    or a coloured key, keeps it."""

    COLOURED = 40                       # the spread between channels that is a colour and not a grey

    def __init__(self, scale, face, looks):
        super().__init__(scale, face, looks)
        self._curves = _tint_curves(face.tint)
        self._dyed = {}

    def _dye(self, img):
        r, g, b = img.convert("RGB").split()
        most, least = ImageChops.lighter(ImageChops.lighter(r, g), b), ImageChops.darker(ImageChops.darker(r, g), b)
        own = ImageChops.subtract(most, least).point(lambda v: 255 if v > self.COLOURED else 0)
        dyed = Image.merge("RGB", [most.point(curve) for curve in self._curves])
        dyed.paste(img.convert("RGB"), (0, 0), own)
        if img.mode == "RGBA":
            dyed.putalpha(img.getchannel("A"))
        return dyed

    def _tinted(self, sprite):
        img, at = sprite
        if id(img) not in self._dyed:
            self._dyed[id(img)] = img, self._dye(img)     # with img, so its id stays its own
        return self._dyed[id(img)][1], at

    def _body(self):
        return self._dye(super()._body())

    # The still parts are pasted into the body before it is dyed.
    def _resting(self, c):
        moving = {F.Shape.KNOB: lambda: ConsoleArt.knob_sprite(self, c, c.rest),
                  F.Shape.FADER: lambda: ConsoleArt.cap_sprite(self, c, c.rest),
                  F.Shape.ENCODER: lambda: ConsoleArt.encoder_sprite(self, c, 0, False),
                  F.Shape.JOG: lambda: ConsoleArt.platter_sprite(self, c, 0)}.get(c.shape)
        return moving() if moving else None

    def key_sprite(self, key, lit, down, look):
        return self._tinted(super().key_sprite(key, lit, down, look))

    def slide_sprite(self, c, pos):
        return self._tinted(super().slide_sprite(c, pos))

    def knob_sprite(self, c, pos):
        return self._tinted(super().knob_sprite(c, pos))

    def cap_sprite(self, c, pos):
        return self._tinted(super().cap_sprite(c, pos))

    def encoder_sprite(self, c, phase, down):
        return self._tinted(super().encoder_sprite(c, phase, down))

    def platter_sprite(self, c, phase):
        return self._tinted(super().platter_sprite(c, phase))


def make_console_art(scale, face, looks):
    return (TintedConsoleArt if face.tint else ConsoleArt)(scale, face, looks)


def make_face_art(scale, face, deck_label):
    art_class = F.named(face.art) if face.art else FaceArt
    return art_class(scale, face, deck_label)
