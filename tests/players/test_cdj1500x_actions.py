# SPDX-License-Identifier: GPL-2.0-or-later
"""players/cdj1500x/actions.py: the CDJ-1500X's panel frame fields as the bridge sends them."""
import pytest

from midi import cdj_actions as ca
from players.cdj1500x import actions as x15


def test_a_players_actions_are_found_by_its_model_id():
    assert ca.player_actions("cdj1500x") is x15
    assert ca.resolve("play_pause", model="cdj1500x") is x15.ACTIONS["play_pause"]


@pytest.mark.parametrize("name, field, mask", [("play_pause", "e0x10", 0x40), ("cue", "e0x10", 0x80),
                                               ("delete", "e0x10", 0x08), ("shift", "e0x11", 0x01), ("hot_cue_a", "e0x12", 0x80), ("hot_cue_h", "e0x12", 0x01),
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


def test_the_jog_writes_its_position_and_period_high_byte_first():
    platter = x15.resolve("jog").platter()
    for i in range(8):
        platter.tick(1, i / 160)
    turning = platter.datagrams(7 / 160)
    assert [d.split(":")[0] for d in turning] == ["e0x0c", "e0x0e", "e0x13"]
    assert all(d.endswith(":w16be") for d in turning[:2]) and turning[2] == "e0x13:0x02:hold"
    assert platter.datagrams(5.0) == ["e0x0e:65535:w16be", "e0x13:0x02:hold"]
    held, stop = x15.resolve("jog").nudge(-1, 20)
    assert held[0].startswith("e0x0c:-") and held[0].endswith(":add16be") and held[2] == "e0x13:0x02:rel"
    assert stop[0] == "e0x0e:0xffff:w16be"


def test_the_segments_under_the_jogs_glass_are_the_players_playback_point():
    lit = lambda frame: set(x15.jog_lights(frame)[0][0][0])  # noqa: E731
    # Frames of a running player: just booted, then with a track loaded and paused.
    booted = bytes.fromhex("00555563ff600000000800009ffb0000")
    paused = bytes.fromhex("80555530ff60000000080000fecb0000")
    assert lit(booted) == set(range(36))
    assert lit(paused) == {4}
    at = lambda value: lit(bytes([0, 0, 0, value]))  # noqa: E731
    assert at(0) == set() and at(0x2C) == at(0x04) == {0} and at(0x29) == {33} and at(0x4C) == at(0x24) == {32}


def test_a_jog_at_33_rpm_has_the_period_and_the_counts_the_player_divides_by():
    held, _ = x15.resolve("jog").nudge(1, 1800)
    assert held[:2] == ["e0x0c:6480:add16be", "e0x0e:1111:w16be"]
