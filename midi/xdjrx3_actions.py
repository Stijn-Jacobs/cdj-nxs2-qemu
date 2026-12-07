#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""The XDJ-RX3 side of the controller map: its front panel as the player reads it.

The XDJ-RX3's player (rbp, firmware v1.20) reads two panel MCUs: the EUP
frame carries each deck's buttons, tempo slider and platter, the browse
section and the mixer's knobs; the SUB frame each deck's PLAY, CUE and
performance pads, and the faders. Its two jog CPUs only drive the jog
displays. Its panel row (linux/families/imx6-pdj/standins.tbl) names the
fields: e<off> is the deck's block of the EUP frame (frame byte off, 0x10 on
for the right deck), m<off> the EUP frame's shared bytes, s<off> the deck's
block of the SUB frame (4 bytes on for the right deck) and f<off> the SUB
frame's faders. cdj_actions.py defines the frame actions, the line format and
the statuses.

Every bit is one the player's own parsers turn into a key code (v1.20
addresses): EupRxDataCheck::checkDeckData 0x37eecc, ::checkOtherData
0x37fb04 and SubRxDataCheck::checkDeckData 0x37e570. A key's name is the one
the player's debug console gives its code (allinone_debug::button 0x1df3c);
where the console has no name for a code, the name is the key left over on
the panel in the bit's place and the action is a GUESS.

The player mixes in software from the mixer fields, 10-bit little-endian
readings (EupRxDataCheck::checkMixerData 0x37ebf8, SubRxDataCheck::checkMixerData
0x37eb10), so the faders and knobs here change the sound.
"""

from cdj_actions import (CONFIRMED, DECODED, GUESS, TWO_DECK_KEYS, FrameEncoder, FrameJog, FrameKey,
                         FrameSlider)
from xdjxz_actions import TempoSlider

KEYS = TWO_DECK_KEYS


def _keys(field, off, names):
    """Byte `off`'s named bits, bit 0 first, in the frame the field letter names."""
    return [FrameKey(name, f"{field}0x{off:02x}", 1 << bit, status)
            for bit, (name, status) in enumerate(names) if name]


# The platter is in the deck's EUP block: a position counter (u16 at 0x0e), a
# pulse period (u16 at 0x0c, 0 and 0xffff stopped) and at 0x10 the touch (bit
# 0) and a direction bit (bit 1) that the player's speed guesser
# (JogSpeedGuesser::notifyJogMove 0x36624c) negates the speed by. That bit is
# set for a backward turn: with it set a forward-counting platter slows the
# playing deck, with it clear speeds it up. The frame platter holds its
# direction bit for forward, so until it can be told the opposite this jog
# bends the wrong way. Neither the counts per turn nor the period at 33 1/3
# rpm has been measured.
JOG = {"position": "e0x0e", "period": "e0x0c", "direction": ("e0x10", 0x02),
       "counts_per_turn": 3240, "nominal_period": 555.5556}


def _mixer_channel(n):
    """Channel n's EUP block (0x24, 0x34) and its SUB fader (0x0e, 0x12)."""
    block = 0x24 + 0x10 * (n - 1)
    return [FrameSlider(f"ch{n}_eq_hi", f"m0x{block:02x}", DECODED),
            FrameSlider(f"ch{n}_trim", f"m0x{block + 2:02x}", DECODED),
            FrameSlider(f"ch{n}_eq_low", f"m0x{block + 4:02x}", DECODED),
            FrameSlider(f"ch{n}_eq_mid", f"m0x{block + 6:02x}", DECODED),
            FrameSlider(f"ch{n}_color", f"m0x{block + 0x0a:02x}", DECODED),
            FrameSlider(f"ch{n}_fader", f"f0x{0x0e + 4 * (n - 1):02x}", DECODED)]


_D = DECODED
ACTIONS = {a.name: a for a in [
    # Bit 2 (code 0x4121) has no console name; VINYL SPEED ADJ. ON/OFF is the
    # deck key left over.
    *_keys("e", 0x11, [("slip_mode", _D), (None, None), ("vinyl_speed_adjust", GUESS), ("quantize", _D),
                       ("scan_fwd", _D), ("scan_rev", _D), ("track_fwd", _D), ("track_rev", _D)]),
    *_keys("e", 0x12, [("shift", _D), ("direction_rev", _D), ("master_tempo", _D), ("tempo_range", _D),
                       ("master", _D), ("sync", _D), ("jog_mode", _D), ("reloop_exit", _D)]),
    # Bit 1 (code 0x410c) has no console name; it sits beside LOOP OUT's 0x410d.
    *_keys("e", 0x13, [("loop_out", _D), ("loop_in", GUESS), ("memory", _D), ("delete", _D),
                       ("call_fwd", _D), ("call_rev", _D)]),
    TempoSlider("tempo", "e0x04", _D),
    FrameKey("jog_touch", "e0x10", 0x01, _D),
    FrameJog("jog", GUESS, **JOG),

    *_keys("s", 0x06, [(f"pad_{i}", _D) for i in range(1, 9)]),
    *_keys("s", 0x07, [("pad_mode_beat_jump", _D), ("pad_mode_slip_loop", _D), ("pad_mode_beat_loop", _D),
                       ("pad_mode_hot_cue", _D), (None, None), (None, None), ("play_pause", CONFIRMED), ("cue", _D)]),

    # The keys above the screen, in their order on the panel; codes 0x204 and
    # 0x205 have no console names.
    *_keys("m", 0x5c, [(None, None), (None, None), ("menu_utility", _D), ("search", GUESS), ("playlist", GUESS),
                       ("taglist", _D), ("browse", _D), ("source", CONFIRMED)]),
    # Codes 0x210 and 0x420f have no console names: SHORTCUT and TRACK
    # FILTER/EDIT are the keys left beside the selector.
    *_keys("m", 0x5d, [(None, None), (None, None), ("shortcut", GUESS), ("track_filter", GUESS),
                       ("rotary_push", CONFIRMED), ("load_2", CONFIRMED), ("load_1", CONFIRMED)]),
    # Bits 4 and 3 both send USB STOP (0x8002), one per USB port; 0x401 has
    # no console name, MASTER REC is left over.
    *_keys("m", 0x5e, [("back", _D), ("track_mark", _D), ("master_rec", GUESS), ("usb2_stop", GUESS),
                       ("usb1_stop", GUESS)]),
    # The same bit is read for TAG TRACK (0x420e) and the headphones' MASTER
    # CUE (0x4407); which key it is was not settled.
    FrameKey("tagtrack", "m0x58", 0x80, GUESS),
    # The first change after the player starts only seeds its reference.
    FrameEncoder("select_turn", "m0x56", CONFIRMED),

    *_mixer_channel(1), *_mixer_channel(2),
    FrameSlider("crossfader", "f0x16", _D),
    FrameSlider("booth_monitor", "m0x48", _D),
    FrameSlider("master_level", "m0x4a", _D),
    FrameSlider("headphones_level", "m0x50", _D),
    FrameSlider("headphones_mixing", "m0x52", _D),
]}

# The player's lamp frames to the panel MCUs are not decoded yet.
LAMPS = {}


def resolve(name):
    if name in ACTIONS:
        return ACTIONS[name]
    raise KeyError(f"unknown XDJ-RX3 action {name!r}; known: {', '.join(sorted(ACTIONS))}")
