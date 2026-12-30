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
and 0x23df280 two 14-bit analogues at 0x04 and 0x06. The jog reader 0x23de880
takes a position word at 0x0c, a period word at 0x0e and bits 0 and 1 of 0x13
for touch and direction. The buttons' names are the player's own: it makes
their ids from them in the order play/pause, cue, hot cue delete, shift
(0x23e3780). A key marked CONFIRMED was pressed on a running player and its
effect seen on the screen or the playhead.

The unit sends its lamps back in a 32-byte frame (LAMPS below), which the
panel row logs as the lamp frame of the deck.
"""

from midi.cdj_actions import CONFIRMED, DECODED, FrameEncoder, FrameJog, FrameKey, FrameSlider, dim_levels, resolver

WHITE = (255, 255, 255)

_C, _D = CONFIRMED, DECODED


class Frame14(FrameSlider):
    """A 14-bit reading the player builds from two bytes, the high one first
    (6 bits of it), written through the panel port as the little-endian word
    those two bytes make."""

    def at(self, share):
        value = round(share * 0x3FFF)
        return f"{self.field}:{(value >> 8) | (value & 0xFF) << 8}:w16"


# With bit 1 of 0x13 set a small word at 0x0e moved the paused deck forward, and
# a turn in 0x0c alone, 0x0e at rest (0xffff), moved nothing. The player makes a
# speed of the period as 1111.1111 / period and turns of the position over
# 6480.0 counts (0x23e0ae0), both twice the CDJ-3000X's.
JOG = {"position": "e0x0c", "period": "e0x0e", "direction": ("e0x13", 0x02), "touch": ("e0x13", 0x01),
       "counts_per_turn": 6480, "nominal_period": 1111.1111, "big_endian": True}


# 0x3fff is +10 %, 0 is -10 % and 0x2000 is 0.00 % on the TEMPO readout.
ACTIONS = {a.name: a for a in [
    FrameKey("play_pause", "e0x10", 0x40, _C),
    FrameKey("cue", "e0x10", 0x80, _C),
    # The pads A..H are bits 7..0 of byte 0x12.
    *[FrameKey(f"hot_cue_{pad}", "e0x12", 0x80 >> i, _C) for i, pad in enumerate("abcdefgh")],
    # Each of these deletes a hot cue when held with its pad.
    FrameKey("delete", "e0x10", 0x08, _D),
    FrameKey("shift", "e0x11", 0x01, _D),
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
    FrameJog("jog", _D, **JOG),
    FrameKey("jog_touch", *JOG["touch"], _D),
]}


# The lamp frame the player sends back (the panel port's `pnl` state), seen to
# follow the keys on a running player: byte 0 bit 6 is PLAY (it blinks while
# paused and burns while playing), bit 7 CUE; each hot cue pad has two bits,
# the lower one its dim backlight and the upper one lit, pad A in bits 7:6 of
# byte 1 down to pad H in bits 1:0 of byte 2. Byte 9 bit 5 is the player's
# wakeupLed, the dot beside DELETE. Two more of its lamps are not drawn: usbLed,
# three colour bytes from byte 4, and nfcLed, bits 7:6 of byte 9.
LAMPS = {
    "play": (0x00, 0x40),
    "cue": (0x00, 0x80),
    **{f"hot_cue_{pad}": (1 + i // 4, 0x80 >> 2 * (i % 4)) for i, pad in enumerate("abcdefgh")},
    "wake_up": (0x09, 0x20),
}


DIM_LAMPS = dim_levels(LAMPS, "play", "cue", "wake_up")


def jog_lights(frame):
    """The jog's lights: which of the 36 pairs of segments under its glass are
    lit, 0 the top one and counted clockwise, their colour, and no ring. Byte 3 is the player's jogTopMeter
    (0x2307ec0): 0 none, 0x63 all, else the playback position, counted from 1
    with SLIP on and from 0x29 with it off, the top fourth."""
    at = frame[0x03] if len(frame) > 0x03 else 0
    lit = tuple(range(36)) if at == 0x63 else ()
    for first in (0x01, 0x29):
        if first <= at < first + 36:
            lit = ((at - first - 3) % 36,)
    return ((lit, WHITE),), (0, 0, 0)


resolve = resolver("CDJ-1500X", ACTIONS)
