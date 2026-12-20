# SPDX-License-Identifier: GPL-2.0-or-later
"""The DJS-1000 side of the controller map: its front panel as the player reads it.

The DJS-1000's player (EP113_Main_R, firmware v1.22) reads one panel MCU, a
128-byte frame on /dev/subucom_spi0.1 that it takes only with byte 0 = 1.
Its panel row (linux/families/imx6-pdj/standins.tbl) names one field, p<off>
the frame byte off. cdj_actions.py defines the frame actions, the line format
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
frame. The firmware names none of the button ids, so a key's name is what
pressing its bit did on the VM: CONFIRMED where the screen it opened is
titled with the key's name, GUESS where the effect only suggests the key.

The player answers on the same port: a 128-byte lamp frame (LAMPS and
RGB_LAMPS below, logged by the panel row's lamps= token). Byte 0 is 2; bytes
0x01-0x30 are the sixteen pads' colours, three bytes each; 0x31-0x60 the sixteen
step keys' colours, three bytes each; 0x61-0x6c flags; the CRC is at 0x7c. A
mode key's lamp is two bits and lit while its high bit is clear.
"""

from cdj_actions import CONFIRMED, DECODED, GUESS, FrameEncoder, FrameKey, FramePad, FrameSlider, pad_rgb, resolver  # noqa: F401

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
    FrameKey("back", "p0x01", 0x04, GUESS),
    # Leaves BROWSE for the track pads (HOME).
    FrameKey("home", "p0x01", 0x08, GUESS),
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
    # 'No LINKED Players found': the key that syncs to a linked player.
    FrameKey("sync", "p0x06", 0x40, GUESS),
    # The pattern's transport, bits 0-3 of byte 2 top to bottom: REC, STOP/GATE
    # and PLAY each move a lamp (SHIFT, bit 0, moves none and stays unwired).
    FrameKey("rec", "p0x02", 0x02, DECODED),
    FrameKey("stop", "p0x02", 0x04, DECODED),
    # The sound modes: each key lights its lamp in the one group. HOT SLICE
    # and MUTE are known from their lamp alone, SLICE and SCALE by name.
    FrameKey("hot_slice", "p0x01", 0x20, DECODED),
    FrameKey("mute", "p0x02", 0x10, DECODED),
    # The sixteen pads: a press of both sensor words selects the track.
    *[FramePad(f"pad_{n}", f"p0x{0x14 + 2 * n:02x}", f"p0x{0x34 + 2 * n:02x}", (PRESS, PRESS), CONFIRMED)
      for n in range(1, 17)],
    # The sixteen step keys, bits 0-7 of byte 3 then of byte 4: each toggles
    # its step in the pattern and its lamp in the player's frame.
    *[FrameKey(f"step_{n}", f"p0x{3 + (n - 1) // 8:02x}", 1 << (n - 1) % 8, CONFIRMED) for n in range(1, 17)],
]}


# The lamp frame the player sends back (the panel row's lamps= block). A
# negative mask is a lamp lit while those bits are clear: the mode lamps are
# two-bit fields of byte 0x65 and 0x66, the high bit low for the lit key.
LAMPS = {
    "mute": (0x65, -0x02), "hot_slice": (0x65, -0x08), "slice": (0x65, -0x20), "scale": (0x65, -0x80),
    "rec": (0x66, -0x20), "stop": (0x66, -0x08),
    "tempo_reset": (0x68, 0x40),
}

# Pads and steps carry a colour of three bytes each, red first.
RGB_LAMPS = {
    **{f"pad_{n}": 0x01 + 3 * (n - 1) for n in range(1, 17)},
    **{f"step_{n}": 0x31 + 3 * (n - 1) for n in range(1, 17)},
}


resolve = resolver("DJS-1000", ACTIONS)
