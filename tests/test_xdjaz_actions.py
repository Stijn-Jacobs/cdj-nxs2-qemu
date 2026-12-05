# SPDX-License-Identifier: GPL-2.0-or-later
"""midi/xdjaz_actions.py: the XDJ-AZ's frame fields as the bridge sends them."""
import pytest

import cdj_actions as ca
import xdjaz_actions as az


def test_the_browse_encoder_is_the_rotary_selector_counter_and_its_push():
    assert az.resolve("select_turn").datagram(-3) == "m0x22:-3:add16"
    push = az.resolve("rotary_push")
    assert (push.hold_datagram(), push.release_datagram()) == ("m0x1f:0x01:hold", "m0x1f:0x01:rel")


@pytest.mark.parametrize("name, msb", [("ch1_fader", 0x0A), ("ch2_fader", 0x0B), ("crossfader", 0x0F),
                                       ("ch1_trim", 0x24), ("ch2_eq_low", 0x2C), ("ch2_color", 0x3E),
                                       ("master_level", 0x38), ("headphones_level", 0x4D)])
def test_mixer_levels_assign_the_top_byte_of_their_10_bit_reading(name, msb):
    level = az.resolve(name)
    assert level.datagram(0) == f"m0x{msb:02x}:0:w8"
    assert level.datagram(127) == f"m0x{msb:02x}:255:w8"


def test_the_az_actions_come_through_the_model_seam():
    assert ca.resolve("ch1_fader", model="xdjaz") is az.ACTIONS["ch1_fader"]


def test_each_lamp_masks_one_2_bit_level_in_the_first_five_block_bytes():
    for role, (byte, mask) in az.LAMPS.items():
        assert byte < 5 and mask in (0x03, 0x0C, 0x30, 0xC0), role


def test_a_players_actions_are_found_by_its_model_id():
    assert ca.player_actions("xdjaz") is az
    assert ca.player_actions("cdj2000nxs2") is None and ca.player_actions("") is None


def test_the_frame_platter_reports_on_the_fields_its_layout_names():
    jog = ca.FrameJog("jog", ca.CONFIRMED, position="j0x02", period="j0x04", direction=("j0x01", 0x10),
                      counts_per_turn=1000, nominal_period=100)
    platter = jog.platter(nominal_tps=100.0)
    for i in range(5):
        platter.tick(1, 10 + i * 0.01)
    assert platter.datagrams(10.04) == ["j0x02:27:w16", "j0x04:160:w16", "j0x01:0x10:hold"]
    assert platter.datagrams(11.0) == ["j0x04:65535:w16", "j0x01:0x10:hold"]
