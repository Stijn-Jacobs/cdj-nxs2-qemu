# SPDX-License-Identifier: GPL-2.0-or-later
"""players/xdjrx/actions.py: the XDJ-RX's panel frame fields as the keyboard sends them."""
from midi import cdj_actions as ca
from players.xdjrx import actions as rx

from launcher import model
from linux import image


def test_the_deck_block_is_the_xdjrrs():
    assert rx.resolve("play_pause").hold_datagram() == "e0x0f:0x40:hold"
    assert rx.resolve("cue").hold_datagram() == "e0x0f:0x80:hold"
    assert rx.resolve("master_tempo").hold_datagram() == "e0x0e:0x04:hold"
    assert rx.resolve("pad_1").hold_datagram() == "e0x0c:0x80:hold"
    assert rx.resolve("tempo").at(0.5) == "e0x00:8192:w16"


def test_the_platter_reads_the_rx2s_turn():
    held, _ = rx.resolve("jog").nudge(-1, 1800)
    assert held == ["e0x0a:-1620:add16", "e0x08:417:w16", "e0x0c:0x02:hold"]


def test_the_load_keys_and_browse_section_are_shared_bytes():
    assert rx.resolve("load_1").hold_datagram() == "m0x5d:0x40:hold"
    assert rx.resolve("rotary_push").hold_datagram() == "m0x5d:0x10:hold"
    assert rx.resolve("browse").hold_datagram() == "m0x5f:0x08:hold"


def test_the_faders_are_on_the_same_frame():
    assert rx.resolve("ch1_fader").at(1.0) == "m0x2c:1023:w10"
    assert rx.resolve("crossfader").at(0.5) == "m0x4e:512:w10"


def test_no_two_actions_share_a_bit():
    keys = [(a.field, a.mask) for a in rx.ACTIONS.values() if isinstance(a, ca.FrameKey)]
    assert len(keys) == len(set(keys))


def test_its_panel_row_names_every_field_letter_the_actions_use():
    rows = image.standin_table(image.family_dir("imx6-pdj"), model.load("xdjrx").standins)
    panel = next(line for line in rows.splitlines() if line.startswith("panel"))
    letters = {w.split("=")[0] for w in panel.split()[3:]}
    # g<pin> is a GPIO key, which needs no row arg.
    assert {a.field[0] for a in rx.ACTIONS.values() if hasattr(a, "field")} <= letters | {"g"}


def test_the_mic_and_curve_switches_go_out_in_their_printed_order():
    for name in ("mic_switch", "crossfader_curve"):
        assert [int(rx.resolve(name).at(k / 2).split(":")[1]) for k in range(3)] == [1, 0, 2]
