# SPDX-License-Identifier: GPL-2.0-or-later
"""players/omnisduo/actions.py: where each control lies in the OMNIS-DUO's one panel frame, and which of them its
face drives."""
import json
import os

from midi.cdj_actions import key_table
from players.omnisduo import actions as omnis


def test_the_deck_keys_are_bits_of_a_decks_own_block():
    assert omnis.resolve("play_pause").hold_datagram() == "e0x10:0x40:hold"
    assert omnis.resolve("cue").release_datagram() == "e0x10:0x80:rel"
    assert omnis.resolve("hot_cue_a").hold_datagram() == "e0x12:0x80:hold"
    assert omnis.resolve("hot_cue_h").hold_datagram() == "e0x12:0x01:hold"


def test_the_browse_encoder_is_shared_and_counts_high_byte_first():
    assert omnis.resolve("select_turn").datagram(-1) == "m0x4c:-1:add16be"


def test_the_tempo_reading_falls_as_the_tempo_rises():
    tempo = omnis.resolve("tempo")
    assert tempo.at(1) == "e0x04:0:w16be"
    assert tempo.at(0) == "e0x04:16383:w16be"
    assert tempo.at(0.5) == "e0x04:8192:w16be"      # the idle frame's centre, 0.00 %


def test_the_jogs_words_go_out_high_byte_first():
    platter = omnis.resolve("jog").platter()
    for i in range(20):
        platter.tick(2, i / 100)
    lines = platter.datagrams(0.2)
    assert [d.split(":")[0] for d in lines] == ["e0x0c", "e0x0e", "e0x13"]
    assert lines[0].endswith(":w16be") and lines[1].endswith(":w16be") and lines[2] == "e0x13:0x02:hold"
    held, stop = omnis.resolve("jog").nudge(-1, 40)
    assert held[0].endswith(":add16be") and held[2] == "e0x13:0x02:rel" and stop[0] == "e0x0e:0xffff:w16be"


def test_the_keyboard_plays_both_decks():
    table = key_table("omnisduo")
    assert "down kb1 e0x10:0x40:hold" in table and "down kb2 e0x10:0x40:hold" in table
    assert "down kb1 m0x4c:1:add16be" in table


def test_the_mixers_words_are_ten_bits_high_byte_first():
    assert omnis.resolve("ch1_fader").at(1) == "m0x2e:1023:w16be"
    assert omnis.resolve("ch2_trim").at(0) == "m0x30:0:w16be"
    assert omnis.resolve("ch2_fader").field == "m0x3a"
    assert omnis.resolve("master_level").field == "m0x40"
    assert omnis.resolve("crossfader").at(0.5) == "m0x4a:512:w16be"


def test_the_headphones_and_load_keys_have_channel_1_in_the_higher_bit():
    assert omnis.resolve("ch1_cue").hold_datagram() == "m0x4e:0x20:hold"
    assert omnis.resolve("ch2_cue").hold_datagram() == "m0x4e:0x10:hold"
    assert omnis.resolve("load_1").hold_datagram() == "m0x4f:0x20:hold"
    assert omnis.resolve("load_2").hold_datagram() == "m0x4f:0x10:hold"


def test_the_bluetooth_keys_are_the_five_bits_the_decoder_reads():
    keys = {name: a.mask for name, a in omnis.ACTIONS.items() if name.startswith("bt_")}
    assert keys == {"bt_search_fwd": 0x01, "bt_search_rev": 0x02, "bt_play_pause": 0x04, "bt_cue": 0x20,
                    "bt_pairing": 0x80}


def test_the_headphones_and_booth_knobs_have_their_words_in_the_frames_order():
    names = ("mic1_level", "mic2_level", "master_level", "booth_monitor", "headphones_mixing", "headphones_level",
             "beat_fx_level_depth", "crossfader")
    assert [omnis.resolve(name).field for name in names] == [f"m0x{at:02x}" for at in range(0x3C, 0x4C, 2)]


