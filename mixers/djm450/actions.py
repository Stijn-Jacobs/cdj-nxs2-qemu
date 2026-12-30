# SPDX-License-Identifier: GPL-2.0-or-later
"""The DJM-450's controls: where the knobs and channel faders that are worked
out sit in what its panel MCU, and its own converter, give SH0.

mixer_panel.json, beside this file, lays that out and says how it is known, and
midi/mixer_actions.py makes the actions of it. A control the face draws that is
not placed there has a name and sends nothing.
"""

import os

from midi.cdj_actions import resolver
from midi.mixer_actions import mixer_actions, mixer_lamps

# What a switch's own bits read at its stops, in the order they are printed.
STOPS = {"input": [2, 0, 1],            # the computer, LINE, PHONO; AUX's in the same order
         "headphones_mode": [1, 0],     # MONO SPLIT, STEREO
         "return_type": [1, 0],         # AUX, INSERT
         "eq_curve": [0, 1],            # ISOLATOR, EQ
         "crossfader_curve": [2, 0, 1],
         "crossfader_reverse": [1, 0],  # OFF, ON
         "beat_fx_select": [1, 3, 2, 6, 7, 5, 4, 12],
         "fx_channel": [1, 2, 3, 4, 5, 6, 7]}

STOP_NAMES = {"fx_channel": ("cf_b", "cf_a", "mic", "aux", "1", "2", "master")}

# Drawn, and not connected.
UNPLACED = ()

_FOLDER = os.path.dirname(os.path.abspath(__file__))
ACTIONS = mixer_actions(_FOLDER, UNPLACED, STOPS, STOP_NAMES)
KEYS = ()
LAMPS, METER_LAMPS = mixer_lamps(_FOLDER)
MIXER_LAMP_PAGE = 1                     # the one lamp frame is the mixer's
resolve = resolver("DJM-450", ACTIONS)
