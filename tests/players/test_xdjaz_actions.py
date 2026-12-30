# SPDX-License-Identifier: GPL-2.0-or-later
"""players/xdjaz/actions.py: the XDJ-AZ's frame fields as the bridge sends them."""
import types

import pytest

from midi import cdj_actions as ca, leds
from players.xdjaz import actions as az
from launcher import mixer_panel
from linux import image

LAYOUT = mixer_panel.layout("xdjaz")
PANEL, MATRIX = LAYOUT["frames"][0], LAYOUT["matrix"]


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


def test_a_drawn_level_sends_its_share_at_the_fields_whole_resolution():
    assert az.resolve("ch1_fader").at(0.5) == "m0x0a:128:w8"
    assert az.resolve("tempo").at(1.0) == "d0x10:1023:w10"
    assert az.resolve("ch1_fader").datagram(64) == az.resolve("ch1_fader").at(64 / 127)


def test_the_two_channel_faders_step_a_tenth_from_their_own_keys():
    table = ca.key_table("xdjaz").splitlines()
    assert "20 down kb1 m0x0a:26:add8" in table and "34 down kb1 m0x0a:-26:add8" in table
    assert "21 down kb1 m0x0b:26:add8" in table and "49 down kb1 m0x0b:-26:add8" in table


def test_the_az_actions_come_through_the_model_seam():
    assert ca.resolve("ch1_fader", model="xdjaz") is az.ACTIONS["ch1_fader"]


DECK_LAMPS = {role: at for role, at in az.LAMPS.items() if role not in az.MIXER_LAMP_ROLES}


def test_each_deck_lamp_is_the_upper_bit_of_a_2_bit_level_in_the_first_five_block_bytes():
    for role, (byte, mask) in DECK_LAMPS.items():
        assert byte < 5 and mask in (0x02, 0x08, 0x20, 0x80), role


# Blocks the player sent: deck 1 the master and deck 2 in key with it, then
# deck 2 the master, then DECK 3 chosen on the left.
@pytest.mark.parametrize("block, lit", [
    ("6000a82a26", {"master", "deck_select"}),
    ("5808a00826", {"master_tempo", "key_sync", "deck_select"}),
    ("6800a00826", {"master_tempo", "master", "deck_select"}),
    ("5004a80829", {"deck_select_3_4"}),
])
def test_a_dim_lamp_is_not_lit(block, lit):
    roles = ("master", "master_tempo", "key_sync", "deck_select", "deck_select_3_4")
    assert {r for r in roles if leds.lamp_lit(bytes.fromhex(block), r, az.LAMPS)} == lit


def test_no_deck_lamp_reads_the_byte_3_blink():
    # Byte 0x03 bits 5:4 blink with no track and while paused on one, so no
    # role may read them as a lamp.
    assert all(not (byte == 0x03 and mask & 0x30) for byte, mask in DECK_LAMPS.values())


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


def test_each_side_of_the_az_plays_from_its_own_hand_and_space_plays_nothing():
    table = ca.key_table("xdjaz").splitlines()
    assert "45 down kb1 e2:0x02:hold" in table and "45 up kb1 e2:0x02:rel" in table
    assert "52 down kb2 e2:0x02:hold" in table
    assert not [line for line in table if line.startswith("57 ")]


def test_the_az_keys_load_select_its_four_decks_and_browse_with_the_encoder():
    table = ca.key_table("xdjaz").splitlines()
    assert "2 down kb1 m0x21:0x08:hold" in table and "5 down kb1 m0x21:0x01:hold" in table
    assert "59 down kb1 e0:0x01:hold" in table and "62 down kb2 e1:0x01:hold" in table
    assert "108 down kb1 m0x22:1:add16" in table and "104 down kb1 m0x22:-10:add16" in table


def test_a_held_nudge_key_turns_the_platter_a_tick_at_a_time_and_shift_turns_it_faster():
    table = ca.key_table("xdjaz").splitlines()
    assert [line for line in table if line.startswith("31 held")] == [
        "31 held kb1 d0x0a:72:add16", "31 held kb1 d0x0c:556:w16", "31 held kb1 d0x09:0x04:hold"]
    assert "shift+30 held kb1 d0x0a:-144:add16" in table
    assert "31 up kb1 d0x0c:0xffff:w16" in table


@pytest.mark.parametrize("keys", [ca.KEYS, ca.TWO_DECK_KEYS])
def test_every_key_has_a_code_and_does_one_thing(keys):
    names = [row[0] for row in keys]
    assert len(names) == len(set(names))
    assert all(name in ca.KEY_CODES for name in names)


