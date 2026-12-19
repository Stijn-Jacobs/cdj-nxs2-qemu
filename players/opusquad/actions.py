# SPDX-License-Identifier: GPL-2.0-or-later
"""The OPUS-QUAD side of the controller map: the deck keys and jogs its player
reads.

The OPUS-QUAD's player (EP136) reads the same sub-microcontroller frames as
the XDJ-AZ's: the ErP frame carries each deck's buttons, each deck's own frame
its jog. Its panel row (linux/families/rk3399-pdj/standins.tbl) names the
fields: e<n> is that deck's ErP button byte n (frame byte 0x08+n left,
0x18+n right), d<off> the deck's own frame. cdj_actions.py defines the frame
actions, the line format and the statuses.

The firmware names every ErP bit itself (each is registered under a hash of
its name: beatSyncButton, jogModeButton and so on), so the keys below are the
names it gives them. A key is CONFIRMED where the deck's own frame, sent back
to the panel, changed at that key's hold on both decks in two runs; the others
are decoded from the parser only.
"""

from cdj_actions import CONFIRMED, DECODED, TWO_DECK_KEYS, FrameJog, FrameKey, resolver

KEYS = TWO_DECK_KEYS

# The deck parser (EP136 v1.32, 0x1CEE4F8) reads the jog two bytes on from the
# XDJ-AZ's: its flags at 0x0b (bit 1 touch, 2 forward, 3 back), the position
# counter at 0x0c and the pulse period at 0x0e (0xffff stopped). The deck MCU
# answers 616 us at half a turn a second. The converter (0x1CEF200) turns the
# period into a speed as 555.5556 / period and the position change into turns
# over 3240.0 counts, the XDJ-AZ's scale.
JOG = {"position": "d0x0c", "period": "d0x0e", "direction": ("d0x0b", 0x04), "touch": ("d0x0b", 0x02),
       "counts_per_turn": 3240, "nominal_period": 555.5556}


def _deck_keys(n, names):
    """ErP deck byte n's named bits, bit 0 first."""
    return [FrameKey(name, f"e{n}", 1 << bit, status)
            for bit, (name, status) in enumerate(names) if name]


_D = DECODED
ACTIONS = {a.name: a for a in [
    *_deck_keys(0, [(None, _D), ("sync", CONFIRMED), ("jog_mode", CONFIRMED), ("master_tempo", CONFIRMED),
                    ("master", _D), ("loop_out", _D), ("loop_in", _D), ("slip_reverse", _D)]),
    *_deck_keys(1, [(None, _D), ("key_sync", _D), ("tempo_reset", _D), (None, _D), ("tempo_range", _D),
                    ("beat_jump_fwd", CONFIRMED), ("beat_jump_rev", _D), ("shift", _D)]),
    *_deck_keys(2, [("quantize", CONFIRMED), ("play_pause", CONFIRMED), ("cue", CONFIRMED)]),
    FrameJog("jog", DECODED, **JOG),
    FrameKey("jog_touch", *JOG["touch"], DECODED),
]}

resolve = resolver("OPUS-QUAD", ACTIONS)
