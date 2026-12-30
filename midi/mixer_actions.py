# SPDX-License-Identifier: GPL-2.0-or-later
"""The controls of a mixer of which part is worked out, from the `fields` of its
players/<model>/mixer_panel.json: a knob is a 10-bit word of the controls frame,
a fader a byte, a rotary a 16-bit count of its steps, a switch some bits of one and a key one bit. A field here is `p` and the byte's
offset, and launcher/mixer_relay.py writes it there. cdj_actions.py defines the
actions, the line format and the statuses."""

import json
import os

from midi.cdj_actions import DECODED, UNBOUND, Action, FrameByte, FrameEncoder, FrameField, FrameKey, FrameSlider


class Unplaced(Action):
    """A control the face draws that is not placed in the frame: it has a name
    and sends nothing."""

    def __init__(self, name):
        super().__init__(name, UNBOUND)

    def datagram(self, value=0, dur_ms=0):
        return ""

    at = step = hold_datagram = release_datagram = datagram


def mixer_actions(folder, unplaced, stops=None, names=None):
    """{name: action} of the mixer in `folder`: the `unplaced` ones, and each
    other field of its layout; `stops` is what the bits of a switch read at its
    stops, by its name or its name without the channel, and `names` what those
    stops are called, in the same order. Other bits are a key's."""
    with open(os.path.join(folder, "mixer_panel.json"), encoding="utf-8") as f:
        fields = json.load(f)["fields"]
    actions = {name: Unplaced(name) for name in unplaced}
    for spec in fields:
        name, field = spec["name"], f"p0x{spec['at']:02x}"
        if name in actions:
            continue
        read = (stops or {}).get(name) or (stops or {}).get(name.partition("_")[2])
        if "count" in spec:
            actions[name] = FrameEncoder(name, field, DECODED)
        elif "mask" in spec and not read:
            actions[name] = FrameKey(name, field, spec["mask"], DECODED)
        elif "mask" in spec:
            low = (spec["mask"] & -spec["mask"]).bit_length() - 1
            read = [v << low for v in read]
            actions[name] = FrameField(name, field, DECODED, spec["mask"].bit_length() - 1, low, len(read), read,
                                       (names or {}).get(name, ()))
        elif name == "crossfader":
            # full is its A end, where a controller sends 0: DJM-900NXS2, 750MK2 and 450 alike
            actions[name] = FrameByte(name, field, DECODED, invert=True)
        else:
            actions[name] = (FrameByte if spec["bits"] == 8 else FrameSlider)(name, field, DECODED)
    return actions


def mixer_lamps(folder):
    """({name: (byte, mask)}, {meter: its segments' (byte, mask), the lowest
    first}) of the frame the mixer in `folder` sends its panel, from the
    `lamps` of its layout, whose meters, if it has any, are [byte, how many
    of its bits from bit 0 up] each, the lowest segment's first."""
    with open(os.path.join(folder, "mixer_panel.json"), encoding="utf-8") as f:
        lamps = json.load(f)["lamps"]
    meters = lamps.get("meters", {"at": {}})["at"]
    return ({spec["name"]: (spec["at"], spec["mask"]) for spec in lamps["fields"]},
            {name: tuple((at, 1 << n) for at, bits in bar for n in range(bits)) for name, bar in meters.items()})
