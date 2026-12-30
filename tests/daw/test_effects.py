# SPDX-License-Identifier: GPL-2.0-or-later
"""The laws by which a player's effects are made with a DAW's plugins."""
import json
import math
import sys

import pytest

from helpers import path

sys.path.insert(0, path("mods", "set_recorder", "daw"))
import effects  # noqa: E402

TRIANGLE = {"knobs": "beat_fx", "block": "flanger", "sweep": {"from": 0, "period": "time_ms"},
            "laws": {"ms": {"of": "sweep", "parts": [[0, 1, 0, 2, 1]]}}, "off": {"mix": 0}}


def told(*rows):
    return {(0, "beatfx"): [(t, {"name": "F", "deck": 1, "on": on, "depth": 0.5, "time_ms": 1000, **more})
                            for t, on, more in rows]}


def test_a_law_is_held_at_its_ends_and_takes_the_part_it_is_in():
    law = {"of": "x", "parts": [[0, 1, 0, 10, 2], [2, 3, 5, 6, 1]]}
    assert [effects.value(law, {"x": x}) for x in (-1, 0.5, 1, 2.5, 9)] == [0, 2.5, 10, 5.5, 6]
    assert effects.value([2, {"less": 0.25}], {}) == 1.5


def test_a_warped_filter_lands_lower():
    law = {"of": "x", "parts": [[0, 1, 0, 10000, 1]], "warp": 44100}
    assert effects.value(law, {"x": 1}) == pytest.approx(math.atan(math.pi * 10000 / 44100) * 44100 / math.pi)


def test_a_sweep_goes_there_and_back_from_the_switch_on():
    knobs = effects.Knobs(told((1, True, {}), (3, False, {})), 1, "F", TRIANGLE)
    points = effects.moves(TRIANGLE, knobs, 4)["ms"]
    at = lambda t: min(points, key=lambda p: abs(p[0] - t))[1]
    assert [at(t) for t in (1, 1.5, 2, 2.5)] == pytest.approx([0, 2, 0, 2], abs=0.09)


@pytest.mark.parametrize("on, quantize, why", [
    (1.04, True, ""), (1.04, False, "QUANTIZE off"), (1.04, None, "does not say"), (1.24, True, "too close")])
def test_a_sweep_with_a_snap_begins_on_the_beat_where_it_is_known_which(on, quantize, why):
    spec = dict(TRIANGLE, sweep={"from": 0, "period": "time_ms", "snap": 0.5, "late_ms": 6, "close_ms": 20})
    knobs = effects.Knobs(told((on, True, {} if quantize is None else {"quantize": quantize})), 1, "F", spec,
                          lambda deck, t, part: round(t * 2) / 2)
    assert knobs.sweeps_from(on) == pytest.approx(1.006)
    assert why in knobs.unsure(on) and bool(why) == bool(knobs.unsure(on))


GATE = {"knobs": "beat_fx", "block": "volume", "laws": {"level": {"of": "sweep", "parts": [[0, 1, 0, 1, 1]]}}, "off": {},
        "sweep": {"from": 1, "period": "time_ms", "open": 0.25, "fade_ms": 10, "snap": 0.5, "late_ms": 0, "close_ms": 20}}


def test_a_gate_is_open_for_its_part_of_the_time_and_on_the_beat_from_the_second_time_on():
    knobs = effects.Knobs(told((1.1, True, {}), (4, False, {})), 1, "F", GATE, lambda deck, t, part: round(t * 2) / 2)
    points = effects.moves(GATE, knobs, 5)["level"]
    at = lambda t: [v for when, v in points if when <= t][-1]
    assert [at(t) for t in (0.5, 1.11, 1.3, 1.35, 1.99, 2.02, 2.24, 2.27, 2.99, 3.02, 4.5)] == [1, 1, 1, 0, 0, 1, 1, 0, 0, 1, 1]


@pytest.mark.parametrize("changes, why", [
    ([], ""), ([(1.5, True, {"depth": 0.4})], "LEVEL this low"), ([(1.5, True, {"time_ms": 500})], "was changed")])
