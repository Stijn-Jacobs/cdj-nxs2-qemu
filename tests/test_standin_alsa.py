# SPDX-License-Identifier: GPL-2.0-or-later
"""The alsa kind's tap (linux/standin/kinds/alsa.c, built on the host from
tests/standin_alsa.c): without mix= it copies channels 0-1 of the first
output, with mix= it sums the listed stereo pairs of the first output and of
later ones and clips at full scale, and a pair the first output does not have
is left out."""
import os
import shutil
import subprocess

import pytest

EMU = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CC = shutil.which("gcc") or shutil.which("cc")
FLOAT_LE, S16_LE, S24_LE = 14, 2, 6


@pytest.fixture(scope="module")
def tap(tmp_path_factory):
    if not CC or os.name == "nt":
        pytest.skip("no C compiler with dlfcn")
    out = str(tmp_path_factory.mktemp("standin") / "standin_alsa")
    subprocess.run([CC, "-O1", "-Wall", "-o", out, os.path.join(EMU, "tests", "standin_alsa.c"), "-ldl"],
                   check=True)

    def run(fmt, channels, frames, *args, later=(0, [])):
        """frames of the first output, each after the later output's frame of the same index, if any."""
        lines = []
        for i, f in enumerate(frames):
            if i < len(later[1]):
                lines.append("1 " + " ".join(str(v) for v in later[1][i]))
            lines.append("0 " + " ".join(str(v) for v in f))
        r = subprocess.run([out, str(fmt), str(channels), str(later[0]), *args], input="\n".join(lines) + "\n",
                           capture_output=True, text=True, check=True)
        return [[float(v) for v in line.split()] for line in r.stdout.splitlines()]
    return run


def test_without_mix_channels_0_1_are_copied(tap):
    assert tap(FLOAT_LE, 10, [[0.5, -0.25, 0.75, 0.75, 1, 1, 1, 1, 1, 1]]) == [[0.5, -0.25]]


def test_mix_sums_the_listed_pairs(tap):
    frames = [[0.5, -0.25, 0, 0, 0, 0, 0, 0, 0, 0],
              [0, 0, 0.125, 0.375, 1, 1, 0, 0, 0, 0],
              [0.25, 0.25, 0.25, -0.5, 0, 0, 0, 0, 0, 0]]
    assert tap(FLOAT_LE, 10, frames, "mix=0,2") == [[0.5, -0.25], [0.125, 0.375], [0.5, -0.25]]


def test_a_sum_past_full_scale_is_clipped(tap):
    assert tap(FLOAT_LE, 4, [[0.75, -0.75, 0.5, -0.5]], "mix=0,2") == [[1, -1]]
    assert tap(S16_LE, 4, [[30000, -30000, 10000, -10000]], "mix=0,2") == [[32767, -32768]]
    assert tap(S24_LE, 4, [[-0x400000, 0x100000, -0x400000, 0x200000]], "mix=0,2") == [[-0x800000, 0x300000]]


def test_a_pair_the_output_lacks_is_left_out(tap):
    assert tap(S16_LE, 2, [[1234, -5678]], "mix=0,2") == [[1234, -5678]]


def test_mix_adds_a_later_output(tap):
    deck1 = [[0.5, 0.25], [0, 0], [0.5, 0.5]]
    deck2 = [[0, 0], [0.125, -0.5], [0.75, 0.75]]
    assert tap(FLOAT_LE, 2, deck1, "mix=0,1:0", later=(2, deck2)) == [[0.5, 0.25], [0.125, -0.5], [1, 1]]


def test_a_later_output_is_not_heard_without_mix(tap):
    assert tap(S16_LE, 2, [[100, 200]], later=(2, [[3000, 4000]])) == [[100, 200]]
