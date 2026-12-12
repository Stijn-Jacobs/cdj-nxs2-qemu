#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""The XDJ-RX2 side of the controller map: its front panel as the player reads it.

The XDJ-RX2's player (rbp, firmware v1.43) reads two sub-microcontroller
frames: the EUP's carries each deck's buttons, tempo slider and jog in the
XDJ-RR's deck block, and after the blocks the browse section, the LOAD keys
and the mixer knobs; the SUB's carries each deck's PLAY, CUE and performance
pads and the channel faders and crossfader. Its panel row
(linux/families/imx6-pdj/standins.tbl) names the fields: e<off> is the
deck's EUP block (frame byte 0x04 on for the left deck, 0x14 for the right),
m<off> a byte of the whole EUP frame, s<off> the deck's SUB block (0x04 left,
0x08 right) and f<off> a byte of the whole SUB frame. cdj_actions.py defines
the frame actions, the line format and the statuses.

Every bit is one the player's own parsers turn into a key code (v1.43
addresses): EupRxDataCheck::checkDeckData 0x2f7958, checkOtherData 0x2f8538
and checkMixerData 0x2f7684, SubRxDataCheck::checkDeckData 0x2f6ffc,
checkMixerData 0x2f759c and checkOtherData 0x2f6f4c. A key's name is the one
the player's debug console gives its code (allinone_debug::button 0x21090).
"""

from cdj_actions import CONFIRMED, DECODED, TWO_DECK_KEYS, FrameEncoder
from xdjrr_actions import JOG as RR_JOG, KNOBS, bits, deck_keys, level, mixer_channel

KEYS = TWO_DECK_KEYS

# The XDJ-RR's jog fields; the RX2's guesser is built for 1620 counts a turn
# in 2.667 us ticks (0x2f3cec): a period of 1.8 s / 1620 / 2.667 us = 416.67
# at 33 1/3 rpm.
JOG = {**RR_JOG, "counts_per_turn": 1620, "nominal_period": 416.67}

_D = DECODED
ACTIONS = {a.name: a for a in [
    *deck_keys(JOG),
    *bits("e0x0d", [("slip_mode", _D)]),
    *bits("e0x0e", [None, ("direction_rev", _D)]),
    *bits("s0x02", [(f"pad_{i}", _D) for i in range(1, 9)]),
    *bits("s0x03", [("pad_mode_beat_jump", _D), ("pad_mode_slip_loop", _D), ("pad_mode_beat_loop", _D),
                    ("pad_mode_hot_cue", _D), None, None, ("play_pause", CONFIRMED), ("cue", _D)]),

    *bits("m0x5d", [None, None, None, None, ("rotary_push", CONFIRMED), ("load_2", CONFIRMED),
                    ("load_1", CONFIRMED), ("tagtrack", _D)]),
    # TIME MODE: held, AUTO CUE on or off.
    *bits("m0x5e", [("back", _D), None, None, None, None, ("quantize", _D), None, ("time_mode", _D)]),
    *bits("m0x5f", [("menu_utility", _D), ("info", _D), ("taglist", _D), ("browse", _D),
                    ("usb2", _D), ("usb1", CONFIRMED), ("midi", _D), ("rekordbox", _D)]),
    # The first change after the player starts only seeds its reference.
    FrameEncoder("select_turn", "m0x54", _D),

    *mixer_channel(1, 0x24, KNOBS),
    *mixer_channel(2, 0x34, KNOBS),
    level("booth_monitor", "m0x48"),
    level("master_level", "m0x4a"),
    level("headphones_level", "m0x50"),
    level("headphones_mixing", "m0x52"),
    level("ch1_fader", "f0x0e"),
    level("ch2_fader", "f0x12"),
    level("crossfader", "f0x16"),
    *bits("m0x59", [None, None, None, None, ("color_fx_filter", _D), ("color_fx_sweep", _D),
                    ("color_fx_dub_echo", _D), ("color_fx_noise", _D)]),
    *bits("m0x5b", [None, None, ("beat_fx_on", _D), ("beat_fx_tap", _D)]),
]}

# The lamps go back to the EUP MCU in the player's TX frame, a 4-byte block a
# deck (EupMiconTx::formatDeck 0x279c98; the left deck's at frame byte 0, the
# right deck's at 4), as (byte, mask) in the block. Bound here are the lamps a
# key press on the VM lit within a second of it and put out with the second
# press; MASTER's stays lit, as a deck stays master once made so. The pad-mode
# LEDs are full-colour LEDs on the SUB MCU's frame, which is not relayed yet.
LAMPS = {
    "sync": (0x01, 0x40),
    "master": (0x01, 0x20),
    "slip_mode": (0x01, 0x80),
    "jog_mode": (0x02, 0x08),
    "master_tempo": (0x03, 0x08),
    "direction_rev": (0x03, 0x01),
}

# The jog display's light, byte 0 of the deck's block: 36 positions, 0x00 to
# 0x23, stepped round once in 1.8 s while the track plays.
JOG_POINTER = (0x00, 36)


def resolve(name):
    if name in ACTIONS:
        return ACTIONS[name]
    raise KeyError(f"unknown XDJ-RX2 action {name!r}; known: {', '.join(sorted(ACTIONS))}")
