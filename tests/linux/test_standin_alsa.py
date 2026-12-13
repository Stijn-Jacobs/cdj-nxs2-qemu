# SPDX-License-Identifier: GPL-2.0-or-later
"""The alsa kind's tap (linux/standin/kinds/alsa.c, built on the host from
tests/linux/standin_alsa.c): without mix= it copies channels 0-1 of the first
output, with mix= it sums the listed stereo pairs of the first output and of
later ones and clips at full scale, and a pair the first output does not have
is left out. fader= and master= scale the pairs by 10-bit controls read live
from a sub-MCU frame, and leave the tap as it was while that link is closed;
eq= filters each pair by its three EQ knobs and xfader= scales it by its side
of the crossfader; trim= scales it by its TRIM, and color= runs it through the
SOUND COLOR FX FILTER once color_fx= has seen FILTER pressed. A sound card
that stops taking frames is restarted."""
import math
import os
import shutil
import subprocess

import pytest

EMU = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CC = shutil.which("gcc") or shutil.which("cc")
FLOAT_LE, S16_LE, S24_LE = 14, 2, 6


@pytest.fixture(scope="module")
def runner(tmp_path_factory):
    if not CC or os.name == "nt":
        pytest.skip("no C compiler with dlfcn")
    out = str(tmp_path_factory.mktemp("standin") / "standin_alsa")
    subprocess.run([CC, "-O1", "-Wall", "-rdynamic", "-o", out, os.path.join(EMU, "tests", "linux", "standin_alsa.c"),
                    "-ldl", "-lm"], check=True)
    return out


@pytest.fixture(scope="module")
def tap(runner):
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
        cmd = [runner] + (["vu"] if vu else []) + [str(fmt), str(channels), str(later[0]), *args]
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
    assert tap(S24_LE, 4, [[-0x400000, 0x100000, -0x400000, 0x200000]], "mix=0,2") == [[-0x80000000, 0x30000000]]


def test_24_bit_samples_go_to_the_tap_as_32_bit(tap):
    assert tap(S24_LE, 2, [[0x123456, -0x123456]]) == [[0x12345600, -0x12345600]]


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


# The XDJ-AZ's channel EQs: per channel n the HI/MID/LOW tops at 0x25/0x26/0x27
# + 5(n-1), low bits in 0x28 + 5(n-1) at 5:4, 3:2, 1:0; the crossfader at 0x0f,
# low bits 0x10 1:0, with deck 1 on side A and deck 2 on side B.
AZ_EQ = AZ_LEVELS + ("eq=3:0x25:0x28:4/3:0x26:0x28:2/3:0x27:0x28:0,3:0x2a:0x2d:4/3:0x2b:0x2d:2/3:0x2c:0x2d:0",
                     "xfader=3:0x0f:0x10:0:A,B")
AZ_EQ_REST = AZ_REST + [(3, at, 0x80) for at in (0x25, 0x26, 0x27, 0x2a, 0x2b, 0x2c, 0x0f)]
RATE = 44100


