# SPDX-License-Identifier: GPL-2.0-or-later
"""The CDJ-2000NXS's keys that lie elsewhere than on the NXS2 (cdj_actions.ACTIONS).

It reports the DIRECTION lever at 0x0F bit 0x02 (key ID 1, DirectionRev,
read by its decoder at 0x042F529A). The bit reads 1 in FWD and the board
inverts it, so holding it is REV, as holding 0x11:0x04 is on the NXS2: with
it clear the player stays at frame 0.
"""

from cdj_actions import CONFIRMED, KeyAction

MOVED = {"direction_rev": KeyAction("direction_rev", 0x0F, 0x02, CONFIRMED)}
