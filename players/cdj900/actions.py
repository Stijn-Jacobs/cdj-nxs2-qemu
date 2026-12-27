# SPDX-License-Identifier: GPL-2.0-or-later
"""The CDJ-900's keys that lie elsewhere than on the NXS2 (cdj_actions.ACTIONS).

SLIP: MAIN 4.32 pairs this bit with the SLIP lamp (0x042E08DE). The
firmware's key table calls it QuickReturn, and the bit named SlipMode,
0x13:0x20, has no reader. The NXS2's bit is AUTO BEAT LOOP 1 here.
"""

from cdj_actions import CONFIRMED, KeyAction

MOVED = {"slip_mode": KeyAction("slip_mode", 0x15, 0x20, CONFIRMED)}
