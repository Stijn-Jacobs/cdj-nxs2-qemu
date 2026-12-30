# SPDX-License-Identifier: GPL-2.0-or-later
"""What the faces share, drawn with painter.py: the keys, the jog, the rotary
selector and the tempo slider's cap, in the NXS2's materials.

A face is a static body plus small sprites for whatever changes: a key's
lit and pressed looks, the jog at a few rotation phases, the jog's centre
display, the light in its outer ring, the rotary selector and the tempo
slider's cap. The view stacks them on the body and redraws a sprite only when
its state changes. The bodies are face_art.py's, console_art.py's and the
players' own art.py's.
"""

import hashlib
import math
import os
import tempfile
from dataclasses import replace

from PIL import Image

from app import jog_fl, keys as K
from app.painter import POINTER_RED, PRINT, PRINT_DIM, Painter, _dim, _mix, selector


CLEAR = (150, 152, 156)                  # a clear key's light while its lamp is off


class Art:
    """The parts of one deck face at one scale."""

    GLOW = 12                           # margin around a key for its light
    narrow = False                      # its print in the condensed cut
    KNOB_REST = 0                       # where the face shows a knob that sets a report byte until it is turned

    # What an art class drawing more of the frame than the common face says
    # (players/cdj400/art.py): CENTRE_PHASES > 1, the centre turns with the
    # platter, centre_sprite(live, angle); JOG_RING_SLICE (lo, hi), the bytes
    # of MAIN's frame jog_ring_sprite(ring bytes) draws the jog's LED ring
    # from; INDICATORS {name: (byte, mask, ...)}, lamps that are not keys,
    # drawn lit by indicator_sprite(name) while the frame sets the bit.
    CENTRE_PHASES = 1
    JOG_RING_SLICE = None
    INDICATORS = {}
    # A key once lit or pressed stays a sprite when it is neither: for an art
    # whose sprites are fitted to the scale apart from the body, where going
    # back to the body's own would shift it by part of a pixel.
    KEYS_STAY = False

    # The jog and the selector where the NXS2 has them; other faces draw them
    # at the scale that fits their own and centre them on it.
    JOG = (483, 815, 327)               # centre x, centre y, outer radius
    JOG_RIM = 257                       # the rubber rim ends here
    JOG_DISPLAY = 120                   # the centre display's window
    SELECT = (783, 198, 42)             # the rotary selector

    def __init__(self, scale, deck_label, face=None):
        self.scale = scale
        self.deck_label = deck_label
        self.face = face
        if face:
            self.size = (round(face.size[0] * scale), round(face.size[1] * scale))
        self._sprites = {}

    # -- parts of the body ------------------------------------------------------

    def _jog_surround(self, p, jog):
        cx, cy, r = jog
        p.circle(cx, cy, r + 10, fill=(10, 10, 11), outline=(80, 82, 88), width=1)
        for a0, a1, head in ((120, 148, 120), (32, 60, 60)):
            p.d.arc(p.c(cx, cy, r + 24), a0, a1, fill=PRINT, width=p.w(1.2))
            a = math.radians(head)
            tip = (cx + (r + 24) * math.cos(a), cy + (r + 24) * math.sin(a))
            # A small solid wedge, as printed on the panel.
            back = math.radians(head + (7 if head > 90 else -7))
            p.d.polygon([p.p(*tip)] + [
                p.p(cx + (r + 24 + off) * math.cos(back), cy + (r + 24 + off) * math.sin(back))
                for off in (-3.5, 3.5)], fill=PRINT)

    def _pill(self, p, x, y, text, size=7.5):
        tw = p.width(text, size)
        h = size * 0.8
        p.rrect((x - tw / 2 - 5, y - h, x + tw / 2 + 5, y + h), 3, fill=(190, 192, 196))
        p.text(x, y, text, size, (20, 20, 22), bold=True)

    def _badge(self, p, x, y, text, col, lit=True):
        """A coloured printed box; one that is a lamp is a grey window until
        lit, as the CDJ-2000's unlit CDJ indicator."""
        p.rrect((x - 19, y - 7, x + 19, y + 7), 2, fill=_mix(col, (0, 0, 0), 0.25) if lit else (80, 85, 100))
        p.text(x, y, text, 8, (240, 240, 245) if lit else (36, 39, 50), bold=True)

    def _frame(self, p, x, y, text, size=7.5):
        """A word in a printed outline, as DELETE beside CALL."""
        tw = p.width(text, size)
        h = size * 0.8
        p.rrect((x - tw / 2 - 4, y - h, x + tw / 2 + 4, y + h), 2, outline=PRINT, width=1)
        p.text(x, y, text, size, PRINT, bold=True)

    def _knob(self, p, style, cx, cy, r):
        if style == "vinyl":
            # Tick lines round the dial, all but its bottom.
            for i in range(11):
                a = math.radians(118 + i * 30.4)
                p.line([(cx + (r + 4) * math.cos(a), cy + (r + 4) * math.sin(a)),
                        (cx + (r + 9) * math.cos(a), cy + (r + 9) * math.sin(a))],
                       PRINT_DIM, 1.1)
        else:
            # Jog adjust: dots over the top, a bigger one at twelve, and a
            # short line at each end, at LIGHT and HEAVY.
            for i in range(11):
                a = math.radians(135 + i * 27)
                big = i == 5
                p.circle(cx + (r + 6) * math.cos(a), cy + (r + 6) * math.sin(a),
                         1.5 if big else 0.9, fill=PRINT if big else PRINT_DIM)
            for deg in (121, 59):
                a = math.radians(deg)
                p.line([(cx + (r + 9) * math.cos(a), cy + (r + 9) * math.sin(a)),
                        (cx + (r + 16) * math.cos(a), cy + (r + 16) * math.sin(a))],
                       PRINT, 1.2)
        p.circle(cx, cy, r, fill=(6, 6, 7))
        for i in range(24):
            a = math.radians(i * 15)
            p.line([(cx + (r - 3) * math.cos(a), cy + (r - 3) * math.sin(a)),
                    (cx + r * math.cos(a), cy + r * math.sin(a))], (60, 62, 66), 1)
        if style == "jog_adjust":
            # A spun silver cap inside the knurled rim, its pointer at twelve.
            p.chrome(cx, cy, r - 5, lobes=3)
            p.line([(cx, cy), (cx, cy - (r - 6))], (250, 250, 252), 2.2)
            return
        p.dome(cx, cy, r - 4, (20, 20, 22))
        # The pointer at rest, as the knob ships: about seven o'clock.
        a = math.radians(120)
        p.line([(cx, cy), (cx + (r - 4) * math.cos(a), cy + (r - 4) * math.sin(a))],
               (235, 236, 240), 2)

    # -- keys -----------------------------------------------------------------

    def key_box(self, key):
        x0, y0, x1, y1 = key.bounds()
        g = self.GLOW
        return (x0 - g, y0 - g, x1 + g, y1 + g)

    def key_sprite(self, key, lit, down, look):
        """(image, pixel position) of one key in one state."""
        k = (key.name, lit, down, look)
        if k not in self._sprites:
            p = Painter(self.key_box(key), self.scale, self.narrow)
            self._key(p, key, look, lit, down)
            self._sprites[k] = (p.finish(), p.px)
        return self._sprites[k]

    DIM_SHARE = 0.4                     # a dim lamp's light, of the lit one's

    def dim_sprite(self, key, look):
        """(image, pixel position) of one key with its lamp dim: between unlit and lit."""
        k = ("dim", key.name, look)
        if k not in self._sprites:
            (off, at), (lit, _) = (self.key_sprite(key, on, False, look) for on in (False, True))
            # Mixed with the colours weighed by their opacity, so a glow has no dark edge.
            mix = Image.blend(*(img.convert("RGBA").convert("RGBa") for img in (off, lit)), self.DIM_SHARE)
            self._sprites[k] = (mix.convert("RGBA"), at)
        return self._sprites[k]

    def _key(self, p, key, look, lit=False, down=False):
        """look: 'live', 'untested' (decoded, not yet tried) or 'inert'. The
        face draws them alike: a mark on the key read as a lamp the real deck
        does not have, so the status bar says how sure a control is instead."""
        if key.clear and not lit:
            key = replace(key, color=CLEAR, dot=key.dot and CLEAR)
        getattr(self, "_k_" + key.kind)(p, key, lit or (down and not key.clear), down)

    def _led_outline(self, p, box, radius, color, lit, width=1.6):
        if lit:
            p.glow(box, lambda d, c: d.rounded_rectangle(p.b(box), radius=p.n(radius),
                                                    outline=c, width=p.w(width * 2)),
                   color, 3, 0.9)
        p.rrect(box, radius, outline=color if lit else _dim(color), width=width)

    def _k_src(self, p, key, lit, down):
        x0, y0, x1, y1 = key.box
        p.rrect((x0 - 1, y0 - 1, x1 + 1, y1 + 2), 3, fill=(0, 0, 0))
        p.gradient(key.box, (34, 34, 36) if not down else (16, 16, 17),
                   (10, 10, 11), radius=3)
        self._led_outline(p, key.box, 3, key.color, lit)
        p.text((x0 + x1) / 2, (y0 + y1) / 2 + (1 if down else 0), key.label,
               key.font, (255, 255, 255) if lit else (200, 202, 206), bold=True)

    _k_top = _k_src

    def _k_pad(self, p, key, lit, down):
        x0, y0, x1, y1 = key.box
        p.rrect((x0 - 2, y0 - 2, x1 + 2, y1 + 3), 5, fill=(6, 6, 7))
        p.gradient(key.box, (44, 45, 48), (26, 27, 29), radius=4)
        self._led_outline(p, (x0 + 6, y0 + 6, x1 - 6, y1 - 6), 1, key.color, lit, 1.8)

    def _k_rect(self, p, key, lit, down):
        x0, y0, x1, y1 = key.box
        p.rrect((x0 - 1, y0 - 1, x1 + 1, y1 + 2), 3, fill=(0, 0, 0))
        p.gradient(key.box, (58, 59, 62) if not down else (30, 31, 33),
                   (20, 20, 22), radius=3)
        if lit and key.label:
            self._led_outline(p, key.box, 3, key.color, True, 1.2)
        p.text((x0 + x1) / 2, (y0 + y1) / 2, key.label, key.font, (230, 232, 236),
               bold=True)

    def _k_bare(self, p, key, lit, down):
        """A key with no look of its own: the push of an encoder that is drawn
        under it, which stays as it is when the key is held."""

    def _k_dome(self, p, key, lit, down):
        cx, cy, r = key.circle
        p.circle(cx, cy, r + 3, fill=(70, 72, 76))
        p.circle(cx, cy, r + 1.5, fill=(4, 4, 5))
        p.dome(cx, cy, r, (8, 8, 9) if down else (18, 18, 20))
        if key.dot:
            rd = max(2.5, r * 0.3)
            if lit:
                p.glow((cx - rd, cy - rd, cx + rd, cy + rd), lambda d, c: d.ellipse(p.c(cx, cy, rd * 1.4), fill=c), key.dot,
                       rd, 1.0)
            p.circle(cx, cy, rd, fill=_mix(key.dot, (255, 255, 255), 0.25) if lit
                     else _dim(key.dot, 0.45))

    def _k_frame(self, p, key, lit, down):
        """A lit outline around a fixed opening, e.g. the USB port -- the
        indicator is the opening's own frame, not a separate LED."""
        self._led_outline(p, key.box, 5, key.color, lit, 2)

    def _led(self, p, cx, cy, rd, color, lit):
        """An LED dot in a key's centre."""
        if lit:
            p.glow((cx - rd, cy - rd, cx + rd, cy + rd),
                   lambda d, c: d.ellipse(p.c(cx, cy, rd * 1.5), fill=c), color, rd, 1.0)
        p.circle(cx, cy, rd, fill=_mix(color, (255, 255, 255), 0.25) if lit
                 else _mix((10, 10, 11), color, 0.55))

    # Chrome on the small keys is darker and more contrasty than the big
    # search keys'.
    DARK_CHROME = (-44, -44, -42)

    def _k_cdome(self, p, key, lit, down):
        """A chrome dome: spun metal with a smaller spun cap."""
        cx, cy, r = key.circle
        p.circle(cx, cy, r + 2.5, fill=(6, 6, 7))
        p.chrome(cx, cy, r, tint=self.DARK_CHROME, spin=8 if down else 0)
        p.chrome(cx, cy, r * 0.62, tint=self.DARK_CHROME, lobes=3, spin=30)
        if key.dot:
            self._led(p, cx, cy, max(2.5, r * 0.3), key.dot, lit)

    def _k_ring(self, p, key, lit, down, ring=None):
        """A glossy black dome in a ring: chrome, or `ring` as a colour."""
        cx, cy, r = key.circle
        p.circle(cx, cy, r + 3.5, fill=(4, 4, 5))
        if ring:
            p.circle(cx, cy, r + 2, fill=ring)
        else:
            p.chrome(cx, cy, r + 2, tint=self.DARK_CHROME, spin=20)
        p.circle(cx, cy, r - 0.5, fill=(3, 3, 4))
        p.dome(cx, cy, r - 1.5, (6, 6, 7) if down else (14, 14, 15))
        if key.dot:
            self._led(p, cx, cy, max(2.5, r * 0.3), key.dot, lit)

    def _k_pale(self, p, key, lit, down):
        self._k_ring(p, key, lit, down, ring=(196, 198, 202))

    def _k_plate(self, p, key, lit, down):
        """A chrome key with its name on a small plate, lit in its colour."""
        cx, cy, r = key.circle
        p.circle(cx, cy, r + 3, fill=(4, 4, 5))
        p.chrome(cx, cy, r - 1, spin=8 if down else 0)
        face = key.color if lit else _mix((40, 40, 42), key.color, 0.55)
        tw = p.width(key.label, 7)
        p.rrect((cx - tw / 2 - 4, cy - 6, cx + tw / 2 + 4, cy + 6), 3, fill=face)
        p.text(cx, cy, key.label, 7, (24, 20, 16), bold=True)

    def _k_chrome(self, p, key, lit, down):
        cx, cy, r = key.circle
        if key.symbol and key.symbol != "eject":
            # The search keys: a small spun disc in a thick black bezel.
            p.circle(cx, cy, r + 1, fill=(4, 4, 5))
            p.circle(cx, cy, r - 1, fill=(18, 18, 19))
            p.chrome(cx, cy, r - 4, tint=self.DARK_CHROME, spin=8 if down else 0)
            self._symbol(p, key.symbol, cx, cy, r * 0.3, K.AMBER)
            return
        p.circle(cx, cy, r + 3, fill=(4, 4, 5))
        eject = key.symbol == "eject"
        if key.name == "master" or lit and not eject:
            if lit:
                p.glow((cx - r, cy - r, cx + r, cy + r), lambda d, c: d.ellipse(p.c(cx, cy, r + 2), fill=c), key.color,
                       4, 0.8)
            p.circle(cx, cy, r + 2, fill=key.color if lit else _dim(key.color, 0.5))
            p.circle(cx, cy, r - 2, fill=(4, 4, 5))
        p.chrome(cx, cy, r - 3, spin=8 if down else 0)
        if eject:
            # Only the icon is lit through the cap.
            if lit:
                p.glow((cx - r * 0.4, cy - r * 0.4, cx + r * 0.4, cy + r * 0.4),
                       lambda d, c: d.ellipse(p.c(cx, cy, r * 0.4), fill=c), K.LIME, 4, 0.5, over=True)
            self._symbol(p, key.symbol, cx, cy, r * 0.4, (190, 255, 60) if lit else (80, 200, 40))
        p.text(cx, cy, key.label, key.font, (30, 30, 32), bold=True)

    def _k_loop(self, p, key, lit, down):
        cx, cy, r = key.circle
        p.circle(cx, cy, r + 5, fill=(34, 35, 38))
        p.circle(cx, cy, r + 3, fill=(4, 4, 5))
        if lit:
            p.glow((cx - r, cy - r, cx + r, cy + r), lambda d, c: d.ellipse(p.c(cx, cy, r), fill=c), key.color, 5, 0.9)
            p.gradient((cx - r, cy - r, cx + r, cy + r), (255, 205, 130),
                       (255, 110, 20), ellipse=True)
        else:
            p.gradient((cx - r, cy - r, cx + r, cy + r), (150, 96, 52),
                       (84, 44, 16), ellipse=True)
        p.glow((cx - r, cy - r, cx + r, cy + r), lambda d, c: d.ellipse(p.c(cx - r * 0.15, cy - r * 0.45, r * 0.45),
                                      fill=c), (255, 255, 255), r * 0.3, 0.5, over=True)

    def _k_call(self, p, key, lit, down):
        cx, cy, r = key.circle
        p.circle(cx, cy, r + 3, fill=(70, 72, 76))
        p.circle(cx, cy, r + 1.5, fill=(4, 4, 5))
        p.dome(cx, cy, r, (8, 8, 9) if down else (22, 22, 24))
        self._symbol(p, key.symbol, cx, cy, r * 0.45, (255, 200, 90) if lit else K.AMBER)

    def _k_big(self, p, key, lit, down):
        cx, cy, r = key.circle
        p.circle(cx, cy, r + 2, fill=(4, 4, 5))
        if lit:
            p.glow((cx - r, cy - r, cx + r, cy + r), lambda d, c: d.ellipse(p.c(cx, cy, r + 1), fill=c), key.color, 9, 1.0)
        p.circle(cx, cy, r, fill=_mix(key.color, (255, 255, 255), 0.15) if lit
                 else _dim(key.color, 0.42))
        p.circle(cx, cy, r - 8, fill=(4, 4, 5))
        p.chrome(cx, cy, r - 11, spin=10 if down else 0)
        if key.symbol:
            self._symbol(p, key.symbol, cx, cy, r * 0.16, (40, 40, 42))
        p.text(cx, cy, key.label, key.font, (40, 40, 42), bold=True)

    def _k_sunk(self, p, key, lit, down):
        """A small dome deep in a wide black collar, its LED in its centre."""
        cx, cy, r = key.circle
        p.circle(cx, cy, r, fill=(74, 75, 78))
        p.circle(cx, cy, r - 0.9, fill=(16, 16, 17))
        p.circle(cx, cy, r * 0.72, fill=(2, 2, 3))
        p.dome(cx, cy, r * 0.6, (8, 8, 9) if down else (20, 20, 21))
        if key.dot:
            self._led(p, cx, cy, r * 0.22, key.dot, lit)

    def _k_seek(self, p, key, lit, down, ink=(236, 238, 242)):
        """A search key: dark spun metal in a black collar, its icon white or `ink`."""
        cx, cy, r = key.circle
        p.circle(cx, cy, r, fill=(3, 3, 4))
        p.chrome(cx, cy, r - 1.6, tint=(-104, -104, -102), lobes=2, spin=62 if down else 50)
        self._symbol(p, key.symbol, cx, cy, r * 0.3, ink)

    def _k_spun(self, p, key, lit, down, tint=(-8, -8, -7)):
        """CUE and PLAY as one spun-metal cap in a black collar: only their
        legend lights."""
        cx, cy, r = key.circle
        cap = r * 0.82
        p.circle(cx, cy, r, fill=(52, 53, 56))
        p.circle(cx, cy, r - 1, fill=(12, 12, 13))
        p.circle(cx, cy, cap + 2, fill=(2, 2, 3))
        p.chrome(cx, cy, cap, tint=tint, lobes=2, spin=68 if down else 58)
        ink = key.color if lit else _dim(key.color, 0.62)
        if lit:
            p.glow((cx - cap * 0.6, cy - cap * 0.3, cx + cap * 0.6, cy + cap * 0.3),
                   lambda d, c: d.ellipse(p.b((cx - cap * 0.45, cy - cap * 0.12, cx + cap * 0.45, cy + cap * 0.12)), fill=c),
                   key.color, cap * 0.12, 0.35, over=True)
        if key.symbol:
            self._symbol(p, key.symbol, cx, cy, key.font * 0.62, ink)
        p.text(cx, cy, key.label, key.font, ink, bold=True)

    def _k_dark_spun(self, p, key, lit, down):
        """The same cap in black metal."""
        self._k_spun(p, key, lit, down, tint=(-124, -124, -123))

    def _k_tag(self, p, key, lit, down):
        """A dark rubber cap with its name on a small window that its lamp lights."""
        cx, cy, r = key.circle
        p.circle(cx, cy, r, fill=(2, 2, 3))
        p.gradient((cx - r + 1.2, cy - r + 1.2, cx + r - 1.2, cy + r - 1.2), (66, 67, 70) if not down else (34, 34, 36),
                   (16, 16, 18), ellipse=True)
        w, h = r * 0.72, r * 0.32
        window = (cx - w, cy - h, cx + w, cy + h)
        if lit:
            p.glow(window, lambda d, c: d.rounded_rectangle(p.b(window), radius=p.n(h * 0.4), fill=c), key.color, 2, 0.6,
                   over=True)
        p.rrect(window, h * 0.4, fill=_mix(key.color, (255, 255, 255), 0.15) if lit else _mix((30, 30, 32), key.color, 0.22))
        p.text(cx, cy, key.label, key.font, (16, 14, 12), bold=True)

    def _k_lamp(self, p, key, lit, down):
        """A round translucent key lit through its whole face."""
        cx, cy, r = key.circle
        p.circle(cx, cy, r, fill=(70, 72, 76))
        p.circle(cx, cy, r - 0.9, fill=(14, 14, 15))
        p.circle(cx, cy, r * 0.84, fill=(2, 2, 3))
        lens = r * 0.78
        box = (cx - lens, cy - lens, cx + lens, cy + lens)
        if lit:
            p.glow(box, lambda d, c: d.ellipse(p.b(box), fill=c), key.color, 4, 0.7, over=True)
            p.gradient(box, _mix(key.color, (255, 255, 255), 0.3), key.color, ellipse=True)
        else:
            p.gradient(box, _dim(key.color, 0.5), _dim(key.color, 0.3), ellipse=True)

    def _k_window(self, p, key, lit, down):
        """A performance pad: a black frame, a square line of light in it and
        a dark top."""
        x0, y0, x1, y1 = key.box
        p.rrect((x0 - 0.8, y0 - 0.8, x1 + 0.8, y1 + 1.2), 3, fill=(52, 53, 56))
        p.rrect(key.box, 2.4, fill=(6, 6, 7))
        m = 5
        line = (x0 + m, y0 + m, x1 - m, y1 - m)
        p.gradient(line, (40, 40, 42) if not down else (24, 24, 26), (28, 28, 30))
        self._led_outline(p, line, 0.5, key.color if lit else (74, 75, 80), lit, 4 if lit else 3)

    def _k_arc(self, p, key, lit, down):
        x0, y0, x1, y1 = key.box
        p.rrect(key.box, 9, fill=(4, 4, 5))
        p.gradient((x0 + 1.5, y0 + 1.5, x1 - 1.5, y1 - 1.5),
                   (64, 66, 70) if not down else (30, 31, 33), (26, 27, 29), radius=8)
        p.line([(x0 + 8, y0 + 3), (x1 - 8, y0 + 3)], (110, 112, 118), 1)

    def _k_lever(self, p, key, lit, down):
        x0, y0, x1, y1 = key.box
        p.rrect(key.box, 3, fill=(6, 6, 7), outline=(80, 82, 86), width=1)
        p.gradient((x0 + 4, y0 + 4, x1 - 4, y1 - 4), (30, 31, 33), (10, 10, 11),
                   radius=2)
        hy = (y0 + y1) / 2 + (8 if down else 0)
        p.gradient((x0 + 6, hy - 11, x1 - 6, hy + 5), (120, 122, 128), (48, 49, 53),
                   radius=2)
        p.rrect((x0 + 10, hy - 6, x1 - 10, hy + 1), 1, fill=(70, 72, 76))

    def _symbol(self, p, name, cx, cy, s, col):
        """Transport glyphs, drawn rather than typed so every system agrees."""
        def tri(x, y, s, right):
            d = 1 if right else -1
            p.d.polygon([p.p(x - d * s * 0.5, y - s * 0.6), p.p(x + d * s * 0.6, y),
                         p.p(x - d * s * 0.5, y + s * 0.6)], fill=col)

        if name in ("scan_fwd", "scan_rev"):
            right = name == "scan_fwd"
            tri(cx - s * 0.45, cy, s, right)
            tri(cx + s * 0.45, cy, s, right)
        elif name in ("track_fwd", "track_rev"):
            right = name == "track_fwd"
            sgn = 1 if right else -1
            tri(cx - sgn * s * 0.55, cy, s, right)
            tri(cx + sgn * s * 0.25, cy, s, right)
            bx = cx + sgn * s * 0.95
            p.rrect((bx - s * 0.12, cy - s * 0.6, bx + s * 0.12, cy + s * 0.6), 0,
                    fill=col)
        elif name in ("left", "right"):
            tri(cx, cy, s * 1.3, name == "right")
        elif name == "stop":
            p.rrect((cx - s * 0.8, cy - s * 0.8, cx + s * 0.8, cy + s * 0.8), 0, fill=col)
        elif name == "rec":
            p.circle(cx, cy, s * 0.95, fill=col)
        elif name == "return":
            w = max(0.9, s * 0.22)
            p.line([(cx - s, cy - s * 0.35), (cx + s * 1.1, cy - s * 0.35), (cx + s * 1.5, cy),
                    (cx + s * 1.5, cy + s * 0.2), (cx + s * 1.1, cy + s * 0.6), (cx - s * 0.3, cy + s * 0.6)], col, w)
            p.d.polygon([p.p(cx - s * 1.9, cy - s * 0.35), p.p(cx - s * 0.6, cy - s * 0.95),
                         p.p(cx - s * 0.6, cy + s * 0.05)], fill=col)
        elif name == "usb":
            w = max(0.7, s * 0.16)
            p.line([(cx - s * 1.9, cy), (cx + s * 1.8, cy)], col, w)
            p.circle(cx - s * 1.9, cy, s * 0.36, fill=col)
            p.d.polygon([p.p(cx + s * 1.5, cy - s * 0.36), p.p(cx + s * 2.3, cy), p.p(cx + s * 1.5, cy + s * 0.36)],
                        fill=col)
            p.line([(cx - s * 1.1, cy), (cx - s * 0.3, cy - s * 0.75), (cx + s * 0.4, cy - s * 0.75)], col, w)
            p.circle(cx + s * 0.5, cy - s * 0.75, s * 0.24, fill=col)
            p.line([(cx - s * 0.5, cy), (cx + s * 0.3, cy + s * 0.75), (cx + s * 0.9, cy + s * 0.75)], col, w)
            p.rrect((cx + s * 0.8, cy + s * 0.53, cx + s * 1.24, cy + s * 0.97), 0, fill=col)
        elif name == "dc":
            w = max(0.7, s * 0.2)
            p.line([(cx - s, cy - s * 0.3), (cx + s, cy - s * 0.3)], col, w)
            for i in (-1, 0, 1):
                p.line([(cx + (i * 0.72 - 0.26) * s, cy + s * 0.3), (cx + (i * 0.72 + 0.26) * s, cy + s * 0.3)], col, w)
        elif name == "laptop":
            w = max(0.7, s * 0.16)
            p.rrect((cx - s * 0.8, cy - s * 0.9, cx + s * 0.8, cy + s * 0.25), s * 0.15, outline=col, width=w)
            p.line([(cx - s * 0.9, cy + s * 0.4), (cx - s * 1.3, cy + s * 0.9), (cx + s * 1.3, cy + s * 0.9),
                    (cx + s * 0.9, cy + s * 0.4), (cx - s * 0.9, cy + s * 0.4)], col, w)
        elif name == "play":
            tri(cx - s * 1.1, cy, s * 1.5, True)
            p.line([(cx - s * 0.2, cy + s * 0.8), (cx + s * 0.15, cy - s * 0.8)], col, 1.2)
            for dx in (0.45, 1.0):
                p.rrect((cx + s * dx, cy - s * 0.8, cx + s * (dx + 0.32), cy + s * 0.8),
                        0, fill=col)
        elif name == "play_low":
            # The same signs drawn low and wide.
            p.d.polygon([p.p(cx - s * 3.3, cy - s), p.p(cx - s * 0.9, cy), p.p(cx - s * 3.3, cy + s)], fill=col)
            p.line([(cx - s * 0.55, cy + s), (cx + s * 0.45, cy - s)], col, s * 0.24)
            for dx in (1.2, 2.4):
                p.rrect((cx + s * dx, cy - s, cx + s * (dx + 0.92), cy + s), 0, fill=col)
        elif name == "start":
            tri(cx + s * 0.15, cy, s * 1.6, False)
            p.rrect((cx - s * 1.3, cy - s, cx - s * 0.95, cy + s), 0, fill=col)
        elif name == "power":
            w = max(0.9, s * 0.2)
            p.d.arc(p.c(cx, cy, s * 0.8), -60, 240, fill=col, width=p.w(w))
            p.line([(cx, cy - s * 1.05), (cx, cy - s * 0.2)], col, w)
        elif name == "gear":
            outline = []
            for t in range(8):
                for rr, da in ((0.7, -17), (1.0, -9), (1.0, 9), (0.7, 17)):
                    a = math.radians(t * 45 + da)
                    outline.append(p.p(cx + s * rr * math.cos(a), cy + s * rr * math.sin(a)))
            p.d.polygon(outline, fill=col)
            p.circle(cx, cy, s * 0.3, fill=(12, 12, 13))
        elif name in ("up", "down"):
            d = 1 if name == "down" else -1
            p.d.polygon([p.p(cx - s * 0.7, cy - d * s * 0.6), p.p(cx + s * 0.7, cy - d * s * 0.6),
                         p.p(cx, cy + d * s * 0.7)], fill=col)
        elif name == "dot":
            p.circle(cx, cy, s, fill=col)
        elif name == "notebook":
            # A laptop seen from the front, its base a flat bar.
            p.rrect((cx - s * 0.72, cy - s * 0.78, cx + s * 0.72, cy + s * 0.32), s * 0.08, outline=col, width=max(0.6, s * 0.14))
            p.d.polygon([p.p(cx + s * x, cy + s * y) for x, y in ((-1, 0.46), (1, 0.46), (0.92, 0.78), (-0.92, 0.78))], fill=col)
        elif name == "low_laptop":
            # The same, wide and low.
            p.rrect((cx - s * 0.8, cy - s * 0.58, cx + s * 0.8, cy + s * 0.3), s * 0.06, outline=col, width=max(0.6, s * 0.12))
            p.d.polygon([p.p(cx + s * x, cy + s * y) for x, y in ((-0.98, 0.4), (0.98, 0.4), (1.1, 0.62), (-1.1, 0.62))], fill=col)
        elif name == "infinity":
            loop = []
            for i in range(73):
                a = math.radians(i * 5)
                d = 1 + math.sin(a) ** 2
                loop.append((cx + s * math.cos(a) / d, cy + s * 1.62 * math.sin(a) * math.cos(a) / d))
            p.line(loop, col, max(0.7, s * 0.17))
        elif name == "strip":
            # A touch strip's scale between its two arrowheads, closer set to the middle.
            for sign in (-1, 1):
                p.d.polygon([p.p(cx + sign * s * x, cy + s * y) for x, y in
                             ((2.68, 0), (2.16, -0.36), (2.38, 0), (2.16, 0.36))], fill=col)
                for x in (0, 0.1, 0.2, 0.45, 0.72, 1.07, 1.45, 1.87):
                    p.line([(cx + sign * s * x, cy - s * 0.27), (cx + sign * s * x, cy + s * 0.27)], col, s * 0.055)
        elif name == "pane":
            p.rrect((cx - s, cy - s * 0.6, cx + s, cy + s * 0.6), s * 0.15, fill=col)
        elif name == "bar":
            p.rrect((cx - s * 1.5, cy - s * 0.4, cx + s * 1.5, cy + s * 0.4), 0, fill=col)
        elif name == "play_stop":
            tri(cx - s * 1.7, cy, s * 1.5, True)
            p.line([(cx - s * 0.35, cy + s * 0.8), (cx + s * 0.25, cy - s * 0.8)], col, s * 0.24)
            p.rrect((cx + s * 0.85, cy - s * 0.8, cx + s * 2.45, cy + s * 0.8), 0, fill=col)
        elif name == "minus_infinity":
            w = max(0.9, s * 0.24)
            p.line([(cx - s * 2.1, cy), (cx - s * 1.2, cy)], col, w)
            for dx in (-0.35, 0.95):
                p.d.ellipse(p.b((cx + s * (dx - 0.62), cy - s * 0.58, cx + s * (dx + 0.72), cy + s * 0.58)),
                            outline=col, width=p.w(w))
        elif name == "headphones":
            w = max(0.9, s * 0.22)
            p.d.arc(p.c(cx, cy, s), 130, 410, fill=col, width=p.w(w))
            for dx in (-0.72, 0.72):
                p.rrect((cx + s * dx - s * 0.2, cy + s * 0.25, cx + s * dx + s * 0.2, cy + s * 1.05), s * 0.15, fill=col)
        elif name == "bluetooth":
            pts = ((-0.5, -0.5), (0.5, 0.5), (0, 1), (0, -1), (0.5, -0.5), (-0.5, 0.5))
            p.line([(cx + s * x, cy + s * y) for x, y in pts], col, max(0.9, s * 0.2))
        elif name in ("curve_slow", "curve_fast"):
            # How the platter comes to a stop: at once, or slowing down.
            pts = ((-0.7, -0.8), (-0.1, -0.8), (-0.1, 0.8), (0.7, 0.8)) if name == "curve_slow" else (
                (-0.9, -0.8), (-0.4, -0.8), (0.5, 0.8), (1, 0.8))
            p.line([(cx + s * x, cy + s * y) for x, y in pts], col, max(0.9, s * 0.22))
        elif name == "direct_current":
            p.line([(cx - s, cy - s * 0.3), (cx + s, cy - s * 0.3)], col, max(0.8, s * 0.2))
            for dx in (-0.8, 0, 0.8):
                p.line([(cx + s * (dx - 0.22), cy + s * 0.3), (cx + s * (dx + 0.22), cy + s * 0.3)], col, max(0.8, s * 0.2))
        elif name == "eject":
            p.d.polygon([p.p(cx - s, cy + s * 0.2), p.p(cx, cy - s * 0.9),
                         p.p(cx + s, cy + s * 0.2)], fill=col)
            p.rrect((cx - s, cy + s * 0.45, cx + s, cy + s * 0.75), 0, fill=col)

    # -- the jog --------------------------------------------------------------

    JOG_DIMPLES = 30                     # the rim repeats every 12 degrees
    JOG_PHASES = 12                      # one sprite per degree of that

    def jog_box(self):
        cx, cy, r = self.JOG
        return (cx - r - 2, cy - r - 2, cx + r + 2, cy + r + 2)

    def jog_sprite(self, phase):
        """The platter turned by `phase` degrees (mod the rim's period)."""
        phase = int(phase) % self.JOG_PHASES
        k = ("jog", phase)
        if k not in self._sprites:
            self._sprites[k] = self._jog(phase)
        return self._sprites[k]

    def _jog(self, phase):
        cx, cy, r = self.JOG
        p = Painter(self.jog_box(), self.scale, self.narrow)
        # The outer chrome ring, broad and bright, between two dark seams.
        p.circle(cx, cy, r, fill=(6, 6, 7))
        p.chrome(cx, cy, r - 1.5, lobes=2, spin=-10)
        p.circle(cx, cy, r - 13, fill=(8, 8, 9))
        # The rubber rim: mid grey, a bump every 12 degrees and three studs
        # between each pair. The light stays put while it turns.
        rim_out, rim_in = r - 15, self.JOG_RIM
        p.gradient((cx - rim_out, cy - rim_out, cx + rim_out, cy + rim_out),
                   (50, 51, 55), (34, 35, 38), ellipse=True)
        p.circle(cx, cy, rim_in + 1, fill=(12, 12, 13))
        mid = (rim_out + rim_in) / 2
        step = 360 / self.JOG_DIMPLES
        for i in range(self.JOG_DIMPLES):
            a = math.radians(i * step + phase - 90)
            self._bump(p, cx + mid * math.cos(a), cy + mid * math.sin(a), a,
                       (rim_out - rim_in) * 0.34, math.radians(step) * mid * 0.42)
            b = math.radians((i + 0.5) * step + phase - 90)
            for rr in (rim_in + 9, mid, rim_out - 9):
                self._stud(p, cx + rr * math.cos(b), cy + rr * math.sin(b))
        # The inner chrome ring, with the teal cast of the lens under it.
        p.chrome(cx, cy, rim_in, tint=(0, 16, 18), lobes=2, spin=-10)
        p.circle(cx, cy, rim_in - 5, fill=(0, 0, 0))
        # The platter top: black, with a faint sheen and the display's window.
        top = rim_in - 7
        p.gradient((cx - top, cy - top, cx + top, cy + top), (16, 16, 18), (6, 6, 7),
                   ellipse=True)
        p.glow((cx - top, cy - top, cx + top, cy + top),
               lambda d, c: d.pieslice(p.c(cx, cy, top - 6), 200, 250, fill=c),
               (255, 255, 255), 40, 0.06, over=True)
        p.circle(cx, cy, self.JOG_DISPLAY, fill=(0, 0, 0), outline=(96, 98, 104),
                 width=0.8)
        return p.finish(), p.px

    def _bump(self, p, x, y, a, half_len, half_wid, edge=(30, 31, 34), light=(62, 64, 68), drift=(0, -0.28), steps=10):
        """One pillow of the rim: `edge` at its edge, `light` toward the top."""
        for k in range(steps):
            t = k / (steps - 1)
            f = 1 - 0.72 * t
            # The lit centre drifts towards the light, wherever the bump is.
            ox, oy = half_len * drift[0] * t, half_len * drift[1] * t
            pts = []
            for deg in range(0, 360, 10):
                tr = math.radians(deg)
                u, v = half_len * f * math.cos(tr), half_wid * f * math.sin(tr)
                pts.append(p.p(x + ox + u * math.cos(a) - v * math.sin(a),
                               y + oy + u * math.sin(a) + v * math.cos(a)))
            p.d.polygon(pts, fill=_mix(edge, light, t ** 1.2))

    def _stud(self, p, x, y):
        p.circle(x, y, 3.4, fill=(22, 22, 24))
        p.circle(x, y - 0.6, 2.4, fill=(64, 66, 70))
        p.circle(x, y - 0.2, 1.6, fill=(40, 41, 44))

    def centre_box(self):
        cx, cy, _ = self.JOG
        r = self.JOG_DISPLAY - 2
        return (cx - r, cy - r, cx + r, cy + r)

    def centre_sprite(self, live):
        """The jog's centre display without its pointer: the tick disc. The
        pointer is drawn over it, so following it costs a canvas move, not an
        image."""
        return self._centre_base(live)

    def jog_display_sprite(self, display):
        """The centre display lit with the fields MAIN sends (jog_fl): the
        tick disc, the pointer's gap and red marks at the playing position,
        and the cue mark, touch, audio memory and VINYL segments."""
        cx, cy, _ = self.JOG
        base, px = self._centre_base(True)
        p = Painter(self.centre_box(), self.scale, self.narrow)
        if display.position is not None:
            r_in, r_out = self.CENTRE_R
            a0 = display.position * 360 / jog_fl.JOG_FRAMES - 90
            arc = [math.radians(a0 + self.CENTRE_GAP * i / 8) for i in range(9)]
            p.d.polygon([p.p(cx + (r_out + 1) * math.cos(a), cy + (r_out + 1) * math.sin(a)) for a in arc]
                        + [p.p(cx + (r_in - 0.5) * math.cos(a), cy + (r_in - 0.5) * math.sin(a))
                           for a in reversed(arc)], fill=(0, 0, 0))
            for da in (-1.2, 1.2):
                jog_fl.tick(p, cx, cy, r_in, (a0 + da + 90) / 360, 1 + 1.5 / r_in, 1 + 11 / r_in,
                            POINTER_RED, 1.6)
        r = self.CENTRE_R[1]
        jog_fl.draw(p, cx, cy, r, display, ring=False,
                    at=jog_fl.Rings(cue=(29 / r, 34 / r), touch=self.CENTRE_TOUCH_R / r))
        return Image.alpha_composite(base, p.finish()), px

    CENTRE_TICKS = 180
    CENTRE_R = (35, 60)                  # the tick band's inner and outer radius
    CENTRE_GAP = 24                      # degrees of ticks the pointer clears
    CENTRE_TOUCH_R = 25                  # the ring of eight jog touch segments

    def _centre_base(self, live):
        k = ("centre-base", live)
        if k in self._sprites:
            return self._sprites[k]
        cx, cy, _ = self.JOG
        p = Painter(self.centre_box(), self.scale, self.narrow)
        p.circle(cx, cy, self.JOG_DISPLAY - 2, fill=(0, 0, 0))
        r_in, r_out = self.CENTRE_R
        tick = (228, 230, 236) if live else (70, 72, 76)
        n = self.CENTRE_TICKS
        for i in range(n):
            a = math.radians(i * 360 / n - 90)
            p.line([(cx + r_in * math.cos(a), cy + r_in * math.sin(a)),
                    (cx + r_out * math.cos(a), cy + r_out * math.sin(a))], tick, 0.55)
        # Concentric seams through the ticks: the display's fine mesh.
        for rr in range(r_in + 4, r_out, 4):
            p.circle(cx, cy, rr, outline=(0, 0, 0), width=0.6)
        # The jog touch segments, lit over this only while MAIN says so.
        for i in range(8):
            p.d.arc(p.c(cx, cy, self.CENTRE_TOUCH_R), i * 45 + 8, i * 45 + 40, fill=(70, 72, 76),
                    width=p.w(3.4))
        p.gradient((cx - 18, cy - 18, cx + 18, cy + 18), (150, 180, 215), (70, 105, 150),
                   ellipse=True)
        p.circle(cx, cy, 18, outline=(30, 40, 60), width=1)
        self._sprites[k] = (p.finish(), p.px)
        return self._sprites[k]

    # -- the jog ring light -----------------------------------------------------

    RING_WHITE = (226, 236, 255)
    RING_RED = (255, 36, 24)

    def ring_box(self):
        cx, cy, r = self.JOG
        return (cx - r - 12, cy - r - 12, cx + r + 12, cy + r + 12)

    def ring_sprite(self, white, red):
        """The light in the jog's outer ring, drawn over the platter: white and
        red each at a level 0-3, as MAIN sends them (JOGILM_W / JOGILM_R)."""
        k = ("ring", white, red)
        if k not in self._sprites:
            cx, cy, r = self.JOG
            p = Painter(self.ring_box(), self.scale, self.narrow)
            for color, level in ((self.RING_WHITE, white), (self.RING_RED, red)):
                if level:
                    strength = level / 3
                    p.glow(self.ring_box(),
                           lambda d, c: d.ellipse(p.c(cx, cy, r + 4), outline=c,
                                                  width=p.w(18)), color, 5, strength)
                    p.circle(cx, cy, r - 2, outline=color + (round(255 * strength),),
                             width=8)
            self._sprites[k] = (p.finish(), p.px)
        return self._sprites[k]

    # -- the rotary selector and the tempo slider --------------------------------

    SELECT_FLUTES = 18                   # the knob's skirt repeats every 20 degrees
    SELECT_PHASES = 4                    # 5 degrees a detent
    SELECT_DISH = 1.32                   # the dish round the knob, a share of its radius

    def select_box(self):
        cx, cy, r = self.SELECT
        reach = r * self.SELECT_DISH + 3
        return (cx - reach, cy - reach, cx + reach, cy + reach)

    def select_sprite(self, phase, down):
        phase = int(phase) % self.SELECT_PHASES
        k = ("select", phase, down)
        if k not in self._sprites:
            p = Painter(self.select_box(), self.scale, self.narrow)
            selector(p, *self.SELECT, phase * 360 / self.SELECT_FLUTES / self.SELECT_PHASES, down,
                     self.SELECT_FLUTES, self.SELECT_DISH)
            self._sprites[k] = (p.finish(), p.px)
        return self._sprites[k]

    SLIDER_CAP = (58, 56)

    def slider_cap(self):
        k = ("cap",)
        if k not in self._sprites:
            w, h = self.SLIDER_CAP
            p = Painter((0, 0, w + 8, h + 8), self.scale, self.narrow)
            p.rrect((2, 5, w + 6, h + 8), 4, fill=(0, 0, 0, 170))
            p.gradient((4, 4, w + 4, h + 4), (78, 80, 84), (26, 27, 29), radius=3)
            for i in range(7):
                y = 8 + i * (h - 8) / 6
                if abs(y - (4 + h / 2)) < 5:
                    continue
                p.line([(8, y), (w, y)], (16, 16, 18), 1.2)
                p.line([(8, y + 1.3), (w, y + 1.3)], (96, 98, 104), 0.6)
            p.rrect((6, 2 + h / 2, w + 2, 6 + h / 2), 1, fill=(245, 246, 250))
            self._sprites[k] = (p.finish(), None)
        return self._sprites[k][0]

    def cap_pos(self, pos):
        """Where the slider cap's sprite goes with the fader `pos` of the way down."""
        x, top, bottom = self.face.slider[:3]
        cap_w, cap_h = self.SLIDER_CAP
        return (round((x - cap_w / 2 - 4) * self.scale),
                round((top + (bottom - top) * pos - cap_h / 2 - 4) * self.scale))


