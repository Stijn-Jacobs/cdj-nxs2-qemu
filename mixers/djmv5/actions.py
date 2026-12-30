# SPDX-License-Identifier: GPL-2.0-or-later
"""The DJM-V5's controls and lamps. The controls mixer_panel.json has a field
for go to its main CPU (launcher/mixer_relay.py); the others are drawn and not
connected yet (drawn_actions.py), and its lamps stay dark."""

import json
import os

from midi.cdj_actions import DECODED, FrameSlider, resolver
from midi.drawn_actions import drawn

_HERE = os.path.dirname(os.path.abspath(__file__))
ACTIONS, MIXER_LAMP_ROLES = drawn(_HERE)
with open(os.path.join(_HERE, "mixer_panel.json"), encoding="utf-8") as f:
    ACTIONS.update((spec["name"], FrameSlider(spec["name"], f"p0x{spec['at']:02x}", DECODED)) for spec in json.load(f)["fields"])
KEYS = ()
LAMPS = {}
resolve = resolver("DJM-V5", ACTIONS)
