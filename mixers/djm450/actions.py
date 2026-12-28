# SPDX-License-Identifier: GPL-2.0-or-later
"""The DJM-450's controls: where the knobs and channel faders that are worked
out sit in what its panel MCU, and its own converter, give SH0.

mixer_panel.json, beside this file, lays that out and says how it is known, and
midi/mixer_actions.py makes the actions of it. A control the face draws that is
not placed there has a name and sends nothing.
"""

import os

from cdj_actions import resolver
from mixer_actions import mixer_actions

# Drawn, and not connected: none of these has been found in the frame. The
# crossfader has its place there, but not which of its ends reads full.
UNPLACED = ("aux_input", "aux_level", "mic_level", "mic_tone", "ch1_input", "ch2_input",
            "color_fx_dub_echo", "color_fx_sweep", "color_fx_noise", "color_fx_filter",
            "headphones_mode", "headphones_mixing", "headphones_level", "ch1_cue", "ch2_cue", "master_cue",
            "crossfader", "eq_curve", "crossfader_curve", "crossfader_reverse",
            "return_type", "return_level", "return_on",
            "beat_fx_beat_down", "beat_fx_beat_up", "beat_fx_tap",
            "beat_fx_select", "fx_channel", "beat_fx_time", "beat_fx_on")

ACTIONS = mixer_actions(os.path.dirname(os.path.abspath(__file__)), UNPLACED)
KEYS = ()
LAMPS = {}                              # what SH0 sends the panel is not worked out
resolve = resolver("DJM-450", ACTIONS)