def test_every_control_on_the_face_but_the_power_switch_is_driven():
    with open(os.path.join(os.path.dirname(omnis.__file__), "face.json"), encoding="utf-8") as f:
        face = json.load(f)
    driven = {(c["action"], c["deck"]) for c in face["controls"] if "action" in c}
    assert {(a, d) for a in ("play_pause", "cue", "beat_jump_rev", "tempo", "jog", "hot_cue_h") for d in (1, 2)} <= driven
    assert {("shift", 1), ("shift", 2)} <= driven
    assert {a for a, _ in driven} == set(omnis.ACTIONS) - {"jog_touch"}
    assert [c["circle"][:2] for c in face["controls"] if "action" not in c] == [[473.8, 35.0]] * 2


def test_the_faces_mixer_stands_as_the_idle_frame_does():
    """Drawn elsewhere than the player reads them, a knob would jump at its first touch."""
    here = os.path.dirname(omnis.__file__)
    with open(os.path.join(here, "face.json"), encoding="utf-8") as f:
        rest = {c["action"]: c["rest"] for c in json.load(f)["controls"] if "rest" in c and "action" in c}
    assert {"crossfader", "master_level"} | {"ch%d_%s" % (n, c) for n in (1, 2) for c in (
        "trim", "eq_hi", "eq_mid", "eq_low", "color", "fader")} <= set(rest)
    frame = os.path.join(here, "..", "..", "linux", "families", "rk3399-pdj", "frames", "erp_omnisduo.hex")
    with open(frame, encoding="utf-8") as f:
        idle = bytes.fromhex("".join(line for line in f if not line.startswith("#")))
    for name, share in rest.items():
        if not name.startswith("tempo"):
            field, value, _ = omnis.resolve(name).at(share).split(":")
            at = int(field[1:], 0)
            assert int.from_bytes(idle[at:at + 2], "big") == int(value), name


def test_the_lamps_lie_where_the_stand_ins_row_puts_the_frames_bytes():
    """A page is the deck's own four bytes, then the ten from 0x08 the decks share."""
    table = os.path.join(os.path.dirname(omnis.__file__), "..", "..", "linux", "families", "rk3399-pdj", "standins.tbl")
    with open(table, encoding="utf-8") as f:
        row = next(line for line in f if line.startswith("subucom_omnisduo"))
    assert dict(w.split("=", 1) for w in row.split()[3:])["lamps"] == "om:0x00:0x04,0x08:0x0a"
    frame = bytes(range(0x12))
    page = frame[:4] + frame[8:18]
    in_frame = {name: page[byte] for name, (byte, _mask) in omnis.LAMPS.items()}
    assert (in_frame["play"], in_frame["hot_cue_h"]) == (0x00, 0x02)
    assert (in_frame["ch1_level_1"], in_frame["ch2_level_7"]) == (0x09, 0x0B)
    assert (in_frame["mic_on"], in_frame["beat_fx_on"], in_frame["bt_pairing"]) == (0x0C, 0x0C, 0x10)


def test_every_lamp_of_the_player_is_on_the_face():
    with open(os.path.join(os.path.dirname(omnis.__file__), "face.json"), encoding="utf-8") as f:
        face = json.load(f)
    assert {part["lamp"] for part in face["leds"] + face["controls"] if "lamp" in part} == set(omnis.LAMPS)


def test_the_faces_meters_light_from_the_bottom_up():
    with open(os.path.join(os.path.dirname(omnis.__file__), "face.json"), encoding="utf-8") as f:
        leds = {led["lamp"]: led["circle"] for led in json.load(f)["leds"]
                if "_level_" in led.get("lamp", "")}
    for n in (1, 2):
        segments = [leds[f"ch{n}_level_{i}"] for i in range(1, 8)]
        assert len({x for x, _, _ in segments}) == 1
        assert [y for _, y, _ in segments] == sorted((y for _, y, _ in segments), reverse=True)
        assert all(omnis.LAMPS[f"ch{n}_level_{i}"][1] == 1 << i - 1 for i in range(1, 8))


def test_a_jog_at_33_rpm_has_the_period_and_the_counts_the_player_divides_by():
    held, _ = omnis.resolve("jog").nudge(1, 1800)
    assert held[:2] == ["e0x0c:720:add16be", "e0x0e:2500:w16be"]
