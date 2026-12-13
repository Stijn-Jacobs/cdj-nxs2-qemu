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
"""

from cdj_actions import CONFIRMED, GUESS, FrameEncoder, FrameKey, FrameSlider

# The keyboard's rows (cdj_actions.KEYS's form) for the keys bound here.
KEYS = [
    ("SPACE", 1, "play_pause"),
    ("UP", 1, "select_turn", -1), ("DOWN", 1, "select_turn", 1), ("ENTER", 1, "select_push"),
    ("P", 1, "project"), ("L", 1, "live_sampling"), ("F", 1, "performance_fx"),
    ("R", 1, "tempo_range"),
]

ACTIONS = {a.name: a for a in [
    # The counter at 0x14 moves the PROJECT list's cursor a row a detent, and
    # on HOME the selected track, in BROWSE the selected row.
    FrameEncoder("select_turn", "p0x14", CONFIRMED),
    # Opens the selected BROWSE folder, and on a sample assigns it to the track.
    FrameKey("select_push", "p0x01", 0x02, CONFIRMED),
    # Opens the PROJECT screen and closes it again.
    FrameKey("project", "p0x05", 0x20, CONFIRMED),
    FrameKey("live_sampling", "p0x05", 0x40, CONFIRMED),
    FrameKey("performance_fx", "p0x05", 0x80, CONFIRMED),
    # Moves the BROWSE cursor up to the folder it is in.
    FrameKey("back", "p0x01", 0x04, GUESS),
    # Leaves BROWSE for the track pads (HOME).
    FrameKey("browse", "p0x01", 0x08, GUESS),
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
    # Sets TEMPO to 0.00 % and back.
    FrameKey("tempo_reset", "p0x06", 0x08, GUESS),
    # 'No LINKED Players found': the key that syncs to a linked player.
    FrameKey("sync", "p0x06", 0x40, GUESS),
]}


def resolve(name):
    if name in ACTIONS:
        return ACTIONS[name]
    raise KeyError(f"unknown DJS-1000 action {name!r}; known: {', '.join(sorted(ACTIONS))}")
