# SPDX-License-Identifier: GPL-2.0-or-later
"""The controls of a mixer of which part is worked out, from the `fields` of its
players/<model>/mixer_panel.json: a knob is a 10-bit word of the controls frame,
a fader a byte and a switch some bits of one. A field here is `p` and the byte's
offset, and launcher/mixer_relay.py writes it there. cdj_actions.py defines the
actions, the line format and the statuses."""

import json
import os

from cdj_actions import DECODED, UNBOUND, Action, FrameByte, FrameField, FrameSlider


class Unplaced(Action):
    """A control the face draws that is not placed in the frame: it has a name
    and sends nothing."""

    def __init__(self, name):
        super().__init__(name, UNBOUND)

    def datagram(self, value=0, dur_ms=0):
        return ""

    at = step = hold_datagram = release_datagram = datagram


def mixer_actions(folder, unplaced, stops=None):
    """{name: action} of the mixer in `folder`: the `unplaced` ones, and each
    other field of its layout; `stops` is what the bits of a switch read at its
    stops, by its name without the channel."""
    with open(os.path.join(folder, "mixer_panel.json"), encoding="utf-8") as f:
        fields = json.load(f)["fields"]
    actions = {name: Unplaced(name) for name in unplaced}
    for spec in fields:
        name, field = spec["name"], f"p0x{spec['at']:02x}"
        if name in actions:
            continue
        if "mask" in spec:
            low = (spec["mask"] & -spec["mask"]).bit_length() - 1
            read = [v << low for v in stops[name.partition("_")[2]]]
            actions[name] = FrameField(name, field, DECODED, spec["mask"].bit_length() - 1, low, len(read), read)
        else:
            actions[name] = (FrameByte if spec["bits"] == 8 else FrameSlider)(name, field, DECODED)
    return actions
