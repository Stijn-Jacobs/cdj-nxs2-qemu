# SPDX-License-Identifier: GPL-2.0-or-later
"""app/mixer_wait.py and the launcher's --mixer-wait: the line that stands
from an all-in-one's first screen until its mixer's own microcontroller has
started."""
import json
import os
import sys
import types

import pytest

EMU = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
for folder in (EMU, os.path.join(EMU, "app")):
    if folder not in sys.path:
        sys.path.insert(0, folder)

import mixer_wait as W  # noqa: E402
from launcher import mixer_dsp  # noqa: E402

# The XDJ-XZ's lamp page before and after its mixer MCU has started.
BEFORE = bytes.fromhex("000000000000000000000000050000 1f3f00000000800000".replace(" ", ""))
AFTER = bytes.fromhex("000000000000000000000000050101 1f3f00000000800000".replace(" ", ""))


def wait():
    said = []
    state = types.SimpleNamespace(live=False, pnl=None)
    return W.MixerWait(state, "13:1,14:1", said.append), state, said


def test_the_line_stands_from_the_first_screen_until_the_mixer_has_started():
    w, state, said = wait()
    assert w.words(1.0, False) is None
    assert w.words(2.0, True) == W.WAITING
    state.live, state.pnl = True, BEFORE
    assert w.words(40.0, True) == W.WAITING
    state.pnl = AFTER
    assert w.words(65.0, True) is None
    state.pnl = BEFORE
    assert w.words(66.0, True) is None
    assert said == [W.WAITING, "the mixer has started: sound is on"]


def test_a_mixer_that_never_starts_is_said_to_have_not():
    w, state, said = wait()
    w.words(5.0, True)
    assert w.words(5.0 + W.LATE_S - 1, True) == W.WAITING
    assert w.words(5.0 + W.LATE_S, True) == W.LATE
    assert w.words(5.0 + W.LATE_S + 9, True) == W.LATE
    assert said == [W.WAITING, W.LATE]


def test_a_frame_that_is_no_longer_live_ends_no_wait():
    w, state, _said = wait()
    state.pnl = AFTER
    assert w.words(1.0, True) == W.WAITING


@pytest.mark.parametrize("player", ["xdjxz", "xdjaz", "opusquad"])
def test_the_app_waits_only_for_a_mixer_program_this_start_runs(player):
    m = types.SimpleNamespace(id=player)
    with open(os.path.join(EMU, "players", player, "mixer_panel.json"), encoding="utf-8") as f:
        ready = json.load(f)["lamps"]["ready"]
    options = mixer_dsp.app_wait(m, [("mixer-dsp", [])])
    assert options == ["--mixer-wait", ",".join("%d:%d" % tuple(pair) for pair in ready)]
    assert mixer_dsp.app_wait(m, [("mixer-panel", [])]) == []
