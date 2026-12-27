# SPDX-License-Identifier: GPL-2.0-or-later
"""The drawn controls of the mixers with two SH7269s against their panel frame:
each connected one sends the field mixer_panel.json names, at rest what the
frame starts as, and the others send nothing and are named as such."""

import os
import sys

import pytest

EMU = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
for path in (EMU, os.path.join(EMU, "app"), os.path.join(EMU, "midi")):
    if path not in sys.path:
        sys.path.insert(0, path)

import cdj_actions  # noqa: E402
from launcher import mixer_panel, mixer_relay  # noqa: E402


@pytest.fixture(params=["djm450", "djm750mk2"])
def mixer(request):
    face = cdj_actions.player_face(request.param)
    return (cdj_actions.player_actions(request.param), mixer_panel.layout(request.param),
            {c["action"]: c for c in face["controls"]}, face)


def test_every_drawn_control_has_an_action_and_every_action_is_drawn(mixer):
    actions, _, controls, face = mixer
    assert len(controls) == len(face["controls"]) and set(controls) == set(actions.ACTIONS)


def test_a_control_without_a_known_place_sends_nothing(mixer):
    actions, lay, _, _ = mixer
    sent = {name for name, a in actions.ACTIONS.items() if a.sendable}
    assert set(actions.ACTIONS) - sent == set(actions.UNPLACED)
    assert {f["name"] for f in lay["fields"]} - sent == {"crossfader"}
    for name in actions.UNPLACED:
        a = actions.resolve(name)
        assert a.at(1) == a.hold_datagram() == a.release_datagram() == ""


def test_each_connected_control_moves_its_own_field_and_no_other(mixer):
    actions, lay, controls, _ = mixer
    start = mixer_relay.initial(lay)
    for f in lay["fields"]:
        a = actions.resolve(f["name"])
        if not a.sendable:
            continue
        mine = {f["at"]} if "mask" in f or f["bits"] == 8 else {f["at"], f["at"] + 1}
        stops = controls[f["name"]].get("positions") or 6
        seen = {mixer_relay.moved(start, a.at(k / (stops - 1))) for k in range(stops)}
        assert len(seen) == stops, f["name"]
        for after in seen:
            assert {i for i in range(len(start)) if after[i] != start[i]} <= mine, f["name"]
            assert "mask" not in f or not (after[f["at"]] ^ start[f["at"]]) & ~f["mask"] & 0xFF, f["name"]


def test_a_control_is_drawn_at_rest_where_the_frame_starts(mixer):
    actions, lay, controls, _ = mixer
    start = mixer_relay.initial(lay)
    for name, a in actions.ACTIONS.items():
        if a.sendable:
            assert mixer_relay.moved(start, a.at(controls[name].get("rest", 0.0))) == start, name


def test_no_lamp_is_drawn_as_known(mixer):
    actions, _, controls, face = mixer
    assert actions.LAMPS == {} and not any(c.get("lamp") for c in controls.values())
    assert not any(led.get("lamp") for led in face["leds"])
