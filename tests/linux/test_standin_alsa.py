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
that stops taking frames is restarted. With dsp= the pairs go to the mixer's
DSP unmixed, each in the place of its position in mix=."""
import math
import os
import shutil
import subprocess
import sys

import pytest

EMU = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CC = shutil.which("gcc") or shutil.which("cc")
FLOAT_LE, S16_LE, S24_LE, S32_LE = 14, 2, 6, 10


@pytest.fixture(scope="module")
def runner(tmp_path_factory):
    if not CC or not sys.platform.startswith("linux"):
        pytest.skip("no C compiler for Linux")
    d = tmp_path_factory.mktemp("standin")
    here = os.path.join(EMU, "tests", "linux")
    out = str(d / "standin_alsa")
    subprocess.run([CC, "-shared", "-fPIC", "-o", str(d / "libreal.so"), os.path.join(here, "standin_alsa_real.c")],
                   check=True)
    subprocess.run([CC, "-O1", "-Wall", "-rdynamic", "-o", out, os.path.join(here, "standin_alsa.c"),
                    "-L" + str(d), "-Wl,--no-as-needed", "-lreal", "-Wl,-rpath," + str(d), "-ldl", "-lpthread", "-lm"],
                   check=True)
    return out


@pytest.fixture(scope="module")
def tap(runner):
    def run(fmt, channels, frames, *args, later=(0, []), frame=(), vu=False, dsp=False):
        """frames of the first output, each after the later output's frame of the same index, if any.
        frame: (unit, byte, value) settings of the sub-MCU frames, before them. vu: print the meter
        levels (each pair's post-fader peak, then the master L and R) instead of the tap's samples.
        dsp: print the eight samples the mixer's DSP is sent."""
        lines = ["f %d %d %d" % f for f in frame]
        for i, f in enumerate(frames):
            if isinstance(f, str):
                lines.append(f)
                continue
            if i < len(later[1]):
                lines.append("1 " + " ".join(str(v) for v in later[1][i]))
            lines.append("0 " + " ".join(str(v) for v in f))
        cmd = [runner] + (["vu"] if vu else ["dsp"] if dsp else []) + [str(fmt), str(channels), str(later[0]), *args]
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


def test_a_pair_can_name_its_right_channel(tap):
    frames = [[1000, 7, -2000, 9], [-3, 30000, 4, -30000]]
    assert tap(S16_LE, 4, frames, "mix=0/2") == [[1000, -2000], [-3, 4]]
    assert tap(S16_LE, 4, frames, "mix=2/0,0/2") == [[-1000, -1000], [1, 1]]


def test_a_sum_past_full_scale_is_clipped(tap):
    assert tap(FLOAT_LE, 4, [[0.75, -0.75, 0.5, -0.5]], "mix=0,2") == [[1, -1]]
    assert tap(S16_LE, 4, [[30000, -30000, 10000, -10000]], "mix=0,2") == [[32767, -32768]]
    assert tap(S24_LE, 4, [[-0x400000, 0x100000, -0x400000, 0x200000]], "mix=0,2") == [[-0x80000000, 0x30000000]]


@pytest.mark.parametrize("fmt,full", [(S16_LE, 1 << 15), (S24_LE, 1 << 23), (S32_LE, 1 << 31)])
def test_a_plain_sum_is_the_same_as_one_through_a_color_knob_at_rest(tap, fmt, full):
    """A plain sum is taken in integers, one through a pair's COLOR in doubles."""
    values = [0, 1, -1, 1234, -full, full - 1, full // 2, -(full // 2), 77 - full // 3]
    frames = [[a, b, b, a] for a in values for b in values]
    plain = tap(fmt, 4, frames, "mix=0,2")
    assert len(plain) == len(frames)
    assert plain == tap(fmt, 4, frames, "mix=0,2", "color=3:0x3d:0x41:6")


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


def test_the_dsp_gets_each_pair_in_its_place_unscaled(tap):
    az = [[1000, -2000, 3000, -4000, 5, 6, 7, 8, 9, 10]]
    faders_down = [(3, 0x0a, 0), (3, 0x0b, 0), (3, 0x0e, 0), (3, 0x38, 0x80)]
    sent = tap(S16_LE, 10, az, "mix=0,2", "fader=3:0x0a:0x0e:6,3:0x0b:0x0e:4", frame=faders_down, dsp=True)
    assert [[round(v / 65536) for v in f] for f in sent] == [[1000, -2000, 3000, -4000, 0, 0, 0, 0]]


def test_the_dsp_gets_a_later_outputs_pair_with_the_first_outputs_next_frame(tap):
    deck1 = [[1000, -1000], [0, 0], [3000, -3000], [4000, -4000]]
    deck2 = [[500, -500], [600, -600], [700, -700]]
    sent = tap(S16_LE, 2, deck1, "mix=0,1:0", later=(2, deck2), dsp=True)
    assert [[round(v / 65536) for v in f] for f in sent] == [
        [1000, -1000, 500, -500, 0, 0, 0, 0], [0, 0, 600, -600, 0, 0, 0, 0],
        [3000, -3000, 700, -700, 0, 0, 0, 0], [4000, -4000, 0, 0, 0, 0, 0, 0]]


def test_the_order_of_mix_is_the_order_of_the_dsps_places(tap):
    sent = tap(S16_LE, 4, [[1, 2, 3, 4]], "mix=1:0,2,0", later=(2, [[5, 6]]), dsp=True)
    assert [[round(v / 65536) for v in f] for f in sent] == [[5, 6, 3, 4, 1, 2, 0, 0]]


def test_the_dsp_gets_every_frame_in_order_across_its_writes(tap):
    sent = tap(S16_LE, 2, [[i, -i] for i in range(600)], "mix=0", dsp=True)
    assert [[round(v / 65536) for v in f[:2]] for f in sent] == [[i, -i] for i in range(600)]


@pytest.mark.parametrize("outputs, played", [
    # Nothing asked for: the frame is the master's pair alone, as it always was.
    ("", []), ("headphones", ["headphones"]), ("booth", ["booth"]),
    ("headphones,booth", ["headphones", "booth"]), ("booth,headphones", ["booth", "headphones"]),
])
def test_the_dsps_other_outputs_come_back_after_the_master_each_to_its_own_card(runner, outputs, played):
    back = [[100 * i + c for c in range(2 + 2 * len(played))] for i in range(1, 400)]
    r = subprocess.run([runner, "back", "mix=0", "headphones=dsp", "booth=dsp"], capture_output=True, text=True, check=True,
                       input="".join(" ".join(map(str, f)) + "\n" for f in back), env=dict(os.environ, CDJ_OUTPUTS=outputs))
    assert [[int(v) for v in line.split()] for line in r.stdout.splitlines()] == back


@pytest.mark.parametrize("outputs", ["", "headphones", "headphones,booth"])
def test_what_the_player_captures_comes_back_last(runner, outputs):
    width = 4 + 2 * len([o for o in outputs.split(",") if o])
    back = [[100 * i + c for c in range(width)] for i in range(1, 400)]
    r = subprocess.run([runner, "back", "mix=0", "headphones=dsp", "booth=dsp", "capture=dsp"], capture_output=True,
                       text=True, check=True, input="".join(" ".join(map(str, f)) + "\n" for f in back),
                       env=dict(os.environ, CDJ_OUTPUTS=outputs))
    assert [[int(v) for v in line.split()] for line in r.stdout.splitlines()] == back


def test_an_output_the_row_lacks_takes_no_place_in_the_dsps_frame(runner):
    r = subprocess.run([runner, "back", "mix=0", "headphones=dsp"], capture_output=True, text=True, check=True,
                       input="1 2 3 4\n5 6 7 8\n", env=dict(os.environ, CDJ_OUTPUTS="booth,headphones"))
    assert r.stdout.splitlines() == ["1 2 3 4", "5 6 7 8"]


# The XDJ-AZ row's levels: channel faders 1 and 2 (mixer 0x0a/0x0b, low bits in
# 0x0e 7:6 and 5:4) and MASTER LEVEL (0x38, low bits 0x3c 7:6), on unit 3.
AZ_LEVELS = ("mix=0,2", "fader=3:0x0a:0x0e:6,3:0x0b:0x0e:4", "master=3:0x38:0x3c:6")
AZ_REST = [(3, 0x0a, 0xff), (3, 0x0b, 0xff), (3, 0x0e, 0xf0), (3, 0x38, 0xff), (3, 0x3c, 0xc0)]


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
    centre = AZ_REST + [(3, 0x38, 0x80), (3, 0x3c, 0)]
    gain = (512 / 1023) ** 2
    assert tap(FLOAT_LE, 4, [[0.5, 0.5, 0.25, -0.25]], *AZ_LEVELS, frame=centre) == [
        pytest.approx([0.75 * gain, 0.25 * gain], rel=1e-5)]
    # A top byte at 0 is silence, whatever low bits the frame was left with.
    assert tap(FLOAT_LE, 4, [[0.5, 0.5, 0.25, -0.25]], *AZ_LEVELS, frame=AZ_REST + [(3, 0x38, 0)]) == [[0, 0]]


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
    # and the master are unity, so each channel peak is its own max.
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
    half = AZ_REST + [(3, 0x38, 0x80), (3, 0x3c, 0)]
    want = pytest.approx(0.8 * (512 / 1023) ** 2, abs=2e-3)
    _, _, ml, mr = tap(FLOAT_LE, 4, [[0.8, -0.8, 0, 0]], *AZ_VU, frame=half, vu=True)[0]
    assert ml == want and mr == want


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
# SOUND COLOR FX buttons at 0x15 bits 5-0 with FILTER at bit 2, PARAMETER at
# 0x4e (low bits 0x50 3:2).
AZ_FX = AZ_EQ + ("trim=3:0x24:0x28:6,3:0x29:0x2d:6", "color=3:0x3d:0x41:6,3:0x3e:0x41:4",
                 "color_fx=3:0x15:0x3f:2", "color_parameter=3:0x4e:0x50:2")
AZ_FX_REST = AZ_EQ_REST + [(3, at, 0x80) for at in (0x24, 0x29, 0x3d, 0x3e, 0x4e)]
PRESS_FILTER = ["f 3 0x15 4", [0, 0, 0, 0], "f 3 0x15 0"]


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


@pytest.mark.parametrize("second", ["f 3 0x15 4", "f 3 0x15 2"], ids=["filter again", "space"])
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


def scan(runner, *row):
    r = subprocess.run([runner, "scan", *row], capture_output=True, text=True, check=True)
    return r.stdout.splitlines()


def test_a_row_without_a_card_lists_only_the_real_one(runner):
    assert scan(runner, "pcm=outs") == ["0 Real | Real card | 0"]


def test_a_numeric_card_of_the_row_is_listed_after_the_real_one(runner):
    assert scan(runner, "card=1", "pcm=outs", "max_channels=8") == [
        "0 Real | Real card | 0", "1 1 | Virtual card 1 | 0"]


def test_every_numeric_card_of_the_row_is_listed_once_in_order(runner):
    assert [line.split()[0] for line in scan(runner, "card=3,0,1,name")] == ["0", "1", "3"]


def hints(runner, *row):
    r = subprocess.run([runner, "hints", *row], capture_output=True, text=True, check=True)
    return r.stdout.splitlines()


def test_a_row_without_a_card_leaves_the_device_list_alone(runner):
    assert hints(runner, "pcm=outs") == ["NAMEnull|DESCDiscard all samples"]


def test_a_numeric_card_of_the_row_is_a_hw_entry_that_opens_its_control_device(runner):
    assert hints(runner, "card=1", "pcm=outs") == [
        "NAMEnull|DESCDiscard all samples",
        "NAMEhw:CARD=1,DEV=0|DESCVirtual card 1, Virtual/Direct hardware device without any conversions -> card 1"]


def test_every_numeric_card_gets_one_entry_and_a_name_card_none(runner):
    names = [line.split("|")[0] for line in hints(runner, "card=3,1,name")]
    assert names == ["NAMEnull", "NAMEhw:CARD=3,DEV=0", "NAMEhw:CARD=1,DEV=0"]


def opens(runner, names, *row):
    r = subprocess.run([runner, "opens", names, *row], capture_output=True, text=True, check=True)
    return r.stdout.splitlines()


OMNIS = ("card=1", "pcm=outs", "max_channels=8", "hw_as=0:null:2")


@pytest.mark.parametrize("name", ["hw:0,0", "hw:0", "hw:CARD=0,DEV=0"])
def test_a_hw_as_card_opens_as_its_pcm_held_to_its_channels(runner, name):
    assert opens(runner, name, *OMNIS) == ["null 2"]


def test_a_card_of_the_row_still_opens_as_pcm(runner):
    assert opens(runner, "hw:1,0", *OMNIS) == ["outs any"]


def test_without_hw_as_the_vms_card_opens_as_it_is(runner):
    assert opens(runner, "hw:0,0+hw:10,0", "card=1", "pcm=outs") == ["hw:0,0 any", "hw:10,0 any"]


def test_a_closed_hw_as_pcm_does_not_hold_the_next_one(runner):
    assert opens(runner, "hw:0,0+hw:2,0+plughw:0,0", *OMNIS) == ["null 2", "hw:2,0 any", "plughw:0,0 any"]


def link(runner, a, b, *row):
    r = subprocess.run([runner, "links", a, b, *row], capture_output=True, text=True, check=True)
    return int(r.stdout)


def test_with_link_two_stood_in_pcms_link(runner):
    assert link(runner, "hw:1,0", "hw:1,0", *OMNIS, "link=1") == 0
    assert link(runner, "hw:0,0", "hw:1,0", *OMNIS, "link=1") == 0


def test_without_link_the_null_pcms_link_fails_as_it_does(runner):
    assert link(runner, "hw:1,0", "hw:1,0", *OMNIS) == -38


def test_link_leaves_a_pcm_the_row_does_not_stand_in_for_alone(runner):
    assert link(runner, "hw:1,0", "plughw:0,0", *OMNIS, "link=1") == -38


def test_frames_the_dsp_dropped_do_not_keep_its_made_up_silence_in(runner):
    """Half of what the decks sent never comes back; then they stall and the DSP
    sends 8192 frames of silence of its own."""
    steps = ["s256", "a256:1000", "s8192", "a4096:1000", "s256", "a8192:0", "s256"]
    r = subprocess.run([runner, "ahead", *steps], capture_output=True, text=True, check=True)
    card = [int(n) for n in r.stdout.split()]
    before, after = card[4], card[-1]
    assert before == 256 + 4096 and after - before <= 1024 + 256


def ahead(runner, *steps, outputs="headphones"):
    r = subprocess.run([runner, "ahead", *steps], capture_output=True, text=True, check=True,
                       env=dict(os.environ, CDJ_OUTPUTS=outputs))
    return [[int(n) for n in line.split()] for line in r.stdout.splitlines()]


@pytest.mark.parametrize("outputs", ["headphones", "headphones,booth"])
def test_silence_the_dsp_made_up_is_left_out_of_every_output_alike(runner, outputs):
    counts = ahead(runner, "s256", "a256:1000", "s256", "a4096:0", "s256", "a512:1000", "s256", outputs=outputs)
    assert all(len(set(frames)) == 1 for frames in counts)
    assert counts[4][0] < 256 + 4096 and counts[-1][0] == counts[4][0] + 512


def test_a_cue_in_the_headphones_under_a_silent_master_is_played(runner):
    counts = ahead(runner, "s256", "a256:0:1000", "s256", "a4096:0:1000", "s256")
    assert counts[-1] == [256 + 4096] * 2
