#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""The CDJ-3000X side of the controller map: its top panel as the player reads it.

The CDJ-3000X's player (EP145) reads one sub-microcontroller frame of 64 bytes
over SPI for its whole panel. Its panel row (linux/families/rk3399-pdj/
standins.tbl) names the one field letter: e<off> is byte <off> of that frame.
cdj_actions.py defines the frame actions, the line format and the statuses.

Every field is one the player's own frame handler (firmware v1.40 addresses,
0x225ae40) passes to a control registered under a hash of its name, as on the
XDJ-AZ: h(name) = sum(ord(c) * 137**i) mod 0x1de5d6e3f8868a2, kept as
(h << 8) | deck in 64 bits. The button parser 0x22579a8 reads bytes 0x08-0x10;
the jog converter 0x2256d90 reads 0x1e-0x22 (the XDJ-AZ deck parser's layout,
moved); 0x22570c0 the rotary selector; the handler itself the tempo slider
(0x18 and 0x1a) and VINYL SPEED ADJ. (0x1c). A key marked CONFIRMED was pressed
on a running player and its effect seen (screen or lamp).
"""

from cdj_actions import CONFIRMED, DECODED, GUESS, FrameEncoder, FrameJog, FrameKey, FrameSlider, UnboundAction

# The jog converter is the XDJ-AZ's: a position counter (u16 at 0x1e), a pulse
# period (u16 at 0x20; 0xffff is stopped) and the direction (0x22 bit 2, set =
# forward). The turn and speed scales are the XDJ-AZ's, assumed unchanged.
JOG = {"position": "e0x1e", "period": "e0x20", "direction": ("e0x22", 0x04),
       "counts_per_turn": 3240, "nominal_period": 555.5556}


class FrameWord(FrameSlider):
    """A reading the player takes whole as a 16-bit word: the 10-bit reading
    shifted up six, as the XDJ-AZ's deck parser builds its own from two bytes."""

    def at(self, share):
        return f"{self.field}:{round(share * 0x3FF) << 6}:w16"


def _keys(byte, names):
    """Frame byte `byte`'s named bits, bit 0 first; None for a bit nothing reads."""
    return [FrameKey(key[0], f"e0x{byte:02x}", 1 << bit, key[1])
            for bit, key in enumerate(names) if key]


_C, _D = CONFIRMED, DECODED
ACTIONS = {a.name: a for a in [
    # The firmware calls the deck keys by their own names: SEARCH is search,
    # TRACK SEARCH trackSearch, CUE/LOOP CALL memoryCueRev/Fwd, DELETE
    # memoryCueDelete, MEMORY memoryCueMemory, BEAT SYNC beatSync.
    *_keys(0x09, [("play_pause", _C), ("cue", _D), ("scan_fwd", _D), ("scan_rev", _D),
                  ("track_fwd", _D), ("track_rev", _D), ("beat_jump_fwd", _D), ("beat_jump_rev", _D)]),
    *_keys(0x0a, [("tempo_reset", _C), ("master_tempo", _C), ("tempo_range", _C), None,
                  ("key_sync", _C), ("sync", _D), ("master", _D)]),
    *_keys(0x0b, [("loop_in", _C), ("loop_out", _C), ("reloop_exit", _C), None,
                  ("four_beat_loop", _C), ("eight_beat_loop", _D), None, ("slip_mode", _C)]),
    *_keys(0x0c, [("memory", _D), ("delete", _D), ("call_fwd", _D), ("call_rev", _D), None,
                  ("hot_cue_call_delete", _D)]),
    # Eight slots the parser fills from one byte, which the panel object frees
    # as one array: the HOT CUE pads A-H. Their names are not in the binary;
    # bit 0 sets hot cue A.
    *_keys(0x0d, [("hot_cue_a", _C)] + [(f"hot_cue_{pad}", _D) for pad in "bcdefgh"]),
    *_keys(0x0e, [("source", _C), ("browse", _C), ("taglist", _C), ("playlist", _C),
                  ("search", _C), ("menu_utility", _D), None, ("jog_mode", _C)]),
    *_keys(0x0f, [("back", _C), ("tagtrack", _D), ("track_filter", _D), ("shortcut", _C),
                  ("rotary_push", _C), None, None, ("quantize", _C)]),
    # usb1Stop; usb2Stop (0x10 bit 2) has no key on this panel.
    FrameKey("usb_stop", "e0x10", 0x02, _D),
    # The DIRECTION lever is a 2-bit field at 0x08 bits 1:0 (the control
    # "direction"); which value is REV and which SLIP REV is not known.
    FrameKey("direction_rev", "e0x08", 0x01, GUESS),
    FrameKey("slip_reverse", "e0x08", 0x02, GUESS),

    # rotarySelector: a counter the player differences between frames.
    FrameEncoder("select_turn", "e0x12", _D),
    FrameJog("jog", _C, **JOG),
    # The converter's first flag, as on the XDJ-AZ; that it is touch is inferred.
    FrameKey("jog_touch", "e0x22", 0x02, GUESS),
    # tempoSlider: two words, at 0x18 and 0x1a. Writing 0x1a moves TEMPO and
    # 0x18 alone does not, but the reading depends on both: with 0x18 at 0,
    # 0x1a's 0x8000 shows +8.1% where 0x8000 in both shows 0%. Until that
    # conversion is read, the slider writes 0x1a alone.
    FrameWord("tempo", "e0x1a", _D),
    FrameWord("tempo_inverted", "e0x1a", _D, invert=True),
    FrameWord("vinyl_speed_adjust", "e0x1c", _D),
    # Nothing in the frame handler reads TIME MODE/AUTO CUE (nor JOG ADJUST).
    UnboundAction("time_mode_auto_cue"),
]}


# The lamps, from the player's frames back (the panel port's `pnl` state),
# seen to follow the keys on a running player: whole bytes for PLAY and CUE,
# which blink while paused, single bits for the rest. 0x18-0x2f are the eight
# pads' colours, three bytes each.
LAMPS = {
    "quantize": (0x09, 0x80),
    "loop_in": (0x0d, 0x08),
    "loop_out": (0x0d, 0x10),
    "reloop": (0x0d, 0x20),
    "tempo_reset": (0x0e, 0x08),
    "master_tempo": (0x0e, 0x10),
    "jog_mode": (0x0e, 0x80),
    "play": (0x13, 0xFF),
    "cue": (0x15, 0xFF),
}


def resolve(name):
    if name in ACTIONS:
        return ACTIONS[name]
    raise KeyError(f"unknown CDJ-3000X action {name!r}; known: {', '.join(sorted(ACTIONS))}")
