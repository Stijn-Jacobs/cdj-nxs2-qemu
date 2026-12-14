# SPDX-License-Identifier: GPL-2.0-or-later
"""players/xdjrx2/actions.py: the XDJ-RX2's EUP and SUB frame fields as the app and the keyboard send them."""
import cdj_actions as ca
from players.xdjrx2 import actions as rx2

from launcher import model
from linux import image


def test_the_load_keys_and_browse_section_are_shared_eup_bytes():
    assert rx2.resolve("load_1").hold_datagram() == "m0x5d:0x40:hold"
    assert rx2.resolve("load_2").hold_datagram() == "m0x5d:0x20:hold"
    assert rx2.resolve("usb1").hold_datagram() == "m0x5f:0x20:hold"
    assert rx2.resolve("time_mode").hold_datagram() == "m0x5e:0x80:hold"
    assert rx2.resolve("select_turn").datagram(3) == "m0x54:3:add16"


def test_play_cue_and_the_pads_are_in_the_sub_deck_block():
    assert rx2.resolve("play_pause").hold_datagram() == "s0x03:0x40:hold"
    assert rx2.resolve("cue").hold_datagram() == "s0x03:0x80:hold"
    assert rx2.resolve("pad_8").hold_datagram() == "s0x02:0x80:hold"
    assert rx2.resolve("pad_mode_hot_cue").hold_datagram() == "s0x03:0x08:hold"


def test_the_other_deck_keys_are_the_xdjrr_eup_block():
    assert rx2.resolve("master_tempo").hold_datagram() == "e0x0e:0x04:hold"
    assert rx2.resolve("slip_mode").hold_datagram() == "e0x0d:0x01:hold"
    assert rx2.resolve("direction_rev").hold_datagram() == "e0x0e:0x02:hold"
    assert rx2.resolve("tempo").at(0.5) == "e0x00:8192:w16"


def test_the_faders_are_sub_frame_fields_and_the_knobs_eup_ones():
    assert rx2.resolve("ch1_fader").at(1.0) == "f0x0e:1023:w10"
    assert rx2.resolve("crossfader").at(0.5) == "f0x16:512:w10"
    assert rx2.resolve("ch2_eq_low").at(0.5) == "m0x38:512:w10"


def test_no_two_actions_share_a_bit():
    keys = [(a.field, a.mask) for a in rx2.ACTIONS.values() if isinstance(a, ca.FrameKey)]
    assert len(keys) == len(set(keys))


def test_the_panel_row_names_every_field_letter_the_actions_use():
    row = image.standin_table(image.family_dir("imx6-pdj"), ["panel_xdjrx2"]).strip()
    letters = {w.split("=")[0] for w in row.split()[3:]}
    assert {a.field[0] for a in rx2.ACTIONS.values() if hasattr(a, "field")} <= letters


def test_its_touch_screen_is_the_tsc_on_the_xzs_calibration():
    rows = image.standin_table(image.family_dir("imx6-pdj"), model.load("xdjrx2").standins)
    assert "screen=800x480 x=75:3904:1 y=88:3868" in rows


def test_the_platter_counts_the_rx2s_own_turn():
    held, _ = rx2.resolve("jog").nudge(-1, 1800)
    assert held == ["e0x0a:-1620:add16", "e0x08:417:w16", "e0x0c:0x02:hold"]


def test_a_hand_on_the_apps_platter_touches_the_top_plate():
    assert rx2.resolve("jog").platter().touch_key.hold_datagram() == "e0x0c:0x01:hold"
