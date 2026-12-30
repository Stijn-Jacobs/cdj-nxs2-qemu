# SPDX-License-Identifier: GPL-2.0-or-later
"""The DJM-900NXS's controls and lamps, drawn and not connected yet (drawn_actions.py)."""

import os

from midi.cdj_actions import resolver
from midi.drawn_actions import drawn

ACTIONS, MIXER_LAMP_ROLES = drawn(os.path.dirname(os.path.abspath(__file__)))
KEYS = ()
LAMPS = {}
resolve = resolver("DJM-900NXS", ACTIONS)
