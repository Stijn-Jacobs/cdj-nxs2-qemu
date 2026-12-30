# SPDX-License-Identifier: GPL-2.0-or-later
"""The strip under the decks: each deck's state in a few plain words, and
what the control under the mouse does.

Quiet when all is well: a running deck is one grey line, and only a deck
that is waiting or offline says so in a warmer tone. Drawn in the face's own
type (painter.py's Helvetica-style print) so the window reads as one product,
at the display's pixel density like the rest of the window.
"""

from PIL import Image, ImageDraw

from app import gfx, painter as ART

BG = (11, 11, 12)
RULE = (29, 30, 33)
NAME = (185, 189, 196)
TEXT = (125, 130, 138)
WARN = (200, 154, 74)
ON_WARN = (20, 16, 8)


class StatusBar:
    H = 26                              # points
    PAD = 16
    TEXT_PT = 12

    def __init__(self):
        self.shown = None
        self.surf = None
        self.spots = []                 # (x0, x1, what a click there means), points: a deck's place, or HELP

    HELP = "help"
    OWN = "own"                         # (OWN, i): the window button beside deck i's name

    def at(self, x):
        """What is under `x` (points): the place of a deck in `decks`, HELP or None."""
        return next((what for x0, x1, what in self.spots if x0 <= x < x1), None)

    def show(self, width, ratio, decks, help_text, banner=None, help_button=False, own=()):
        """decks: [(name, state, ok)] -- a deck's name, its state in words and
        whether that state is the normal one; help_text: shown on the right, or
        several, the first that fits; own: for each deck that can have a window of
        its own whether it has, which gives it a button; banner: a
        line the whole window waits on, first and on a filled ground; help_button:
        a "?" at the right end.
        True when the strip was drawn anew (self.surf)."""
        state = (tuple(decks), help_text, width, ratio, banner, help_button, tuple(own))
        if state == self.shown:
            return False
        self.shown = state
        r = ratio
        w, h = max(1, round(width * r)), round(self.H * r)
        img = Image.new("RGB", (w, h), BG)
        d = ImageDraw.Draw(img)
        d.line([(0, 0), (w, 0)], fill=RULE, width=max(1, round(r)))
        font = ART.font(self.TEXT_PT * r)
        mid = h / 2
        x = self.PAD * r
        if banner:
            box = [x - 8 * r, 3 * r, x + font.getlength(banner) + 8 * r, h - 3 * r]
            d.rounded_rectangle(box, radius=4 * r, fill=WARN)
            x = self._text(d, font, x, mid, banner, ON_WARN) + 28 * r
        self.spots = []
        for i, (name, words, ok) in enumerate(decks):
            left = x
            x = self._text(d, font, x, mid, name, NAME) + 10 * r
            x = self._text(d, font, x, mid, words, TEXT if ok else WARN) + 28 * r
            self.spots.append(((left - 8 * r) / r, (x - 20 * r) / r, i))
            if i < len(own):
                x = self._window_button(d, x - 18 * r, mid, r, own[i])
                self.spots.append(((x - 36 * r) / r, (x - 14 * r) / r, (self.OWN, i)))
        right = w - self.PAD * r
        if help_button:
            half = 9 * r
            d.ellipse([right - 2 * half, mid - half, right, mid + half], outline=NAME, width=max(1, round(r)))
            d.text((right - half, mid), "?", font=font, fill=NAME, anchor="mm")
            self.spots.insert(0, ((right - 2 * half) / r - 6, width, self.HELP))
            right -= 2 * half + 14 * r
        room = right - x
        if help_text and room > 40 * r:
            d.text((right, mid), self._fit(font, help_text, room),
                   font=font, fill=TEXT, anchor="rm")
        self.surf = gfx.surface(img)
        return True

    @staticmethod
    def _text(d, font, x, y, text, fill):
        d.text((x, y), text, font=font, fill=fill, anchor="lm")
        return x + font.getlength(text)

    @staticmethod
    def _window_button(d, x, mid, r, out):
        """Two windows, one before the other; the front one filled while the
        deck has its own. The x after it, its space included."""
        line = max(1, round(r))
        d.rectangle([x, mid - 6 * r, x + 9 * r, mid + 2 * r], outline=TEXT, width=line)
        d.rectangle([x + 4 * r, mid - 2 * r, x + 13 * r, mid + 6 * r], outline=NAME, width=line, fill=NAME if out else BG)
        return x + 33 * r

    @staticmethod
    def _fit(font, text, room):
        """text, or the first of several that fits, cut with an ellipsis to
        `room` pixels."""
        if isinstance(text, tuple):
            text = next((t for t in text if font.getlength(t) <= room), text[-1])
        if font.getlength(text) <= room:
            return text
        while text and font.getlength(text + "…") > room:
            text = text[:-1]
        return text.rstrip() + "…"
