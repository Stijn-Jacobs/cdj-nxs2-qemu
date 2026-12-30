# SPDX-License-Identifier: GPL-2.0-or-later
"""A key as every face has it, and the colours of the lights in them."""

from dataclasses import dataclass

LIME = (160, 255, 60)
BLUE = (60, 130, 255)
GREEN = (40, 235, 90)
ORANGE = (255, 120, 30)
AMBER = (255, 160, 40)
RED = (255, 30, 30)
CYAN = (70, 220, 255)
YELLOW = (240, 235, 40)
WHITE = (235, 240, 255)
PALE_CYAN = (205, 230, 255)             # the USB port frame's lit colour


@dataclass
class Key:
    """One pressable control.

    kind picks the look (art.py): src, top, pad, dome (black), cdome (chrome),
    ring (black in a chrome ring), pale (black in a pale ring), chrome, plate
    (chrome with a label plate), loop, call, big, arc, lever, rect. A key has a box (x0, y0, x1, y1) or a circle
    (cx, cy, r).
    """
    name: str
    kind: str
    action: str | None
    box: tuple = None
    circle: tuple = None
    label: str = ""                     # printed on the key
    lamp: str | None = None             # LAMPS role that lights it
    color: tuple = LIME                 # its light
    dot: tuple | None = None            # a small LED in the key's centre
    symbol: str = ""                    # arrow glyph drawn on the key
    font: int = 11
    keycap: str = ""                    # the host key that presses it too
    legend: str = ""                    # "box": its label printed in an outline on it
    thumb: tuple = ()                   # a slide switch: (stop, stops)
    top: tuple = ()                     # a flush key's own colour, where it is not the panel's
    arch: tuple = ()                    # an arched key's circles: (cx, cy, inner r, outer r)
    clear: bool = False                 # its light's colour shows only while the lamp is on
    rgb: tuple = ()                     # a lamp per colour: (byte, mask, colour)

    def bounds(self):
        if self.box:
            return self.box
        cx, cy, r = self.circle
        return (cx - r, cy - r, cx + r, cy + r)

    def hit(self, x, y):
        if self.circle:
            cx, cy, r = self.circle
            return (x - cx) ** 2 + (y - cy) ** 2 <= (r + 3) ** 2
        x0, y0, x1, y1 = self.box
        return x0 - 2 <= x <= x1 + 2 and y0 - 2 <= y <= y1 + 2
