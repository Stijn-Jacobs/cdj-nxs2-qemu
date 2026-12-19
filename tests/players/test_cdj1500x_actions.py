# SPDX-License-Identifier: GPL-2.0-or-later
"""players/cdj1500x/actions.py: the CDJ-1500X's panel frame fields as the bridge sends them."""
import pytest

import cdj_actions as ca
from players.cdj1500x import actions as x15


def test_a_players_actions_are_found_by_its_model_id():
    assert ca.player_actions("cdj1500x") is x15
    assert ca.resolve("play_pause", model="cdj1500x") is x15.ACTIONS["play_pause"]


@pytest.mark.parametrize("name, field, mask", [("play_pause", "e0x10", 0x40), ("cue", "e0x10", 0x80),
                                               ("delete", "e0x10", 0x08), ("hot_cue_a", "e0x12", 0x80), ("hot_cue_h", "e0x12", 0x01),
                                               ("back", "e0x16", 0x01), ("tag_track", "e0x16", 0x02),
                                               ("rotary_push", "e0x16", 0x80), ("beat_loop", "e0x0a", 0x80)])
def test_a_key_holds_its_bit_of_the_one_panel_frame(name, field, mask):
    key = x15.resolve(name)
    assert (key.hold_datagram(), key.release_datagram()) == (f"{field}:0x{mask:02x}:hold", f"{field}:0x{mask:02x}:rel")


def test_no_two_keys_share_a_bit():
    bits = [(a.field, a.mask) for a in x15.ACTIONS.values() if isinstance(a, ca.FrameKey)]
    assert len(bits) == len(set(bits))


def test_the_encoders_count_big_endian_words():
    assert x15.resolve("beat_loop_turn").datagram(1) == "e0x08:1:add16be"
    assert x15.resolve("select_turn").datagram(-2) == "e0x14:-2:add16be"


def test_the_tempo_slider_writes_its_14_bits_high_byte_first():
    tempo = x15.resolve("tempo")
    # The word is little-endian, so byte 0x04 gets the high six bits and 0x05 the low eight.
    assert [tempo.at(s) for s in (0, 0.5, 1.0)] == ["e0x04:0:w16", "e0x04:32:w16", "e0x04:65343:w16"]
    assert (0x3F | 0xFF << 8) == 65343


def test_the_lamps_are_the_bits_of_the_lamp_frame():
    assert x15.LAMPS["play"] == (0, 0x40) and x15.LAMPS["cue"] == (0, 0x80)
    pads = [x15.LAMPS[f"hot_cue_{p}"] for p in "abcdefgh"]
    assert pads == [(1, 0x80), (1, 0x20), (1, 0x08), (1, 0x02), (2, 0x80), (2, 0x20), (2, 0x08), (2, 0x02)]
