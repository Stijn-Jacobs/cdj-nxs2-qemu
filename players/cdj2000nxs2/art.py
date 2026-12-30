# SPDX-License-Identifier: GPL-2.0-or-later
"""The CDJ-2000NXS2's face, laid out in layout.py.

A gloss-black display panel, matte gunmetal side columns, brushed dark metal
around the jog, chrome search keys, translucent orange loop keys, keys outlined
by their LED, and a jog with a dimpled rubber rim between two chrome rings.
"""

import hashlib
import math
from functools import lru_cache

from PIL import Image

from app.art import REF_SCALE, Art, _stored
from app.painter import GLOSS, PRINT, PRINT_DIM, Painter
from players.cdj2000nxs2 import layout as L


class CDJ2000NXS2Art(Art):
    """Every image of the NXS2's face at one scale."""

    KEYS_STAY = True

    def __init__(self, scale, face, deck_label):
        super().__init__(scale, deck_label, face)

    # -- the static body --------------------------------------------------------

    def body(self):
        p = Painter((0, 0, L.W, L.H), self.scale, self.narrow)
        self._chassis(p)
        self._display_panel(p)
        self._left_column(p)
        self._right_column(p)
        self._jog_surround(p, L.JOG)
        self._slider_frame(p)
        for x, y, text in L.PILLS:
            self._pill(p, x, y, text)
        for x, y, text, col, _ in L.BADGES:
            self._badge(p, x, y, text, col)
        for names, margin in L.RECESSES:
            self._recess(p, L.recess_box(names, margin))
        for x, y, text in L.FRAMES:
            self._frame(p, x, y, text)
        for style, cx, cy, r in L.KNOBS:
            self._knob(p, style, cx, cy, r)
        for pts in L.PRINTED_LINES:
            p.line(pts, PRINT, 1.2)
        for t in L.TEXTS:
            p.text(t.x, t.y, t.text, t.size, PRINT, t.anchor, t.bold)
        for key in L.KEYS:
            self._key(p, key, key.look)
        p.text(900, 1207, "MULTI PLAYER", 8, PRINT)
        p.text(900, 1222, L.TITLE, 11, PRINT)
        p.text(485, 1196, self.deck_label, 16, (150, 154, 160), bold=True)
        body = p.finish()
        body.putalpha(255)
        return body

    BADGE_BOX = (25, 13)                # round a badge's middle

    def badge_box(self, x, y):
        w, h = self.BADGE_BOX
        return x - w, y - h, x + w, y + h

    def badge_sprite(self, x, y, text, color, lit=False):
        """(image, pixel position) of a badge whose lamp is off: the body has it lit."""
        p = Painter(self.badge_box(x, y), self.scale, self.narrow)
        # A hair larger, or the edge of the lit one shows round it.
        p.rrect((x - 19.8, y - 7.8, x + 19.8, y + 7.8), 2.6, fill=(80, 85, 100))
        self._badge(p, x, y, text, color, lit)
        return p.finish(), p.px

    def _chassis(self, p):
        H, W = L.H, L.W
        # The columns and the lower plate first, the raised panel over them,
        # all under the face's one light from above its left edge.
        p.rrect((0, 52, W, H), 10, fill=(4, 4, 5))
        p.lit((2, 54, 135, H - 2), (20, 20, 21), 80, (0, 52, 400, 700), radius=8)
        p.lit((837, 54, W - 2, H - 2), (26, 26, 27), 14, (837, 52, 300, 900), radius=8)
        p.lit((139, 404, 833, H - 2), (6, 6, 7), 150, L.LIGHT, brushed=True)
        p.line([(137, 404), (137, H)], (8, 8, 9), 2)
        p.line([(835, 404), (835, H)], (8, 8, 9), 2)
        # The foot at the front edge.
        p.rrect((225, H - 24, 745, H + 6), 10, fill=(18, 18, 20),
                outline=(60, 62, 66), width=1)

    def _display_panel(self, p):
        x0, y0, x1, y1 = L.TOP_BLOCK
        p.rrect((x0, y0, x1, y1 + 4), 8, fill=(4, 4, 5))
        p.gradient((x0 + 2, y0 + 2, x1 - 2, y1), (22, 22, 24), GLOSS, radius=7)
        # The slanted lip at the back of the panel.
        p.gradient((x0 + 4, 2, x1 - 4, 26), (48, 49, 52), (14, 14, 15), radius=5)
        p.line([(x0 + 6, 27), (x1 - 6, 27)], (70, 72, 76), 1)
        # Its front edge: a chrome bevel onto the brushed plate.
        p.gradient((x0, y1 - 3, x1, y1 + 5), (170, 172, 178), (40, 41, 44))
        # The screen's glass and the dark panel behind the selector.
        lx0, ly0, lx1, ly1 = L.LCD
        p.rrect((lx0 - 10, ly0 - 12, lx1 + 10, ly1 + 10), 4, fill=(2, 2, 3),
                outline=(44, 45, 48), width=1)
        p.rrect(L.SELECT_PANEL, 10, fill=(24, 25, 27), outline=(60, 62, 66), width=1)
        # The source keys hang on one line.
        p.line([(188, 74), (188, 234)], (120, 122, 128), 1)
        # A gloss reflection across the panel.
        p.glow((137, 0, 520, 402), lambda d, c: d.polygon([p.p(137, 250), p.p(430, 0), p.p(520, 0),
                                       p.p(230, 402), p.p(137, 402)], fill=c),
               (255, 255, 255), 30, 0.05, over=True)

    def _left_column(self, p):
        # USB socket: a chrome frame around the port. Its lit look (the port
        # opening's own indicator frame) is drawn as key usb_indicator, over
        # this same box.
        p.rrect(L.USB_PORT, 5, fill=(10, 10, 11))
        p.gradient((20, 70, 78, 124), (200, 202, 208), (110, 112, 118), radius=4)
        p.rrect((27, 78, 71, 110), 3, fill=(14, 14, 15))
        p.rrect((33, 84, 65, 94), 1, fill=(62, 64, 68))
        p.line([(40, 150), (56, 150)], PRINT, 1)
        p.rrect((97, 72, 111, 82), 1, outline=PRINT, width=1)
        p.line([(94, 84), (114, 84)], PRINT, 1)
        # SD slot: a recess with its light bar. SD isn't modelled, so the bar
        # is drawn dark -- there is no measured signal to light it from.
        p.rrect((18, 188, 122, 246), 4, fill=(8, 8, 9), outline=(70, 72, 76), width=1)
        p.rrect((26, 196, 114, 228), 2, fill=(20, 20, 22))
        p.rrect((30, 237, 110, 241), 1, fill=(50, 52, 56))
        p.rrect((54, 255, 62, 267), 1, outline=PRINT, width=1)
        # The hot cue ladder.
        for x in (26, 115):
            for y0, y1 in ((330, 366), (404, 440), (478, 514), (554, 596)):
                p.line([(x, y0 + 10), (x, y1 - 4)], PRINT_DIM, 1)

    def _right_column(self, p):
        p.circle(900, 99, 2.5, fill=(200, 20, 20))
        p.d.arc(p.c(882, 70, 6), 300, 240, fill=PRINT, width=p.w(1.3))
        p.line([(882, 62), (882, 70)], PRINT, 1.3)
        # The jog mode panel.
        p.rrect((843, 504, 958, 554), 4, fill=(16, 16, 17), outline=(70, 72, 76),
                width=1)

    def _slider_frame(self, p):
        x0, y0, x1, y1 = L.SLIDER_FRAME
        p.rrect((x0, y0, x1, y1), 5, fill=(8, 8, 9), outline=(64, 66, 70), width=1)
        p.rrect((x0 + 5, y0 + 6, x1 - 5, y1 - 22), 3, fill=(20, 21, 23))
        for i in range(24):
            y = y0 + 16 + i * (y1 - y0 - 44) / 23
            p.line([(x0 + 8, y), (x1 - 8, y)], (44, 45, 48), 1.2)
        p.rrect((897, y0 + 12, 903, y1 - 28), 3, fill=(0, 0, 0))
        top, bottom = L.SLIDER[1], L.SLIDER[2]
        for i in range(28):
            p.circle(857, top + i * (bottom - top) / 27, 1, fill=PRINT_DIM)
        p.rrect((838, 994, 850, 999), 1, fill=(200, 230, 40))

    def _recess(self, p, box):
        """A well a key group sits in: a shallow stadium, its top edge in
        shadow and a faint lip of light along its bottom."""
        x0, y0, x1, y1 = box
        r = (y1 - y0) / 2
        p.rrect((x0, y0 + 0.5, x1, y1 + 1), r, fill=(58, 59, 62))
        p.rrect(box, r, fill=(14, 14, 15))
        p.gradient((x0 + 0.8, y0 + 1.2, x1 - 0.8, y1 - 0.4), (30, 30, 32), (44, 44, 47),
                   radius=r - 1)

    def centre_pointer(self, step):
        """The pointer at `step` turns, in canvas pixels: the black gap it
        clears in the ticks (a polygon) and its two red marks (lines)."""
        cx, cy, _ = L.JOG
        s = self.scale
        r_in, r_out = [v * s for v in self.CENTRE_R]
        r_in -= 0.5
        r_out += 1
        a0 = step * 360 - 90
        arc = [math.radians(a0 + self.CENTRE_GAP * i / 8) for i in range(9)]
        gap = [(cx * s + r_out * math.cos(a), cy * s + r_out * math.sin(a)) for a in arc]
        gap += [(cx * s + r_in * math.cos(a), cy * s + r_in * math.sin(a))
                for a in reversed(arc)]
        marks = []
        for da in (-1.2, 1.2):
            a = math.radians(a0 + da)
            marks.append([(cx * s + (r_in + 1.5 * s) * math.cos(a),
                           cy * s + (r_in + 1.5 * s) * math.sin(a)),
                          (cx * s + (r_in + 11 * s) * math.cos(a),
                           cy * s + (r_in + 11 * s) * math.sin(a))])
        return gap, marks


