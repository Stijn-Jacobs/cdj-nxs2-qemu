# SPDX-License-Identifier: GPL-2.0-or-later
"""The DJM-750MK2's controls: where the knobs, switches and channel faders that
are worked out sit in what its panel MCU, and its own converter, give SH0.

mixer_panel.json, beside this file, lays that out and says how it is known, and
midi/mixer_actions.py makes the actions of it. A control the face draws that is
not placed there has a name and sends nothing.
"""

import os

from midi.cdj_actions import resolver
from midi.mixer_actions import mixer_actions, mixer_lamps

# What a switch's own bits read at its stops, in the order they are printed.
STOPS = {"input": [8, 4, 2, 1],         # the computer, LINE, PHONO, RETURN/AUX
         "assign": [2, 0, 1],           # A, THRU, B
         "mic_switch": [2, 0, 1],       # OFF, ON, TALK OVER
         "return_source": [1, 0],       # 1/4" JACK, USB
         "return_type": [1, 0],         # AUX, INSERT
         "headphones_mode": [1, 0],     # MONO SPLIT, STEREO
         "eq_curve": [0, 1],            # ISOLATOR, EQ
         "fader_curve": [2, 0, 1],
         "crossfader_curve": [2, 0, 1],
         "beat_fx_select": [12, 4, 6, 14, 10, 2, 3, 11, 15, 7, 5],
         "fx_channel": [1, 2, 3, 4, 5, 6, 7, 8]}

STOP_NAMES = {"fx_channel": ("cf_b", "cf_a", "mic", "1", "2", "3", "4", "master")}

# Drawn, and not connected: nothing was found that carries MIC LEVEL.
UNPLACED = ("mic_level",)

_FOLDER = os.path.dirname(os.path.abspath(__file__))
ACTIONS = mixer_actions(_FOLDER, UNPLACED, STOPS, STOP_NAMES)
KEYS = ()
LAMPS, METER_LAMPS = mixer_lamps(_FOLDER)
MIXER_LAMP_PAGE = 1                     # the one lamp frame is the mixer's
resolve = resolver("DJM-750MK2", ACTIONS)
