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
byte, so the names are the CDJ-3000X's (players/cdj3000x/actions.py); the CDJ-3000
adds TIME MODE. A key marked CONFIRMED was pressed on a running player and its
effect seen.
"""

from midi.cdj_actions import CONFIRMED, DECODED, FrameEncoder, FrameJog, FrameKey, dim_levels, frame_bits, resolver
from players.cdj3000x.actions import FrameLevel, FrameWord, pad_rgb  # noqa: F401

# The CDJ-3000X's jog layout, moved: position u16 at 0x1a, pulse period u16
# at 0x1c (0xffff stopped), direction 0x1e bit 2 (set = forward) and the top
# plate's touch 0x1e bit 1; the handler hands them to the jog in the order
# the CDJ-3000X's converter does.
JOG = {"position": "e0x1a", "period": "e0x1c", "direction": ("e0x1e", 0x04), "touch": ("e0x1e", 0x02),
       "counts_per_turn": 3240, "nominal_period": 555.5556}


_C, _D = CONFIRMED, DECODED
ACTIONS = {a.name: a for a in [
    *frame_bits("e0x05", [("play_pause", _C), ("cue", _C), ("scan_fwd", _C), ("scan_rev", _C),
                          ("track_fwd", _C), ("track_rev", _C), ("beat_jump_fwd", _C), ("beat_jump_rev", _C)]),
    # BEAT SYNC and MASTER answer 'No LINKED Players found.' on a player alone.
    *frame_bits("e0x06", [("tempo_reset", _C), ("master_tempo", _C), ("tempo_range", _C), None,
                          ("key_sync", _C), ("sync", _D), ("master", _D)]),
    *frame_bits("e0x07", [("loop_in", _C), ("loop_out", _C), ("reloop_exit", _C), None,
                          ("four_beat_loop", _C), ("eight_beat_loop", _C), None, ("slip_mode", _C)]),
    # HOT CUE CALL/DELETE held with a HOT CUE key deletes that hot cue.
    *frame_bits("e0x08", [("memory", _C), ("delete", _C), ("call_fwd", _C), ("call_rev", _C), None,
                          ("hot_cue_call_delete", _C)]),
    *frame_bits("e0x09", [(f"hot_cue_{pad}", _C) for pad in "abcdefgh"]),
    # MENU/UTILITY held opens UTILITY.
    *frame_bits("e0x0a", [("source", _C), ("browse", _C), ("taglist", _C), ("playlist", _C),
                          ("search", _C), ("menu_utility", _C), None, ("jog_mode", _C)]),
    # TIME MODE/AUTO CUE, which the CDJ-3000X does not have: REMAIN and elapsed.
    *frame_bits("e0x0b", [("back", _C), ("tagtrack", _C), ("track_filter", _C), ("shortcut", _C),
                          ("rotary_push", _C), None, ("time_mode", _C), ("quantize", _C)]),
    # Bit 0 of this byte is read too, but nothing on screen answers it: the SD
    # slot's switch, going by the SD CARD SWITCH of the player's service mode.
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
    FrameLevel("vinyl_speed_adjust", "e0x18", _C),
]}

# The lamps, from the player's frames back (the panel port's `pnl` state), which
# it builds at 0x18eb108. The key lamps are the CDJ-3000X's bits six bytes
# earlier; PLAY and CUE are one bit each here, which blink while paused as the
# manual says.
LAMPS = {
    "key_sync": (0x02, 0x02),
    "sync": (0x02, 0x08),
    "master": (0x02, 0x20),
    "quantize": (0x03, 0x80),
    "slip": (0x03, 0x20),
    "source": (0x04, 0x02),
    "browse": (0x04, 0x08),
    "taglist": (0x04, 0x20),
    "playlist": (0x04, 0x80),
    "search": (0x05, 0x02),
    "menu": (0x05, 0x08),
    "play": (0x07, 0x01),
    "cue": (0x07, 0x02),
    "loop_in": (0x07, 0x08),
    "loop_out": (0x07, 0x10),
    "reloop": (0x07, 0x20),
    "tempo_reset": (0x08, 0x08),
    "master_tempo": (0x08, 0x10),
    # VINYL; 0x40 is CDJ.
    "jog_mode": (0x08, 0x80),
    "reverse": (0x09, 0x10),
}

# The keys with a dim backlight. REV's is left out: its pair was not told apart.
DIM_LAMPS = dim_levels(LAMPS, "play", "cue", "loop_in", "loop_out", "reloop", "tempo_reset", "master_tempo",
                       "jog_mode", "reverse")

# The jog's ring light: red level in bits 1:0, white in bits 3:2.
JOG_RING = 0x03

# The HOT CUE keys' colours: an (R, G, B) triple per key from 0x0c, (0, 127, 0)
# for a hot cue and (6, 12, 12) for a key without one.
RGB_LAMPS = {f"hot_cue_{pad}": 0x0C + 3 * i for i, pad in enumerate("abcdefgh")}


resolve = resolver("CDJ-3000", ACTIONS)
