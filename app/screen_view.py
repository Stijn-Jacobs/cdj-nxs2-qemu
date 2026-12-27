# SPDX-License-Identifier: GPL-2.0-or-later
"""The deck's screen on its own, larger than the drawn face can hold it.

The NXS2's 7-inch screen is a small part of a tall deck, so a face that fits
a monitor shows it small. A ScreenSlot shows one deck's screen at any size
(keeping its shape) at a place in a view, and it is a touch screen like the one
on the face. A face's dock holds a slot per deck in a panel drawn like the
deck, beside the faces; a ScreenWindow holds one in a window of its own.

Sizes and places are in points, as the window lays itself out; each is drawn
at the display's pixel density (ratio pixels a point), so a docked screen at
its own 800 x 480 points is 1600 x 960 pixels on a Retina display: every deck
pixel exactly two by two.
"""

import pygame

import gfx

BG = (5, 5, 5)


def fit(lcd, w, h):
    """The largest size of `lcd`'s shape inside w x h."""
    s = max(0.1, min(w / lcd[0], h / lcd[1]))
    return max(1, round(lcd[0] * s)), max(1, round(lcd[1] * s))


class ScreenSlot:
    """One deck's screen at `origin`, `size` big (points) in a view drawn at
    `ratio` pixels a point.

    It is a sink of the deck (FaceDeckView.add_sink): the deck hands it frames at
    px_size through show()."""

    def __init__(self, deck, origin, size, ratio):
        self.deck = deck
        self.origin = self.size = self.px_size = None
        self.ratio = ratio
        self.surf = None
        self.changed = False
        self.place(origin, size, ratio)

    def place(self, origin, size, ratio):
        self.origin = tuple(origin)
        size = tuple(size)
        px_size = (max(1, round(size[0] * ratio)), max(1, round(size[1] * ratio)))
        self.size, self.ratio = size, ratio
        if px_size != self.px_size:
            self.px_size = px_size
            self.surf = pygame.Surface(px_size)
            self.surf.fill((0, 0, 0))
            self.changed = True
            self.deck.views_changed()

    @property
    def px_origin(self):
        return round(self.origin[0] * self.ratio), round(self.origin[1] * self.ratio)

    def show(self, img):
        if img is not None and img.size == self.px_size:
            self.surf = gfx.surface(img, self.surf)
            self.changed = True

    def contains(self, pos):
        x, y = pos[0] - self.origin[0], pos[1] - self.origin[1]
        return 0 <= x < self.size[0] and 0 <= y < self.size[1]

    def touch(self, pos, down):
        """The mouse at pos (points in the slot's view): a touch on the screen."""
        w, h = self.deck.face.touch
        x = (pos[0] - self.origin[0]) * w / self.size[0]
        y = (pos[1] - self.origin[1]) * h / self.size[1]
        if down and not (0 <= x < w and 0 <= y < h):
            return
        self.deck.touch_at(x, y, down)

    def hover(self):
        self.deck.on_hover(self.deck, f"deck {self.deck.number} screen: click to touch")


class ScreenWindow:
    """A deck's screen in a window of its own, resizable, touchable; F11 there
    for full screen."""

    def __init__(self, deck, on_close):
        self.deck = deck
        self.on_close = on_close
        lcd = deck.face.frame
        self.win = pygame.Window(f"Deck {deck.number} screen", lcd,
                                 allow_high_dpi=True, resizable=True)
        self.win.minimum_size = (200, 120)
        self.view = ScreenSlot(deck, (0, 0), lcd, self._ratio())
        self.full = False
        self.redraw = True
        self.grab = False

    @property
    def id(self):
        return self.win.id

    def _ratio(self):
        return self.win.get_surface().get_width() / max(1, self.win.size[0])

    def resized(self):
        w, h = self.win.size
        size = fit(self.deck.face.frame, w, h)
        self.view.place(((w - size[0]) // 2, (h - size[1]) // 2), size, self._ratio())
        self.redraw = True

    def fullscreen(self):
        self.full = not self.full
        if self.full:
            self.win.set_fullscreen(desktop=True)
        else:
            self.win.set_windowed()

    def present(self):
        if not (self.redraw or self.view.changed):
            return
        surf = self.win.get_surface()
        if self.redraw:
            surf.fill(BG)
            self.redraw = False
        self.view.changed = False
        surf.blit(self.view.surf, self.view.px_origin)
        self.win.flip()

    def down(self, pos):
        self.grab = self.view.contains(pos)
        if self.grab:
            self.view.touch(pos, True)

    def drag(self, pos):
        if self.grab:
            self.view.touch(pos, True)

    def up(self, pos):
        if self.grab:
            self.grab = False
            self.view.touch(pos, False)

    def hover(self, pos):
        self.view.hover()

    def close(self):
        self.win.destroy()
        self.on_close(self)
