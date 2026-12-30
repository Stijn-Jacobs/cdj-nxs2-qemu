# SPDX-License-Identifier: GPL-2.0-or-later
"""The DJS-1000 side of the controller map: its front panel as the player reads it.

The DJS-1000's player (EP113_Main_R, firmware v1.22) reads one panel MCU, a
128-byte frame on /dev/subucom_spi0.1 that it takes only with byte 0 = 1.
Its panel row (linux/families/imx6-pdj/standins.tbl) names two fields, p<off>
the frame byte off and r<off> the touch strip's. cdj_actions.py defines the frame actions, the line format
and the statuses.

The panel parser (0x55a0ac, v1.22 addresses) hands the frame's bytes 1-6 to
button objects one bit each (0x552f28, ids 0-0x2d), differences seven 16-bit
counters at 0x08-0x15 between frames (the one at 0x14 with its push at byte 1
bit 1, read beside it in 0x559dc8 and not among the buttons), reads two 16-bit words a pad at
0x16 and 0x36 (0x54ee7c, 16 pads) and the touch panel's raw x and y at 0x5e
and 0x60 (UITouchPanel 0x5500b8: a touch is x 50-959 and y 53-895 for four
frames running, so the idle zeros are no touch). With no calibration file a
touch lands at screen x = (940 - raw x) * 720/868 + 40, y = (raw y - 87) *
405/779 + 29: where the player moved its own X pointer for touches all over
the screen, to the pixel. So the 24 pixels at the left, 10 at the top, 21 at
the right and 30 at the bottom take no touch. The panel row puts the window's
mouse there (touch=), so a panel line on those bytes lasts no longer than one
frame. The touch strip is not in the frame: the player reads it from
/dev/cdc_spi2.0 when that has news, four bytes of which it takes two
(0x37cf64). Bit 7 of the second is a finger on the strip and the first where it
is, 0x7f - n in the ribbon handler (0x54f660), whose pitch mode (0x1cd1f8)
raises the pitch with n under 0x40 and lowers it over: the byte counts from the
foot up. The words at 0x5a and 0x5c are the player's only two volumes, FX LEVEL/
DEPTH and the headphones' (0x55a268, named by its test page at 0x581e90), so
INPUT LEVEL is in the analogue circuit alone. Bit 0 of byte 6 is no key but the
unit's mute status. The button ids' names are those of the player's test page (0x58274c),
in the ids' order. CONFIRMED is a key whose bit was pressed on the VM and
opened the screen titled with its name, DECODED one known by its id.

The player answers on the same port: a 128-byte lamp frame (LAMPS and
RGB_LAMPS below, logged by the panel row's lamps= token). Byte 0 is 2; bytes
0x01-0x30 are the sixteen pads' colours, three bytes each; 0x31-0x60 the sixteen
step keys' colours, three bytes each; 0x61-0x6b two bits a lamp; the CRC is at
0x7c.
"""

from midi.cdj_actions import (CONFIRMED, DECODED, FrameEncoder, FrameKey, FramePad, FrameSlider,  # noqa: F401
                              FrameStrip, frame_bits, pad_rgb, resolver)

# The keyboard's rows (cdj_actions.KEYS's form) for the keys bound here.
KEYS = [
    ("SPACE", 1, "play_pause"),
    ("UP", 1, "select_turn", -1), ("DOWN", 1, "select_turn", 1), ("ENTER", 1, "select_push"),
    ("P", 1, "project"), ("L", 1, "live_sampling"), ("F", 1, "performance_fx"),
    ("R", 1, "tempo_range"),
]

# Both pad words read 1000 for a press.
PRESS = 1000

