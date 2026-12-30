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

from PIL import Image, ImageDraw

import face as FACE
import gfx
import painter

BG = (5, 5, 5)
CAPTION_BG = (22, 23, 25)
CAPTION_TEXT = (185, 189, 196)


def fit(lcd, w, h):
    """The largest size of `lcd`'s shape inside w x h."""
    s = max(0.1, min(w / lcd[0], h / lcd[1]))
    return max(1, round(lcd[0] * s)), max(1, round(lcd[1] * s))


def screen_name(deck):
    """What a deck's screen is called; a player with its decks in one unit, or
    a mixer, goes by its own name."""
    return f"{deck.face.title} screen" if isinstance(deck.face, FACE.Console) else f"Deck {deck.number} screen"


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
        """The mouse at pos (points in the slot's view): a touch on the screen,
        where the real one is a touch screen."""
        if not self.deck.face.touch_screen:
            return
        w, h = self.deck.face.touch
        x = (pos[0] - self.origin[0]) * w / self.size[0]
        y = (pos[1] - self.origin[1]) * h / self.size[1]
        if down and not (0 <= x < w and 0 <= y < h):
            return
        self.deck.touch_at(x, y, down)

    def hover(self):
        self.deck.on_hover(self.deck, screen_name(self.deck) + (": click to touch" if self.deck.face.touch_screen else ""))


class StripView:
    """A deck of a booth shown as its screen under a caption, a view of the
    window like a face. A click on it asks for the deck itself (`on_pick`):
    at this size the screen is to look at, not to touch."""

    def __init__(self, deck, name, size, caption, ratio, on_pick):
        """size: the caption included, points."""
        self.deck, self.on_pick = deck, on_pick
        self.size = round(size[0]), round(size[1])
        self.slot = ScreenSlot(deck, (0, caption), (self.size[0], self.size[1] - caption), ratio)
        self.surf = pygame.Surface((round(self.size[0] * ratio), round(self.size[1] * ratio)))
        self.surf.fill((0, 0, 0))
        bar = Image.new("RGB", (self.surf.get_width(), round(caption * ratio)), CAPTION_BG)
        ImageDraw.Draw(bar).text((8 * ratio, bar.height / 2), name, font=painter.font(12 * ratio),
                                 fill=CAPTION_TEXT, anchor="lm")
        self.surf.blit(gfx.surface(bar), (0, 0))

    def compose(self):
        if not self.slot.changed:
            return []
        self.slot.changed = False
        return [self.surf.blit(self.slot.surf, self.slot.px_origin)]

    def down(self, pos):
        self.on_pick(self.deck)

    def hover(self, pos):
        self.deck.on_hover(self.deck, f"Deck {self.deck.number}  ·  click to bring it in")

    def nothing(self, *_):
        pass

    up = drag = wheel = popup = nothing


class ScreenWindow:
    """A deck's screen in a window of its own, `size` big (points), resizable, a
    touch screen where the real one is; F11 there for full screen."""

    def __init__(self, deck, on_close, size, hidden=False):
        self.deck = deck
        self.on_close = on_close
        self.win = pygame.Window(screen_name(deck), size,
                                 allow_high_dpi=True, resizable=True, hidden=hidden)
        self.win.minimum_size = (200, 120)
        self.view = ScreenSlot(deck, (0, 0), size, self._ratio())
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
        size = fit(self.deck.face.window_size, w, h)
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
