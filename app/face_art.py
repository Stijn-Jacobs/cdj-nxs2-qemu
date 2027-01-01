# SPDX-License-Identifier: GPL-2.0-or-later
"""The drawing of a one-deck face file (face.py), in painter.py's materials.

Art's key drawers and print helpers do the work: each face key names the kind
of key it is (art.py's `_k_<kind>`), and the printed labels, plates and rules
come from the face file in millimetres. The greys, the metal and the lamp
colours are sampled from a straight-down product photo of the player. The
manufacturer's logos and names are not drawn.
"""

import dataclasses
import math

from PIL import Image, ImageEnhance

from app import face as F, keys as K, painter as ART
from app.art import Art
from app.painter import Painter

LEFT_PLATE = (46, 46, 47)
RIGHT_PLATE = (32, 32, 33)
LOWER_PLATE = (8, 8, 9)
DIM = 0.8                               # how much of its brightness a dark key keeps


class FaceArt(Art):
    def __init__(self, scale, face, deck_label):
        super().__init__(scale, deck_label, face)
        self.keys = {k.name: self._layout_key(k) for k in face.keys}
        self._arts = {}
        # The measured jog circle is the surround's edge; the NXS2's jog sprite
        # sits 10 units inside its own surround.
        self.jog = face.jog[:2] + (face.jog[2] - 10,)

    @staticmethod
    def _layout_key(k):
        color = _colour(k.color) if k.color else K.LIME
        # A dome or ring key shows its lamp as the centre LED art.py draws for a dot.
        return K.Key(k.name, k.kind, None, box=k.rect, circle=k.circle, label=k.label,
                     color=color, symbol=k.symbol, font=k.font, lamp=k.name if k.lamp else None,
                     dot=color if k.lamp or getattr(k, "led", False) else None, legend=getattr(k, "legend", ""),
                     thumb=(round(k.rest * (k.positions - 1)), k.positions) if getattr(k, "positions", 0) else (),
                     arch=getattr(k, "arch", ()), top=getattr(k, "top", ()),
                     clear=getattr(k, "clear", False))

    def key_sprite(self, key, lit, down, look):
        return super().key_sprite(self.keys[key.name], lit, down, look)

    DIM_THROUGH = 0.55                  # a dim lens's colour, of the lit one's

    def dim_sprite(self, key, look):
        """A lens is drawn as lit in a darker colour: its legend is light when
        unlit and dark when lit, so a mix of the two could not be read."""
        key, k = self.keys[key.name], ("dim", key.name, look)
        if key.kind == "lens" and k not in self._sprites:
            p = Painter(self.key_box(key), self.scale, self.narrow)
            self._key(p, dataclasses.replace(key, color=ART._dim(key.color, self.DIM_THROUGH)), look, True)
            self._sprites[k] = p.finish(), p.px
        return super().dim_sprite(key, look)

    def _ink(self, x, y):
        return ART.PRINT

    # -- the body ---------------------------------------------------------------

    def body(self):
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
            self._arts[k] = Art(self.scale * k, self.deck_label)
        return self._arts[k]

    def _centred(self, sprite, cx, cy):
        img, _ = sprite
        return img, (round(cx * self.scale - img.size[0] / 2), round(cy * self.scale - img.size[1] / 2))

    def jog_sprite(self, phase):
        return self._centred(self._nxs2(self.jog[2], Art.JOG[2]).jog_sprite(phase), *self.jog[:2])

    def centre_sprite(self, live):
        if self.face.jog_display:
            return self._centred(self._nxs2(self.jog[2], Art.JOG[2]).centre_sprite(live),
                                 *self.jog[:2])
        # No display in the jog: a flat grey top with a fine mesh over the
        # NXS2 jog's centre.
        cx, cy = self.jog[:2]
        r = Art.JOG_DISPLAY * self.jog[2] / Art.JOG[2]
        p = Painter((cx - r - 1, cy - r - 1, cx + r + 1, cy + r + 1), self.scale, self.narrow)
        p.gradient((cx - r, cy - r, cx + r, cy + r), (75, 75, 77), (59, 59, 61), ellipse=True)
        for rr in range(4, int(r), 3):
            p.circle(cx, cy, rr, outline=(56, 56, 58), width=0.4)
        p.circle(cx, cy, r, outline=(30, 30, 32), width=1.2)
        return p.finish(), p.px

    def jog_display_sprite(self, display):
        return self._centred(self._nxs2(self.jog[2], Art.JOG[2]).jog_display_sprite(display),
                             *self.jog[:2])

    def ring_sprite(self, white, red):
        return self._centred(self._nxs2(self.jog[2], Art.JOG[2]).ring_sprite(white, red), *self.jog[:2])

    def badge_sprite(self, x, y, text, color, lit=True):
        """(image, pixel position) of a badge that is a lamp, lit."""
        col = _colour(color)
        p = Painter((x - 25, y - 13, x + 25, y + 13), self.scale, self.narrow)
        p.glow((x - 19, y - 7, x + 19, y + 7),
               lambda d, c: d.rounded_rectangle(p.b((x - 19, y - 7, x + 19, y + 7)), radius=p.n(2), fill=c), col, 2.0, 0.8)
        self._badge(p, x, y, text, col)
        return p.finish(), p.px

    def select_sprite(self, phase, down):
        return self._centred(self._nxs2(self.face.rotary_radius, Art.SELECT[2]).select_sprite(phase, down),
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

    def level_sprite(self, key, value):
        """A vinyl knob's cap with its pointer at `value` (0-255) of the dial."""
        cx, cy, r = key.circle
        p = Painter((cx - r, cy - r, cx + r, cy + r), self.scale)
        p.dome(cx, cy, r - 4, (20, 20, 22))
        a = math.radians(120 + value * self.KNOB_TURN / 255)
        p.line([(cx, cy), (cx + (r - 4) * math.cos(a), cy + (r - 4) * math.sin(a))],
               (235, 236, 240), 2)
        return p.finish(), p.px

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
        """A rubber key whose edge and legend are in the colour that says
        which deck it stands for: bright while that deck is chosen, else dim."""
        self._k_soft(p, key if lit else dataclasses.replace(key, color=ART._dim(key.color, 0.3)), True, down)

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
        self._k_seek(p, key, lit, down, ink=K.AMBER)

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
        if key.symbol:
            self._symbol(p, key.symbol, *at, key.font * 0.45, ink)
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


def _colour(c):
    """A keys.py colour name, or [r, g, b]."""
    return tuple(c) if isinstance(c, (list, tuple)) else getattr(K, c.upper())


def make_face_art(scale, face, deck_label):
    art_class = F.named(face.art) if face.art else FaceArt
    return art_class(scale, face, deck_label)
