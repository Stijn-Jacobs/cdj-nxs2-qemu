# SPDX-License-Identifier: GPL-2.0-or-later
"""The tools every face is drawn with: the materials, the panel print, the
Painter and the shapes more than one control has.

Nothing is loaded from disk except the fonts. Shapes are drawn with
Pillow at SS times the target size and scaled down, which gives the curves
their anti-aliasing.
"""

import math
import os
import random
from functools import lru_cache

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

SS = 3                                   # supersampling factor

PRINT = (225, 228, 232)                  # panel lettering
POINTER_RED = (255, 42, 32)              # the jog display's pointer marks
PRINT_DIM = (150, 154, 160)
GUNMETAL_TOP = (50, 51, 54)
GUNMETAL_BOTTOM = (30, 31, 33)
GLOSS = (9, 9, 10)

# Panel print is a Helvetica-style grotesque, as on the hardware: Helvetica
# itself where the system has it, Arial or a metric twin elsewhere.
# (file, .ttc index or None).
_FONT_FILES = {
    True: [("/System/Library/Fonts/Helvetica.ttc", 1),
           ("arialbd.ttf", None),
           ("/System/Library/Fonts/Supplemental/Arial Bold.ttf", None),
           ("LiberationSans-Bold.ttf", None), ("NimbusSans-Bold.otf", None),
           ("DejaVuSans-Bold.ttf", None)],
    False: [("/System/Library/Fonts/Helvetica.ttc", 0),
            ("arial.ttf", None),
            ("/System/Library/Fonts/Supplemental/Arial.ttf", None),
            ("LiberationSans-Regular.ttf", None), ("NimbusSans-Regular.otf", None),
            ("DejaVuSans.ttf", None)],
}
TRACKING = 0.05                          # letter spacing, a fraction of the size
PLAIN = "plain"                          # the cut (Painter.narrow) printed without it
HEROS = "heros"                          # the cut in the Helvetica of fonts/, the same on every system
MEDIUM = "heros medium"                  # that in one weight between its regular and bold
# The condensed cut the AlphaTheta-era panels print in.
_NARROW_FILES = {
    True: [("/System/Library/Fonts/Supplemental/Arial Narrow Bold.ttf", None), ("ARIALNB.TTF", None),
           ("LiberationSansNarrow-Bold.ttf", None), ("NimbusSansNarrow-Bold.otf", None)],
    False: [("/System/Library/Fonts/Supplemental/Arial Narrow.ttf", None), ("ARIALN.TTF", None),
            ("LiberationSansNarrow-Regular.ttf", None), ("NimbusSansNarrow-Regular.otf", None)],
}
# TeX Gyre Heros, under the GUST Font License beside it.
_FONTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts")
_HEROS_FILES = {True: [(os.path.join(_FONTS, "texgyreheros-bold.otf"), None)],
                False: [(os.path.join(_FONTS, "texgyreheros-regular.otf"), None)]}
_CUTS = {PLAIN: {True: [], False: []}, HEROS: _HEROS_FILES, True: _NARROW_FILES,
         MEDIUM: dict.fromkeys((True, False), _HEROS_FILES[False])}
_CUT_TRACKING = {PLAIN: 0.0, HEROS: 0.0, MEDIUM: 0.0}
MEDIUM_STEM = 0.055                      # what its stems gain, a fraction of the size


@lru_cache(maxsize=None)
def font(px, bold=False, narrow=False):
    """A TrueType font at px pixels, whichever this system has; `narrow` its
    condensed cut where there is one, or one of the cuts named above."""
    px = max(4, int(round(px)))
    for name, style in (_CUTS[narrow][bold] if narrow else []) + _FONT_FILES[bold]:
        try:
            if isinstance(style, int):
                f = ImageFont.truetype(name, px, index=style)
            else:
                f = ImageFont.truetype(name, px)
                if style:
                    f.set_variation_by_name(style)
            # macOS's Helvetica opens below 8 px and then cannot draw ("division by zero", FreeType 2.14.3)
            f.getmask("0")
            return f
        except (OSError, ValueError):
            continue
    try:
        return ImageFont.load_default(size=px)      # Pillow >= 10.1
    except TypeError:
        return ImageFont.load_default()


