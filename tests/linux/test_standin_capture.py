# SPDX-License-Identifier: GPL-2.0-or-later
"""What a player whose mixer is on a DSP reads back from its sound card
(linux/standin/kinds/alsa_capture.c, built on the host from
tests/linux/standin_capture.c): the pair the DSP sends back, in the card's own
sample format, a fixed time behind the decks however late the DSP is."""
import os
import shutil
import subprocess
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
CC = shutil.which("gcc") or shutil.which("cc")
S16_LE, S24_LE, S32_LE = 2, 6, 10
ROW = ("pcm=null", "capture=dsp")
LEAD = 2048


@pytest.fixture(scope="module")
def runner(tmp_path_factory):
    if not CC or not sys.platform.startswith("linux"):
        pytest.skip("no C compiler for Linux")
    d = tmp_path_factory.mktemp("capture")
    out = str(d / "standin_capture")
    subprocess.run([CC, "-shared", "-fPIC", "-o", str(d / "libreal.so"), os.path.join(HERE, "standin_capture_real.c")],
                   check=True)
    subprocess.run([CC, "-O1", "-Wall", "-rdynamic", "-o", out, os.path.join(HERE, "standin_capture.c"),
                    "-L" + str(d), "-Wl,--no-as-needed", "-lreal", "-Wl,-rpath," + str(d), "-ldl"], check=True)
    return out


@pytest.fixture
def reads(runner):
    def run(*steps, fmt=S32_LE, channels=2, row=ROW):
        r = subprocess.run([runner, str(fmt), str(channels), *row, "--", *steps], capture_output=True, text=True, check=True)
        return [line.split() for line in r.stdout.splitlines()]
    return run


@pytest.mark.parametrize("fmt, left", [(S16_LE, 100), (S24_LE, 25600), (S32_LE, 6553600)])
def test_the_player_reads_the_dsps_pair_in_its_cards_format(reads, fmt, left):
    assert reads("p64:6553600", "r%d" % (LEAD - 64), "r64", fmt=fmt) == [["%d*0/0" % (LEAD - 64)], ["64*%d/-%d" % (left, left)]]


def test_it_is_silent_until_the_dsp_answers(reads):
    assert reads("r64", "r64") == [["64*0/0"]] * 2


def test_what_the_dsp_is_late_for_is_silent_and_the_capture_gets_no_later_for_it(reads):
    """The DSP answers a block a block for a while, then not for 4096 frames, then all at once."""
    steady = ["p64:1", "r64"] * 64
    lines = reads(*steady, "r4096", "p4096:2", "p64:3", "r%d" % (LEAD - 64), "r64")
    assert lines[63] == ["64*1/-1"]
    assert lines[64] == ["%d*1/-1" % (LEAD - 64), "%d*0/0" % (4096 - LEAD + 64)]
    assert lines[65:] == [["%d*2/-2" % (LEAD - 64)], ["64*3/-3"]]


@pytest.mark.parametrize("row", [("pcm=null",), ("pcm=other", "capture=dsp")])
def test_a_card_the_row_does_not_say_it_of_is_read_as_it_is(reads, row):
    assert reads("p64:1", "r8", row=row) == [["8*7/7"]]


def test_only_the_first_capture_the_player_reads_is_the_dsps(reads):
    assert reads("p2048:5", "o8", "r8", "s8") == [["8*7/7"], ["8*5/-5"], ["8*7/7"]]
