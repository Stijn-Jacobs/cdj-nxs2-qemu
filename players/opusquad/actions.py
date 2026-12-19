# SPDX-License-Identifier: GPL-2.0-or-later
"""The OPUS-QUAD side of the controller map: the deck keys and jogs its player
reads.

The OPUS-QUAD's player (EP136) reads the same sub-microcontroller frames as
the XDJ-AZ's: the ErP frame carries each deck's buttons, each deck's own frame
its jog. Its panel row (linux/families/rk3399-pdj/standins.tbl) names the
fields: e<n> is that deck's ErP button byte n (frame byte 0x08+n left,
0x18+n right), d<off> the deck's own frame. cdj_actions.py defines the frame
actions, the line format and the statuses.

Only what has been seen on a running player is here: PLAY started either deck
from its ErP byte 2 bit 1, and a turn in the jog layout below moved a paused
deck. CUE is the bit beside PLAY in the parser that reads it. Every other key
on the panel is drawn but sends nothing yet.
"""

from cdj_actions import CONFIRMED, DECODED, TWO_DECK_KEYS, FrameJog, FrameKey, resolver

KEYS = TWO_DECK_KEYS

# The deck parser (EP136 v1.32, 0x1CEE4F8) reads the jog two bytes on from the
# XDJ-AZ's: its flags at 0x0b (bit 1 touch, 2 forward, 3 back), the position
# counter at 0x0c and the pulse period at 0x0e (0xffff stopped). The deck MCU
# answers 616 us at half a turn a second, the XDJ-AZ's 555.6 at 33 1/3 rpm; the
# counts per turn are taken as the XDJ-AZ's, not measured.
JOG = {"position": "d0x0c", "period": "d0x0e", "direction": ("d0x0b", 0x04), "touch": ("d0x0b", 0x02),
       "counts_per_turn": 3240, "nominal_period": 555.5556}

ACTIONS = {a.name: a for a in [
    FrameKey("play_pause", "e2", 0x02, CONFIRMED),
    FrameKey("cue", "e2", 0x04, DECODED),
    FrameJog("jog", DECODED, **JOG),
    FrameKey("jog_touch", *JOG["touch"], DECODED),
]}

resolve = resolver("OPUS-QUAD", ACTIONS)