def test_a_one_deck_player_keeps_the_cdj_table(monkeypatch):
    monkeypatch.setattr(ca, "player_actions", lambda model: types.SimpleNamespace(ACTIONS=az.ACTIONS))
    table = ca.key_table("one_deck").splitlines()
    assert "57 down kb1 e2:0x02:hold" in table and "46 down kb1 e2:0x04:hold" in table


def test_a_cdj_has_no_key_table():
    assert ca.key_table("cdj2000nxs2") == ""


def test_the_new_status_lamps_are_the_bits_measured_on_the_player():
    assert az.LAMPS["master"] == (0x00, 0x20)
    assert az.LAMPS["quantize"] == (0x02, 0x08)
    assert az.LAMPS["sync"] == (0x01, 0x80)


def test_the_pad_mode_lamps_are_four_colour_entries_on_a_4_byte_stride():
    assert list(az.PAD_MODE_LAMPS.values()) == [0x06, 0x0a, 0x0e, 0x12]
    assert set(az.PAD_MODE_LAMPS) == {a.name for a in az.ACTIONS.values() if a.name.startswith("pad_mode_")}


def test_the_eight_pad_lamps_sit_at_0x16_on_a_4_byte_stride():
    assert az.PAD_LAMPS == {"pad_%d" % i: 0x16 + 4 * (i - 1) for i in range(1, 9)}
    assert max(az.PAD_LAMPS.values()) + 3 <= 0x38


def test_a_pad_colour_is_the_three_rgb_bytes_at_its_offset():
    frame = bytes(range(0x38))
    assert az.pad_rgb(frame, 0x16) == (0x16, 0x17, 0x18)
    assert az.pad_rgb(frame, 0x37) == (0, 0, 0)


def test_rgb_lamps_maps_each_pad_and_pad_mode_role_to_its_block_offset():
    assert az.RGB_LAMPS == {**az.PAD_MODE_LAMPS, **az.PAD_LAMPS}
    assert len(az.RGB_LAMPS) == 12 and az.RGB_LAMPS["pad_1"] == 0x16
    assert az.RGB_LAMPS["pad_mode_hot_cue"] == 0x06


@pytest.mark.parametrize("name, field, mask", [
    ("color_fx_noise", "m0x15", 0x20), ("color_fx_dub_echo", "m0x15", 0x10), ("color_fx_sweep", "m0x15", 0x08),
    ("color_fx_filter", "m0x15", 0x04), ("color_fx_space", "m0x15", 0x02), ("color_fx_crush", "m0x15", 0x01),
    ("beat_fx_on", "m0x16", 0x01),
    ("beat_fx_tap", "m0x14", 0x80), ("fx_freq_hi", "m0x16", 0x08), ("beat_fx_ch_0", "m0x17", 0x20),
    ("beat_fx_ch_7", "m0x17", 0x02), ("ch1_cue", "m0x14", 0x08), ("link_cue", "m0x15", 0x80),
    ("talk_over", "m0x18", 0x20), ("mixer_settings", "m0x18", 0x10)])
def test_the_mixer_keys_hold_their_bit_in_the_mixer_frame(name, field, mask):
    key = az.resolve(name)
    assert key.hold_datagram() == f"{field}:0x{mask:02x}:hold"
    assert key.release_datagram() == f"{field}:0x{mask:02x}:rel"


def test_no_two_mixer_keys_share_a_bit():
    bits = [(a.field, a.mask) for a in az.ACTIONS.values() if isinstance(a, ca.FrameKey) and a.field.startswith("m")]
    assert len(bits) == len(set(bits))


def test_the_beat_fx_level_and_colour_fx_parameter_read_their_decoded_bytes():
    assert az.resolve("beat_fx_level_depth").field == "m0x45"
    assert az.resolve("color_fx_parameter").field == "m0x4e"
    assert [az.resolve(f"ch{n}_color").field for n in range(1, 5)] == ["m0x3d", "m0x3e", "m0x3f", "m0x40"]


def test_beat_fx_select_sends_the_effects_in_the_order_the_player_names_them():
    # Read off the player's BEAT FX box: 0 DELAY, 1 ECHO, 2 PING PONG, 9 TRIPLET FILTER.
    select = az.resolve("beat_fx_select")
    assert [select.at(position / 13) for position in (0, 1, 2, 9)] == [
        "m0x55:0:w8", "m0x55:16:w8", "m0x55:32:w8", "m0x55:144:w8"]


