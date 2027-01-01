# SPDX-License-Identifier: GPL-2.0-or-later
"""The dock: every deck's screen, large, in one panel beside the faces."""

import pygame

from app import gfx
from app.painter import GUNMETAL_BOTTOM, GUNMETAL_TOP, PRINT, PRINT_DIM, Painter, bezel
from app.screen_view import ScreenSlot

LCD_W, LCD_H = 800, 480
# In face units, drawn at the face's scale so its print matches the face's.
PAD = 16                                # the panel's edge to a bezel
BEZEL = 12                              # the gloss surround around the glass
HEADER = 26                             # the deck's name above its bezel


def dock(size, scale, slots):
    """The dock panel: gunmetal like the face's side columns, each deck's
    screen in a gloss bezel under its name.

    size is the panel in face units, drawn at `scale` so its print matches
    the faces beside it. slots: [(title, glass box)] in face units, the glass
    being where the screen image goes.
    """
    w, h = size
    B = BEZEL
    p = Painter((0, 0, w, h), scale)
    p.rrect((0, 0, w, h), 10, fill=(6, 6, 7))
    p.gradient((2, 2, w - 2, h - 2), GUNMETAL_TOP, GUNMETAL_BOTTOM, radius=8)

    def heading(x0, x1, y, text, px):
        """A printed title with a rule after it, as the face prints '— SEARCH'."""
        p.text(x0, y, text, px, PRINT, anchor="lm", bold=True)
        tw = p.width(text, px)
        p.line([(x0 + tw + 8, y), (x1, y)], PRINT_DIM, 1)

    for title, glass in slots:
        x0, y0, x1, y1 = glass
        heading(x0 - B, x1 + B, y0 - B - HEADER / 2, title, 11)
        bezel(p, glass, B)

    return p.finish().convert("RGB")


class DockView:
    """Every docked screen in one panel beside the faces, drawn like the deck:
    gunmetal, each screen in a gloss bezel under its deck's name. The panel is
    only as tall as its screens and sits level with the faces' tops."""

    def __init__(self):
        self.surf = None
        self.bg = None
        self.drawn = None               # what the background was drawn for
        self.slots = {}                 # deck number -> ScreenSlot
        self.size = (0, 0)              # points
        self.full = True                # redraw the background too
        self.grab = None

    @staticmethod
    def overhead():
        """(extra width, extra height per screen, extra height once) around the
        screens, in face units: what the panel adds to z * LCD size."""
        B, pad = BEZEL, PAD
        return 2 * (pad + B), HEADER + 2 * B + 5, pad

    def place(self, decks, z, s, ratio):
        """Lay out every deck's screen at z (points per LCD pixel) in a panel
        drawn at face scale s. Returns the panel's width in points."""
        B, pad = BEZEL, PAD
        gw, gh = round(LCD_W * z), round(LCD_H * z)
        width = round(gw + 2 * (pad + B) * s)
        # The glass boxes in face units, top down.
        boxes, y = [], pad
        for d in decks:
            y += HEADER + B
            x0 = pad + B
            boxes.append((d, (x0, y, x0 + gw / s, y + gh / s)))
            y += gh / s + B + 5
        height = round((y + pad) * s)
        self.size = (width, height)
        key = (width, height, round(s, 4), gw, ratio, tuple(d.number for d in decks))
        if key != self.drawn:
            self.drawn = key
            img = dock((width / s, height / s), s * ratio,
                           [(f"DECK {d.number}", box) for d, box in boxes])
            self.surf = pygame.Surface((round(width * ratio), round(height * ratio)))
            self.bg = gfx.surface(img, self.surf)
            self.full = True
        for d, (x0, y0, _, _) in boxes:
            origin = (round(x0 * s), round(y0 * s))
            slot = self.slots.get(d.number)
            if slot is None:
                slot = self.slots[d.number] = ScreenSlot(d, origin, (gw, gh), ratio)
                d.add_sink("dock", slot)
            else:
                slot.place(origin, (gw, gh), ratio)
        return width

    def clear(self, decks):
        for d in decks:
            if self.slots.pop(d.number, None):
                d.drop_sink("dock")
        self.grab = None

    def compose(self):
        """Bring the surface up to date; the pixel rects that changed."""
        rects = []
        if self.full:
            self.full = False
            self.surf.blit(self.bg, (0, 0))
            for slot in self.slots.values():
                slot.changed = True
            rects.append(self.surf.get_rect())
        for slot in self.slots.values():
            if slot.changed:
                slot.changed = False
                self.surf.blit(slot.surf, slot.px_origin)
                rects.append(pygame.Rect(slot.px_origin, slot.px_size))
        return rects

    def snapshot(self):
        self.compose()
        return gfx.image(self.surf)

    # -- the mouse, in points from the panel's top left --------------------------

    def _slot_at(self, pos):
        return next((s for s in self.slots.values() if s.contains(pos)), None)

    def down(self, pos):
        self.grab = self._slot_at(pos)
        if self.grab:
            self.grab.touch(pos, True)

    def drag(self, pos):
        if self.grab:
            self.grab.touch(pos, True)

    def up(self, pos):
        grab, self.grab = self.grab, None
        if grab:
            grab.touch(pos, False)

    def hover(self, pos):
        slot = self._slot_at(pos)
        if slot:
            slot.hover()

    def wheel(self, pos, sign):
        pass

    def popup(self, pos):
        pass
