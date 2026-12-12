#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""The CDJ-3000 side of the controller map: its top panel as the player reads it.

The CDJ-3000's player (EP122, firmware v3.64) reads one sub-microcontroller
frame of 64 bytes over SPI for its whole panel, as the CDJ-3000X's does, and
shares that player's panel row (linux/families/rk3399-pdj/standins.tbl): e<off>
is byte <off> of the frame. cdj_actions.py defines the frame actions, the line
format and the statuses.

After the frame's CRC check (0x18fe378, CRC-16/X-25 over 0x3e bytes) the
frame handler 0x18f33f8 reads every control from the raw frame: the buttons
from bytes 0x04-0x0c, the rotary selector at 0x0e, the tempo slider at 0x14
and 0x16, VINYL SPEED ADJUST at 0x18 and the jog at 0x1a-0x1e. Each is the
CDJ-3000X's control four bytes earlier, with the same bits read in every
byte, so the names are the CDJ-3000X's (cdj3000x_actions.py); the CDJ-3000
adds TIME MODE. A key marked CONFIRMED was pressed on a running player and its
effect seen.
"""

from cdj_actions import CONFIRMED, DECODED, FrameEncoder, FrameJog, FrameKey
from cdj3000x_actions import FrameLevel, FrameWord

# The CDJ-3000X's jog layout, moved: position u16 at 0x1a, pulse period u16
# at 0x1c (0xffff stopped), direction 0x1e bit 2 (set = forward) and the top
# plate's touch 0x1e bit 1; the handler hands them to the jog in the order
# the CDJ-3000X's converter does.
JOG = {"position": "e0x1a", "period": "e0x1c", "direction": ("e0x1e", 0x04), "touch": ("e0x1e", 0x02),
       "counts_per_turn": 3240, "nominal_period": 555.5556}


def _keys(byte, names):
    """Frame byte `byte`'s named bits, bit 0 first; None for a bit nothing reads."""
    return [FrameKey(key[0], f"e0x{byte:02x}", 1 << bit, key[1])
            for bit, key in enumerate(names) if key]


_C, _D = CONFIRMED, DECODED
ACTIONS = {a.name: a for a in [
    *_keys(0x05, [("play_pause", _C), ("cue", _C), ("scan_fwd", _C), ("scan_rev", _C),
                  ("track_fwd", _C), ("track_rev", _C), ("beat_jump_fwd", _C), ("beat_jump_rev", _C)]),
    # BEAT SYNC and MASTER answer 'No LINKED Players found.' on a player alone.
    *_keys(0x06, [("tempo_reset", _C), ("master_tempo", _C), ("tempo_range", _C), None,
                  ("key_sync", _C), ("sync", _D), ("master", _D)]),
    *_keys(0x07, [("loop_in", _C), ("loop_out", _C), ("reloop_exit", _C), None,
                  ("four_beat_loop", _C), ("eight_beat_loop", _C), None, ("slip_mode", _C)]),
    # HOT CUE CALL/DELETE held with a HOT CUE key deletes that hot cue.
    *_keys(0x08, [("memory", _C), ("delete", _C), ("call_fwd", _C), ("call_rev", _C), None,
                  ("hot_cue_call_delete", _C)]),
    *_keys(0x09, [(f"hot_cue_{pad}", _C) for pad in "abcdefgh"]),
    # MENU/UTILITY held opens UTILITY.
    *_keys(0x0a, [("source", _C), ("browse", _C), ("taglist", _C), ("playlist", _C),
                  ("search", _C), ("menu_utility", _C), None, ("jog_mode", _C)]),
    # TIME MODE/AUTO CUE, which the CDJ-3000X does not have: REMAIN and elapsed.
    *_keys(0x0b, [("back", _C), ("tagtrack", _C), ("track_filter", _C), ("shortcut", _C),
                  ("rotary_push", _C), None, ("time_mode", _C), ("quantize", _C)]),
    # Bit 0 of this byte is read too, but nothing on screen answers it; the
    # player's service mode lists an SD CARD SWITCH, which this deck has no
    # slot for.
    FrameKey("usb_stop", "e0x0c", 0x02, _C),
    FrameKey("direction_rev", "e0x04", 0x01, _C),
    FrameKey("slip_reverse", "e0x04", 0x02, _C),

    FrameEncoder("select_turn", "e0x0e", _C),
    FrameJog("jog", _C, **JOG),
    # The top plate: held in VINYL mode it stops a playing track.
    FrameKey("jog_touch", *JOG["touch"], _C),
    # tempoSlider: the position at 0x16 against the centre word at 0x14.
    FrameWord("tempo", "e0x16", _C),
    FrameWord("tempo_inverted", "e0x16", _C, invert=True),
    FrameLevel("vinyl_speed_adjust", "e0x18", _D),
]}


def resolve(name):
    if name in ACTIONS:
        return ACTIONS[name]
    raise KeyError(f"unknown CDJ-3000 action {name!r}; known: {', '.join(sorted(ACTIONS))}")