# -- every size from one reference render -------------------------------------
#
# Drawing is slow -- supersampled shapes, glows, chrome: about 0.7 s for the
# body and 0.5 s per jog phase at scale 1 -- and a window resize needs every
# image again. So each image is drawn once, at REF_SCALE, and every smaller
# size is a LANCZOS downscale of it (~30 ms for the body), which is what the
# supersampling does anyway. The reference images are kept on disk (art.py),
# so a later start draws nothing at all.

_REFS = {}                               # deck label -> the reference Art


@lru_cache(maxsize=1)
def _sources():
    """What the reference images are named after: this file's and layout.py's contents."""
    h = hashlib.sha1()
    for source in (__file__, L.__file__):
        with open(source, "rb") as fh:
            h.update(fh.read())
    return h.hexdigest()[:12]


class ScaledArt(CDJ2000NXS2Art):
    """The face with its images downscaled from the reference's."""

    def __init__(self, scale, face, deck_label):
        super().__init__(scale, face, deck_label)
        if deck_label not in _REFS:
            _REFS[deck_label] = CDJ2000NXS2Art(REF_SCALE, face, deck_label)
        self.ref = _REFS[deck_label]

    def _fit(self, name, box, render):
        """(image, pixel position) of the reference's `name` at this scale,
        placed on `box` (face units) exactly as a Painter would place it."""
        k = ("fit", name)
        if k not in self._sprites:
            img = _stored(f"nxs2-{_sources()}-{name}", render)
            s = self.scale
            px = (round(box[0] * s), round(box[1] * s))
            size = (max(1, round(box[2] * s) - px[0]), max(1, round(box[3] * s) - px[1]))
            self._sprites[k] = (img.resize(size, Image.LANCZOS), px)
        return self._sprites[k]

    def body(self):
        label = self.deck_label.replace(" ", "_")
        return self._fit(f"body-{label}", (0, 0, L.W, L.H), self.ref.body)[0]

    def key_sprite(self, key, lit, down, look):
        return self._fit(f"key-{key.name}-{int(lit)}{int(down)}-{look}", self.key_box(key),
                         lambda: self.ref.key_sprite(key, lit, down, look)[0])

    def dim_sprite(self, key, look):
        return self._fit(f"key-{key.name}-dim-{look}", self.key_box(key), lambda: self.ref.dim_sprite(key, look)[0])

    def badge_sprite(self, x, y, text, color, lit=False):
        return self._fit(f"badge-{text}-{int(lit)}", self.badge_box(x, y),
                         lambda: self.ref.badge_sprite(x, y, text, color, lit)[0])

    def jog_sprite(self, phase):
        phase = int(phase) % self.JOG_PHASES
        return self._fit(f"jog-{phase}", self.jog_box(),
                         lambda: self.ref.jog_sprite(phase)[0])

    def centre_sprite(self, live):
        return self._fit(f"centre-{int(live)}", self.centre_box(),
                         lambda: self.ref.centre_sprite(live)[0])

    def jog_display_sprite(self, display):
        d = display
        return self._fit(f"jogfl-{d.position}-{d.cue}-{d.vinyl:d}{d.touch:d}{d.audio_memory:d}", self.centre_box(),
                         lambda: self.ref.jog_display_sprite(display)[0])

    def ring_sprite(self, white, red):
        return self._fit(f"ring-{white}{red}", self.ring_box(),
                         lambda: self.ref.ring_sprite(white, red)[0])

    def select_sprite(self, phase, down):
        phase = int(phase) % self.SELECT_PHASES
        return self._fit(f"select-{phase}{int(down)}", self.select_box(),
                         lambda: self.ref.select_sprite(phase, down)[0])

    def slider_cap(self):
        w, h = self.SLIDER_CAP
        return self._fit("cap", (0, 0, w + 8, h + 8), self.ref.slider_cap)[0]


def make_art(scale, face, deck_label):
    """The Art for a face at `scale`: downscaled from the reference when it is
    smaller than that, drawn directly when larger."""
    if scale <= REF_SCALE:
        return ScaledArt(scale, face, deck_label)
    return CDJ2000NXS2Art(scale, face, deck_label)
