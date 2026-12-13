# SPDX-License-Identifier: GPL-2.0-or-later
"""players/xdjxz/actions.py: the XDJ-XZ's frame fields as the app and the keyboard send them."""
import cdj_actions as ca
from players.xdjxz import actions as xz

from linux import image


def test_the_load_keys_and_browse_section_are_mixer_frame_bits():
    assert xz.resolve("load_1").hold_datagram() == "m0x12:0x10:hold"
    assert xz.resolve("load_2").hold_datagram() == "m0x12:0x20:hold"
    assert xz.resolve("usb1").hold_datagram() == "m0x13:0x40:hold"
    assert xz.resolve("browse").hold_datagram() == "m0x13:0x01:hold"
    assert xz.resolve("rotary_push").hold_datagram() == "m0x10:0x01:hold"
    assert xz.resolve("select_turn").datagram(-2) == "m0x16:-2:add16"


def test_play_and_cue_are_on_each_decks_jog_link():
    assert xz.resolve("play_pause").hold_datagram() == "j0x07:0x01:hold"
    assert xz.resolve("cue").hold_datagram() == "j0x06:0x01:hold"


def test_the_deck_keys_are_bits_of_the_eup_deck_block():
    assert xz.resolve("sync").hold_datagram() == "e0x0a:0x20:hold"
    assert xz.resolve("pad_8").hold_datagram() == "e0x04:0x80:hold"
    assert xz.resolve("loop_in").hold_datagram() == "e0x0b:0x01:hold"


def test_no_two_actions_share_a_bit():
    keys = [(a.field, a.mask) for a in xz.ACTIONS.values() if isinstance(a, ca.FrameKey)]
    assert len(keys) == len(set(keys))


def test_the_tempo_slider_rests_on_the_idle_frames_centre_word():
    tempo = xz.resolve("tempo")
    assert tempo.at(0.5) == "e0x00:8192:w16"
    assert tempo.at(0.0) == "e0x00:16368:w16" and tempo.at(1.0) == "e0x00:16:w16"


def test_the_panel_row_names_every_field_letter_the_actions_use():
    row = next(r for r in image.standin_table(image.family_dir("imx6-pdj"), ["panel_xdjxz"]).splitlines())
    letters = {w.split("=")[0] for w in row.split()[3:]}
    used = {a.field[0] for a in xz.ACTIONS.values() if hasattr(a, "field")}
    assert used <= letters


def test_each_side_of_the_xz_plays_from_its_own_hand():
    table = ca.key_table("xdjxz").splitlines()
    assert "45 down kb1 j0x07:0x01:hold" in table and "52 down kb2 j0x07:0x01:hold" in table
    assert "2 down kb1 m0x12:0x10:hold" in table and "3 down kb1 m0x12:0x20:hold" in table


def test_the_platters_direction_byte_is_set_for_a_backward_turn():
    forward, stop = xz.resolve("jog").nudge(1, 100)
    back, _ = xz.resolve("jog").nudge(-1, 100)
    assert (forward[-1], back[-1], stop[-1]) == ("j0x05:0x01:rel", "j0x05:0x01:hold", "j0x05:0x01:rel")


def test_a_platter_at_33_rpm_reads_the_guessers_nominal_period():
    # One turn in 1.8 s: 3240 counts, each 1.8 s / 3240 = 289 ticks of 1.92 us.
    held, _ = xz.resolve("jog").nudge(1, 1800)
    assert held[:2] == ["j0x0a:3240:add16", "j0x08:289:w16"]


def test_a_hand_on_the_apps_platter_touches_the_top_plate():
    touch = xz.resolve("jog").platter().touch_key
    assert (touch.hold_datagram(), touch.release_datagram()) == ("j0x04:0x01:hold", "j0x04:0x01:rel")
