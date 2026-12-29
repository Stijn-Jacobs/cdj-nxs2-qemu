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


def test_a_knob_in_steps_is_taken_down_to_its_step():
    law = {"of": "x", "steps": 128, "parts": [[-1, 1, -128, 128, 1]]}
    assert [effects.value(law, {"x": x}) for x in (-0.4, 0.701)] == [-52, 89]


def test_a_parameter_that_waits_after_the_switch_on():
    spec = {"knobs": "beat_fx", "block": "delay", "laws": {"dry": 0.5}, "off": {"dry": 1}, "after": {"dry": "time_ms"}}
    points = effects.moves(spec, effects.Knobs(told((1, True, {}), (3, False, {})), 1, "F", spec), 4)["dry"]
    for at, dry in ((0.5, 1), (1.5, 1), (1.99, 1), (2.01, 0.5), (2.99, 0.5), (3.5, 1)):
        (t0, v0), (t1, v1) = [p for p in points if p[0] <= at][-1], next(p for p in points if p[0] > at)
        assert v0 + (v1 - v0) * (at - t0) / (t1 - t0) == pytest.approx(dry)


@pytest.mark.parametrize("parameter, own", [(0.5, 0.5), (0.85, 0.171875)])
def test_the_xdj_rx3s_filter_has_its_steps_and_rings_less_the_lower_its_high_pass_is(parameter, own):
    mixer = json.load(open(path("mods", "set_recorder", "xdjrx3", "record.json"), encoding="utf-8"))["mixer"]
    laws = effects.own(mixer, ("filter",))["FILTER"]["laws"]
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
