# SPDX-License-Identifier: GPL-2.0-or-later
"""The CDJ-850's silver chassis, its jog display and its vinyl speed knob.

app/faces/cdj850.json names this class in its `art`; everything not drawn here
is FaceArt's.
"""

import math

from PIL import Image, ImageChops

import art as ART
from art import Painter
from cdj850_panel import CUE_SEGMENTS, JOG_FRAMES
from face_art import FaceArt


class CDJ850Art(FaceArt):
    """Silver CDJ-850 chassis and its model-specific moving parts."""

    INK = (27, 28, 29)
    JOG_DIMPLES = 24
    JOG_PHASES = 15

    def __init__(self, scale, face, deck_label):
        super().__init__(scale, face, deck_label)
        self.SLIDER_CAP = face.slider[3:]

    def _key(self, p, key, look, lit=False, down=False):
        if key.lamp:
            getattr(self, "_k_" + key.kind)(p, key, lit, down)
        else:
            super()._key(p, key, look, lit, down)

    def _ink(self, x, y):
        x0, y0, x1, y1 = self.face.panel
        return ART.PRINT if x0 < x < x1 and y0 < y < y1 else self.INK

    def _plates(self, p):
        w, h = self.face.size
        x0, y0, x1, _ = self.face.panel
        foot = h - 8

        def silver_wings(width, height):
            base = p._ramp(width, height, (199, 200, 204), (148, 150, 155))
            grain = Image.effect_noise((width, height), 18).convert("RGB")
            return ImageChops.add(base, grain, offset=-128).convert("RGBA")

        p.gradient((0, y0 + 13, w, h), (215, 216, 220), (113, 115, 118), radius=22)
        p._paste(silver_wings, (2, y0 + 15, w - 2, h - 3), radius=20)
        # The centre plate is a separate, brighter sheet between the textured wings.
        p.lit((x0, y0 + 8, x1, h - 52), (172, 174, 181), 69, (x0 + 95, 245, 450, 540))
        p.line([(x0, y0 + 14), (x0, h - 52), (x1, h - 52), (x1, y0 + 14)],
               (103, 106, 112), 1.3)
        # Recessed front edge between the two feet.
        front = [(3, foot), (w * 0.202, foot), (w * 0.213, h - 21), (w * 0.228, h - 24),
                 (w * 0.770, h - 24), (w * 0.786, h - 21), (w * 0.797, foot), (w - 3, foot)]
        p.d.polygon([p.p(*point) for point in (*front, (w, h + 1), (0, h + 1))], fill=(13, 14, 16))
        p.line(front, (90, 91, 96), 2)

    def _panel(self, p):
        x0, y0, x1, y1 = self.face.panel
        p.gradient(self.face.panel, (213, 214, 219), (121, 124, 130), radius=5)
        p.gradient((x0 + 6, y0 + 5, x1 - 6, y1 - 10), (21, 22, 23), (8, 9, 10), radius=2)
        p.line([(x0 + 6, y0 + 6), (x1 - 6, y0 + 6)], (61, 62, 65), 1)
        p.gradient((x0 + 1, y1 - 10, x1 - 1, y1), (60, 61, 64), (216, 217, 221))
        p.rrect(self.face.lcd, 1, fill=(6, 11, 16))
        bx, by, _, _ = self.face.key_named("BACK").rect
        p.line([(bx + 4, by - 19), (bx + 12, by - 19), (bx + 13.5, by - 21),
                (bx + 12, by - 23), (bx + 5, by - 23), (bx + 8, by - 26)],
               ART.PRINT, 1.3)
        p.line([(bx + 5, by - 23), (bx + 8, by - 20)], ART.PRINT, 1.3)
        p.text(x1 - 27, y1 - 21, "MP3 / AAC / WAV / AIFF", 11, ART.PRINT, anchor="rm", bold=True)

    def _usb(self, p, box):
        x0, y0, x1, y1 = box
        cx = (x0 + x1) / 2
        p.rrect((x0 - 2, y0 - 1, x1 + 2, y1 + 2), 6, fill=(221, 222, 225), outline=(100, 102, 108), width=1)
        p.gradient((x0, y0, x1, y1 - 3), (9, 10, 11), (66, 67, 70), radius=5)
        p.d.arc(p.b((cx - 15, y1 - 19, cx + 15, y1 + 7)), 190, 350,
                fill=(19, 20, 21), width=p.w(2))

    def _standby(self, p):
        x, y = self.face.standby
        ix, iy = x + self.face.standby_icon[0], y + self.face.standby_icon[1]
        p.d.arc(p.c(ix, iy, 5.7), 299, 241, fill=self.INK, width=p.w(1.2))
        p.line([(ix, iy - 7), (ix, iy)], self.INK, 1.2)

    def _pill(self, p, x, y, text):
        tw = ART.text_width(text, p.n(7.5), True) / p.k
        p.rrect((x - tw / 2 - 4, y - 5.5, x + tw / 2 + 4, y + 5.5), 2, fill=(34, 35, 37))
        p.text(x, y, text, 7.5, ART.PRINT, bold=True)

    def _frame(self, p, x, y, text):
        tw = ART.text_width(text, p.n(7.5), True) / p.k
        p.rrect((x - tw / 2 - 4, y - 5.5, x + tw / 2 + 4, y + 5.5), 2, outline=self.INK, width=1)
        p.text(x, y, text, 7.5, self.INK, bold=True)

    def _names(self, p):
        w, h = self.face.size
        p.text(self.face.jog[0], h - 77, self.deck_label, 13, (72, 75, 81), bold=True)
        p.text(w - 129, h - 35, "MULTI PLAYER", 8, self.INK, anchor="rm")
        p.text(w - 16, h - 34, self.face.title, 18, self.INK, anchor="rm")

    def _jog_surround(self, p, jog):
        cx, cy, _ = jog
        r = self.face.jog[2]
        p.circle(cx, cy, r, fill=(32, 33, 34))
        p.gradient((cx - r + 2, cy - r + 2, cx + r - 2, cy + r - 2),
                   (154, 156, 160), (116, 118, 122), ellipse=True)
        for a0, a1, tip, base in ((124, 141, 120, 125), (39, 56, 60, 55)):
            radius = r + 12
            p.d.arc(p.c(cx, cy, radius), a0, a1, fill=self.INK, width=p.w(1.3))
            pts = [(radius, tip), (radius - 3, base), (radius + 3, base)]
            p.d.polygon([p.p(cx + rr * math.cos(math.radians(a)), cy + rr * math.sin(math.radians(a)))
                         for rr, a in pts], fill=self.INK)

    def jog_box(self):
        cx, cy, r = self.jog
        return (cx - r - 2, cy - r - 2, cx + r + 2, cy + r + 2)

    jog_sprite = ART.Art.jog_sprite

    def _jog(self, phase):
        cx, cy, r = self.jog
        top = self.face.platter_radius
        p = Painter(self.jog_box(), self.scale)
        p.gradient((cx - r, cy - r, cx + r, cy + r), (79, 79, 79), (56, 56, 57), ellipse=True)
        p.circle(cx, cy, r, outline=(23, 24, 25), width=2)
        rim = (r + top) / 2
        for i in range(self.JOG_DIMPLES):
            a = math.radians(i * self.JOG_PHASES + phase - 90)
            self._bump(p, cx + rim * math.cos(a), cy + rim * math.sin(a), a, 16, 25)
        p.circle(cx, cy, top + 4, fill=(17, 18, 19))
        p.circle(cx, cy, top + 2.5, fill=(91, 92, 94))
        p.gradient((cx - top, cy - top, cx + top, cy + top), (98, 99, 99), (63, 64, 64), ellipse=True)
        return p.finish(), p.px

    def centre_sprite(self, live):
        # The JOG FL is a separate display. Draw its glass and unlit segments.
        k = ("jog_glass",)
        if k not in self._sprites:
            cx, cy, _ = self.jog
            r = self.face.platter_radius * 0.47
            p = Painter((cx - r - 2, cy - r - 2, cx + r + 2, cy + r + 2), self.scale)
            p.gradient((cx - r, cy - r, cx + r, cy + r), (18, 19, 19), (35, 36, 36), ellipse=True)
            p.circle(cx, cy, r, outline=(17, 18, 18), width=1.5)
            p.d.arc(p.c(cx, cy, r - 1.8), 215, 300, fill=(109, 110, 110), width=p.w(1))
            fl = r * 0.58
            for count, inner, outer in ((JOG_FRAMES, 0.60, 1.0), (CUE_SEGMENTS, 0.40, 0.58)):
                for i in range(count):
                    self._jog_tick(p, cx, cy, fl, i / count, inner, outer, (44, 45, 45), 0.7)
            p.circle(cx, cy, fl * 0.25, fill=(12, 13, 14), outline=(49, 52, 55), width=1)
            self._sprites[k] = (p.finish(), p.px)
        return self._sprites[k]

    @staticmethod
    def _jog_tick(p, cx, cy, r, turn, inner, outer, color, width):
        angle = math.tau * turn - math.pi / 2
        dx, dy = math.cos(angle) * r, math.sin(angle) * r
        p.line([(cx + dx * inner, cy + dy * inner), (cx + dx * outer, cy + dy * outer)],
               color, width)

    def jog_display_sprite(self, display):
        cx, cy, _ = self.jog
        r = self.face.platter_radius * 0.47 * 0.58
        p = Painter((cx - r - 2, cy - r - 2, cx + r + 2, cy + r + 2), self.scale)
        white = (237, 239, 235)
        if display.position is not None:
            # Leave a short moving gap in the outer operation ring.
            for i in range(1, JOG_FRAMES - 5):
                turn = (display.position + i) / JOG_FRAMES
                self._jog_tick(p, cx, cy, r, turn, 0.60, 1.0, white, 1.25)
        if display.cue is not None:
            self._jog_tick(p, cx, cy, r, display.cue / CUE_SEGMENTS,
                           0.40, 0.58, (255, 61, 49), 2.6)
        if display.audio_memory:
            for a in range(0, 360, 90):
                p.d.arc(p.c(cx, cy, r * 0.34), a + 2, a + 88, fill=white, width=p.w(1.6))
        if display.touch:
            for a in range(0, 360, 45):
                p.d.arc(p.c(cx, cy, r * 0.27), a + 3, a + 42, fill=white, width=p.w(1.8))
        if display.vinyl:
            p.circle(cx, cy, r * 0.235, fill=(49, 101, 157))
            p.text(cx, cy, "Vinyl", r * 0.17, (237, 244, 251), bold=True)
        return p.finish(), p.px

    def select_sprite(self, phase, down):
        phase = int(phase) % 12
        k = ("select", phase, down)
        if k not in self._sprites:
            cx, cy = self.face.rotary
            r = self.face.rotary_radius
            p = Painter((cx - r - 3, cy - r - 3, cx + r + 3, cy + r + 3), self.scale)
            p.circle(cx, cy, r, fill=(14, 14, 15))
            p.chrome(cx, cy, r - 1, tint=(-100, -100, -97), spin=6)
            p.circle(cx, cy, r * 0.69, fill=(5, 5, 6))
            p.chrome(cx, cy, r * (0.52 if down else 0.56), tint=(-91, -91, -89), lobes=3, spin=phase * 10)
            self._sprites[k] = (p.finish(), p.px)
        return self._sprites[k]

    def _slider_face(self, p):
        x, top, bottom = self.face.slider[:3]
        x0, x1 = x - 32, x + 32
        y0, y1 = top - 38, bottom + 37
        p.gradient((x0, y0, x1, y1), (69, 70, 72), (42, 43, 45), radius=7)
        p.rrect((x0, y0, x1, y1), 7, outline=(39, 40, 42), width=1.5)
        for i in range(61):
            y = top + i * (bottom - top) / 60
            mark = (180, 181, 184) if i % 5 == 0 else (123, 125, 128)
            p.line([(x0 + 5, y), (x1 - 5, y)], mark, 0.8)
            if i % 2 == 0:
                p.circle(x0 - 8, y, 0.85, fill=self.INK)
        p.rrect((x - 6, top - 12, x + 6, bottom + 10), 1, fill=(8, 8, 9))
        p.text(x, y1 - 15, "TEMPO", 9, ART.PRINT)

    def slider_cap(self):
        k = ("cap",)
        if k not in self._sprites:
            w, h = self.SLIDER_CAP
            mid = 4 + h / 2
            p = Painter((0, 0, w + 8, h + 8), self.scale)
            p.rrect((2, 5, w + 6, h + 8), 5, fill=(12, 13, 15, 170))
            p.gradient((4, 4, w + 4, h + 4), (224, 226, 231), (136, 138, 145), radius=5)
            p.gradient((6, mid - 13, w + 2, mid - 2), (140, 142, 150), (226, 228, 232), radius=2)
            p.gradient((6, mid + 3, w + 2, mid + 15), (183, 185, 192), (109, 111, 118), radius=2)
            p.line([(7, mid), (w + 1, mid)], (15, 16, 17), 2.4)
            p.line([(8, h + 1), (w, h + 1)], (232, 233, 236), 1.4)
            self._sprites[k] = (p.finish(), None)
        return self._sprites[k][0]

    def _knob(self, p, style, cx, cy, r):
        for i in range(9):
            a = math.radians(150 + i * 30)
            p.line([(cx + (r - 1) * math.cos(a), cy + (r - 1) * math.sin(a)),
                    (cx + (r + 5) * math.cos(a), cy + (r + 5) * math.sin(a))], self.INK, 1.2)
        p.circle(cx, cy, r, fill=(22, 22, 24))
        self._vinyl_speed_cap(p, cx, cy, r, 0)

    def _vinyl_speed_cap(self, p, cx, cy, r, value):
        p.gradient((cx - r + 2, cy - r + 2, cx + r - 2, cy + r - 2),
                   (83, 84, 86), (44, 45, 47), ellipse=True)
        a = math.radians(150 + value * 240 / 255)
        dx, dy = math.cos(a), math.sin(a)
        p.line([(cx + dx * (r - 4), cy + dy * (r - 4)), (cx + dx * 3, cy + dy * 3)],
               (233, 234, 235), 2.6)

    def level_sprite(self, key, value):
        cx, cy, r = key.circle
        p = Painter((cx - r, cy - r, cx + r, cy + r), self.scale)
        self._vinyl_speed_cap(p, cx, cy, r, value)
        return p.finish(), p.px

    def _k_src(self, p, key, lit, down):
        super()._k_src(p, key, lit, down)
        dim = 0.24 if key.lamp else 0.75
        p.rrect(key.box, 3, outline=key.color if lit else ART._dim(key.color, dim), width=2.4)

    _k_top = _k_src

    def _k_led(self, p, key, lit, down):
        if key.circle:
            self._led(p, *key.circle, key.color, lit)
        else:
            if lit:
                p.glow(key.box, lambda d, color: d.rectangle(p.b(key.box), fill=color),
                       key.color, 2.3, 0.65)
            p.rrect(key.box, 1, fill=key.color if lit else ART._dim(key.color, 0.30))

    def _k_arc(self, p, key, lit, down):
        super()._k_arc(p, key, lit, down)
        p.rrect(key.box, 12, outline=(190, 192, 196), width=1.6)

    def _k_chrome(self, p, key, lit, down):
        cx, cy, r = key.circle
        p.circle(cx, cy, r + 2, fill=(61, 63, 67), outline=(207, 209, 212), width=1.2)
        p.circle(cx, cy, r, fill=(12, 13, 14))
        if key.symbol == "eject":
            p.dome(cx, cy, r - 3)
            color = key.color if lit else ART._dim(key.color, 0.72)
        else:
            p.chrome(cx, cy, r - 3, lobes=2, spin=10 if down else 0)
            color = (20, 21, 22)
        self._symbol(p, key.symbol, cx, cy, r * 0.36, color)

    def _k_big(self, p, key, lit, down):
        cx, cy, r = key.circle
        p.circle(cx, cy, r + 1, fill=(20, 21, 22), outline=(99, 101, 106), width=2)
        p.chrome(cx, cy, r - 6, tint=(5, 6, 9), lobes=4, spin=8 if down else 0)
        color = key.color if lit else ART._dim(key.color, 0.36)
        self._symbol(p, key.symbol, cx, cy, r * 0.17, color)
        p.text(cx, cy, key.label, key.font, color, bold=True)

    def _k_beat(self, p, key, lit, down):
        cx, cy, r = key.circle
        p.circle(cx, cy, r, fill=(12, 13, 14))
        p.dome(cx, cy, r - 2, (10, 10, 11) if down else (28, 29, 30))
        color = ART._mix(key.color, (255, 245, 210), 0.5) if lit else ART._dim(key.color, 0.45)
        p.text(cx, cy, key.label, key.font, color, bold=True)

    def _k_indicator(self, p, key, lit, down):
        self._k_ring(p, key, lit, down)
        if not key.dot:
            x, y, r = key.circle
            self._led(p, x, y, r * 0.33, key.color, lit)

    def _k_inset(self, p, key, lit, down):
        x0, y0, x1, y1 = key.box
        p.rrect((x0 - 6, y0 - 6, x1 + 6, y1 + 6), 6, fill=(130, 132, 137),
                outline=(222, 223, 225), width=1.5)
        p.rrect(key.box, 3, fill=(20, 21, 22))
        if key.name == "DIRECTION REV":
            tint = key.color if lit else ART._dim(key.color, 0.28)
            color = (19, 20, 20) if lit else (222, 177, 177)
        else:
            tint = (24, 25, 28)
            color = key.color if lit else ART._dim(key.color, 0.35)
        p.gradient((x0 + 2, y0 + 2, x1 - 2, y1 - 2), ART._mix(tint, (192, 193, 196), 0.28),
                   tint, radius=2)
        p.text((x0 + x1) / 2, (y0 + y1) / 2 + int(down), key.label, key.font, color, bold=True)
