# SPDX-License-Identifier: GPL-2.0-or-later
"""A host that is busy for a moment costs the music nothing (the queues and the
catching up of linux/standin/kinds/alsa_queue.c, in alsa.c and alsa_side.c, built
on the host from tests/linux/standin_burst.c in simulated time): the sound goes
on where it stopped, the outputs play 0.4 % faster together until they are as
late as before, and nothing of that is heard as a click."""
import os
import shutil
import subprocess
import sys
from collections import namedtuple

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
CC = shutil.which("gcc") or shutil.which("cc")
Output = namedtuple("Output", "missing step silent rest most end")
MS = 44.1


@pytest.fixture(scope="module")
def burst(tmp_path_factory):
    if not CC or not sys.platform.startswith("linux"):
        pytest.skip("no C compiler for Linux")
    d = tmp_path_factory.mktemp("burst")
    out = str(d / "standin_burst")
    subprocess.run([CC, "-shared", "-fPIC", "-o", str(d / "libreal.so"), os.path.join(HERE, "standin_side_real.c")],
                   check=True)
    subprocess.run([CC, "-O1", "-Wall", "-rdynamic", "-o", out, os.path.join(HERE, "standin_burst.c"), "-L" + str(d),
                    "-Wl,--no-as-needed", "-lreal", "-Wl,-rpath," + str(d), "-ldl", "-lpthread", "-lm"], check=True)

    def run(*args):
        r = subprocess.run([out] + [str(a) for a in args], capture_output=True, text=True, check=True)
        v = [float(word) for word in r.stdout.split()]
        return (Output(*v[:6]), Output(*v[6:12]), *v[12:]) if len(v) == 15 else v
    return run


@pytest.mark.parametrize("ms", [150, 207, 300, 450])
@pytest.mark.parametrize("way, what", [("direct", "player"), ("dsp", "player"), ("dsp", "dsp"), ("dsp", "port")])
def test_a_moment_without_the_host_loses_no_sound_and_no_time(burst, way, what, ms):
    master, phones, apart, *lost = burst(way, what, ms, 160)
    for out in (master, phones) if way == "direct" else (master,):
        assert out.missing == 0
        assert out.step < 1.05                          # frames: 0.4 % faster at most, never a jump
        assert out.most > out.rest + (ms - 100) * MS    # the card ran dry
        assert out.most < out.rest + (ms + 50) * MS     # no later than the stop and two blocks
        assert -2 * MS < out.end - out.rest < 2 * MS + (1024 if way == "dsp" else 0)    # the made-up silence it kept
    assert way == "dsp" or apart < 2 * MS
    assert lost == [0, 0]


@pytest.mark.parametrize("ms", [150, 450])
def test_what_comes_while_the_card_is_found_to_have_stopped_is_kept(burst, ms):
    master, phones, _apart, *lost = burst("direct", "card", ms, 160)
    assert master.missing == phones.missing == 0 and master.step < 1.05
    assert lost == [0, 0]


@pytest.mark.parametrize("way", ["direct", "dsp"])
def test_without_one_the_sound_is_as_it_was_written(burst, way):
    master, phones, *_ = burst(way, "none", 0, 60)
    for out in (master, phones) if way == "direct" else (master,):
        assert out.missing == 0 and out.silent == 0
        assert out.rest == out.most == out.end


def test_a_port_that_stays_closed_loses_what_is_over_half_a_second(burst):
    _master, _phones, _apart, lost, _tap = burst("dsp", "port", 1500, 30)
    assert 0 < lost < 1.1 * 44100


@pytest.mark.parametrize("kind", ["int", "float"])
@pytest.mark.parametrize("hz, below", [(100, -70), (1000, -70), (5000, -70), (10000, -60)])
def test_the_catching_up_begins_and_ends_without_a_step(burst, kind, hz, below):
    error, sent, came = burst("tone", hz, kind)
    assert error < below
    assert 0.997 * sent < came < 0.999 * sent
