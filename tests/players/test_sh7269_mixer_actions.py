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
    assert {f["name"] for f in lay["fields"]} <= sent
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
        mine = {f["at"]} if "mask" in f or f.get("bits") == 8 else {f["at"], f["at"] + 1}
        stops = controls[f["name"]].get("positions") or 6
        if "count" in f:
            lines = [a.datagram(n) for n in (-1, 1, 2)]
            mine |= {f["at"] + 1}
        else:
            lines = [a.at(k / (stops - 1)) for k in range(stops)] if hasattr(a, "at") else [a.release_datagram(), a.hold_datagram()]
        stops, seen = len(lines), {mixer_relay.moved(start, line) for line in lines}
        assert len(seen) == stops, f["name"]
        for after in seen:
            assert {i for i in range(len(start)) if after[i] != start[i]} <= mine, f["name"]
            assert "mask" not in f or not (after[f["at"]] ^ start[f["at"]]) & ~f["mask"] & 0xFF, f["name"]


def test_a_control_is_drawn_at_rest_where_the_frame_starts(mixer):
    actions, lay, controls, _ = mixer
    start = mixer_relay.initial(lay)
    for name, a in actions.ACTIONS.items():
        if a.sendable:
            line = a.at(controls[name].get("rest", 0.0)) if hasattr(a, "at") else a.datagram(0) if "encoder" in controls[name] else a.release_datagram()
            assert mixer_relay.moved(start, line) == start, name


def test_a_lamp_is_drawn_only_where_its_place_is_known(mixer):
    actions, _, controls, face = mixer
    drawn = [c["lamp"] for c in [*controls.values(), *face["leds"]] if c.get("lamp")]
    assert set(drawn) <= set(actions.LAMPS) and len(drawn) == len(set(drawn))


def test_no_two_lamps_or_segments_share_a_bit(mixer):
    actions, lay, _, _ = mixer
    bars = actions.METER_LAMPS
    places = [*actions.LAMPS.values(), *(lamp for bar in bars.values() for lamp in bar)]
    assert len(places) == len(set(places)) and all(at < 94 for at, _ in places)
    first, join = {"DJM-450": ((10, 1), ((8, 1), (8, 2))), "DJM-750MK2": ((9, 1), ((8, 2), (8, 4)))}[lay["about"].split("'")[0].split()[-1]]
    assert bars["ch1"][0] == first and bars["ch1"][9:] == join
    assert all(len(bar) == 11 for bar in bars.values())


def test_a_step_of_time_reaches_the_mixer_once(mixer):
    actions, lay, _, _ = mixer
    at = next(f["at"] for f in lay["fields"] if f["name"] == "beat_fx_time")
    start = mixer_relay.initial(lay)
    turned = mixer_relay.moved(start, actions.resolve("beat_fx_time").datagram(-1))
    frame = lay["frames"][0]
    assert mixer_panel.build(frame, turned, start)[at:at + 2] == b"\xff\xff"
    assert mixer_panel.build(frame, turned, turned)[at:at + 2] == bytes(2)


def test_the_crossfader_and_the_assign_switch_agree_on_side_a(mixer):
    actions, lay, controls, _ = mixer
    fader, start = actions.resolve("crossfader"), mixer_relay.initial(lay)
    at = next(f["at"] for f in lay["fields"] if f["name"] == "crossfader")
    # a controller's 0 is the left, A, which reads full; the face draws the reading's 0 on the right
    assert mixer_relay.moved(start, fader.datagram(0))[at] == 255 and mixer_relay.moved(start, fader.datagram(127))[at] == 0
    x = controls["crossfader"]["fader"]
    assert x[0] > x[2]
    if "ch1_assign" in actions.ACTIONS:
        assert [mixer_relay.moved(start, actions.resolve("ch1_assign").at(k / 2))[7] >> 6 for k in range(3)] == [2, 0, 1]


def test_every_stop_of_the_fx_channel_switch_has_a_name_of_its_own(mixer):
    actions, _, controls, _ = mixer
    switch = actions.resolve("fx_channel")
    assert len(set(switch.stops)) == switch.positions == controls["fx_channel"]["positions"]
    assert switch.stops[-1] == "master" and switch.stops.index("2") == switch.stops.index("1") + 1