ACTIONS = {a.name: a for a in [
    # The counter at 0x14 moves the PROJECT list's cursor a row a detent, and
    # on HOME the selected track, in BROWSE the selected row.
    FrameEncoder("select_turn", "p0x14", CONFIRMED),
    # The six encoders under the screen turn the parameters of its bottom
    # strip, left to right: twelve detents one way took VOLUME from 100 to 127,
    # PITCH to +16.0, turned VELOCITY, TIME STRETCH and LOOP on, and stepped
    # TRIGGER MODE; the same the other way took VOLUME to 84 and the rest off.
    FrameEncoder("volume_turn", "p0x08", CONFIRMED),
    FrameEncoder("pitch_turn", "p0x0a", CONFIRMED),
    FrameEncoder("velocity_turn", "p0x0c", CONFIRMED),
    FrameEncoder("stretch_turn", "p0x0e", CONFIRMED),
    FrameEncoder("loop_turn", "p0x10", CONFIRMED),
    FrameEncoder("trigger_turn", "p0x12", CONFIRMED),
    # Opens the selected BROWSE folder, and on a sample assigns it to the track.
    FrameKey("select_push", "p0x01", 0x02, CONFIRMED),
    # Opens the PROJECT screen and closes it again.
    FrameKey("project", "p0x05", 0x20, CONFIRMED),
    FrameKey("live_sampling", "p0x05", 0x40, CONFIRMED),
    FrameKey("performance_fx", "p0x05", 0x80, CONFIRMED),
    # Moves the BROWSE cursor up to the folder it is in.
    FrameKey("back", "p0x01", 0x04, DECODED),
    # Leaves BROWSE for the track pads (HOME).
    FrameKey("home", "p0x01", 0x08, DECODED),
    FrameKey("slice", "p0x01", 0x40, CONFIRMED),
    FrameKey("scale", "p0x01", 0x80, CONFIRMED),
    # The TEMPO slider: the panel parser hands the words at 0x56 and 0x58 to
    # one handler (0x54be90) that scales their difference about a centre.
    # 0x58 is the wiper: 1023 reads +10.00 %, 0 -10.00 % on the +-10 range,
    # with 0x56 at mid-travel (the idle frame's 512); 0x56 moved alone shifts
    # the reading the other way by half as much.
    FrameSlider("tempo", "p0x58", CONFIRMED),
    # Starts the pattern (the step lamps run and the assigned samples play)
    # and pauses it where it is.
    FrameKey("play_pause", "p0x02", 0x08, CONFIRMED),
    # TEMPO's range badge steps +-10, +-16, WIDE.
    FrameKey("tempo_range", "p0x06", 0x10, CONFIRMED),
    # Sets TEMPO to 0.00 % and back, and lights the lamp beside it.
    FrameKey("tempo_reset", "p0x06", 0x08, CONFIRMED),
    # Without a linked player MASTER only shows 'No LINKED Players found'.
    *frame_bits("p0x06", [(None, None), ("nudge_plus", DECODED), ("nudge_minus", DECODED), (None, None), (None, None),
                          ("sync", DECODED), ("master", DECODED), ("fx_on", DECODED)]),
    FrameKey("usb_stop", "p0x01", 0x01, DECODED),
    FrameKey("mute", "p0x01", 0x10, DECODED),
    FrameKey("hot_slice", "p0x01", 0x20, DECODED),
    # HOLD and MODE are the touch strip's.
    *frame_bits("p0x02", [("shift", DECODED), ("rec", DECODED), ("stop", DECODED), (None, None), ("hold", DECODED),
                          ("mode", DECODED), ("scene", DECODED), ("pattern", DECODED)]),
    *frame_bits("p0x05", [(f"bar_{n}", DECODED) for n in range(1, 5)]),
    FrameSlider("fx_level_depth", "p0x5a", DECODED),
    FrameSlider("headphones_level", "p0x5c", DECODED),
    FrameStrip("touch_strip", "r0x00", ("r0x01", 0x80), DECODED),
    # The sixteen pads: a press of both sensor words selects the track.
    *[FramePad(f"pad_{n}", f"p0x{0x14 + 2 * n:02x}", f"p0x{0x34 + 2 * n:02x}", (PRESS, PRESS), CONFIRMED)
      for n in range(1, 17)],
    # The sixteen step keys, bits 0-7 of byte 3 then of byte 4: each toggles
    # its step in the pattern and its lamp in the player's frame.
    *[FrameKey(f"step_{n}", f"p0x{3 + (n - 1) // 8:02x}", 1 << (n - 1) % 8, CONFIRMED) for n in range(1, 17)],
]}


# The lamp frame the player sends back (the panel row's lamps= block), built at
# 0x553a00. A lamp's two bits are 0 off, 1 lit and 3 its dim backlight.
def _lamps(byte, *names):
    """The lamps of one byte, from bits 1:0 up; None is a lamp not on the face."""
    return {name: [(byte, 1 << 2 * i), (byte, -(2 << 2 * i))] for i, name in enumerate(names) if name}


# The strip's bars count from the bottom. Bits 5:2 of 0x69 are two lamps whose
# names were not found; the player never lights the first.
LAMPS = {
    **_lamps(0x61, *(f"bar_{n}_playing" for n in range(1, 5))),
    **_lamps(0x62, *(f"bar_{n}" for n in range(1, 5))),
    **_lamps(0x63, *(f"strip_{n}" for n in range(1, 5))),
    **_lamps(0x64, *(f"strip_{n}" for n in range(5, 9))),
    **_lamps(0x65, "hold", "hot_slice", "slice", "scale"),
    **_lamps(0x66, "mute", "stop", "rec"),
    **_lamps(0x67, "strip_pitch", "strip_repeat", "strip_user1", "strip_user2"),
    **_lamps(0x68, "play", "pattern", "scene", "tempo_reset"),
    **_lamps(0x69, "usb_stop", None, None, "fx_on"),
    **_lamps(0x6A, "sync", "master", "nudge", "project"),
    **_lamps(0x6B, "live_sampling", "performance_fx"),
}
DIM_LAMPS = {name: [lit, (byte, -bit)] for name, [lit, (byte, bit)] in LAMPS.items()}

# Pads and steps carry a colour of three bytes each, red first.
RGB_LAMPS = {
    **{f"pad_{n}": 0x01 + 3 * (n - 1) for n in range(1, 17)},
    **{f"step_{n}": 0x31 + 3 * (n - 1) for n in range(1, 17)},
}


resolve = resolver("DJS-1000", ACTIONS)
