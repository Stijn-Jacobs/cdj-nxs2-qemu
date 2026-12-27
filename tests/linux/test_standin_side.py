# SPDX-License-Identifier: GPL-2.0-or-later
"""The players' outputs beside the master (linux/standin/kinds/alsa_side.c,
built on the host from tests/linux/standin_side.c over sound cards in simulated
time): the right pair of the right output goes to its own card, it stays level
with the tap when the cards' clocks differ, and a card that stands still or is
not there costs nothing but its own sound."""
import os
import shutil
import subprocess
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
CC = shutil.which("gcc") or shutil.which("cc")
S16_LE, S24_LE, S32_LE, FLOAT_LE = 2, 6, 10, 14
RX3 = "headphones=,1", "booth=,2"
OMNIS = "headphones=1,0", "booth=1,0:2"


@pytest.fixture(scope="module")
def side(tmp_path_factory):
    if not CC or not sys.platform.startswith("linux"):
        pytest.skip("no C compiler for Linux")
    d = tmp_path_factory.mktemp("side")
    out = str(d / "standin_side")
    subprocess.run([CC, "-shared", "-fPIC", "-o", str(d / "libreal.so"), os.path.join(HERE, "standin_side_real.c")],
                   check=True)
    subprocess.run([CC, "-O1", "-Wall", "-rdynamic", "-o", out, os.path.join(HERE, "standin_side.c"), "-L" + str(d),
                    "-Wl,--no-as-needed", "-lreal", "-Wl,-rpath," + str(d), "-ldl", "-lpthread", "-lm"], check=True)

    def run(*args, outputs="headphones"):
        env = dict(os.environ, CDJ_OUTPUTS=outputs)
        if outputs is None:
            del env["CDJ_OUTPUTS"]
        r = subprocess.run([out] + [str(a) for a in args], env=env, capture_output=True, text=True, check=True)
        return r.stdout.split()
    return run


@pytest.mark.parametrize("fmt, left, right", [(S16_LE, 1 << 16, 101 << 16), (S24_LE, 1 << 8, 101 << 8),
                                              (S32_LE, 1, 101)])
def test_the_headphones_device_plays_on_the_second_card_in_32_bits(side, fmt, left, right):
    assert side("pick", fmt, 2, "hw:cs4344audiorev8,1", *RX3) == [
        "plughw:SoundCard_1,0", str(S32_LE), str(left), str(right)]


def test_a_pair_further_on_in_a_wide_output(side):
    assert side("pick", FLOAT_LE, 8, "hw:1,0", *OMNIS) == ["plughw:SoundCard_1,0", str(FLOAT_LE), "0.001", "0.101"]
    assert side("pick", FLOAT_LE, 8, "hw:1,0", *OMNIS, outputs="booth") == [
        "plughw:SoundCard_1,0", str(FLOAT_LE), "0.201", "0.301"]


def test_the_players_other_outputs_are_left_alone(side):
    assert side("pick", S32_LE, 2, "hw:cs4344audiorev8,0", *RX3) == []
    assert side("pick", FLOAT_LE, 2, "hw:0,0", *OMNIS) == []


def test_nothing_plays_unless_it_is_asked_for(side):
    assert side("pick", S32_LE, 2, "hw:cs4344audiorev8,1", *RX3, outputs=None) == []
    assert side("pick", S32_LE, 2, "hw:d810audiorev8,1", "mix=0,1:0") == []


@pytest.mark.parametrize("tap, phones", [(0, 0), (100, -100), (-100, 100), (-300, 300)])
def test_the_headphones_stay_with_the_master_when_the_clocks_differ(side, tap, phones):
    most, end, underruns, _starts, step = (int(v) for v in side("run", 300, tap, phones))
    assert most < 600 and end < 600         # frames: under 14 ms
    assert underruns == 0
    # The ramp rises by 100 a sample: at most one is left out or repeated.
    assert step <= 210


def test_a_card_that_stands_still_is_tried_ever_less_often_and_comes_back(side):
    _most, end, underruns, starts, _step = (int(v) for v in side("run", 700, 0, 0, 100, 500))
    assert starts <= 15
    assert end < 600 and underruns <= 1


def test_a_card_that_does_not_open_is_left_out(side):
    assert side("run", 30, 0, 0, "absent")[3] == "0"
