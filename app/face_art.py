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

from PIL import Image, ImageEnhance

import art as ART
import face as F
import layout as L
from art import Painter

LEFT_PLATE = (46, 46, 47)
RIGHT_PLATE = (32, 32, 33)
LOWER_PLATE = (8, 8, 9)
DIM = 0.8                               # how much of its brightness a dark key keeps


class FaceArt(ART.Art):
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
                     dot=color if k.lamp else None)

    def key_sprite(self, key, lit, down, look):
        return super().key_sprite(self.keys[key.name], lit, down, look)

    def _ink(self, x, y):
        return ART.PRINT

    # -- the body ---------------------------------------------------------------

    def body(self, keys_rest=None):
        w, h = self.face.size
        p = Painter((0, 0, w, h), self.scale)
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
        for x, y, text, color in self.face.badges:
            self._badge(p, x, y, text, _colour(color))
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
        p.glow((x0, y0, x0 + 383, y1), lambda d, c: d.polygon(
            [p.p(x0, y0 + 0.62 * (y1 - y0)), p.p(x0 + 293, y0), p.p(x0 + 383, y0), p.p(x0 + 93, y1), p.p(x0, y1)], fill=c),
            (255, 255, 255), 30, 0.05, over=True)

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
        return self._centred(self._nxs2(self.jog[2], L.JOG[2]).centre_sprite(live),
                             *self.jog[:2])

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
        layer = Painter(self.key_box(key), self.scale)
        self._key(layer, key, "inert")
        red, green, blue, alpha = layer.img.split()
        rgb = ImageEnhance.Brightness(Image.merge("RGB", (red, green, blue))).enhance(DIM)
        layer.img = Image.merge("RGBA", (*rgb.split(), alpha))
        offset = ((layer.px[0] - p.px[0]) * ART.SS, (layer.px[1] - p.px[1]) * ART.SS)
        p.img.alpha_composite(layer.img, (round(offset[0]), round(offset[1])))


    # -- the keys of a panel with backlit rubber keys ------------------------------

    def _k_soft(self, p, key, lit, down):
        """A backlit rubber key: dark, its legend and its edge in its light."""
        x0, y0, x1, y1 = key.box
        r = min(3, (y1 - y0) / 4)
        p.rrect((x0 - 1, y0 - 1, x1 + 1, y1 + 2), r + 1, fill=(0, 0, 0))
        p.gradient(key.box, (46, 47, 50) if not down else (20, 20, 22), (16, 16, 18), radius=r)
        self._led_outline(p, (x0 + 0.6, y0 + 0.6, x1 - 0.6, y1 - 0.6), r, key.color, lit, 1.2)
        self._legend(p, key, (x0 + x1) / 2, (y0 + y1) / 2 + (0.6 if down else 0), lit)

    def _k_button(self, p, key, lit, down):
        """A round backlit rubber key: a lit ring round a dark top."""
        cx, cy, r = key.circle
        p.circle(cx, cy, r + 2, fill=(2, 2, 3))
        if lit:
            p.glow((cx - r, cy - r, cx + r, cy + r), lambda d, c: d.ellipse(p.c(cx, cy, r + 1), fill=c),
                   key.color, 3, 0.8)
        p.circle(cx, cy, r + 0.8, fill=ART._mix(key.color, (255, 255, 255), 0.2) if lit else ART._dim(key.color, 0.45))
        p.circle(cx, cy, r - 1.2, fill=(4, 4, 5))
        p.dome(cx, cy, r - 1.8, (10, 10, 11) if down else (26, 26, 28))
        self._legend(p, key, cx, cy, lit)

    def _legend(self, p, key, cx, cy, lit):
        ink = (255, 255, 255) if lit else (214, 216, 220)
        if key.symbol:
            self._symbol(p, key.symbol, cx, cy, key.font * 0.45, ink)
        else:
            p.text(cx, cy, key.label, key.font, ink, bold=True)

    def _k_rubber(self, p, key, lit, down):
        """A performance pad: translucent rubber over its LED, the colour
        faint through it while the pad is dark."""
        x0, y0, x1, y1 = key.box
        r = (x1 - x0) * 0.08
        p.rrect((x0 - 2, y0 - 2, x1 + 2, y1 + 3), r + 2, fill=(2, 2, 3))
        if lit:
            p.glow(key.box, lambda d, c: d.rounded_rectangle(p.b(key.box), radius=p.n(r), fill=c), key.color, 6, 0.9)
            p.gradient(key.box, ART._mix(key.color, (255, 255, 255), 0.45), key.color, radius=r)
        else:
            p.gradient(key.box, (38, 38, 41) if not down else (18, 18, 20), (17, 17, 19), radius=r)
            p.rrect((x0 + 1.5, y0 + 1.5, x1 - 1.5, y1 - 1.5), r, outline=ART._dim(key.color, 0.5), width=1.6)
        sheen = (x0 + 3, y0 + 2, x1 - 3, y0 + (y1 - y0) * 0.35)
        p.glow(key.box, lambda d, c: d.rounded_rectangle(p.b(sheen), radius=p.n(r), fill=c),
               (255, 255, 255), (y1 - y0) * 0.12, 0.10, over=True)
        if key.label:
            p.text((x0 + x1) / 2, (y0 + y1) / 2, key.label, key.font, (20, 20, 22) if lit else (150, 154, 160),
                   bold=True)


