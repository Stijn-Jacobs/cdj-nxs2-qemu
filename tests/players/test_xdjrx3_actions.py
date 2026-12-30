# SPDX-License-Identifier: GPL-2.0-or-later
"""players/xdjrx3/actions.py: the XDJ-RX3's frame fields as the app and the keyboard send them."""
from midi import cdj_actions as ca
from players.xdjrx3 import actions as rx3

from linux import image


def test_the_load_keys_and_browse_section_are_eup_frame_bits():
    assert rx3.resolve("load_1").hold_datagram() == "m0x5d:0x40:hold"
    assert rx3.resolve("load_2").hold_datagram() == "m0x5d:0x20:hold"
    assert rx3.resolve("source").hold_datagram() == "m0x5c:0x80:hold"
    assert rx3.resolve("rotary_push").hold_datagram() == "m0x5d:0x10:hold"
    assert rx3.resolve("select_turn").datagram(-2) == "m0x54:-2:add16"
    assert rx3.resolve("beat_fx_time").datagram(1) == "m0x56:1:add16"


def test_a_full_colour_led_is_black_while_its_dark_flag_is_set():
    block = bytearray(5 + 0x34)
    block[rx3.RGB_LAMPS["pad_1"]:rx3.RGB_LAMPS["pad_1"] + 4] = b"\x00\x00\x11\x19"
    block[rx3.RGB_LAMPS["pad_2"]:rx3.RGB_LAMPS["pad_2"] + 4] = b"\x01\x01\x1e\x15"
    assert rx3.pad_rgb(block, rx3.RGB_LAMPS["pad_1"]) == (0x19, 0x11, 0x00)
    assert rx3.pad_rgb(block, rx3.RGB_LAMPS["pad_2"]) == (0, 0, 0)
    assert rx3.pad_rgb(block[:5], rx3.RGB_LAMPS["pad_mode_hot_cue"]) == (0, 0, 0)


def test_play_cue_and_the_pads_are_in_each_decks_sub_block():
    assert rx3.resolve("play_pause").hold_datagram() == "s0x07:0x40:hold"
    assert rx3.resolve("cue").hold_datagram() == "s0x07:0x80:hold"
    assert rx3.resolve("pad_mode_hot_cue").hold_datagram() == "s0x07:0x08:hold"
    assert rx3.resolve("pad_8").hold_datagram() == "s0x06:0x80:hold"


def test_the_deck_keys_and_platter_are_in_each_decks_eup_block():
    assert rx3.resolve("master_tempo").hold_datagram() == "e0x12:0x04:hold"
    assert rx3.resolve("loop_out").hold_datagram() == "e0x13:0x01:hold"
    assert rx3.resolve("jog_touch").hold_datagram() == "e0x10:0x01:hold"
    assert rx3.resolve("tempo").at(0.5) == "e0x04:8192:w16"


def test_the_platters_direction_bit_is_set_for_a_backward_turn():
    jog = rx3.resolve("jog")
    forward, stop = jog.nudge(1, 100)
    back, _ = jog.nudge(-1, 100)
    assert forward[-1] == "e0x10:0x02:rel"
    assert back[-1] == "e0x10:0x02:hold"
    assert stop[-1] == "e0x10:0x02:rel"
    platter = jog.platter()
    platter.tick(-1, 0.0)
    assert platter.datagrams(0.01)[-1] == "e0x10:0x02:hold"


def test_the_faders_are_ten_bit_readings():
    assert rx3.resolve("ch1_fader").at(1.0) == "f0x0e:1023:w10"
    assert rx3.resolve("ch2_fader").at(0.0) == "f0x12:0:w10"
    assert rx3.resolve("crossfader").at(0.5) == "f0x16:512:w10"
    assert rx3.resolve("ch2_eq_mid").at(0.5) == "m0x3a:512:w10"


def test_no_two_actions_share_a_bit():
    keys = [(a.field, a.mask) for a in rx3.ACTIONS.values() if isinstance(a, ca.FrameKey)]
    assert len(keys) == len(set(keys))


