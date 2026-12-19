# SPDX-License-Identifier: GPL-2.0-or-later
"""The CDJ-1500X side of the controller map: its panel as the player reads it.

The CDJ-1500X's player (EP166, firmware v1.10) reads one sub-microcontroller
frame of 32 bytes over SPI for its keys, jog and encoders; its browser is the
touch screen. It shares the CDJ-3000X's panel row (linux/families/rk3399-pdj/
standins.tbl), so e<off> is byte <off> of that frame. cdj_actions.py defines
the frame actions, the line format and the statuses.

After the frame's CRC check (0x23df94c) the button reader 0x23dbbd0 takes bits
of bytes 0x10-0x12, a second reader (0x23ddd20) bits of 0x16 and 0x17, the
encoder reader 0x23debb0 two int16 counters (0x08 and 0x14, high byte first)
and 0x23df280 two 14-bit analogues at 0x04 and 0x06. A key marked CONFIRMED was
pressed on a running player and its effect seen on the screen or the playhead.

The unit sends its lamps back in a 32-byte frame (LAMPS below), which the
panel row logs as the lamp frame of the deck.
"""

from cdj_actions import CONFIRMED, DECODED, FrameEncoder, FrameKey, FrameSlider, resolver

_C, _D = CONFIRMED, DECODED


class Frame14(FrameSlider):
    """A 14-bit reading the player builds from two bytes, the high one first
    (6 bits of it), written through the panel port as the little-endian word
    those two bytes make."""

    def at(self, share):
        value = round(share * 0x3FFF)
        return f"{self.field}:{(value >> 8) | (value & 0xFF) << 8}:w16"


# 0x3fff is +10 %, 0 is -10 % and 0x2000 is 0.00 % on the TEMPO readout.
ACTIONS = {a.name: a for a in [
    FrameKey("play_pause", "e0x10", 0x40, _C),
    FrameKey("cue", "e0x10", 0x80, _C),
    # The pads A..H are bits 7..0 of byte 0x12.
    *[FrameKey(f"hot_cue_{pad}", "e0x12", 0x80 >> i, _C) for i, pad in enumerate("abcdefgh")],
    # Bit 3 of 0x10 and bit 0 of 0x11 each delete a hot cue when held with its
    # pad, and neither alone deletes a memory cue or brings a loop back, so the
    # screen does not say which is DELETE and which SHIFT. The first is taken
    # for DELETE (its effect is the measured one either way); SHIFT is unwired.
    FrameKey("delete", "e0x10", 0x08, _D),
    FrameKey("back", "e0x16", 0x01, _C),
    FrameKey("tag_track", "e0x16", 0x02, _C),
    # The BROWSE encoder's push: in a list it enters the row, on a track it loads it.
    FrameKey("rotary_push", "e0x16", 0x80, _C),
    FrameEncoder("select_turn", "e0x14", _C, big_endian=True),
    # The BEAT LOOP encoder's push starts a 4-beat loop (a second push ends it)
    # and its turn doubles or halves the loop's size.
    FrameKey("beat_loop", "e0x0a", 0x80, _C),
    FrameEncoder("beat_loop_turn", "e0x08", _C, big_endian=True),
    Frame14("tempo", "e0x04", _C),
]}


# The lamp frame the player sends back (the panel port's `pnl` state), seen to
# follow the keys on a running player: byte 0 bit 6 is PLAY (it blinks while
# paused and burns while playing), bit 7 CUE; each hot cue pad has two bits,
# the lower one its dim backlight and the upper one lit, pad A in bits 7:6 of
# byte 1 down to pad H in bits 1:0 of byte 2.
LAMPS = {
    "play": (0x00, 0x40),
    "cue": (0x00, 0x80),
    **{f"hot_cue_{pad}": (1 + i // 4, 0x80 >> 2 * (i % 4)) for i, pad in enumerate("abcdefgh")},
}


resolve = resolver("CDJ-1500X", ACTIONS)
