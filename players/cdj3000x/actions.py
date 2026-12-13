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
(0x18 and 0x1a) and VINYL SPEED ADJUST (0x1c). A key marked CONFIRMED was
pressed on a running player and its effect seen (screen, lamp or playhead).
"""

from cdj_actions import CONFIRMED, DECODED, FrameEncoder, FrameJog, FrameKey, FrameSlider

# The jog converter is the XDJ-AZ's: a position counter (u16 at 0x1e), a pulse
# period (u16 at 0x20; 0xffff is stopped), the direction (0x22 bit 2, set =
# forward) and the top plate's touch (0x22 bit 1). The turn and speed scales
# are the XDJ-AZ's, assumed unchanged.
JOG = {"position": "e0x1e", "period": "e0x20", "direction": ("e0x22", 0x04), "touch": ("e0x22", 0x02),
       "counts_per_turn": 3240, "nominal_period": 555.5556}


class FrameWord(FrameSlider):
    """A reading the player takes whole as a 16-bit word: the 10-bit reading
    shifted up six, as the XDJ-AZ's deck parser builds its own from two bytes."""

    def at(self, share):
        return f"{self.field}:{round(share * 0x3FF) << 6}:w16"


class FrameLevel(FrameSlider):
    """A reading the player takes as a word but divides by 0xff (VINYL SPEED
    ADJUST: its converter 0x230e590 clamps word / 0xff to 0-1), so 0-255."""

    def at(self, share):
        return f"{self.field}:{round(share * 0xFF)}:w16"


def _keys(byte, names):
    """Frame byte `byte`'s named bits, bit 0 first; None for a bit nothing reads."""
    return [FrameKey(key[0], f"e0x{byte:02x}", 1 << bit, key[1])
            for bit, key in enumerate(names) if key]


_C, _D = CONFIRMED, DECODED
ACTIONS = {a.name: a for a in [
    # The firmware calls the deck keys by their own names: SEARCH is search,
    # TRACK SEARCH trackSearch, CUE/LOOP CALL memoryCueRev/Fwd, DELETE
    # memoryCueDelete, MEMORY memoryCueMemory, BEAT SYNC beatSync.
    *_keys(0x09, [("play_pause", _C), ("cue", _C), ("scan_fwd", _C), ("scan_rev", _C),
                  ("track_fwd", _D), ("track_rev", _C), ("beat_jump_fwd", _C), ("beat_jump_rev", _C)]),
    # BEAT SYNC and MASTER answer 'No LINKED Players found.' on a player alone.
    *_keys(0x0a, [("tempo_reset", _C), ("master_tempo", _C), ("tempo_range", _C), None,
                  ("key_sync", _C), ("sync", _C), ("master", _C)]),
    *_keys(0x0b, [("loop_in", _C), ("loop_out", _C), ("reloop_exit", _C), None,
                  ("four_beat_loop", _C), ("eight_beat_loop", _C), None, ("slip_mode", _C)]),
    *_keys(0x0c, [("memory", _C), ("delete", _C), ("call_fwd", _C), ("call_rev", _C), None,
                  ("hot_cue_call_delete", _C)]),
    # Eight slots the parser fills from one byte, which the panel object frees
    # as one array: the HOT CUE pads A-H. Their names are not in the binary;
    # bit 0 sets hot cue A.
    *_keys(0x0d, [(f"hot_cue_{pad}", _C) for pad in "abcdefgh"]),
    *_keys(0x0e, [("source", _C), ("browse", _C), ("taglist", _C), ("playlist", _C),
                  ("search", _C), ("menu_utility", _C), None, ("jog_mode", _C)]),
    *_keys(0x0f, [("back", _C), ("tagtrack", _D), ("track_filter", _C), ("shortcut", _C),
                  ("rotary_push", _C), None, None, ("quantize", _C)]),
    # usb1Stop and usb2Stop: the STOP keys under the two USB ports.
    FrameKey("usb_stop", "e0x10", 0x02, _D),
    FrameKey("usb2_stop", "e0x10", 0x04, _D),
    # The SLIP REV / FWD / REV lever, the 2-bit control "direction" at 0x08
    # bits 1:0: 0 FWD, 1 REV (the track plays backwards), 2 SLIP REV
    # (backwards over a forward-running slip position it returns to); 3 plays
    # forward.
    FrameKey("direction_rev", "e0x08", 0x01, _C),
    FrameKey("slip_reverse", "e0x08", 0x02, _C),

    # rotarySelector: a counter the player differences between frames.
    FrameEncoder("select_turn", "e0x12", _D),
    FrameJog("jog", _C, **JOG),
    # The top plate: held in VINYL mode it stops a playing track.
    FrameKey("jog_touch", *JOG["touch"], _C),
    # tempoSlider: the slider's position at 0x1a, read against the centre
    # word at 0x18 that the idle frame sets to 0x8000: 0 is -range, 0x8000
    # 0.00 % and 0xffc0 +range.
    FrameWord("tempo", "e0x1a", _C),
    FrameWord("tempo_inverted", "e0x1a", _C, invert=True),
    FrameLevel("vinyl_speed_adjust", "e0x1c", _D),
]}


