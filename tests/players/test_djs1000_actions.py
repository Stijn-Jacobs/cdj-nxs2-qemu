# SPDX-License-Identifier: GPL-2.0-or-later
"""players/djs1000/actions.py: the DJS-1000's panel frame fields as the bridge sends them."""
import json
import os
import sys

import pytest

import cdj_actions as ca
import leds
from players.djs1000 import actions as djs

EMU = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if os.path.join(EMU, "app") not in sys.path:
    sys.path.insert(0, os.path.join(EMU, "app"))

from relay_link import RelayLink  # noqa: E402

FACE = os.path.join(os.path.dirname(os.path.abspath(djs.__file__)), "face.json")


def test_a_players_actions_are_found_by_its_model_id():
    assert ca.player_actions("djs1000") is djs
    assert ca.resolve("play_pause", model="djs1000") is djs.ACTIONS["play_pause"]


@pytest.mark.parametrize("name, field, mask", [("play_pause", "p0x02", 0x08), ("stop", "p0x02", 0x04),
                                               ("rec", "p0x02", 0x02), ("mute", "p0x02", 0x10),
                                               ("hot_slice", "p0x01", 0x20), ("slice", "p0x01", 0x40),
                                               ("scale", "p0x01", 0x80), ("sync", "p0x06", 0x40),
                                               ("tempo_reset", "p0x06", 0x08), ("step_1", "p0x03", 0x01),
                                               ("step_8", "p0x03", 0x80), ("step_9", "p0x04", 0x01),
                                               ("step_16", "p0x04", 0x80)])
def test_a_key_holds_its_bit_of_the_one_panel_frame(name, field, mask):
    key = djs.resolve(name)
    assert (key.hold_datagram(), key.release_datagram()) == (f"{field}:0x{mask:02x}:hold", f"{field}:0x{mask:02x}:rel")


def test_no_two_keys_share_a_bit():
    bits = [(a.field, a.mask) for a in djs.ACTIONS.values() if type(a) is ca.FrameKey]
    assert len(bits) == len(set(bits))


def test_the_encoders_count_little_endian_words_left_to_right_under_the_screen():
    fields = [djs.resolve(n).field for n in ("volume_turn", "pitch_turn", "velocity_turn", "stretch_turn",
                                              "loop_turn", "trigger_turn")]
    assert fields == ["p0x08", "p0x0a", "p0x0c", "p0x0e", "p0x10", "p0x12"]
    assert djs.resolve("volume_turn").datagram(-1) == "p0x08:-1:add16"
    assert djs.resolve("select_turn").datagram(1) == "p0x14:1:add16"


def test_a_pad_is_two_sensor_words_pressed_together():
    assert djs.resolve("pad_1").hold_datagram().split("\n") == ["p0x16:1000:w16", "p0x36:1000:w16"]
    assert djs.resolve("pad_16").release_datagram().split("\n") == ["p0x34:0:w16", "p0x54:0:w16"]
    firsts = [djs.resolve(f"pad_{n}").field for n in range(1, 17)]
    assert firsts == [f"p0x{0x16 + 2 * i:02x}" for i in range(16)]


def test_the_relay_sends_a_pads_two_lines_as_one_line_each():
    link = RelayLink("127.0.0.1", 1)
    sent = []
    link.sock = type("Sock", (), {"sendall": lambda self, data: sent.append(data)})()
    assert link.send("djs", djs.resolve("pad_2").hold_datagram())
    assert sent == [b"djs p0x18:1000:w16\ndjs p0x38:1000:w16\n"]
    link.send("djs", djs.resolve("play_pause").hold_datagram())
    assert sent[-1] == b"djs p0x02:0x08:hold\n"


def test_the_mode_lamps_are_lit_while_their_high_bit_is_clear():
    idle = bytearray(0x80)
    idle[0x65] = 0xFF
    assert not any(ca_lamp(idle, role) for role in ("mute", "hot_slice", "slice", "scale"))
    slice_on = bytearray(idle)
    slice_on[0x65] = 0xDF
    assert [r for r in ("mute", "hot_slice", "slice", "scale") if ca_lamp(slice_on, r)] == ["slice"]


def ca_lamp(frame, role):
    return leds.lamp_lit(frame, role, djs.LAMPS)


def test_the_transport_and_tempo_lamps():
    frame = bytearray(0x80)
    frame[0x66], frame[0x68] = 0x37, 0x40 | 0x3D
    assert ca_lamp(frame, "stop") and not ca_lamp(frame, "rec") and ca_lamp(frame, "tempo_reset")
    frame[0x66], frame[0x68] = 0x1F, 0x3D
    assert not ca_lamp(frame, "stop") and ca_lamp(frame, "rec") and not ca_lamp(frame, "tempo_reset")


def test_pads_and_steps_carry_three_colour_bytes_each():
    frame = bytearray(0x80)
    frame[0x01:0x04] = b"\x4a\x02\x00"
    frame[0x31 + 3 * 15:0x31 + 3 * 16] = b"\x2e\x48\x35"
    assert djs.pad_rgb(frame, djs.RGB_LAMPS["pad_1"]) == (0x4A, 0x02, 0x00)
    assert djs.pad_rgb(frame, djs.RGB_LAMPS["pad_2"]) == (0, 0, 0)
    assert djs.pad_rgb(frame, djs.RGB_LAMPS["step_16"]) == (0x2E, 0x48, 0x35)
    assert max(djs.RGB_LAMPS.values()) + 3 == 0x61
    assert djs.pad_rgb(bytes(4), 0x30) == (0, 0, 0)


def test_every_control_the_face_names_has_an_action_or_lamp():
    with open(FACE, encoding="utf-8") as f:
        controls = json.load(f)["controls"]
    for c in controls:
        if "action" in c:
            djs.resolve(c["action"])
        if "lamp" in c:
            assert c["lamp"] in djs.LAMPS
        if "rgb" in c:
            assert c["rgb"] in djs.RGB_LAMPS
    named = {c["action"] for c in controls if "action" in c}
    assert {f"pad_{n}" for n in range(1, 17)} | {f"step_{n}" for n in range(1, 17)} <= named
