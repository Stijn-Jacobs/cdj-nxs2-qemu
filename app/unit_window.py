# SPDX-License-Identifier: GPL-2.0-or-later
"""A deck or the mixer of a booth in a window of its own, and where such
windows were the last time.

The view is the one the booth's window draws, taken out of it: it works the
same here, and closing this window puts it back. Where a window stood is kept
with the monitors there were, so that one last seen on a monitor that has gone
opens over the booth's window instead of out of sight.
"""

import sys

import pygame

BG = (0, 0, 0)
MARGIN = 5                              # points round the face, where the edge is drawn


def monitors():
    """The sizes of the monitors there are, as kept beside a window's place."""
    return [list(size) for size in pygame.display.get_desktop_sizes()]


def on_a_monitor(at):
    """Whether any of the place `at` (x, y, w, h points) can be seen, where the
    system says; elsewhere only the monitors' sizes tell (place_of)."""
    if sys.platform != "win32" or pygame.display.get_driver() != "windows":
        return True
    try:
        import ctypes
        from ctypes import wintypes
        scale = ctypes.windll.user32.GetDpiForSystem() / 96.0
        x, y, w, h = [round(v * scale) for v in at]
        rect = wintypes.RECT(x, y, x + w, y + h)
        ctypes.windll.user32.MonitorFromRect.restype = ctypes.c_void_p
        return bool(ctypes.windll.user32.MonitorFromRect(ctypes.byref(rect), 0))
    except (OSError, AttributeError):
        return True


def place_of(kept, main, size, nth=0):
    """(x, y, w, h) for a window: where `kept` says it was, or else `size` big
    over the window `main`, so on the same monitor, the `nth` a step further."""
    try:
        at = [int(v) for v in kept["at"]]
        if len(at) == 4 and at[2] > 0 and at[3] > 0 and kept["monitors"] == monitors() and on_a_monitor(at):
            return at
    except (KeyError, TypeError, ValueError):
        pass
    step = 40 + 30 * nth
    return [main.position[0] + step, main.position[1] + step, *size]


def keep(win):
    """What place_of() takes back, of the pygame window `win`."""
    return {"at": [*win.position, *win.size], "monitors": monitors()}


class UnitWindow:
    def __init__(self, deck, title, at, on_close, hidden=False):
        self.deck, self.on_close = deck, on_close
        self.win = pygame.Window(title, tuple(at[2:]), position=tuple(at[:2]), allow_high_dpi=True, resizable=True,
                                 hidden=hidden)
        self.win.minimum_size = (200, 200)
        self.redraw, self.edged = True, None
        self.due = None                 # when to draw the face at the window's new size
        deck.show_face()
        self.arrange()

    @property
    def id(self):
        return self.win.id

    def arrange(self):
        """The face as large as the window takes, in the middle of it."""
        self.due = None
        w, h = self.win.size
        fw, fh = self.deck.face.size
        ratio = self.win.get_surface().get_width() / max(1, w)
        s = max(0.1, min((w - 2 * MARGIN) / fw, (h - 2 * MARGIN) / fh))
        if self.deck.surf is None or abs(self.deck.scale - s) > 0.001 or self.deck.ratio != ratio:
            self.deck.rescale(s, ratio)
        self.ratio = ratio
        self.at = (w - self.deck.size[0]) // 2, (h - self.deck.size[1]) // 2
        self.redraw = True

    def take(self, deck):
        """Another view of the same machine, which has started since."""
        self.deck = deck
        deck.show_face()
        self.arrange()

    def local(self, pos):
        return pos[0] - self.at[0], pos[1] - self.at[1]

    def present(self, now, edge):
        """What changed, and the active one's `edge`, a colour or None."""
        if self.due and now >= self.due:
            self.arrange()
        surf, r = self.win.get_surface(), self.ratio
        origin = round(self.at[0] * r), round(self.at[1] * r)
        rects, full = self.deck.compose(), self.redraw
        self.redraw = False
        if full:
            surf.fill(BG)
            surf.blit(self.deck.surf, origin)
        for rect in [] if full else rects:
            surf.blit(self.deck.surf, rect.move(origin), area=rect)
        if full or edge != self.edged:
            box = pygame.Rect(*self.at, *self.deck.size).inflate(8, 8)
            pygame.draw.rect(surf, edge or BG, pygame.Rect(*[round(v * r) for v in box]), max(2, round(2 * r)))
        elif not rects:
            return
        self.edged = edge
        self.win.flip()

    def close(self):
        self.on_close(self)
        self.win.destroy()
