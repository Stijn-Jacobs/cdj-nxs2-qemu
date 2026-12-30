# SPDX-License-Identifier: GPL-2.0-or-later
"""players/tsp16/actions.py: the Toraiz SP-16's panel frame as the bridge sends it.

The SP-16's player (EP085_Main_R, firmware v1.60) reads the DJS-1000's
128-byte panel frame, with its own layout. CONFIRMED is what was measured on
the VM. The other keys are known by their place in the player's parser
(0x55767c), whose ids it hands to the same screens as the DJS-1000's do, and by
its test pages, which name every key and the three analogue words. LOW PASS
CUTOFF and RESONANCE are in no word the player reads: they are in the analogue
filter alone, of which the player drives only the high pass (DsfHipassDac, the
one device it writes there). The touch strip has the DJS-1000's link and bytes
(read at 0x3848c8, handled at 0x55e8b4).

A pad's sensor words are big-endian 16-bit values, the analogue one at
0x06+2n and the contact one at 0x3f+2n (n = 0..15). The handler (0x55b730)
scales the analogue word against the pad's calibration, 700 being well over
it, and keeps the pad held while the contact word is at least 0x3c. With both
words at those values for half a second the player's lamp frame flashes the
pad's three colour bytes (0x01+3n) and fades them to 0; zeroing both words
releases the pad.

The encoders are big-endian 16-bit counters the player differences between
frames: six under the screen at 0x30-0x3a, the rotary selector at 0x3c with its
push at byte 1 bit 1. A track's volume starts at 0, so a pad with a sample is
silent until the first of the six is turned up.
"""

from midi.cdj_actions import (CONFIRMED, DECODED, FrameEncoder, FrameKey, FramePad, FrameSlider,  # noqa: F401
                              FrameStrip, frame_bits, pad_rgb, resolver)

# The keyboard's rows (cdj_actions.KEYS's form) for the keys bound here.
KEYS = [
    ("SPACE", 1, "play_pause"),
    ("UP", 1, "select_turn", -1), ("DOWN", 1, "select_turn", 1),
    ("PAGEUP", 1, "select_turn", -10), ("PAGEDOWN", 1, "select_turn", 10),
    ("ENTER", 1, "select_push"), ("RIGHT", 1, "select_push"),
    ("ESC", 1, "back"), ("LEFT", 1, "back"), ("BACKSPACE", 1, "back"),
]

PRESS = (700, 511)


class Knob(FrameSlider):
    """A knob's 10 bits, high byte first."""

    def at(self, share):
        return f"{self.field}:{round(share * 0x3FF)}:w16be"


ACTIONS = {a.name: a for a in [
    # Moves the cursor of the PROJECT and BROWSE lists a row a detent.
    FrameEncoder("select_turn", "p0x3c", CONFIRMED, big_endian=True),
    # Opens the selected row; on a sample in BROWSE it assigns it to the track.
    FrameKey("select_push", "p0x01", 0x02, CONFIRMED),
    # The parameters of the screen's bottom strip, left to right as HOME names
    # them. Five detents took PAN to R5, PITCH to +5.0, TIME STRETCH to M.TMP
    # and LOOP to ON; TRIGGER MODE stayed at OneShot, so the sixth is known
    # only by its place in the parser.
    FrameEncoder("volume_turn", "p0x30", CONFIRMED, big_endian=True),
    FrameEncoder("pan_turn", "p0x32", CONFIRMED, big_endian=True),
    FrameEncoder("pitch_turn", "p0x34", CONFIRMED, big_endian=True),
    FrameEncoder("stretch_turn", "p0x36", CONFIRMED, big_endian=True),
    FrameEncoder("loop_turn", "p0x38", CONFIRMED, big_endian=True),
    FrameEncoder("trigger_turn", "p0x3a", DECODED, big_endian=True),
    # Turns recording on and off: the red mark at the top of the screen lights
    # with it, and a pad struck while the pattern runs is written into it.
    FrameKey("rec", "p0x02", 0x02, CONFIRMED),
    # Starts the pattern clock (byte 2 bit 3), as on the DJS-1000.
    FrameKey("play_pause", "p0x02", 0x08, CONFIRMED),
    *frame_bits("p0x01", [(None, None), (None, None), ("back", DECODED), ("home", DECODED), ("track", DECODED),
                          ("mute", DECODED), ("slice", DECODED), ("scale", DECODED)]),
    # HOLD and MODE are the touch strip's.
    *frame_bits("p0x02", [("shift", DECODED), (None, None), ("stop", DECODED), (None, None), ("hold", DECODED),
                          ("mode", DECODED), ("scene", DECODED), ("pattern", DECODED)]),
    *[FrameKey(f"step_{n}", f"p0x{3 + (n - 1) // 8:02x}", 1 << (n - 1) % 8, DECODED) for n in range(1, 17)],
    *frame_bits("p0x05", [*((f"bar_{n}", DECODED) for n in range(1, 5)), (None, None), ("filter_active", DECODED),
                          ("usb_stop", DECODED)]),
    Knob("drive", "p0x26", DECODED), Knob("main_out", "p0x28", DECODED), Knob("high_pass_cutoff", "p0x2a", DECODED),
    FrameStrip("touch_strip", "r0x00", ("r0x01", 0x80), DECODED),
    *[FramePad(f"pad_{n}", f"p0x{0x04 + 2 * n:02x}", f"p0x{0x3d + 2 * n:02x}", PRESS, CONFIRMED, op="w16be")
      for n in range(1, 17)],
]}


# The lamp frame the player sends back, built at 0x55f888: one bit a lamp in
# 0x61-0x65, and for the lamps with a dim backlight a second bit, the same one
# of another byte, set while it is dim.
def _lamps(byte, dim, first, *names):
    """The lamps of one byte, from bit `first` up."""
    return {name: [(byte, 1 << bit)] + ([(dim, -(1 << bit))] if dim else [])
            for bit, name in enumerate(names, first)}


# The strip's bars count from the bottom.
LAMPS = {
    **_lamps(0x61, 0x69, 0, *(f"bar_{n}_playing" for n in range(1, 5)), *(f"bar_{n}" for n in range(1, 5))),
    **_lamps(0x62, None, 0, *(f"strip_{n}" for n in range(1, 9))),
    **_lamps(0x63, 0x6A, 0, "hold", "mute", "slice", "scale", "track", "stop", "rec"),
    **_lamps(0x64, None, 0, "strip_pitch", "strip_repeat", "strip_user1", "strip_user2"),
    **_lamps(0x64, 0x6B, 4, "play", "pattern", "scene"),
    **_lamps(0x65, None, 0, "usb_stop", "over"),
    **_lamps(0x65, None, 3, "filter_active"),
}
DIM_LAMPS = {name: [on, (dim[0][0], -dim[0][1])] for name, [on, *dim] in LAMPS.items() if dim}

# Pads and steps carry a colour of three bytes each, red first.
RGB_LAMPS = {
    **{f"pad_{n}": 0x01 + 3 * (n - 1) for n in range(1, 17)},
    **{f"step_{n}": 0x31 + 3 * (n - 1) for n in range(1, 17)},
}

resolve = resolver("TORAIZ SP-16", ACTIONS)
