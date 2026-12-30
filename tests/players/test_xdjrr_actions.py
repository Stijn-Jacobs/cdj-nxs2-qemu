# SPDX-License-Identifier: GPL-2.0-or-later
"""players/xdjrr/actions.py: the XDJ-RR's EUP frame fields as the app and the keyboard send them."""
from midi import cdj_actions as ca
from players.xdjrr import actions as rr

from linux import image


def test_the_load_keys_and_browse_section_are_shared_eup_bytes():
    assert rr.resolve("load_1").hold_datagram() == "m0x59:0x40:hold"
    assert rr.resolve("load_2").hold_datagram() == "m0x59:0x20:hold"
    assert rr.resolve("usb1").hold_datagram() == "m0x5b:0x20:hold"
    assert rr.resolve("rotary_push").hold_datagram() == "m0x59:0x10:hold"
    assert rr.resolve("time_mode").hold_datagram() == "m0x5a:0x80:hold"
    assert rr.resolve("select_turn").datagram(-2) == "m0x5e:-2:add16"


def test_the_transport_pads_and_jog_are_in_the_deck_block():
    assert rr.resolve("play_pause").hold_datagram() == "e0x0f:0x40:hold"
    assert rr.resolve("cue").hold_datagram() == "e0x0f:0x80:hold"
    assert rr.resolve("pad_1").hold_datagram() == "e0x0c:0x80:hold"
    assert rr.resolve("pad_4").hold_datagram() == "e0x0c:0x10:hold"
    assert rr.resolve("jog_touch").hold_datagram() == "e0x0c:0x01:hold"
    assert rr.resolve("jog").layout["position"] == "e0x0a"
    assert "pad_5" not in rr.ACTIONS


def test_the_tempo_slider_rests_on_the_idle_frames_centre_word():
    assert rr.resolve("tempo").at(0.5) == "e0x00:8192:w16"


def test_the_mixer_levels_are_ten_bit_fields():
    assert rr.resolve("ch2_fader").at(1.0) == "m0x38:1023:w10"
    assert rr.resolve("crossfader").at(0.0) == "m0x52:0:w10"


def test_no_two_actions_share_a_bit():
    keys = [(a.field, a.mask) for a in rr.ACTIONS.values() if isinstance(a, ca.FrameKey)]
    assert len(keys) == len(set(keys))


def test_the_panel_row_names_every_field_letter_the_actions_use():
    row = image.standin_table(image.family_dir("imx6-pdj"), ["panel_xdjrr"]).strip()
    letters = {w.split("=")[0] for w in row.split()[3:]}
    assert {a.field[0] for a in rr.ACTIONS.values() if hasattr(a, "field")} <= letters


def test_tab_holds_time_mode_for_auto_cue():
    table = ca.key_table("xdjrr").splitlines()
    assert "15 down kb1 m0x5a:0x80:hold" in table and "15 up kb1 m0x5a:0x80:rel" in table
    assert "45 down kb1 e0x0f:0x40:hold" in table and "52 down kb2 e0x0f:0x40:hold" in table


def test_the_platters_direction_bit_is_set_for_a_backward_turn():
    forward, stop = rr.resolve("jog").nudge(1, 100)
    back, _ = rr.resolve("jog").nudge(-1, 100)
    assert (forward[-1], back[-1], stop[-1]) == ("e0x0c:0x02:rel", "e0x0c:0x02:hold", "e0x0c:0x02:rel")


def test_a_platter_at_33_rpm_reads_the_guessers_nominal_period():
    held, _ = rr.resolve("jog").nudge(1, 1800)
    assert held[:2] == ["e0x0a:180:add16", "e0x08:3750:w16"]


def test_the_browse_keys_the_debug_console_leaves_out():
    keys = {"track_mark": 0x02, "master_rec": 0x04, "usb2_stop": 0x08, "usb1_stop": 0x10, "deck_select": 0x40}
    for name, mask in keys.items():
        assert rr.resolve(name).hold_datagram() == f"m0x5a:0x{mask:02x}:hold"


def test_the_headphone_cues_and_the_beat_keys():
    assert rr.resolve("ch1_cue").hold_datagram() == "m0x57:0x02:hold"
    assert rr.resolve("ch2_cue").hold_datagram() == "m0x57:0x01:hold"
    assert rr.resolve("beat_fx_beat_down").hold_datagram() == "m0x56:0x02:hold"
    assert rr.resolve("beat_fx_beat_up").hold_datagram() == "m0x56:0x01:hold"


def test_a_switchs_stops_go_out_in_their_printed_order():
    def stops(name):
        return [rr.resolve(name).at(k / 2) for k in range(3)]
    assert stops("mic_switch") == ["m0x57:2:f0xc0", "m0x57:1:f0xc0", "m0x57:0:f0xc0"]
    assert stops("aux_switch") == ["m0x55:1:f0x03", "m0x55:0:f0x03", "m0x55:2:f0x03"]
    assert stops("beat_fx_select") == ["m0x56:1:f0xe0", "m0x56:0:f0xe0", "m0x56:2:f0xe0"]
    assert stops("beat_fx_channel") == ["m0x56:1:f0x1c", "m0x56:0:f0x1c", "m0x56:2:f0x1c"]
