#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""The CDJ-1500X side of the controller map: its panel as the player reads it.

The CDJ-1500X's player (EP166, firmware v1.10) reads one sub-microcontroller
frame of 32 bytes over SPI for its keys, jog and encoders; its browser is the
touch screen. It shares the CDJ-3000X's panel row (linux/families/rk3399-pdj/
standins.tbl), so e<off> is byte <off> of that frame. cdj_actions.py defines
the frame actions, the line format and the statuses.

After the frame's CRC check (0x23df94c) the button reader 0x23dbbd0 takes
bits of bytes 0x10-0x12; only PLAY and CUE are named here, both pressed on a
running player and their effect seen on the playhead.
"""

from cdj_actions import CONFIRMED, FrameKey

ACTIONS = {a.name: a for a in [
    FrameKey("play_pause", "e0x10", 0x40, CONFIRMED),
    FrameKey("cue", "e0x10", 0x80, CONFIRMED),
]}


def resolve(name):
    if name in ACTIONS:
        return ACTIONS[name]
    raise KeyError(f"unknown CDJ-1500X action {name!r}; known: {', '.join(sorted(ACTIONS))}")