def test_the_panel_row_names_every_field_letter_the_actions_use():
    row = image.standin_table(image.family_dir("imx6-pdj"), ["panel_xdjrx3"]).splitlines()[0]
    letters = {w.split("=")[0] for w in row.split()[3:]}
    used = {a.field[0] for a in rx3.ACTIONS.values() if hasattr(a, "field")}
    assert used <= letters


def test_the_idle_frame_centres_both_tempo_sliders():
    row = image.standin_table(image.family_dir("imx6-pdj"), ["subucom_eup_rx3"]).splitlines()[0]
    frame = bytes.fromhex(next(w for w in row.split() if w.startswith("idle="))[5:])
    for block in (0x04, 0x14):
        assert frame[block:block + 2] == frame[block + 6:block + 8] == b"\x00\x20"


def test_each_side_of_the_rx3_plays_from_its_own_hand():
    table = ca.key_table("xdjrx3").splitlines()
    assert "45 down kb1 s0x07:0x40:hold" in table and "52 down kb2 s0x07:0x40:hold" in table
    assert "2 down kb1 m0x5d:0x40:hold" in table and "3 down kb1 m0x5d:0x20:hold" in table


def test_the_slide_switches_write_their_bits_of_the_frame_bytes_the_keys_share():
    assert rx3.resolve("mic_switch").at(1) == "m0x5b:0:f0xc0"
    assert rx3.resolve("crossfader_curve").at(0) == "m0x5b:1:f0x30"
    assert rx3.resolve("aux_switch").at(1) == "m0x59:2:f0x03"


def test_a_channels_input_switch_reads_deck_at_its_first_stop():
    assert [rx3.resolve("ch2_input").at(k / 2) for k in range(3)] == ["m0x43:2:f0xc0", "m0x43:0:f0xc0",
                                                                      "m0x43:1:f0xc0"]


def test_the_beat_fx_selectors_send_the_readings_their_stops_give():
    select = [rx3.resolve("beat_fx_select").at(k / 13) for k in range(14)]
    assert select[:4] == ["m0x58:0:f0x0f", "m0x58:1:f0x0f", "m0x58:3:f0x0f", "m0x58:2:f0x0f"]
    assert select[-1] == "m0x58:11:f0x0f"
    assert rx3.resolve("beat_fx_channel").at(0) == "m0x5a:5:f0x1c"
    assert rx3.resolve("beat_fx_channel").at(1) == "m0x5a:0:f0x1c"


def test_every_effect_key_answers_a_click():
    # A key whose action is a guess is drawn, but the app ignores it.
    keys = {"color_fx_space": "m0x59:0x08", "color_fx_dub_echo": "m0x59:0x40", "color_fx_sweep": "m0x59:0x20",
            "color_fx_noise": "m0x59:0x80", "color_fx_crush": "m0x59:0x04", "color_fx_filter": "m0x59:0x10",
            "beat_fx_beat_down": "m0x5a:0x02", "beat_fx_beat_up": "m0x5a:0x01",
            "beat_fx_tap": "m0x5b:0x08", "beat_fx_on": "m0x5b:0x04"}
    for name, bit in keys.items():
        action = rx3.resolve(name)
        assert action.hold_datagram() == bit + ":hold" and action.status in (ca.CONFIRMED, ca.DECODED), name


def test_the_switches_send_the_reading_of_their_printed_stop():
    mic, aux = rx3.resolve("mic_switch"), rx3.resolve("aux_switch")
    assert [mic.at(k / 2) for k in range(3)] == ["m0x5b:2:f0xc0", "m0x5b:1:f0xc0", "m0x5b:0:f0xc0"]
    assert [aux.at(k / 2) for k in range(3)] == ["m0x59:1:f0x03", "m0x59:0:f0x03", "m0x59:2:f0x03"]


def test_the_resting_frame_has_the_mic_and_aux_switches_off():
    idle = bytes.fromhex(image.frame_hex(image.family_dir("imx6-pdj") + "/frames/rx3-eup.hex"))
    assert idle[0x5B] >> 6 == 2 and idle[0x59] & 3 == 1
    assert not idle[0x59] & 0xFC and not idle[0x5B] & 0x0F      # and no key is held


def test_nothing_on_the_face_is_a_guess():
    assert not [a.name for a in rx3.ACTIONS.values() if a.status == ca.GUESS]