def test_a_repeat_with_the_deck_under_it_or_with_another_time_halfway_stays_as_recorded(changes, why):
    spec = {"knobs": "beat_fx", "block": "repeat", "needs": {"depth": 0.5}, "laws": {}, "off": {},
            "sweep": {"from": 0, "period": "time_ms", "steady": True}}
    knobs = effects.Knobs(told((1, True, {}), *changes, (3, False, {})), 1, "F", spec)
    assert why in knobs.cannot(1, 3) and bool(why) == bool(knobs.cannot(1, 3))


def test_an_effect_that_feeds_itself_too_much_stays_as_recorded():
    spec = {"knobs": "beat_fx", "block": "delay", "most": {"depth": 0.8}, "laws": {}, "off": {}}
    why = [effects.Knobs(told((1, True, {"depth": depth}), (3, False, {})), 1, "F", spec).cannot(1, 3) for depth in (0.8, 0.9)]
    assert why[0] == "" and "LEVEL this high" in why[1]


def test_what_a_parameter_is_while_the_effect_is_off_may_follow_a_knob_too():
    spec = {"knobs": "beat_fx", "block": "delay", "laws": {"feedback": 1},
            "off": {"feedback": {"of": "depth", "parts": [[0, 1, 0, 1, 1]]}}}
    points = effects.moves(spec, effects.Knobs(told((1, True, {}), (3, False, {})), 1, "F", spec), 4)["feedback"]
    assert {v for t, v in points if 1 <= t < 3} == {1} and {v for t, v in points if t >= 3} == {0.5}


def test_a_parameter_that_waits_after_the_switch_on():
    spec = {"knobs": "beat_fx", "block": "delay", "laws": {"dry": 0.5}, "off": {"dry": 1}, "after": {"dry": "time_ms"}}
    points = effects.moves(spec, effects.Knobs(told((1, True, {}), (3, False, {})), 1, "F", spec), 4)["dry"]
    for at, dry in ((0.5, 1), (1.5, 1), (1.99, 1), (2.01, 0.5), (2.99, 0.5), (3.5, 1)):
        (t0, v0), (t1, v1) = [p for p in points if p[0] <= at][-1], next(p for p in points if p[0] > at)
        assert v0 + (v1 - v0) * (at - t0) / (t1 - t0) == pytest.approx(dry)


def test_a_deck_that_is_stopped_slows_down_evenly_and_then_to_nothing():
    sweep = {"period": "time_ms", "slows": 0.875, "slow_end": 0.125, "end_s": 0.6}
    points = effects.slowed(sweep, effects.Knobs(told((1, True, {}), (5, False, {})), 1, "F", {"knobs": "beat_fx"}), 1, 5)
    at = lambda t: min(points, key=lambda p: abs(p[0] - t))[1]
    assert [at(t) for t in (1, 1.4375, 1.875, 2.175, 2.475, 5)] == pytest.approx([1, 0.5625, 0.125, 0.0625, 0, 0], abs=0.004)


def test_a_knob_in_steps_is_taken_down_to_its_step():
    law = {"of": "x", "steps": 128, "parts": [[-1, 1, -128, 128, 1]]}
    assert [effects.value(law, {"x": x}) for x in (-0.4, 0.701)] == [-52, 89]


@pytest.mark.parametrize("parameter, own", [(0.5, 0.5), (0.85, 0.171875)])
def test_the_xdj_rx3s_filter_has_its_steps_and_rings_less_the_lower_its_high_pass_is(parameter, own):
    mixer = json.load(open(path("mods", "set_recorder", "xdjrx3", "record.json"), encoding="utf-8"))["mixer"]
    laws = effects.parts(effects.own(mixer, {"plugins": ("filter",)})["color_fx", "FILTER"])[0]["laws"]
    for color in (-0.6, -0.2, 0.02, 0.05, 0.15, 0.2, 0.25, 0.3, 0.4, 0.5, 0.7, 1):
        step = int(1023 * (color + 1) / 2) >> 2
        hz = 20 + 8200 * max(0, (step - 130) / 126) ** 3
        least = min(2, 0.03 + 4 * (1 - (hz - 20) / 230) ** 3) if step > 130 and hz < 249 else 0
        damping = max(own, least)
        share = 0.5 + abs(step - (192 if step > 127 else 64)) / 128
        said = {name: effects.value(laws[name], {"color": color, "color_parameter": parameter}) for name in laws}
        assert said["damping"] == pytest.approx(damping, abs=0.002), color
        assert said["level"] == pytest.approx(1 - share * (1 - min(1, 2 * damping)), abs=0.002), color
        if step > 130:
            assert said["hz"] == pytest.approx(math.atan(math.pi * hz / 44100) * 44100 / math.pi), color


