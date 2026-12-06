# SPDX-License-Identifier: GPL-2.0-or-later
"""midi/cdj3000x_actions.py: the CDJ-3000X's panel frame fields as the bridge sends them."""
import pytest

import cdj_actions as ca
import cdj3000x_actions as x3


def test_a_players_actions_are_found_by_its_model_id():
    assert ca.player_actions("cdj3000x") is x3
    assert ca.resolve("play_pause", model="cdj3000x") is x3.ACTIONS["play_pause"]


@pytest.mark.parametrize("name, field, mask", [("play_pause", "e0x09", 0x01), ("cue", "e0x09", 0x02),
                                               ("loop_in", "e0x0b", 0x01), ("slip_mode", "e0x0b", 0x80),
                                               ("browse", "e0x0e", 0x02), ("back", "e0x0f", 0x01),
                                               ("rotary_push", "e0x0f", 0x10), ("hot_cue_a", "e0x0d", 0x01),
                                               ("hot_cue_h", "e0x0d", 0x80), ("usb_stop", "e0x10", 0x02)])
def test_a_key_holds_its_bit_of_the_one_panel_frame(name, field, mask):
    key = x3.resolve(name)
    assert (key.hold_datagram(), key.release_datagram()) == (f"{field}:0x{mask:02x}:hold", f"{field}:0x{mask:02x}:rel")


def test_no_two_keys_share_a_bit():
    bits = [(a.field, a.mask) for a in x3.ACTIONS.values() if isinstance(a, ca.FrameKey) and a.name != "jog_touch"]
    assert len(bits) == len(set(bits))


def test_the_buttons_stay_out_of_the_jog_selector_and_slider_words():
    for a in x3.ACTIONS.values():
        if isinstance(a, ca.FrameKey) and a.name != "jog_touch":
            assert 0x08 <= int(a.field[1:], 16) <= 0x10, a.name


def test_the_selector_counts_at_0x12_and_the_slider_writes_its_word_at_0x1a():
    assert x3.resolve("select_turn").datagram(-2) == "e0x12:-2:add16"
    assert x3.resolve("tempo").at(1.0) == "e0x1a:65472:w16"
    assert x3.resolve("tempo").at(0.5) == "e0x1a:32768:w16"
    assert x3.resolve("tempo_inverted").datagram(127) == "e0x1a:0:w16"


def test_the_jog_reports_on_the_moved_xdj_az_layout():
    held, stop = x3.resolve("jog").nudge(1, ca.NUDGE_TICK_MS)
    assert held == ["e0x1e:72:add16", "e0x20:556:w16", "e0x22:0x04:hold"]
    assert stop == ["e0x20:0xffff:w16", "e0x22:0x04:hold"]


def test_the_keyboard_plays_one_deck_with_the_cdj_keys():
    table = ca.key_table("cdj3000x").splitlines()
    assert "57 down kb1 e0x09:0x01:hold" in table and "57 up kb1 e0x09:0x01:rel" in table
    assert "108 down kb1 e0x12:1:add16" in table and "48 down kb1 e0x0e:0x02:hold" in table


def test_a_control_nothing_reads_is_kept_unbound():
    assert x3.resolve("time_mode_auto_cue").status == ca.UNBOUND


def test_each_lamp_masks_bits_of_the_frame_before_its_crc():
    for role, (byte, mask) in x3.LAMPS.items():
        assert byte < 0x3e and 0 < mask <= 0xFF, role


def test_an_unknown_action_says_what_is_known():
    with pytest.raises(KeyError, match="CDJ-3000X"):
        x3.resolve("load_1")
