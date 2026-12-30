# SPDX-License-Identifier: GPL-2.0-or-later
"""Where the units of a booth go in its window. Arithmetic only: units in
millimetres and a window in points in, places in points out.

The units stand in one row at one scale, their fronts on one line, as in a
real booth: the mixer in the middle, the players beside it by channel,
3-1-M-2-4. Where a row of all of them would be too small to work with, the
mixer and the two decks in use keep the row and every other deck is shown as
its screen. One unit can also be large, with the other decks' screens beside it.
"""

from dataclasses import dataclass

MIXER = 0                               # the mixer's number; a player's is its channel
MARGIN = 5                              # points round everything, where a unit's edge is drawn
GAP = 10
CAPTION = 20                            # the line over a deck shown as its screen
WHOLE_MIN = 2.0                         # points a mm: three players or more all stand in the row from here
SCALE_MAX = 4.8
SCREEN_MIN = 170                        # the narrowest such screen, points


@dataclass(frozen=True)
class Unit:
    number: int                         # its channel, or MIXER
    size: tuple                         # mm
    screen: tuple = (5, 3)              # its screen's pixels


@dataclass(frozen=True)
class Place:
    number: int
    kind: str                           # "face", or "screen": the deck as its screen under a caption
    x: float
    y: float
    w: float
    h: float
    scale: float = 0.0                  # of a face, points a mm


def in_order(units):
    """The units left to right: the players by channel, in turn left and right
    of the mixer, the first two next to it."""
    players = sorted((u for u in units if u.number != MIXER), key=lambda u: u.number)
    return players[0::2][::-1] + [u for u in units if u.number == MIXER] + players[1::2]


def in_use(units, recent):
    """The numbers of the two decks to keep in the row: those of `recent`, the
    latest first, and then the lowest channels."""
    players = sorted(u.number for u in units if u.number != MIXER)
    return list(dict.fromkeys([n for n in recent if n in players] + players))[:2]


def _row_scale(row, w, h):
    return min(SCALE_MAX, (w - 2 * MARGIN - GAP * (len(row) - 1)) / sum(u.size[0] for u in row),
               (h - 2 * MARGIN) / max(u.size[1] for u in row))


def _row(row, s, w, floor):
    """The faces of `row` side by side, centred in `w`, standing on `floor`."""
    x = (w - s * sum(u.size[0] for u in row) - GAP * (len(row) - 1)) / 2
    out = []
    for u in row:
        uw, uh = u.size[0] * s, u.size[1] * s
        out.append(Place(u.number, "face", x, floor - uh, uw, uh, s))
        x += uw + GAP
    return out


def _screen(u, w, h):
    """The size of a deck shown as its screen in w x h, its caption included."""
    sw = max(1.0, min(w, (h - CAPTION) * u.screen[0] / u.screen[1], u.screen[0]))
    return sw, sw * u.screen[1] / u.screen[0] + CAPTION


def _screens(units, x, w, floor, h):
    """`units` as screens in equal parts of the strip `w` wide and `h` high
    that ends at `floor`."""
    part = (w - GAP * (len(units) - 1)) / len(units)
    sizes = [_screen(u, part, h) for u in units]
    top = floor - max(sh for _, sh in sizes)
    return [Place(u.number, "screen", x + i * (part + GAP) + (part - sw) / 2, top, sw, sh)
            for i, (u, (sw, sh)) in enumerate(zip(units, sizes))]


def _middle(places, h):
    """`places` moved up or down so that together they stand in the middle of `h`."""
    top, bottom = min(p.y for p in places), max(p.y + p.h for p in places)
    by = (h - bottom + top) / 2 - top
    return [Place(p.number, p.kind, p.x, p.y + by, p.w, p.h, p.scale) for p in places]


def whole(units, room, recent=()):
    """The whole booth in `room` (w, h points)."""
    w, h = room
    row = in_order(units)
    s = _row_scale(row, w, h)
    if len(units) <= 3 or s >= WHOLE_MIN:
        return _middle(_row(row, s, w, h - MARGIN), h)
    front = in_use(units, recent)
    rest = [u for u in row if u.number not in front and u.number != MIXER]
    # The mixer between the two, also when both have their channel on one side.
    pair = [u for u in row if u.number in front]
    row = pair[:1] + [u for u in row if u.number == MIXER] + pair[1:]
    s = _row_scale(row, w, h)
    floor = h - MARGIN
    faces = _row(row, s, w, floor)
    # Over the mixer, which is lower than the decks beside it ...
    mixer = next((p for p in faces if p.number == MIXER), None)
    if mixer:
        over = _screens(rest, mixer.x, mixer.w, mixer.y - GAP, mixer.y - GAP - MARGIN)
        if min(p.w for p in over) >= SCREEN_MIN:
            return _middle(faces + over, h)
    # ... or in a row of their own over the booth, which gets smaller for it.
    need = max(SCREEN_MIN * u.screen[1] / u.screen[0] for u in rest) + CAPTION + GAP
    tall = max(u.size[1] for u in row)
    s = max(0.1, min(s, (h - 2 * MARGIN - need) / tall))
    top = floor - tall * s - GAP
    return _middle(_row(row, s, w, floor) + _screens(rest, MARGIN, w - 2 * MARGIN, top, top - MARGIN), h)


def large(units, room, number):
    """Unit `number` as large as `room` takes, and the other decks' screens
    under each other beside it where there is room for them."""
    w, h = room
    unit = next(u for u in units if u.number == number)
    s = _row_scale([unit], w, h)
    uw, uh = unit.size[0] * s, unit.size[1] * s
    others = [u for u in in_order(units) if u.number not in (number, MIXER)]
    others.sort(key=lambda u: u.number)
    left = w - 2 * MARGIN - uw - GAP
    if not others or left < SCREEN_MIN:
        return _middle([Place(number, "face", (w - uw) / 2, 0, uw, uh, s)], h)
    part = (h - 2 * MARGIN - GAP * (len(others) - 1)) / len(others)
    sizes = [_screen(u, left, part) for u in others]
    side = max(sw for sw, _ in sizes)
    x = (w - uw - GAP - side) / 2
    y = (uh - sum(sh for _, sh in sizes) - GAP * (len(others) - 1)) / 2
    out = [Place(number, "face", x, 0, uw, uh, s)]
    for u, (sw, sh) in zip(others, sizes):
        out.append(Place(u.number, "screen", x + uw + GAP, y, sw, sh))
        y += sh + GAP
    return _middle(out, h)