def colored(*rows):
    spec = {"knobs": "color_fx", "block": "filter", "laws": {"hz": {"of": "color", "parts": [[0, 1, 0, 1, 1]]}}, "off": {"mix": 0}}
    knobs = effects.Knobs({(1, "color_fx"): [(1.0, "F")], (1, "color"): list(rows)}, 1, "F", spec)
    points = effects.moves(spec, knobs, 5)["hz"]
    return lambda t: [v for when, v in points if when <= t][-1]


def test_a_knob_that_jumps_soon_after_the_effect_was_chosen_does_not_slide_there():
    at = colored((0.1, 0.0), (1.2, 0.8))
    assert [at(t) for t in (1.1, 1.199999, 1.2, 3)] == [0, 0, 0.8, 0.8]


def test_a_knob_goes_on_where_the_log_missed_a_few_of_its_changes_but_not_from_a_rest():
    moving = effects.Knobs({(1, "color"): [(1, 0.5), (1.1, 0.4), (1.5, 0.2)]}, 1, "F", {"knobs": "color_fx"})
    resting = effects.Knobs({(1, "color"): [(1, 0.4), (1.4, 0.2)]}, 1, "F", {"knobs": "color_fx"})
    assert (moving.at(1.3)["color"], resting.at(1.2)["color"]) == (pytest.approx(0.3), 0.4)


def test_an_effect_on_another_deck_is_not_this_decks():
    assert effects.Knobs(told((1, True, {"deck": 2})), 1, "F", TRIANGLE).spans(4) == []


def test_a_lane_that_does_not_begin_at_nothing():
    knob = {"from": 1, "full": 769, "scale": 1}
    assert effects.on_lane(knob, effects.number(knob, 193, 0.5)) == 0.25
    assert effects.off_lane(knob, 0.25) == 193
    assert effects.number(knob, 0, 0.5) == 1


def test_a_beat_effect_is_left_out_whole_and_a_color_effect_only_where_it_is_recorded():
    beat = effects.Knobs(told((1, True, {}), (3, False, {}), (5, True, {}), (7, False, {})), 1, "F", TRIANGLE, left=[(1, 3.5)])
    assert beat.spans(9) == [(5, 7)]
    controls = {(1, "color_fx"): [(1.0, "F")], (1, "color"): [(1, 0.5)]}
    color = effects.Knobs(controls, 1, "F", {"knobs": "color_fx"}, left=[(6, 7), (2, 3)])
    assert color.spans(9) == [(1.0, 2), (3, 6), (7, 9)]
    assert color.within(2.5, 5, 9) == [(3, 5)]


def test_a_daw_that_has_one_row_of_plugins_gets_no_effect_that_needs_two():
    low, echo = {"block": "filter", "laws": {}}, {"block": "delay", "laws": {}}
    mixer = {"own_effects": {"beat_fx": {
        "ROW": {"laws": {}, "off": {}, "parts": [dict(low, part="a", to="b"), dict(echo, part="b")]},
        "SIDES": {"laws": {}, "off": {}, "parts": [dict(echo, laws={"side": side}) for side in (-1, 1)]},
        "TWO": {"laws": {}, "off": {}, "parts": [low, echo]},
        "INTO ONE": {"laws": {}, "off": {}, "parts": [dict(low, to="b"), dict(low, to="b"), dict(echo, part="b")]}}}}
    found = lambda **more: [name for _, name in effects.own(mixer, {"plugins": {"filter": {}, "delay": {}}, **more})]
    assert found() == ["ROW", "SIDES", "TWO", "INTO ONE"] and found(one_row=True) == ["ROW", "SIDES"]