def test_the_mixer_mcu_reads_the_effect_the_face_selects():
    # MIXER_CONT v2.00's effect for each switch position from 2 (0x26E0).
    effects = (2, 1, 6, 5, 3, 4, 0, 13, 11, 12, 7, 8, 10, 9)
    for effect in range(14):
        controls = bytearray(LAYOUT["controls"])
        controls[0x55] = effect << 4
        position = mixer_panel.build(PANEL, controls)[0x0A ^ 3] >> 4
        assert effects[position - 2] == effect


def lamp_frame(**at):
    """The mixer MCU's lamp frame with the bytes named x<offset> set, sealed."""
    frame = bytearray(128)
    frame[4:6] = b"\xef\xbe"
    for byte, value in at.items():
        frame[int(byte[1:], 16)] = value
    frame[60:62] = mixer_panel.crc_x25(frame[:60]).to_bytes(2, "little")
    return bytes(frame)


def test_the_mixers_lamp_frames_are_read_off_the_wire():
    sent = lamp_frame(x08=2, x2c=0x7e)
    wire = bytes(sent[i ^ 3] for i in range(128))
    assert mixer_panel.lamp_frames(LAYOUT["lamps"], wire[50:] + wire) == ([sent], b"")


def test_a_mixer_lamp_is_lit_at_its_own_byte_and_dark_when_dim():
    for role, (byte, _mask) in az.MIXER_LAMPS.items():
        lit = lamp_frame(**{"x%02x" % byte: 2})
        assert [r for r in az.MIXER_LAMP_ROLES if leds.lamp_lit(lit, r, az.LAMPS)] == [role]
        assert not leds.lamp_lit(lamp_frame(**{"x%02x" % byte: 1}), role, az.LAMPS)
    color_fx = sorted((byte, role) for role, (byte, _mask) in az.MIXER_LAMPS.items() if role.startswith("color_fx_"))
    assert [role[9:] for _byte, role in color_fx] == ["space", "dub_echo", "noise", "crush", "sweep", "filter"]


def test_each_meters_segments_are_bits_of_its_own_word():
    seen = [bit for bars in az.METER_LAMPS.values() for bit in bars]
    assert len(seen) == len(set(seen)) == 66
    assert {at for at, _mask in seen} == set(range(0x2c, 0x38))
    assert az.METER_LAMPS["ch2"][0] == (0x2e, 0x02) and az.METER_LAMPS["ch2"][-1] == (0x2f, 0x10)


def test_the_stand_in_publishes_the_page_the_mixers_lamps_are_read_from():
    row = next(r for r in image.standin_table(image.family_dir("rk3399-pdj"), ["subucom"]).splitlines()
               if "mculamps=" in r)
    tag, size, shown = row.split("mculamps=")[1].split()[0].split(":")
    assert (tag, int(size, 0), int(shown, 0)) == ("az" + az.MIXER_LAMP_PAGE, LAYOUT["lamps"]["size"], 0x38)


def test_the_x_pad_sends_the_finger_and_its_place_to_the_mixers_panel_frame():
    pad = az.resolve("x_pad")
    assert (pad.at(0), pad.at(1)) == ("m0x1d:0:w8", "m0x1d:127:w8")
    assert (pad.hold_datagram(), pad.release_datagram()) == ("m0x1c:0x01:hold", "m0x1c:0x01:rel")
    controls = bytearray(128)
    controls[0x1c:0x1e] = 1, 100
    wire = mixer_panel.build(PANEL, controls)
    assert bytes(wire[i ^ 3] for i in range(0x40, 0x42)) == bytes([1, 100])


def test_every_browse_and_load_key_is_one_key_of_the_mixer_mcus_matrix():
    names = [a.name for a in az.ACTIONS.values() if getattr(a, "field", "") in ("m0x20", "m0x21")]
    held = []
    for name in names:
        controls = bytearray(LAYOUT["controls"])
        field, mask, _ = az.resolve(name).hold_datagram().split(":")
        controls[int(field[1:], 0)] = int(mask, 0)
        held.append(mixer_panel.held_keys(MATRIX, controls))
    assert all(sum(row.bit_count() for row in keys) == 1 for keys in held)
    assert len(set(held)) == len(names) == 14
    assert held[names.index("load_1")] == b"\x00\x04"


def test_usb_stop_is_in_the_byte_after_both_deck_blocks():
    row = image.standin_table(image.family_dir("rk3399-pdj"), ["panel_xdjaz"]).split()
    left = int(next(w for w in row if w.startswith("e=")).split(":")[1], 0)
    assert left + 0x10 == 0x18
    assert az.resolve("usb1_stop").hold_datagram() == "e0x10:0x02:hold"
    assert az.resolve("usb2_stop").hold_datagram() == "e0x10:0x04:hold"
