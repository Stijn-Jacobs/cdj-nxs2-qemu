# SPDX-License-Identifier: GPL-2.0-or-later
"""The controls and lamps of a mixer that is drawn and not connected: where
they sit in what its panel sends and receives has not been worked out yet.

players/<model>/actions.py takes them from here by the names its face.json
gives them. Each control moves in the window and sends nothing, and each lamp
and meter stays dark. A control whose place is found becomes an action of its
own there (cdj_actions.py defines them).
"""

import json
import os

from midi.cdj_actions import UNBOUND, Action


class Unplaced(Action):
    """A control that sends nothing, as its place in the panel's frame is not known."""

    def __init__(self, name):
        super().__init__(name, UNBOUND)

    def datagram(self, value=0, dur_ms=0):
        return ""

    at = step = hold_datagram = release_datagram = turn_datagram = datagram


def drawn(folder):
    """What the face in `folder` names: its controls as actions, and its lamps."""
    with open(os.path.join(folder, "face.json"), encoding="utf-8") as f:
        face = json.load(f)
    actions = {c["action"]: Unplaced(c["action"]) for c in face["controls"] if "action" in c}
    lamps = [part["lamp"] for part in (*face["controls"], *face.get("leds", ())) if "lamp" in part]
    return actions, tuple(dict.fromkeys(lamps))