# -- the drawn images on disk --------------------------------------------------
#
# Drawing is slow -- supersampled shapes, glows, chrome -- so the images a face
# takes longest over are kept on disk, in a folder keyed by the contents of the
# files here that draw them, under names keyed by the face's own.

REF_SCALE = 1.3                          # pixels a unit of the reference images


def _cache_dir():
    """Where the reference images live; CDJ_APP_CACHE overrides."""
    h = hashlib.sha1()
    here = os.path.dirname(os.path.abspath(__file__))
    for name in ("art.py", "painter.py", "keys.py", "jog_fl.py"):
        with open(os.path.join(here, name), "rb") as fh:
            h.update(fh.read())
    base = os.environ.get("CDJ_APP_CACHE") or os.path.join(tempfile.gettempdir(),
                                                          "cdj-app-art")
    return os.path.join(base, h.hexdigest()[:12])


_CACHE = None
_LOADED = {}                             # name -> reference image, once read


def _stored(name, render):
    """The reference image `name`: from memory, from disk, or rendered and
    then stored."""
    global _CACHE
    if name in _LOADED:
        return _LOADED[name]
    if _CACHE is None:
        _CACHE = _cache_dir()
        os.makedirs(_CACHE, exist_ok=True)
    path = os.path.join(_CACHE, name + ".png")
    try:
        with Image.open(path) as img:
            _LOADED[name] = img.copy()
            return _LOADED[name]
    except OSError:
        pass
    img = render()
    try:
        tmp = f"{path}.{os.getpid()}.tmp"
        img.save(tmp, "PNG")
        os.replace(tmp, path)            # atomic: two decks may store at once
    except OSError:
        pass                             # a read-only cache just costs time
    _LOADED[name] = img
    return img
