# SPDX-License-Identifier: GPL-2.0-or-later
"""The DJM-2000NXS's controls and lamps, drawn and not connected yet (drawn_actions.py)."""

import os

from cdj_actions import resolver
from drawn_actions import drawn

ACTIONS, MIXER_LAMP_ROLES = drawn(os.path.dirname(os.path.abspath(__file__)))
KEYS = ()
LAMPS = {}
resolve = resolver("DJM-2000NXS", ACTIONS)