def _colour(c):
    """A layout.py colour name, or [r, g, b]."""
    return tuple(c) if isinstance(c, (list, tuple)) else getattr(L, c.upper())


# The console's plates: base colour, the light's peak over it, brushed.
MATERIALS = {
    "matte": ((18, 18, 19), 26, False),
    "gunmetal": ((36, 37, 39), 30, False),
    "brushed": ((11, 11, 12), 64, True),
}


class ConsoleArt(FaceArt):
    """A console face (face.Console): its plates under one light from the top
    left, the screen in a gloss bezel, the print, and each control by its
    shape; the keys, the jogs and the encoders as a one-deck face draws them,
    the knobs and faders as a mixer's."""

    KNOB_SWEEP = 300                    # degrees from a knob's 0 to its full turn
    KNOB_STEPS = 49                     # odd, so a centred knob points straight up

    def __init__(self, scale, face, looks):
        ART.Art.__init__(self, scale, "")
        self.face = face
        self.looks = looks              # control name -> controls.look_for's look
        self.size = (round(face.size[0] * scale), round(face.size[1] * scale))
        self.keys = {c.name: self._layout_key(c) for c in face.controls
                     if c.shape in (F.Shape.RECT, F.Shape.CIRCLE)}
        self._arts = {}
        w, h = face.size
        self.light = (w * 0.3, -h * 0.3, w * 0.7, h * 1.2)

    def body(self):
        """The face at rest, kept on disk with the NXS2's reference images: a
        console's plates take seconds to light at a Retina scale."""
        with open(__file__, "rb") as fh:
            h = hashlib.sha1(fh.read())
        h.update(repr((self.scale, self.face, sorted(self.looks.items()))).encode())
        return ART._stored("console-" + h.hexdigest()[:16], self._body)

    def _body(self):
        f = self.face
        w, h = f.size
        p = Painter((0, 0, w, h), self.scale)
        p.rrect((0, 0, w, h), 10, fill=(4, 4, 5))
        for box, material, radius in f.plates:
            self._plate(p, box, material, radius)
        ART.bezel(p, f.screen, f.bezel)
        for box in f.recesses:
            self._recess(p, box)
        for box, title, size in f.sections:
            self._section(p, box, title, size)
        for m in f.meters:
            self._meter(p, m)
        for led in f.leds:
            self._status_led(p, led, led.rest)
        for box in f.ports:
            self._socket(p, box)
        for box in f.strips:
            self._strip(p, box)
        for x, y, text, size, style in f.printed:
            p.text(x, y, text, size, ART.PRINT_DIM if "dim" in style else ART.PRINT, bold="bold" in style)
        if f.name:
            x, y, size = f.name
            p.text(x, y, f.title, size, (196, 198, 204), bold=True)
        for pts in f.rules:
            p.line(pts, ART.PRINT_DIM, 1)
        for x, y, text, size in f.pills:
            self._pill(p, x, y, text, size)
        for x, y, text, size in f.frames:
            self._frame(p, x, y, text, size)
        for c in f.controls:
            self._fixed(p, c, self.looks[c.name] == "inert")
        for c in f.parts:
            self._fixed(p, c, True)
        img = p.finish()
        for c in f.parts:
            sprite = self._resting(c)
            if sprite:
                img.alpha_composite(*sprite)
        return img.convert("RGB")

    def _plate(self, p, box, material, radius):
        x0, y0, x1, y1 = box
        p.rrect((x0 - 1.5, y0 - 1.5, x1 + 1.5, y1 + 3), radius + 1.5, fill=(1, 1, 2))
        if material == "gloss":
            p.gradient(box, (26, 26, 28), ART.GLOSS, radius=radius)
            reach = (y1 - y0) * 0.9
            p.glow(box, lambda d, c: d.polygon([p.p(x0, y1), p.p(x0, y0), p.p(x0 + reach, y0),
                                                p.p(x0 + reach * 0.35, y1)], fill=c),
                   (255, 255, 255), 30, 0.05, over=True)
        else:
            base, peak, brushed = MATERIALS[material]
            p.lit(box, base, peak, self.light, radius=radius, brushed=brushed)
        # Its top edge catches the light.
        p.line([(x0 + radius, y0 + 0.8), (x1 - radius, y0 + 0.8)], (74, 76, 80), 0.8)

    def _section(self, p, box, title, size):
        """A printed outline with its title in a gap in the top line."""
        x0, y0, x1, y1 = box
        if not title:
            p.line([(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)], ART.PRINT_DIM, 1)
            return
        half = ART.text_width(title, p.n(size), True) / p.k / 2 + 5
        cx = (x0 + x1) / 2
        p.line([(cx - half, y0), (x0, y0), (x0, y1), (x1, y1), (x1, y0), (cx + half, y0)], ART.PRINT_DIM, 1)
        p.text(cx, y0, title, size, ART.PRINT, bold=True)

    @staticmethod
    def _segments(m):
        """A meter's LEDs from the 0 end: (box, colour), green, then orange,
        red at the top."""
        x0, y0, x1, y1 = m.box
        n = m.segments
        upright = y1 - y0 > x1 - x0
        step = ((y1 - y0) if upright else (x1 - x0)) / n
        for i in range(n):
            share = i / max(1, n - 1)
            color = L.RED if share > 0.86 else L.ORANGE if share > 0.62 else L.GREEN
            if upright:
                yield (x0 + 0.4, y1 - (i + 1) * step + 0.8, x1 - 0.4, y1 - i * step - 0.8), color
            else:
                yield (x0 + i * step + 0.8, y0 + 0.4, x0 + (i + 1) * step - 0.8, y1 - 0.4), color

    def _meter(self, p, m):
        """A level meter, unlit."""
        x0, y0, x1, y1 = m.box
        p.rrect((x0 - 1, y0 - 1, x1 + 1, y1 + 1), 1, fill=(3, 3, 4), outline=(40, 41, 44), width=0.6)
        for seg, color in self._segments(m):
            p.rrect(seg, 0.4, fill=ART._dim(color, 0.16))

    def meter_sprite(self, m, share):
        """(image, pixel position) of a meter's lit LEDs, `share` of full scale."""
        lit = round(max(0.0, min(1.0, share)) * m.segments)
        k = ("meter", m.box, lit)
        if k not in self._sprites:
            x0, y0, x1, y1 = m.box
            p = Painter((x0 - 2, y0 - 2, x1 + 2, y1 + 2), self.scale)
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
            return cx - r - 4, cy - r - 4, cx + r + 4, cy + r + 4
        x0, y0, x1, y1 = led.at
        return x0 - 4, y0 - 4, x1 + 4, y1 + 4

    def _status_led(self, p, led, level):
        """A status light at an off/dim/lit level, in its colour."""
        color = _colour(led.color)
        face = (ART._dim(color, 0.22), ART._dim(color, 0.6), ART._mix(color, (255, 255, 255), 0.3))[level]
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
            p = Painter(self._led_box(led), self.scale)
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
            key = dataclasses.replace(self.keys[c.name], color=rgb if any(rgb) else _colour(c.color or "white"))
            p = Painter(self.key_box(key), self.scale)
            self._key(p, key, "live", any(rgb), down)
            self._sprites[k] = (p.finish(), p.px)
        return self._sprites[k]

    def _fixed(self, p, c, inert):
        """The part of a control that does not move, into the body."""
        drawer = {F.Shape.FADER: self._fader_slot, F.Shape.KNOB: self._knob_scale,
                  F.Shape.JOG: self._jog_well, F.Shape.ENCODER: self._encoder_well}.get(c.shape)
        if drawer:
            drawer(p, c)
        else:
            self._fixed_key(p, c, inert)

    def _encoder_well(self, p, c):
        cx, cy, r = c.at
        p.circle(cx, cy, r + 9, fill=(6, 6, 7), outline=(58, 60, 64), width=1)

    def _fixed_key(self, p, c, inert):
        key = self.keys[c.name] if c.action else self._layout_key(c)
        if inert:
            self._dark_key(p, key)
        else:
            self._key(p, key, "live")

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
        """The jog's surround: a dark well and its ring of light ports."""
        cx, cy, r = c.at
        p.circle(cx, cy, r + 4, fill=(2, 2, 3))
        p.circle(cx, cy, r, fill=(12, 12, 13), outline=(84, 86, 92), width=1)
        for i in range(60):
            a = math.radians(i * 6)
            p.circle(cx + (r - 5) * math.cos(a), cy + (r - 5) * math.sin(a), 1.4, fill=(30, 31, 34))

    # -- knobs ------------------------------------------------------------------------

    def _knob_angle(self, share):
        return math.radians(90 + (360 - self.KNOB_SWEEP) / 2 + share * self.KNOB_SWEEP)

    def _knob_scale(self, p, c):
        cx, cy, r = c.at
        for i in range(11):
            a = self._knob_angle(i / 10)
            big = i in (0, 5, 10)
            p.circle(cx + (r + 4) * math.cos(a), cy + (r + 4) * math.sin(a), 1.3 if big else 0.8,
                     fill=ART.PRINT if big else ART.PRINT_DIM)

    def knob_sprite(self, c, pos):
        """(image, pixel position) of a knob turned to `pos` of its sweep."""
        step = round(pos * (self.KNOB_STEPS - 1))
        k = ("knob", c.at[2], c.kind, step)
        if k not in self._sprites:
            r = c.at[2]
            p = Painter((-r - 4, -r - 4, r + 4, r + 4), self.scale)
            self._knob_cap(p, r, self._knob_angle(step / (self.KNOB_STEPS - 1)), c.kind == "color")
            self._sprites[k] = p.finish()
        return self._placed(self._sprites[k], c.at[0], c.at[1])

    def _knob_cap(self, p, r, a, silver):
        """A mixer knob: a knurled rubber skirt, a smooth top (spun metal on a
        large one) and the white line it points with."""
        p.circle(0, 1.5, r + 1, fill=(0, 0, 0, 150))
        p.circle(0, 0, r, fill=(5, 5, 6))
        p.gradient((-r + 0.6, -r + 0.6, r - 0.6, r - 0.6), (64, 65, 69), (20, 20, 22), ellipse=True)
        for i in range(40):
            b = a + math.radians(i * 9)
            p.line([(r * 0.8 * math.cos(b), r * 0.8 * math.sin(b)), (r * 0.97 * math.cos(b), r * 0.97 * math.sin(b))],
                   (8, 8, 9), 0.8)
        top = r * 0.68
        p.circle(0, 0, top + 0.8, fill=(6, 6, 7))
        if silver:
            p.chrome(0, 0, top, tint=self.DARK_CHROME, lobes=3, spin=math.degrees(a))
        else:
            p.dome(0, 0, top, (30, 30, 33))
        tip = (r * 0.96 * math.cos(a), r * 0.96 * math.sin(a))
        p.line([(r * 0.12 * math.cos(a), r * 0.12 * math.sin(a)), tip], (246, 246, 250), max(1.2, r * 0.1))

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
        across = c.cap[0] / 2
        level = abs(x1 - x0) > abs(y1 - y0)
        for i in range(c.ticks):
            share = i / (c.ticks - 1)
            x, y = x0 + (x1 - x0) * share, y0 + (y1 - y0) * share
            if level:
                p.line([(x, y - across - 4), (x, y + across + 4)], ART.PRINT_DIM, 0.9)
            else:
                p.line([(x - across - 4, y), (x + across + 4, y)], ART.PRINT_DIM, 0.9)
            if i < len(c.numbers):
                at = (x, y - across - 10) if level else (x - across - 10, y)
                p.text(*at, c.numbers[i], 6, ART.PRINT)
        reach = c.cap[1] / 2
        lx0, lx1 = sorted((x0, x1))
        ly0, ly1 = sorted((y0, y1))
        slot = (lx0 - reach, ly0 - 2.2, lx1 + reach, ly1 + 2.2) if level else (lx0 - 2.2, ly0 - reach, lx1 + 2.2, ly1 + reach)
        p.rrect((slot[0] - 1.2, slot[1] - 1.2, slot[2] + 1.2, slot[3] + 1.2), 3.4, fill=(46, 47, 50))
        p.rrect(slot, 2.2, fill=(0, 0, 0))

    def _pitch_plate(self, p, c):
        """A long thin tempo slider: a plate just wider than its cap, a narrow
        slot and its ticks to the left, the centre one longer."""
        x, top, _, bottom = c.at
        top, bottom = min(top, bottom), max(top, bottom)
        half, reach = c.cap[0] / 2 + 5, c.cap[1] / 2 + 4
        p.rrect((x - half - 1, top - reach - 1, x + half + 1, bottom + reach + 2), 5, fill=(2, 2, 3))
        p.gradient((x - half, top - reach, x + half, bottom + reach), (30, 31, 33), (14, 14, 15), radius=4)
        p.rrect((x - half, top - reach, x + half, bottom + reach), 4, outline=(64, 66, 70), width=1)
        p.rrect((x - 3.4, top - reach + 3, x + 3.4, bottom + reach - 3), 3, fill=(46, 47, 50))
        p.rrect((x - 2.2, top - reach + 4, x + 2.2, bottom + reach - 4), 2.2, fill=(0, 0, 0))
        n = max(c.ticks, 2)
        for i in range(n):
            y = top + i * (bottom - top) / (n - 1)
            mid = i == (n - 1) / 2
            p.line([(x - half - (12 if mid else 9), y), (x - half - 4, y)], ART.PRINT if mid else ART.PRINT_DIM,
                   1.2 if mid else 0.9)

    def cap_sprite(self, c, pos):
        """(image, pixel position) of a fader's cap at `pos` of its travel."""
        x0, y0, x1, y1 = c.at
        cx, cy = x0 + (x1 - x0) * pos, y0 + (y1 - y0) * pos
        if c.kind == "tempo":
            return self._placed(self._nxs2(c.cap[1], self.SLIDER_CAP[1]).slider_cap(), cx, cy)
        across, along = c.cap
        level = abs(x1 - x0) > abs(y1 - y0)
        w, h = (along, across) if level else (across, along)
        k = ("cap", w, h)
        if k not in self._sprites:
            p = Painter((-w / 2 - 3, -h / 2 - 3, w / 2 + 3, h / 2 + 3), self.scale)
            p.rrect((-w / 2, -h / 2 + 1.5, w / 2, h / 2 + 2), 2, fill=(0, 0, 0, 150))
            p.rrect((-w / 2, -h / 2, w / 2, h / 2), 2, fill=(4, 4, 5))
            p.gradient((-w / 2 + 0.8, -h / 2 + 0.8, w / 2 - 0.8, h / 2 - 0.8), (96, 98, 103), (30, 31, 34), radius=1.5)
            for t in (-0.34, -0.2, 0.2, 0.34):
                if level:
                    p.line([(w * t, -h / 2 + 1.5), (w * t, h / 2 - 1.5)], (22, 22, 24), 0.9)
                else:
                    p.line([(-w / 2 + 1.5, h * t), (w / 2 - 1.5, h * t)], (22, 22, 24), 0.9)
            if level:
                p.line([(0, -h / 2 + 1), (0, h / 2 - 1)], (245, 246, 250), 1.4)
            else:
                p.line([(-w / 2 + 1, 0), (w / 2 - 1, 0)], (245, 246, 250), 1.4)
            self._sprites[k] = p.finish()
        return self._placed(self._sprites[k], cx, cy)

    def _placed(self, img, cx, cy):
        return img, (round(cx * self.scale - img.size[0] / 2), round(cy * self.scale - img.size[1] / 2))

    RING = {"white": (2, 0), "red": (0, 2)}     # levels of the NXS2's ring light, 0-3

    def platter_sprite(self, c, phase):
        cx, cy, r = self._platter(c)
        art = self._nxs2(r, L.JOG[2])
        if c.display == "screen":
            # The on-jog LCD glass sits in the platter, so the screen is there
            # at rest and never an empty well; its position ring sweeps and its
            # ring light blink over it as their own live layers.
            k = ("screen platter", c.at, int(phase) % self.JOG_PHASES)
            if k not in self._sprites:
                jog, _ = art.jog_sprite(phase)
                base, _ = self._jog_screen_base(c)
                img = jog.copy()
                img.alpha_composite(base, ((jog.width - base.width) // 2,
                                           (jog.height - base.height) // 2))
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
    SCREEN_SWEEP = (120, 205, 255)       # the LCD position ring's lit arc

    def ring_light_sprite(self, c, white):
        """(image, pixel position) of a jog's outer ring light at a white level
        0-3, centred on the platter: a screen jog draws its ring on its own so
        it can flash."""
        cx, cy, _ = c.at
        r = c.at[2] - 10
        ring, _ = self._nxs2(r, L.JOG[2]).ring_sprite(white, 0)
        return self._placed(ring, cx, cy)

    def jog_display_sprite(self, c, turns):
        """(image, pixel position) of a jog's centre display, lit, its position
        `turns` of the way round: a colour LCD on a `"screen"` jog, else the
        NXS2's tick disc with the pointer's gap and red marks drawn in."""
        if c.display == "screen":
            return self._jog_screen(c, turns)
        step = round(turns * self.JOG_POINTER_STEPS) % self.JOG_POINTER_STEPS
        k = ("jog display", c.at, step)
        if k not in self._sprites:
            cx, cy, r = self._platter(c)
            art = self._nxs2(r, L.JOG[2])
            base, _ = art.centre_sprite(True)
            scale = r / L.JOG[2]
            radius = (L.JOG_DISPLAY - 2) * scale
            r_in, r_out = (v * scale for v in ART.Art.CENTRE_R)
            p = Painter((cx - radius, cy - radius, cx + radius, cy + radius), self.scale)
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

    def _screen_box(self, c):
        """The LCD's radius in units and the painter box over the platter's
        display window."""
        cx, cy, r = self._platter(c)
        radius = (L.JOG_DISPLAY - 2) * r / L.JOG[2]
        return cx, cy, radius, (cx - radius, cy - radius, cx + radius, cy + radius)

    def _jog_screen_base(self, c):
        """The still part of a screen jog's on-jog display: the dark glass, the
        dim full track the position arc sweeps on, and the centred artwork tile
        the real unit shows a loaded track's art in (a glossy dark disc here)."""
        k = ("jog screen base", c.at)
        if k not in self._sprites:
            cx, cy, radius, box = self._screen_box(c)
            p = Painter(box, self.scale)
            p.circle(cx, cy, radius, fill=(4, 6, 11))
            p.circle(cx, cy, radius * 0.86, outline=(40, 46, 68), width=1.6)
            ar = radius * 0.6
            p.gradient((cx - ar, cy - ar, cx + ar, cy + ar), (44, 50, 72), (12, 15, 26), ellipse=True)
            p.circle(cx, cy, ar, outline=(74, 82, 110), width=1)
            p.glow((cx - ar, cy - ar, cx + ar, cy + ar),
                   lambda d, col: d.pieslice(p.c(cx, cy, ar - 2), 200, 320, fill=col),
                   (255, 255, 255), ar * 0.3, 0.12, over=True)
            self._sprites[k] = (p.finish(), p.px)
        return self._sprites[k]

    def _jog_screen(self, c, turns):
        """The LCD with its position ring swept `turns` of the way round from
        the top, over the still base: the XDJ-AZ's jog screen."""
        step = round(turns * self.JOG_POINTER_STEPS) % self.JOG_POINTER_STEPS
        k = ("jog screen", c.at, step)
        if k not in self._sprites:
            base, px = self._jog_screen_base(c)
            cx, cy, radius, box = self._screen_box(c)
            tr = radius * 0.86
            p = Painter(box, self.scale)
            sweep = step * 360 / self.JOG_POINTER_STEPS
            if sweep:
                p.d.arc(p.c(cx, cy, tr), -90, -90 + sweep, fill=self.SCREEN_SWEEP, width=p.w(2.6))
            a = math.radians(-90 + sweep)
            p.circle(cx + tr * math.cos(a), cy + tr * math.sin(a), 2.4, fill=(236, 246, 255))
            img = base.copy()
            img.alpha_composite(p.finish())
            self._sprites[k] = (img, px)
        return self._sprites[k]

    def encoder_sprite(self, c, phase, down):
        cx, cy, r = c.at
        return self._centred(self._nxs2(r, L.SELECT[2]).select_sprite(phase, down), cx, cy)


def make_face_art(scale, face, deck_label):
    art_class = F.named(face.art) if face.art else FaceArt
    return art_class(scale, face, deck_label)
