# SPDX-License-Identifier: GPL-2.0-or-later
"""The XDJ-1000MK2's keys that lie elsewhere than on the NXS2 (cdj_actions.ACTIONS).

It has a DIRECTION push button at 0x0F bit 0x02, where the CDJ-2000 and
CDJ-2000NXS report their lever, and each press turns the direction round.
"""

from cdj_actions import CONFIRMED, KeyAction

MOVED = {"direction_rev": KeyAction("direction_rev", 0x0F, 0x02, CONFIRMED)}