def _sine_db(tap, hz, frame, deck=1, frames=4410):
    """The tap's level of a 0.25 sine at hz on one deck (the other silent), in dB
    of the input, over its last half (past the filters' settling)."""
    rows = []
    for i in range(frames):
        v = 0.25 * math.sin(2 * math.pi * hz * i / RATE)
        rows.append([v, v, 0, 0] if deck == 1 else [0, 0, v, v])
    out = tap(FLOAT_LE, 4, rows, *AZ_EQ, frame=frame)[frames // 2:]
    rms = math.sqrt(sum(l * l for l, _ in out) / len(out))
    return 20 * math.log10(rms / (0.25 / math.sqrt(2)))


def test_eq_and_crossfader_at_rest_pass_the_tap_through(tap):
    frames = [[0.5, -0.25, 0.125, 0.125], [0.1, 0.2, -0.3, 0.4]]
    assert tap(FLOAT_LE, 4, frames, *AZ_EQ, frame=AZ_EQ_REST) == [[0.625, -0.125], [-0.2, 0.6]]


@pytest.mark.parametrize("at, hz, untouched", [(0x25, 13000, 300), (0x26, 1000, 13000), (0x27, 70, 5000)],
                         ids=["hi", "mid", "low"])
def test_a_band_at_its_bottom_cuts_26_db_at_its_frequency_only(tap, at, hz, untouched):
    cut = AZ_EQ_REST + [(3, at, 0)]
    assert _sine_db(tap, hz, cut) == pytest.approx(-26, abs=1)
    assert abs(_sine_db(tap, untouched, cut)) < 1


def test_a_band_full_up_boosts_6_db(tap):
    assert _sine_db(tap, 13000, AZ_EQ_REST + [(3, 0x25, 0xff), (3, 0x28, 0x30)]) == pytest.approx(6, abs=0.5)


def test_an_eq_shapes_only_its_own_channel(tap):
    low_cut_ch1 = AZ_EQ_REST + [(3, 0x27, 0)]
    assert abs(_sine_db(tap, 70, low_cut_ch1, deck=2)) < 0.1
    assert _sine_db(tap, 70, AZ_EQ_REST + [(3, 0x2c, 0)], deck=2) == pytest.approx(-26, abs=1)


@pytest.mark.parametrize("top, low, deck1, deck2", [
    (0x80, 0, 1, 1),                        # centre: both sides open
    (0, 0, 1, 0),                           # hard left: side B closed
    (0xff, 3, 0, 1),                        # hard right: side A closed
    (0xc0, 0, (255 * 2 / 1023) ** 2, 1),    # three quarters right: A at half its law
])
def test_the_crossfader_scales_each_deck_by_its_side(tap, top, low, deck1, deck2):
    frame = AZ_EQ_REST + [(3, 0x0f, top), (3, 0x10, low)]
    left, right = tap(FLOAT_LE, 4, [[0.5, 0, 0, 0.5]], *AZ_EQ, frame=frame)[0]
    assert left == pytest.approx(0.5 * deck1, abs=1e-6) and right == pytest.approx(0.5 * deck2, abs=1e-6)


def test_a_pair_left_out_of_the_crossfader_goes_through(tap):
    levels = ("mix=0,2", "xfader=3:0x0f:0x10:0:A")
    assert tap(FLOAT_LE, 4, [[0.5, 0, 0, 0.5]], *levels, frame=[(3, 0x0f, 0xff), (3, 0x10, 3)]) == [[0, 0.5]]


# The XDJ-AZ's TRIM and SOUND COLOR FX: per channel n TRIM at 0x24 + 5(n-1)
# (low bits 0x28 + 5(n-1) at 7:6), COLOR at 0x3c + n (low bits 0x41), the six
# SOUND COLOR FX buttons at 0x15 bits 5-0 with FILTER at bit 0, PARAMETER at
# 0x4e (low bits 0x50 3:2).
AZ_FX = AZ_EQ + ("trim=3:0x24:0x28:6,3:0x29:0x2d:6", "color=3:0x3d:0x41:6,3:0x3e:0x41:4",
                 "color_fx=3:0x15:0x3f:0", "color_parameter=3:0x4e:0x50:2")
AZ_FX_REST = AZ_EQ_REST + [(3, at, 0x80) for at in (0x24, 0x29, 0x3d, 0x3e, 0x4e)]
PRESS_FILTER = ["f 3 0x15 1", [0, 0, 0, 0], "f 3 0x15 0"]


def _fx_db(tap, hz, frame, deck=1, before=(), frames=4410):
    """As _sine_db, through the AZ_FX row, after the lines in before."""
    rows = list(before)
    for i in range(frames):
        v = 0.25 * math.sin(2 * math.pi * hz * i / RATE)
        rows.append([v, v, 0, 0] if deck == 1 else [0, 0, v, v])
    out = tap(FLOAT_LE, 4, rows, *AZ_FX, frame=frame)[-(frames // 2):]
    rms = math.sqrt(sum(l * l for l, _ in out) / len(out))
    return 20 * math.log10(max(rms, 1e-12) / (0.25 / math.sqrt(2)))


def test_trim_and_color_at_rest_pass_the_tap_through(tap):
    frames = [[0.5, -0.25, 0.125, 0.125], [0.1, 0.2, -0.3, 0.4]]
    assert tap(FLOAT_LE, 4, PRESS_FILTER + frames, *AZ_FX, frame=AZ_FX_REST)[1:] == [[0.625, -0.125], [-0.2, 0.6]]


@pytest.mark.parametrize("top, low, gain", [(0xff, 0xc0, 10 ** (9 / 20)), (0x40, 0, 0.25), (0, 0, 0)],
                         ids=["full", "quarter", "bottom"])
def test_trim_scales_only_its_own_channel(tap, top, low, gain):
    frame = AZ_FX_REST + [(3, 0x24, top), (3, 0x28, low)]
    left, right = tap(FLOAT_LE, 4, [[0.1, 0, 0, 0.1]], *AZ_FX, frame=frame)[0]
    assert left == pytest.approx(0.1 * gain, rel=1e-5, abs=1e-9) and right == pytest.approx(0.1)


def test_color_does_nothing_until_filter_is_selected(tap):
    assert abs(_fx_db(tap, 1000, AZ_FX_REST + [(3, 0x3d, 0)])) < 0.01


def test_filter_left_is_a_low_pass_closing_as_the_knob_turns(tap):
    half_left = AZ_FX_REST + [(3, 0x3d, 0x40)]
    assert abs(_fx_db(tap, 200, half_left, before=PRESS_FILTER)) < 2
    assert _fx_db(tap, 5000, half_left, before=PRESS_FILTER) < -20
    assert _fx_db(tap, 1000, AZ_FX_REST + [(3, 0x3d, 0)], before=PRESS_FILTER) < -40


def test_filter_right_is_a_high_pass(tap):
    full_right = AZ_FX_REST + [(3, 0x3d, 0xff), (3, 0x41, 0xc0)]
    assert _fx_db(tap, 200, full_right, before=PRESS_FILTER) < -30
    assert abs(_fx_db(tap, 16000, full_right, before=PRESS_FILTER)) < 4


def test_filter_at_the_centre_detent_passes_through(tap):
    assert abs(_fx_db(tap, 1000, AZ_FX_REST + [(3, 0x3d, 0x81)], before=PRESS_FILTER)) < 0.01


def test_filter_shapes_only_the_channel_whose_color_is_turned(tap):
    ch1_left = AZ_FX_REST + [(3, 0x3d, 0)]
    assert abs(_fx_db(tap, 1000, ch1_left, deck=2, before=PRESS_FILTER)) < 0.01
    assert _fx_db(tap, 1000, AZ_FX_REST + [(3, 0x3e, 0)], deck=2, before=PRESS_FILTER) < -40


@pytest.mark.parametrize("second", ["f 3 0x15 1", "f 3 0x15 0x20"], ids=["filter again", "space"])
def test_a_second_press_or_another_effect_releases_filter(tap, second):
    before = PRESS_FILTER + [[0, 0, 0, 0], second, [0, 0, 0, 0], "f 3 0x15 0"]
    assert abs(_fx_db(tap, 1000, AZ_FX_REST + [(3, 0x3d, 0)], before=before)) < 0.01


def test_parameter_raises_the_filters_resonance(tap):
    # Half left the corner is 1 kHz: there the cookbook filter's gain is Q.
    low_q = _fx_db(tap, 1000, AZ_FX_REST + [(3, 0x3d, 0x40), (3, 0x4e, 0)], before=PRESS_FILTER)
    high_q = _fx_db(tap, 1000, AZ_FX_REST + [(3, 0x3d, 0x40), (3, 0x4e, 0xff), (3, 0x50, 0x0c)], before=PRESS_FILTER)
    assert low_q == pytest.approx(20 * math.log10(0.7), abs=1)
    assert high_q == pytest.approx(20 * math.log10(4), abs=1)


def card(runner, blocks):
    """The blocks of 20 ms the card took (a) and refused (r), and the lines logged."""
    r = subprocess.run([runner, "card", blocks], capture_output=True, text=True, check=True)
    return r.stdout.strip(), r.stderr.splitlines()


def test_a_stopped_card_is_back_within_a_second_and_logged_once(runner):
    took, log = card(runner, "aaas" + 60 * "a")
    assert took.startswith("aaar")
    assert 0.3 <= took.count("r") * 0.02 < 1
    assert took.endswith(10 * "a")
    assert len(log) == 1 and "restarted: 0" in log[0]


def test_a_card_that_is_only_full_for_a_moment_is_left_alone(runner):
    assert card(runner, 10 * "rrrra") == (10 * "rrrra", [])


def test_an_underrun_loses_no_block(runner):
    assert card(runner, "aaxaa") == ("aaaaa", [])
