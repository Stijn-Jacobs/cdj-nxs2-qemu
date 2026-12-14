# SPDX-License-Identifier: GPL-2.0-or-later
"""The jog display of the older players, as MAIN sends it to the panel MCU.

The display in the jog's centre is a fixed set of segments the panel MCU
lights from three bytes of MAIN's frame: the playing position (1-135, a
turn being 1.8 s of the track at 75 frames a second), the cue or slip mark
(1-85) and a flags byte (VINYL, jog touch, audio memory). The same three
bytes in the same order are in every family's frame, only where they start
differs; zero and the display's special values (above the range) light no
position.
"""

import math
from dataclasses import dataclass

JOG_FRAMES = 135
CUE_SEGMENTS = 85
# 0x10 is set and cleared with VINYL by the same lamp command (NXS2 MAIN
# 0x08468DB2), so it has nothing of its own to light.
VINYL = 0x08
TOUCH = 0x20
AUDIO_MEMORY = 0x40
# The segments' line widths are set for a ring of this radius in face units
# (the CDJ-850's), and scale with the ring.
LINE_R = 71.3


@dataclass(frozen=True)
class JogDisplay:
    position: int | None
    cue: int | None
    vinyl: bool
    touch: bool
    audio_memory: bool

    @classmethod
    def from_fields(cls, cue, flags, position):
        position = position - 1 if 1 <= position <= JOG_FRAMES else None
        cue = cue - 1 if position is not None and 1 <= cue <= CUE_SEGMENTS else None
        # The top lights for a touch only in VINYL mode.
        vinyl = bool(flags & VINYL)
        return cls(position, cue, vinyl, vinyl and bool(flags & TOUCH),
                   position is not None and bool(flags & AUDIO_MEMORY))


class PanelFields:
    """The display's bytes (cue, flags, position) from `at` on in a status
    page of MAIN's panel frame: a face's `jog.display` {"at": n, "page": p}."""

    def __init__(self, at, page=1):
        self.at = at
        self.page = page

    def from_frame(self, frame):
        if not frame or len(frame) < self.at + 3:
            return None
        return JogDisplay.from_fields(*frame[self.at:self.at + 3])


def tick(p, cx, cy, r, turn, inner, outer, color, width):
    angle = math.tau * turn - math.pi / 2
    dx, dy = math.cos(angle) * r, math.sin(angle) * r
    p.line([(cx + dx * inner, cy + dy * inner), (cx + dx * outer, cy + dy * outer)], color, width)


@dataclass(frozen=True)
class Rings:
    """Where a display's segments sit, as shares of its operation ring's
    outer radius: the CDJ-850's JOG FL unless a face's disc puts them
    elsewhere."""
    cue: tuple = (0.40, 0.58)
    audio_memory: float = 0.34
    touch: float = 0.27
    vinyl: float = 0.235


def draw(p, cx, cy, r, display, ring=True, at=Rings()):
    """The lit segments on a Painter, `r` the operation ring's outer radius:
    the ring with its moving gap (unless `ring` is False, where the face
    draws the position its own way), the cue mark inside it, the audio
    memory and touch rings and VINYL in the middle."""
    white = (237, 239, 235)
    if ring and display.position is not None:
        for i in range(1, JOG_FRAMES - 5):
            tick(p, cx, cy, r, (display.position + i) / JOG_FRAMES, 0.60, 1.0, white, 1.25 * r / LINE_R)
    if display.cue is not None:
        tick(p, cx, cy, r, display.cue / CUE_SEGMENTS, *at.cue, (255, 61, 49), 2.6 * r / LINE_R)
    if display.audio_memory:
        for a in range(0, 360, 90):
            p.d.arc(p.c(cx, cy, r * at.audio_memory), a + 2, a + 88, fill=white, width=p.w(1.6 * r / LINE_R))
    if display.touch:
        for a in range(0, 360, 45):
            p.d.arc(p.c(cx, cy, r * at.touch), a + 3, a + 42, fill=white, width=p.w(1.8 * r / LINE_R))
    if display.vinyl:
        p.circle(cx, cy, r * at.vinyl, fill=(49, 101, 157))
        p.text(cx, cy, "Vinyl", r * at.vinyl * 0.72, (237, 244, 251), bold=True)
