# SPDX-License-Identifier: GPL-2.0-or-later
"""The all-in-one players' drawn controls that no click drives, and why: a
control without an action is left out of the ones the app plays, without a
word, so each one has to be listed here."""
import os
import sys

import pytest

APP = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "app")
if APP not in sys.path:
    sys.path.insert(0, APP)

import cdj_actions as ca  # noqa: E402
import controls as C  # noqa: E402
import face as F  # noqa: E402
from linux import image  # noqa: E402

MIC = "sets the microphone in the analogue circuit: no knob of the panel's frame, or of the volume test page, is it"
FEEL = "sets how heavy the platter turns: nothing the player reads from its panel or jog changes with it"

UNDRIVEN = {
    "xdjrr": {"MIC LEVEL": ("knob", MIC)},
    "xdjrx": {"MIC 1 LEVEL": ("knob", MIC), "MIC 2 LEVEL": ("knob", MIC)},
    "xdjrx2": {"MIC 1 LEVEL": ("knob", MIC), "MIC 2 LEVEL": ("knob", MIC)},
    "xdjrx3": {"JOG ADJUST, deck 1": ("knob", FEEL), "JOG ADJUST, deck 2": ("knob", FEEL),
               "MIC 1 LEVEL": ("knob", MIC), "MIC 2 LEVEL": ("knob", MIC)},
    "xdjxz": {"JOG ADJUST, deck 1": ("knob", FEEL), "JOG ADJUST, deck 2": ("knob", FEEL),
              "MIC 1 LEVEL": ("knob", MIC), "MIC 2 LEVEL": ("knob", MIC)},
    "xdjaz": {"JOG FEEL, deck 1": ("knob", FEEL), "JOG FEEL, deck 2": ("knob", FEEL),
              "MIC 1 LEVEL": ("knob", MIC), "MIC 2 LEVEL": ("knob", MIC)},
}


@pytest.mark.parametrize("mid", UNDRIVEN)
def test_every_control_without_an_action_is_a_known_one(mid):
    drawn = [part.shape.value for part in F.load(mid).parts]
    assert drawn == [shape for shape, _ in UNDRIVEN[mid].values()]


@pytest.mark.parametrize("mid", UNDRIVEN)
def test_every_other_control_answers(mid):
    face = F.load(mid)
    assert not [c.name for c in face.controls if C.look_for(c.action, face.actions) == C.INERT]


@pytest.mark.parametrize("mid, frame", [("xdjrr", "rr-eup"), ("xdjrx", "xdjrx-eup"), ("xdjrx2", "rx-eup"),
                                        ("xdjrx3", "rx3-eup")])
def test_the_panel_frame_idles_with_each_control_where_the_face_draws_it(mid, frame):
    idle = bytes.fromhex(image.frame_hex(image.family_dir("imx6-pdj") + f"/frames/{frame}.hex")).ljust(0x64, b"\0")
    face, apart = F.load(mid), []
    for c in face.controls:
        action = ca.resolve(c.action, model=face.actions)
        if not isinstance(action, (ca.FrameField, ca.FrameSlider)) or action.field[0] != "m":
            continue
        field, value, op = action.at(c.rest).split(":")
        at = int(field[1:], 16)
        if op == "w10":
            same = abs((idle[at] | idle[at + 1] << 8) - int(value)) <= 1
        else:
            mask = int(op[1:], 16)
            same = (idle[at] & mask) // (mask & -mask) == int(value)
        if not same:
            apart.append(c.name)
    assert not apart