# The lamps, from the player's frames back (the panel port's `pnl` state),
# seen to follow the keys on a running player: whole bytes for PLAY and CUE,
# which blink while paused, single bits for the rest. Most keys have a pair of
# bits, the lower one their dim backlight and the upper one lit: QUANTIZE
# 0x09 bits 6/7, SLIP 4/5, the lever's REV 0x0f bits 3/4; the screen keys
# light for the screen shown.
LAMPS = {
    "key_sync": (0x08, 0x02),
    "sync": (0x08, 0x08),
    "master": (0x08, 0x20),
    "quantize": (0x09, 0x80),
    "slip": (0x09, 0x20),
    "source": (0x0a, 0x02),
    "browse": (0x0a, 0x08),
    "taglist": (0x0a, 0x20),
    "playlist": (0x0a, 0x80),
    "search": (0x0b, 0x02),
    "menu": (0x0b, 0x08),
    "loop_in": (0x0d, 0x08),
    "loop_out": (0x0d, 0x10),
    "reloop": (0x0d, 0x20),
    "tempo_reset": (0x0e, 0x08),
    "master_tempo": (0x0e, 0x10),
    # VINYL; 0x40 is CDJ.
    "jog_mode": (0x0e, 0x80),
    "reverse": (0x0f, 0x10),
    "play": (0x13, 0xFF),
    "cue": (0x15, 0xFF),
}

# The jog ring's light: its white level in bits 3:2 and its red one in 1:0.
JOG_RING = 0x09


# The HOT CUE keys' colours in the same frame: an (R, G, B) triple per key from
# 0x18, read off a running player: a hot cue lights its key green (29, 243, 0),
# one set during a loop orange (255, 85, 0), the manual's colours with [Hot Cue
# Color] off; a key without one holds the player's empty level (9, 9, 12),
# which the manual calls no light; with SLIP pressed the keys Slip can use
# flash blue (0, 0, 255).
RGB_LAMPS = {f"hot_cue_{pad}": 0x18 + 3 * i for i, pad in enumerate("abcdefgh")}
EMPTY_LEVEL = 0x10


def pad_rgb(frame, off):
    """The (r, g, b) a HOT CUE key shows at frame offset `off`; the empty level is unlit."""
    rgb = tuple(frame[off:off + 3]) if off + 3 <= len(frame) else (0, 0, 0)
    return rgb if max(rgb) >= EMPTY_LEVEL else (0, 0, 0)


def resolve(name):
    if name in ACTIONS:
        return ACTIONS[name]
    raise KeyError(f"unknown CDJ-3000X action {name!r}; known: {', '.join(sorted(ACTIONS))}")
