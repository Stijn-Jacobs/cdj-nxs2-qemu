# SPDX-License-Identifier: GPL-2.0-or-later
"""The OPUS-QUAD side of the controller map: the deck keys and jogs its player
reads.

The OPUS-QUAD's player (EP136) reads the same sub-microcontroller frames as
the XDJ-AZ's: the ErP frame carries each deck's buttons, each deck's own frame
its jog. Its panel row (linux/families/rk3399-pdj/standins.tbl) names the
fields: e<n> is that deck's ErP button byte n (frame byte 0x08+n left,
0x18+n right), d<off> the deck's own frame. cdj_actions.py defines the frame
actions, the line format and the statuses.

The mixer MCU's frame is m<off> in the panel row (link unit 3). It has no
actions here: with deck 1 playing, setting channel 1's fader, trim, ISO EQ
band or COLOR to 0 changed the recorded sound by under 1 dB, and the
crossfader and master level at 0 did not silence it, so none of them is a
control the player's sound follows. Their bytes are 0x18 + 8(n-1) for channel
n's five readings, 0x49, 0x4a, 0x4b and 0x4d for the faders, 0x4e for the
crossfader and 0x3b for master level.

The firmware names every ErP bit itself (each is registered under a hash of
its name: beatSyncButton, jogModeButton and so on), so the keys below are the
names it gives them. A key is CONFIRMED where the deck's own frame, sent back
to the panel, changed at that key's hold on both decks in two runs; the others
are decoded from the parser only.
"""

from cdj_actions import CONFIRMED, DECODED, TWO_DECK_KEYS, FrameJog, FrameKey, frame_bits, resolver

KEYS = TWO_DECK_KEYS

# The deck parser (EP136 v1.32, 0x1CEE4F8) reads the jog two bytes on from the
# XDJ-AZ's: its flags at 0x0b (bit 1 touch, 2 forward, 3 back), the position
# counter at 0x0c and the pulse period at 0x0e (0xffff stopped). The deck MCU
# answers 616 us at half a turn a second. The converter (0x1CEF200) turns the
# period into a speed as 555.5556 / period and the position change into turns
# over 3240.0 counts, the XDJ-AZ's scale.
JOG = {"position": "d0x0c", "period": "d0x0e", "direction": ("d0x0b", 0x04), "touch": ("d0x0b", 0x02),
       "counts_per_turn": 3240, "nominal_period": 555.5556}


_D = DECODED
ACTIONS = {a.name: a for a in [
    *frame_bits("e0", [(None, _D), ("sync", CONFIRMED), ("jog_mode", CONFIRMED), ("master_tempo", CONFIRMED),
                       ("master", _D), ("loop_out", _D), ("loop_in", _D), ("slip_reverse", _D)]),
    *frame_bits("e1", [(None, _D), ("key_sync", _D), ("tempo_reset", CONFIRMED), (None, _D), ("tempo_range", _D),
                       ("beat_jump_fwd", CONFIRMED), ("beat_jump_rev", _D), ("shift", _D)]),
    *frame_bits("e2", [("quantize", CONFIRMED), ("play_pause", CONFIRMED), ("cue", CONFIRMED)]),
    # The mixer section's screen keys, bits of bytes 0x0b and 0x0c of the mixer
    # MCU's frame (m<off>). Each was held 0.4 s on its own in two runs and the
    # player's screen went to the one it is named for (PLAYLIST, TAG LIST,
    # SHORTCUT and SOURCE carry their names in the title; BROWSE shows the
    # library). WAVEFORM took the screen there once and changed nothing on the
    # waveform screen in the other, and BEAT FX opened its screen in one run and
    # not in the other, so those two are decoded only. 0x0b bit 4 and bit 7
    # also change the screen (back to the one before, and the library) and are
    # not named.
    FrameKey("browse", "m0x0b", 0x08, CONFIRMED),
    FrameKey("waveform", "m0x0b", 0x04, DECODED),
    FrameKey("playlist", "m0x0b", 0x20, CONFIRMED),
    FrameKey("taglist", "m0x0b", 0x40, CONFIRMED),
    FrameKey("beat_fx", "m0x0c", 0x02, DECODED),
    FrameKey("shortcut", "m0x0c", 0x04, CONFIRMED),
    FrameKey("source", "m0x0c", 0x08, CONFIRMED),
    FrameJog("jog", DECODED, **JOG),
    FrameKey("jog_touch", *JOG["touch"], DECODED),
]}

# The lamps come back in the ErP frame the player sends, 16 bytes a deck (the
# left deck's from frame byte 0x08, the right deck's from 0x18), as (byte, mask)
# in the block. Each was seen to go on and off with its key at the deck's
# own press, on both decks. A lamp is a 2-bit field the player writes as 01
# (off) or 10 (on) for MASTER and SYNC, and as 00 or 10 for MASTER TEMPO and
# TEMPO RESET, so the mask is the upper bit. QUANTIZE starts lit and goes dark
# with its key. JOG MODE's field swaps 10 and 01 between the two modes, which
# of them is lit is not known, so it has no lamp here.
LAMPS = {
    "master_tempo": (0x00, 0x08),
    "master": (0x00, 0x20),
    "sync": (0x01, 0x80),
    "tempo_reset": (0x01, 0x20),
    "quantize": (0x02, 0x08),
}

resolve = resolver("OPUS-QUAD", ACTIONS)
