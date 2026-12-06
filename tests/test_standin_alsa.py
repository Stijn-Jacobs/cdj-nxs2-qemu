# SPDX-License-Identifier: GPL-2.0-or-later
"""The alsa kind's tap (linux/standin/kinds/alsa.c, built on the host from
tests/standin_alsa.c): without mix= it copies channels 0-1 of the first
output, with mix= it sums the listed stereo pairs of the first output and of
later ones and clips at full scale, and a pair the first output does not have
is left out. fader= and master= scale the pairs by 10-bit controls read live
from a sub-MCU frame, and leave the tap as it was while that link is closed."""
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
    subprocess.run([CC, "-O1", "-Wall", "-o", out, os.path.join(EMU, "tests", "standin_alsa.c"), "-ldl", "-lm"],
                   check=True)

    def run(fmt, channels, frames, *args, later=(0, []), frame=(), vu=False):
        """frames of the first output, each after the later output's frame of the same index, if any.
        frame: (unit, byte, value) settings of the sub-MCU frames, before them. vu: print the meter
        levels (each pair's post-fader peak, then the master L and R) instead of the tap's samples."""
        lines = ["f %d %d %d" % f for f in frame]
        for i, f in enumerate(frames):
            if isinstance(f, str):
                lines.append(f)
                continue
            if i < len(later[1]):
                lines.append("1 " + " ".join(str(v) for v in later[1][i]))
            lines.append("0 " + " ".join(str(v) for v in f))
        cmd = [out] + (["vu"] if vu else []) + [str(fmt), str(channels), str(later[0]), *args]
        r = subprocess.run(cmd, input="\n".join(lines) + "\n", capture_output=True, text=True, check=True)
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


# The XDJ-AZ row's levels: channel faders 1 and 2 (mixer 0x0a/0x0b, low bits in
# 0x0e 7:6 and 5:4) and MASTER LEVEL (0x38, low bits 0x3c 7:6), on unit 3.
AZ_LEVELS = ("mix=0,2", "fader=3:0x0a:0x0e:6,3:0x0b:0x0e:4", "master=3:0x38:0x3c:6")
AZ_REST = [(3, 0x0a, 0xff), (3, 0x0b, 0xff), (3, 0x0e, 0xf0), (3, 0x38, 0x80)]


def test_levels_at_rest_are_unity(tap):
    frames = [[0.5, -0.25, 0.125, 0.125]]
    assert tap(FLOAT_LE, 4, frames, *AZ_LEVELS, frame=AZ_REST) == [[0.625, -0.125]]


def test_a_fader_scales_only_its_own_pair(tap):
    half = AZ_REST + [(3, 0x0a, 0x80), (3, 0x0e, 0x30)]
    down = AZ_REST + [(3, 0x0a, 0), (3, 0x0e, 0x30)]
    frames = [[0.5, 0.5, 0.25, -0.25]]
    left, right = tap(FLOAT_LE, 4, frames, *AZ_LEVELS, frame=half)[0]
    assert left == pytest.approx(0.25 + 0.5 * (512 / 1023) ** 2, rel=1e-5)
    assert tap(FLOAT_LE, 4, frames, *AZ_LEVELS, frame=down) == [[0.25, -0.25]]


def test_channel_2_fader_scales_deck_2_on_channels_2_3(tap):
    # Deck 2 is written to channels 2-3 and summed in by mix=0,2, with its own
    # fader on byte 0x0b: with channel 1 shut and channel 2 open the tap is
    # deck 2 alone, and closing channel 2's top byte silences it.
    deck2_only = AZ_REST + [(3, 0x0a, 0)]
    both_shut = AZ_REST + [(3, 0x0a, 0), (3, 0x0b, 0)]
    frames = [[0.5, 0.5, 0.3, -0.3]]
    assert tap(FLOAT_LE, 4, frames, *AZ_LEVELS, frame=deck2_only) == [[0.3, -0.3]]
    assert tap(FLOAT_LE, 4, frames, *AZ_LEVELS, frame=both_shut) == [[0, 0]]


def test_master_scales_the_sum(tap):
    quiet = AZ_REST + [(3, 0x38, 0x40)]
    assert tap(FLOAT_LE, 4, [[0.5, 0.5, 0.25, -0.25]], *AZ_LEVELS, frame=quiet) == [[0.1875, 0.0625]]


def test_a_level_follows_the_frame_as_it_changes(tap):
    frames = [[0.5, 0.5, 0, 0], "f 3 0x0a 0", "f 3 0x0e 0x30", [0.5, 0.5, 0, 0]]
    assert tap(FLOAT_LE, 4, frames, *AZ_LEVELS, frame=AZ_REST) == [[0.5, 0.5], [0, 0]]


def test_a_later_output_takes_its_fader(tap):
    deck1 = [[0.5, 0.25]]
    deck2 = [[0.25, -0.5]]
    levels = ("mix=0,1:0", "fader=3:0x0a:0x0e:6,3:0x0b:0x0e:4")
    assert tap(FLOAT_LE, 2, deck1, *levels, later=(2, deck2),
               frame=AZ_REST + [(3, 0x0b, 0), (3, 0x0e, 0xc0)]) == [[0.5, 0.25]]


def test_levels_without_their_link_leave_a_copy(tap):
    assert tap(S16_LE, 2, [[1234, -5678]], *AZ_LEVELS) == [[1234, -5678]]
    assert tap(S16_LE, 4, [[1234, -5678, 1, 1]], *AZ_LEVELS) == [[1235, -5677]]


def test_a_fader_with_its_top_byte_at_0_is_closed(tap):
    assert tap(FLOAT_LE, 4, [[0.5, 0.5, 0, 0]], *AZ_LEVELS, frame=AZ_REST + [(3, 0x0a, 0)]) == [[0, 0]]


# The XDJ-AZ's meters: vu=az:1,2:3 publishes channel 1's level as deck 1, channel
# 2's as deck 2, and the summed master as deck 3's L and R.
AZ_VU = AZ_LEVELS + ("vu=az:1,2:3",)


def test_each_channel_meter_is_its_own_decks_peak_post_fader(tap):
    # Deck 1 louder on the left, deck 2 louder on the right; at rest the faders
    # are unity and the master centred, so each channel peak is its own max.
    pair1, pair2, ml, mr = tap(FLOAT_LE, 4, [[0.8, -0.2, 0.3, -0.6]], *AZ_VU, frame=AZ_REST, vu=True)[0]
    assert pair1 == pytest.approx(0.8) and pair2 == pytest.approx(0.6)
    # The master sums both decks: left 0.8 + 0.3, right -0.2 + -0.6, clipped.
    assert ml == pytest.approx(1.0) and mr == pytest.approx(0.8)


def test_a_closed_channel_fader_drops_its_meter(tap):
    shut = AZ_REST + [(3, 0x0a, 0)]
    pair1, pair2, ml, mr = tap(FLOAT_LE, 4, [[0.8, -0.8, 0.3, -0.3]], *AZ_VU, frame=shut, vu=True)[0]
    assert pair1 == 0 and pair2 == pytest.approx(0.3)
    assert ml == pytest.approx(0.3) and mr == pytest.approx(0.3)


def test_the_master_meter_follows_master_level(tap):
    quiet = AZ_REST + [(3, 0x38, 0x40)]     # half travel: (256/512)^2 = 0.25 on a 0.8 peak
    _, _, ml, mr = tap(FLOAT_LE, 4, [[0.8, -0.8, 0, 0]], *AZ_VU, frame=quiet, vu=True)[0]
    assert ml == pytest.approx(0.2) and mr == pytest.approx(0.2)
