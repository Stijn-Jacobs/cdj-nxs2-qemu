# SPDX-License-Identifier: GPL-2.0-or-later
"""players/tsp16/actions.py: the SP-16's panel as the bridge sends and reads it."""
import json
import os

from midi import cdj_actions as ca, leds
from players.djs1000 import actions as djs
from players.tsp16 import actions as tsp

FACE = os.path.join(os.path.dirname(os.path.abspath(tsp.__file__)), "face.json")


def test_a_players_actions_are_found_by_its_model_id():
    assert ca.player_actions("tsp16") is tsp


def test_a_pad_is_a_big_endian_pressure_word_and_a_contact_word_pressed_together():
    assert tsp.resolve("pad_1").hold_datagram().split("\n") == ["p0x06:700:w16be", "p0x3f:511:w16be"]
    assert tsp.resolve("pad_6").hold_datagram().split("\n") == ["p0x10:700:w16be", "p0x49:511:w16be"]
    assert tsp.resolve("pad_16").release_datagram().split("\n") == ["p0x24:0:w16be", "p0x5d:0:w16be"]


def test_an_encoder_adds_to_a_big_endian_counter():
    assert tsp.resolve("volume_turn").datagram(3) == "p0x30:3:add16be"
    assert tsp.resolve("select_turn").datagram(-1) == "p0x3c:-1:add16be"


def test_the_touch_strip_is_a_height_and_a_finger_bit_on_a_link_of_its_own():
    strip = tsp.resolve("touch_strip")
    assert [strip.at(share) for share in (0, 1)] == ["r0x00:0:w8", "r0x00:127:w8"]
    assert (strip.hold_datagram(), strip.release_datagram()) == ("r0x01:0x80:hold", "r0x01:0x80:rel")


def test_rec_and_play_are_neighbouring_bits_of_the_transport_byte():
    assert tsp.resolve("rec").hold_datagram() == "p0x02:0x02:hold"
    assert tsp.resolve("play_pause").hold_datagram() == "p0x02:0x08:hold"


def test_the_djs1000_pads_still_send_their_little_endian_words():
    assert djs.resolve("pad_1").hold_datagram().split("\n") == ["p0x16:1000:w16", "p0x36:1000:w16"]


def test_every_control_the_face_names_has_an_action_and_the_pads_their_colour():
    with open(FACE, encoding="utf-8") as f:
        face = json.load(f)
    controls = face["controls"]
    assert {c["lamp"] for c in controls + face["leds"] if "lamp" in c} == set(tsp.LAMPS)
    # LOW PASS CUTOFF and RESONANCE are in no field.
    assert [c.get("knob") for c in controls if "action" not in c] == [[112.8, 36.5, 7.1], [150.9, 36.5, 7.1]]
    for c in controls:
        if "action" in c:
            tsp.resolve(c["action"])
        if "rgb" in c:
            assert c["rgb"] in tsp.RGB_LAMPS
    named = {c["action"] for c in controls if "action" in c}
    assert {f"{kind}_{n}" for kind in ("pad", "step") for n in range(1, 17)} <= named


def test_no_two_keys_share_a_bit():
    bits = [(a.field, a.mask) for a in tsp.ACTIONS.values() if type(a) is ca.FrameKey]
    assert len(bits) == len(set(bits))


def lit(flags):
    """The lamps lit by a frame with these bytes from 0x61 on."""
    frame = bytes(0x61) + bytes.fromhex(flags) + bytes(0x10)
    return {role for role in tsp.LAMPS if leds.lamp_lit(frame, role, tsp.LAMPS)}


def test_the_lamps_of_a_running_player():
    # Stopped, then recording, then playing with the first bar's light on.
    assert lit("10 00 7f 71 08 00 00 00 00 5f 70") == {"bar_1", "stop", "strip_pitch", "filter_active"}
    assert lit("10 00 7f 71 09 00 00 00 00 1f 70") == {"bar_1", "stop", "rec", "strip_pitch", "filter_active", "usb_stop"}
    assert lit("11 00 7f 71 09 00 00 00 00 3f 60") == {"bar_1", "bar_1_playing", "rec", "play", "strip_pitch",
                                                     "filter_active", "usb_stop"}


def test_a_step_key_takes_its_colour_after_the_pads():
    assert tsp.RGB_LAMPS["step_1"] == 0x31 and max(tsp.RGB_LAMPS.values()) + 3 == 0x61


def test_the_knobs_send_their_10_bits_high_byte_first_and_rest_as_the_idle_frame_has_them():
    with open(FACE, encoding="utf-8") as f:
        rest = {c.get("action"): c["rest"] for c in json.load(f)["controls"] if "knob" in c}
    at = {name: tsp.resolve(name).at(rest[name]) for name in ("drive", "main_out", "high_pass_cutoff")}
    assert at == {"drive": "p0x26:1023:w16be", "main_out": "p0x28:1023:w16be", "high_pass_cutoff": "p0x2a:0:w16be"}
