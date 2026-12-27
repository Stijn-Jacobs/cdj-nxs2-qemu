# SPDX-License-Identifier: GPL-2.0-or-later
"""The CDJ-900NXS's keys that lie elsewhere than on the NXS2 (cdj_actions.ACTIONS).

Its panel sends 0x81 as its first report byte, and MAIN 1.31 then decodes
the keys at 0x08B62098's second branch: these are elsewhere than on the
NXS2. DIRECTION REV is a push button here.
"""

from cdj_actions import CONFIRMED, KeyAction

MOVED = {name: KeyAction(name, off, mask, CONFIRMED) for name, off, mask in (
    ("four_beat_loop", 0x10, 0x20), ("direction_rev", 0x10, 0x80), ("slip_mode", 0x11, 0x04),
    ("beat_divide_3_4", 0x11, 0x08), ("beat_divide_1_3", 0x11, 0x10), ("beat_divide_1_2", 0x11, 0x20),
    ("beat_divide_1_4", 0x11, 0x40), ("beat_divide_1_8", 0x11, 0x80),
    ("track_rev", 0x12, 0x01), ("track_fwd", 0x12, 0x02), ("scan_rev", 0x12, 0x04), ("scan_fwd", 0x12, 0x08),
    ("dev_disc", 0x13, 0x08), ("time_a_cue", 0x13, 0x10), ("quantize", 0x13, 0x20))}
