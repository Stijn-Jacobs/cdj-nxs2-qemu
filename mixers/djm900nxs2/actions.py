# SPDX-License-Identifier: GPL-2.0-or-later
"""The DJM-900NXS2's controls and lamps: where each knob, fader, switch and key
sits in what its panel MCU and its fader board send the main CPU, and each lamp
and meter in what the main sends back.

mixer_panel.json, beside this file, lays both frames out: its `fields` name the
controls, its `lamps` the lamps and meters, and each says how sure it is and
why. A knob or fader is a 10-bit word there, a switch some bits of a byte, a
key one bit, and TIME a count of its steps. A field here is `p` and the byte's
offset in the frame, and launcher/mixer_relay.py writes it there.
cdj_actions.py defines the actions, the line format and the statuses.

A control the face draws that is not in that frame is `Unplaced`: it has a name
and sends nothing.
"""

import json
import os

from midi.cdj_actions import DECODED, UNBOUND, Action, FrameEncoder, FrameField, FrameKey, FrameSlider, resolver

# The readings of each switch's stops, in the order they are printed.
_INPUT = [32, 16, 8, 4, 2, 1]           # A, B, DIGITAL, LINE, PHONO, RETURN/AUX
_ASSIGN = [128, 0, 64]                  # A, THRU, B
STOPS = {"mic_switch": [8, 0, 4],       # OFF, ON, TALK OVER
         "return_source": [1, 0],       # 1/4" JACK, USB
         "return_type": [2, 0],         # AUX, INSERT
         "fader_curve": [2, 0, 1],
         "crossfader_curve": [8, 0, 4],
         "eq_curve": [0, 16],           # ISOLATOR, EQ
         "phones_mode": [32, 0],        # MONO SPLIT, STEREO
         # DELAY to HELIX, clockwise: a Gray code in the byte's high half.
         "beat_fx_select": [n << 4 for n in (1, 3, 2, 6, 7, 5, 4, 12, 13, 15, 14, 10, 11, 9)],
         **{f"ch{n}_input": _INPUT for n in range(1, 5)},
         **{f"ch{n}_assign": _ASSIGN for n in range(1, 5)}}

# Drawn, and not connected: the microphones' levels are analogue and reach the
# main in no frame, and the effect's channel comes to it from another MCU.
UNPLACED = ("mic1_level", "mic2_level", "fx_channel")


class Unplaced(Action):
    """A control that sends nothing, as it is not in the panel's frame."""

    def __init__(self, name):
        super().__init__(name, UNBOUND)

    def datagram(self, value=0, dur_ms=0):
        return ""

    at = step = hold_datagram = release_datagram = datagram


def _placed(fields):
    for spec in fields:
        name, field = spec["name"], f"p0x{spec['at']:02x}"
        if name in STOPS:
            mask = spec["mask"]
            low = (mask & -mask).bit_length() - 1
            yield FrameField(name, field, DECODED, mask.bit_length() - 1, low, len(STOPS[name]), STOPS[name])
        elif "max" in spec:
            # The crossfader's full reading is its A end, where a controller sends 0.
            yield FrameSlider(name, field, DECODED, invert=name == "crossfader")
        elif "count" in spec:
            yield FrameEncoder(name, field, DECODED)
        else:
            yield FrameKey(name, field, spec["mask"], DECODED)


with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "mixer_panel.json"), encoding="utf-8") as f:
    _LAYOUT = json.load(f)
_METERS = _LAYOUT["lamps"]["meters"]

ACTIONS = {a.name: a for a in [*_placed(_LAYOUT["fields"]), *map(Unplaced, UNPLACED)]}
KEYS = ()
LAMPS = {spec["name"]: (spec["at"], spec["mask"]) for spec in _LAYOUT["lamps"]["fields"]}
# Each meter's segments from the lowest up, two bits each.
METER_LAMPS = {name: tuple((at + n // 4, 3 << 2 * (n % 4)) for n in range(_METERS["segments"]))
               for name, at in _METERS["at"].items()}
MIXER_LAMP_PAGE = 1                     # the one lamp frame is the mixer's
resolve = resolver("DJM-900NXS2", ACTIONS)