def _tracking(narrow):
    return _CUT_TRACKING.get(narrow, TRACKING)


def text_width(text, px, bold=False, narrow=False):
    """How wide `text` prints at px pixels, letter spacing included."""
    f = font(px, bold, narrow)
    return sum(f.getlength(ch) for ch in text) + _tracking(narrow) * px * max(0, len(text) - 1)


def _mix(a, b, t):
    return tuple(int(round(x + (y - x) * t)) for x, y in zip(a, b))


def _dim(c, t=0.28):
    """An LED that is off still shows its colour faintly through the lens."""
    return _mix((12, 12, 13), c, t)


def _clip_alpha(layer, under):
    """layer, visible only where `under` is opaque."""
    layer.putalpha(ImageChops.multiply(layer.getchannel("A"), under.getchannel("A")))
    return layer


@lru_cache(maxsize=64)
def _conic(lobes, spin, tint):
    """The chrome's light, small: it is smooth, so it scales up cleanly."""
    n = 128
    img = Image.new("RGB", (n, n))
    d = ImageDraw.Draw(img)
    for a in range(0, 360, 2):
        v = 0.5 + 0.5 * math.cos(math.radians(lobes * (a - 35 - spin)))
        g = int(70 + 170 * v)
        d.pieslice((-n // 2, -n // 2, n + n // 2, n + n // 2), a, a + 2.5,
                   fill=tuple(max(0, min(255, g + t)) for t in tint))
    return img.filter(ImageFilter.GaussianBlur(1.0))


def selector(p, cx, cy, r, turn, down, flutes=18, dish=1.32, chrome=False, ring=True, black=False, dull=False):
    """The rotary selector of the NXS2 and the players after it: a dark gloss
    dish, the white light ring in it, and a black knob fluted round its skirt
    under a spun chrome top, turned `turn` degrees. `r` reaches the ring's
    outside edge; `chrome` a bright spun-metal dish instead of a dark one,
    `black` a darker one, `ring` False a selector without the light, `dull` a
    knob whose top is dark metal."""
    d = r * dish
    p.circle(cx, cy + 1.5, d + 1, fill=(0, 0, 0, 170))
    p.circle(cx, cy, d, fill=(2, 2, 3))
    shade = 18 if chrome else 112 if black or not ring else 62
    p.chrome(cx, cy, d - 0.8, tint=(-shade, -shade, 2 - shade), lobes=2, spin=-25)
    p.circle(cx, cy, r + 1.4, fill=(4, 4, 5))
    if ring:
        p.glow((cx - r, cy - r, cx + r, cy + r),
               lambda dr, col: dr.ellipse(p.c(cx, cy, r * 0.93), outline=col, width=p.w(r * 0.16)),
               (235, 240, 255), r * 0.06, 0.9)
        p.circle(cx, cy, r * 0.93, outline=(248, 250, 255), width=r * 0.13)
    fluted_knob(p, cx, cy, r * 0.72, turn, down, flutes, tint=(-112, -112, -111) if dull else (-40, -40, -38))


def fluted_knob(p, cx, cy, r, turn, down, flutes, chrome=True, tint=(-40, -40, -38)):
    """A black endless knob fluted round its skirt under a spun chrome top,
    or a black one."""
    p.circle(cx, cy, r + 0.6, fill=(0, 0, 0))
    p.gradient((cx - r, cy - r, cx + r, cy + r), (70, 70, 74), (18, 18, 20), ellipse=True)
    for i in range(flutes):
        a = math.radians(i * 360 / flutes + turn)
        p.circle(cx + r * 0.98 * math.cos(a), cy + r * 0.98 * math.sin(a), r * 0.12, fill=(8, 8, 9))
    top = r * 0.74
    p.circle(cx, cy, top + 0.9, fill=(6, 6, 7))
    if chrome:
        p.chrome(cx, cy, top, tint=tint, lobes=3, spin=turn + (15 if down else 0))
    else:
        p.dome(cx, cy, top, (12, 12, 13) if down else (24, 24, 26))


# The light's falloff exp(-d) as a table, FALLOFF_STEPS pixels a unit of d,
# its centre at (128, 128): mapping a plate onto it is one affine transform
# where working exp() out per pixel cost seconds a face.
FALLOFF_STEPS = 24


@lru_cache(maxsize=1)
def _falloff():
    table = Image.new("L", (256, 256))
    table.putdata([int(255 * math.exp(-math.hypot(i % 256 + 0.5 - 128, i // 256 + 0.5 - 128) / FALLOFF_STEPS))
                   for i in range(256 * 256)])
    return table


class Painter:
    """A supersampled RGBA canvas over a box of face units."""

    def __init__(self, box, scale, narrow=False):
        self.scale = scale
        self.narrow = narrow            # print in the condensed cut
        self.k = scale * SS
        x0, y0, x1, y1 = box
        self.px = (round(x0 * scale), round(y0 * scale))
        self.size = (max(1, round(x1 * scale) - self.px[0]),
                     max(1, round(y1 * scale) - self.px[1]))
        self.img = Image.new("RGBA", (self.size[0] * SS, self.size[1] * SS),
                             (0, 0, 0, 0))
        self.d = ImageDraw.Draw(self.img)
        self.off = (0, 0)               # a glow layer's origin, while drawing it

    # Unit coordinates to supersampled pixels, and unit lengths to pixels.
    def p(self, x, y):
        return ((x * self.scale - self.px[0]) * SS - self.off[0],
                (y * self.scale - self.px[1]) * SS - self.off[1])

    def n(self, v):
        return v * self.k

    def w(self, v):
        return max(1, round(self.n(v)))

    def b(self, box):
        x0, y0 = self.p(box[0], box[1])
        x1, y1 = self.p(box[2], box[3])
        return (x0, y0, x1, y1)

    def c(self, cx, cy, r):
        x, y = self.p(cx, cy)
        r = self.n(r)
        return (x - r, y - r, x + r, y + r)

    def rrect(self, box, radius, fill=None, outline=None, width=0):
        self.d.rounded_rectangle(self.b(box), radius=self.n(radius), fill=fill,
                                 outline=outline, width=self.w(width) if outline else 0)

    def circle(self, cx, cy, r, fill=None, outline=None, width=0):
        self.d.ellipse(self.c(cx, cy, r), fill=fill, outline=outline,
                       width=self.w(width) if outline else 0)

    def line(self, pts, fill, width=1):
        self.d.line([self.p(x, y) for x, y in pts], fill=fill, width=self.w(width))

    def _paste(self, fill, box, radius=0, ellipse=False):
        """Paste fill(w, h) over a rounded rectangle (or the ellipse in box)."""
        fx0, fy0, fx1, fy1 = self.b(box)
        x0, y0 = int(math.floor(fx0)), int(math.floor(fy0))
        w = max(1, int(math.ceil(fx1)) - x0)
        h = max(1, int(math.ceil(fy1)) - y0)
        mask = Image.new("L", (w, h), 0)
        local = (fx0 - x0, fy0 - y0, fx1 - x0, fy1 - y0)
        if ellipse:
            ImageDraw.Draw(mask).ellipse(local, fill=255)
        else:
            ImageDraw.Draw(mask).rounded_rectangle(local, radius=self.n(radius),
                                                   fill=255)
        self.img.paste(fill(w, h), (x0, y0), mask)

    @staticmethod
    def _ramp(w, h, top, bottom):
        ramp = Image.linear_gradient("L").resize((w, h))
        bands = [ramp.point(lambda v, a=a, b=b: int(a + (b - a) * v / 255))
                 for a, b in zip(top[:3], bottom[:3])]
        return Image.merge("RGB", bands)

    def gradient(self, box, top, bottom, radius=0, ellipse=False):
        """A vertical gradient, top colour to bottom colour."""
        self._paste(lambda w, h: self._ramp(w, h, top, bottom).convert("RGBA"),
                    box, radius, ellipse)

    def brushed(self, box, top, bottom, radius=0, seed=7):
        """Dark metal brushed top to bottom: a gradient with fine streaks."""
        def fill(w, h):
            base = self._ramp(w, h, top, bottom)
            rnd = random.Random(seed)
            cols = max(1, w // SS)
            streak = Image.new("L", (cols, 1))
            streak.putdata([rnd.randint(90, 255) for _ in range(cols)])
            streak = streak.resize((w, h), Image.NEAREST)
            lit = ImageChops.multiply(base, Image.merge("RGB", [streak] * 3))
            return Image.blend(base, ImageChops.add(base, lit, 1.6), 0.5).convert("RGBA")
        self._paste(fill, box, radius)

    def lit(self, box, base, peak, light, radius=0, brushed=False, seed=7, grain=0):
        """A surface under the face's light: base colour plus `peak` more at
        the light, falling off with distance -- light = (x, y, reach across,
        reach down) in face units. brushed adds the plate's fine streaks,
        top to bottom, or side to side if it is "across"; grain a matte
        finish's speckle of that many levels, drawn out along the streaks of a
        brushed one."""
        lx, ly, rx, ry = light
        x0, y0, x1, y1 = box

        def fill(w, h):
            sw, sh = max(1, w // 8), max(1, h // 8)
            across, down = (x1 - x0) / sw / rx * FALLOFF_STEPS, (y1 - y0) / sh / ry * FALLOFF_STEPS
            mask = _falloff().transform(
                (sw, sh), Image.AFFINE,
                (across, 0, 128 + (x0 - lx) / rx * FALLOFF_STEPS, 0, down, 128 + (y0 - ly) / ry * FALLOFF_STEPS),
                Image.BILINEAR, fillcolor=0)
            mask = mask.resize((w, h), Image.BILINEAR)
            lo = Image.new("RGB", (w, h), base)
            hi = Image.new("RGB", (w, h), tuple(min(255, c + peak) for c in base))
            out = Image.composite(hi, lo, mask)
            if brushed:
                rnd = random.Random(seed)
                across = brushed == "across"
                n = max(1, (h if across else w) // SS)
                streak = Image.new("L", (1, n) if across else (n, 1))
                streak.putdata([rnd.randint(90, 255) for _ in range(n)])
                streak = streak.resize((w, h), Image.NEAREST)
                streaks = ImageChops.multiply(out, Image.merge("RGB", [streak] * 3))
                out = Image.blend(out, ImageChops.add(out, streaks, 1.6), 0.5)
            if grain:
                long_x, long_y = (1, 1) if not brushed else (90, 1) if brushed == "across" else (1, 90)
                speck = Image.effect_noise((max(1, w // SS // long_x), max(1, h // SS // long_y)), grain).resize(
                    (w, h), Image.BILINEAR if brushed else Image.NEAREST)
                out = ImageChops.add(out, Image.merge("RGB", [speck] * 3), 1, -128)
            return out.convert("RGBA")
        self._paste(fill, box, radius)

    def chrome(self, cx, cy, r, tint=(0, 0, 0), lobes=2, spin=0):
        """Spun chrome: light and dark lobes around the centre."""
        def fill(w, h):
            return _conic(lobes, spin, tint).resize((w, h), Image.BICUBIC).convert("RGBA")
        self._paste(fill, (cx - r, cy - r, cx + r, cy + r), ellipse=True)

    def dome(self, cx, cy, r, base=(14, 14, 15)):
        """A glossy black dome: a dark disc with a soft highlight on top."""
        self.gradient((cx - r, cy - r, cx + r, cy + r), _mix(base, (80, 82, 88), 0.5),
                      base, ellipse=True)
        self.glow((cx - r, cy - r, cx + r, cy + r), lambda d, c: d.ellipse(self.c(cx - r * 0.18, cy - r * 0.42, r * 0.42),
                                         fill=c), (255, 255, 255), r * 0.25, 0.35,
                  over=True)

    def text(self, x, y, text, px, fill, anchor="mm", bold=False):
        """Panel print, letter-spaced like the hardware's. Lines of a
        multi-line text are centred on each other."""
        if not text:
            return
        n = self.n(px)
        lines = text.split("\n")
        lead = n * 1.12
        top = self.p(x, y)[1] - {"t": 0, "a": 0, "m": lead * (len(lines) - 1) / 2,
                                 "s": lead * (len(lines) - 1),
                                 "b": lead * (len(lines) - 1),
                                 "d": lead * (len(lines) - 1)}[anchor[1]]
        f = font(n, bold, self.narrow)
        for i, line in enumerate(lines):
            w = text_width(line, n, bold, self.narrow)
            x0 = self.p(x, y)[0] - {"l": 0, "m": w / 2, "r": w}[anchor[0]]
            cy = top + i * lead
            for ch in line:
                self.d.text((x0, cy), ch, font=f, fill=fill, anchor="l" + anchor[1])
                if self.narrow == MEDIUM:
                    self.d.text((x0 + MEDIUM_STEM * n, cy), ch, font=f, fill=fill, anchor="l" + anchor[1])
                x0 += f.getlength(ch) + _tracking(self.narrow) * n

    def char(self, cx, cy, r, deg, ch, px, fill, flip=False):
        """One bold character of print that follows a circle: centred `deg`
        clockwise from the top at radius r, its foot to the centre, or away
        from it with `flip`."""
        n = self.n(px)
        side = round(n * 2)
        cell = Image.new("RGBA", (side, side), fill[:3] + (0,))
        ImageDraw.Draw(cell).text((side / 2, side / 2), ch, font=font(n, True, self.narrow), fill=fill, anchor="mm")
        cell = cell.rotate(-(deg - 180 if flip else deg), Image.BICUBIC)
        a = math.radians(deg - 90)
        x, y = self.p(cx + r * math.cos(a), cy + r * math.sin(a))
        self.img.alpha_composite(cell, (round(x - side / 2), round(y - side / 2)))

    def glow(self, box, draw_fn, color, blur, strength=1.0, over=False):
        """A soft light: draw_fn's shape (inside box) in color, blurred.

        Underneath what is drawn so far, like light around a key, or `over`
        it and clipped to it, like a reflection. Only the box plus the blur's
        reach is processed, which keeps a full-face render fast.
        """
        m = blur * 3
        fx0, fy0, fx1, fy1 = self.b((box[0] - m, box[1] - m, box[2] + m, box[3] + m))
        x0, y0 = max(0, int(fx0)), max(0, int(fy0))
        x1 = min(self.img.size[0], int(math.ceil(fx1)))
        y1 = min(self.img.size[1], int(math.ceil(fy1)))
        if x1 <= x0 or y1 <= y0:
            return
        layer = Image.new("RGBA", (x1 - x0, y1 - y0), (0, 0, 0, 0))
        self.off = (x0, y0)
        try:
            draw_fn(ImageDraw.Draw(layer), color + (int(255 * strength),))
        finally:
            self.off = (0, 0)
        # A wide blur runs on a smaller copy: the result is as smooth, and
        # blurring at full supersampled size cost most of a face's build.
        shrink = max(1, int(self.n(blur) // 4))
        if shrink > 1:
            size = layer.size
            layer = layer.resize((max(1, size[0] // shrink), max(1, size[1] // shrink)), Image.BOX)
            layer = layer.filter(ImageFilter.GaussianBlur(self.n(blur) / shrink)).resize(size, Image.BILINEAR)
        else:
            layer = layer.filter(ImageFilter.GaussianBlur(self.n(blur)))
        under = self.img.crop((x0, y0, x1, y1))
        if over:
            out = Image.alpha_composite(under, _clip_alpha(layer, under))
        else:
            out = Image.alpha_composite(layer, under)
        self.img.paste(out, (x0, y0))
        self.d = ImageDraw.Draw(self.img)

    def width(self, text, px, bold=True):
        """How wide `text` prints at px, in face units."""
        return text_width(text, self.n(px), bold, self.narrow) / self.k

    def finish(self):
        return self.img.resize(self.size, Image.LANCZOS)


def bezel(p, glass, B):
    """A screen's bezel, B wide round its glass: the display panel's gloss
    black and its chrome front edge."""
    x0, y0, x1, y1 = glass
    p.rrect((x0 - B - 2, y0 - B - 2, x1 + B + 2, y1 + B + 5), 9, fill=(4, 4, 5))
    p.gradient((x0 - B, y0 - B, x1 + B, y1 + B), (26, 26, 28), GLOSS, radius=8)
    p.gradient((x0 - B + 4, y1 + B - 2, x1 + B - 4, y1 + B + 3),
               (170, 172, 178), (40, 41, 44), radius=2)
    # The glass's own edge; the screen image covers the inside.
    p.rrect((x0 - 2, y0 - 2, x1 + 2, y1 + 2), 3, fill=(2, 2, 3),
            outline=(48, 49, 52), width=1)
