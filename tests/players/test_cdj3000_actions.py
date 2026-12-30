# SPDX-License-Identifier: GPL-2.0-or-later
"""players/cdj3000/actions.py: the CDJ-3000's panel frame fields as the bridge sends them."""
import pytest

from midi import cdj_actions as ca
from players.cdj3000 import actions as c3
from players.cdj3000x import actions as x3


def test_a_players_actions_are_found_by_its_model_id():
    assert ca.player_actions("cdj3000") is c3
    assert ca.resolve("play_pause", model="cdj3000") is c3.ACTIONS["play_pause"]


@pytest.mark.parametrize("name, field, mask", [("play_pause", "e0x05", 0x01), ("cue", "e0x05", 0x02),
                                               ("loop_in", "e0x07", 0x01), ("slip_mode", "e0x07", 0x80),
                                               ("browse", "e0x0a", 0x02), ("back", "e0x0b", 0x01),
                                               ("rotary_push", "e0x0b", 0x10), ("hot_cue_a", "e0x09", 0x01),
                                               ("hot_cue_h", "e0x09", 0x80), ("usb_stop", "e0x0c", 0x02),
                                               ("direction_rev", "e0x04", 0x01), ("jog_touch", "e0x1e", 0x02),
                                               ("time_mode", "e0x0b", 0x40)])
def test_a_key_holds_its_bit_of_the_one_panel_frame(name, field, mask):
    key = c3.resolve(name)
    assert (key.hold_datagram(), key.release_datagram()) == (f"{field}:0x{mask:02x}:hold", f"{field}:0x{mask:02x}:rel")


def test_every_key_but_time_mode_is_the_cdj3000x_one_four_bytes_earlier():
    for name, key in c3.ACTIONS.items():
        if isinstance(key, ca.FrameKey) and name != "time_mode":
            twin = x3.ACTIONS[name]
            assert (int(key.field[1:], 16) + 4, key.mask) == (int(twin.field[1:], 16), twin.mask), name


def test_no_two_keys_share_a_bit():
    bits = [(a.field, a.mask) for a in c3.ACTIONS.values() if isinstance(a, ca.FrameKey)]
    assert len(bits) == len(set(bits))


def test_the_selector_counts_at_0x0e_and_the_slider_writes_its_word_at_0x16():
    assert c3.resolve("select_turn").datagram(-2) == "e0x0e:-2:add16"
    assert c3.resolve("tempo").at(0.5) == "e0x16:32768:w16"
    assert c3.resolve("vinyl_speed_adjust").at(1.0) == "e0x18:255:w16"


def test_the_jog_reports_where_ep122_reads_it():
    held, stop = c3.resolve("jog").nudge(1, ca.NUDGE_TICK_MS)
    assert held == ["e0x1a:72:add16", "e0x1c:556:w16", "e0x1e:0x04:hold"]
    assert stop == ["e0x1c:0xffff:w16", "e0x1e:0x04:hold"]


def test_the_keyboard_plays_the_deck_with_the_cdj_keys():
    table = ca.key_table("cdj3000").splitlines()
    assert "57 down kb1 e0x05:0x01:hold" in table and "46 up kb1 e0x05:0x02:rel" in table
    assert "108 down kb1 e0x0e:1:add16" in table


def test_the_lamps_read_the_players_frame_paused_at_a_cue_with_hot_cue_a_set():
    frame = bytearray.fromhex("0000145c57c500d383050000" "007f00" + "060c0c" * 7 + "060c0c88f0ff") + bytes(20)
    lit = {role for role, (byte, mask) in c3.LAMPS.items() if frame[byte] & mask}
    assert lit == {"source", "play", "cue", "loop_out", "jog_mode"}
    assert c3.pad_rgb(frame, c3.RGB_LAMPS["hot_cue_a"]) == (0, 127, 0)
    assert c3.pad_rgb(frame, c3.RGB_LAMPS["hot_cue_h"]) == (0, 0, 0)
    assert frame[c3.JOG_RING] >> 2 & 3 == 3 and frame[c3.JOG_RING] & 3 == 0
