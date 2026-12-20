# SPDX-License-Identifier: GPL-2.0-or-later
"""players/tsp16/actions.py: the SP-16's pads as the bridge sends them."""
import json
import os

import cdj_actions as ca
from players.djs1000 import actions as djs
from players.tsp16 import actions as tsp

FACE = os.path.join(os.path.dirname(os.path.abspath(tsp.__file__)), "face.json")


def test_a_players_actions_are_found_by_its_model_id():
    assert ca.player_actions("tsp16") is tsp


def test_a_pad_is_a_big_endian_pressure_word_and_a_contact_word_pressed_together():
    assert tsp.resolve("pad_1").hold_datagram().split("\n") == ["p0x06:700:w16be", "p0x3f:511:w16be"]
    assert tsp.resolve("pad_6").hold_datagram().split("\n") == ["p0x10:700:w16be", "p0x49:511:w16be"]
    assert tsp.resolve("pad_16").release_datagram().split("\n") == ["p0x24:0:w16be", "p0x5d:0:w16be"]


def test_the_djs1000_pads_still_send_their_little_endian_words():
    assert djs.resolve("pad_1").hold_datagram().split("\n") == ["p0x16:1000:w16", "p0x36:1000:w16"]


def test_every_control_the_face_names_has_an_action_and_the_pads_their_colour():
    with open(FACE, encoding="utf-8") as f:
        controls = json.load(f)["controls"]
    for c in controls:
        if "action" in c:
            tsp.resolve(c["action"])
        if "rgb" in c:
            assert c["rgb"] in tsp.RGB_LAMPS
    named = {c["action"] for c in controls if "action" in c}
    assert {f"pad_{n}" for n in range(1, 17)} <= named
