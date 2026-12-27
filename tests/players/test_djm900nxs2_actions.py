# SPDX-License-Identifier: GPL-2.0-or-later
"""The DJM-900NXS2's drawn controls against its panel frame: each connected one
sends the field mixer_panel.json names, at rest what the frame starts as, and
the others send nothing; and its lamps, meters and display against the main's."""

import os
import re
import sys
import types

EMU = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
for path in (EMU, os.path.join(EMU, "app"), os.path.join(EMU, "midi")):
    if path not in sys.path:
        sys.path.insert(0, path)

import cdj_actions  # noqa: E402
from launcher import mixer_panel, mixer_relay  # noqa: E402
from players.djm900nxs2 import display  # noqa: E402

PLAYER = "djm900nxs2"
ACTIONS = cdj_actions.player_actions(PLAYER)
LAY = mixer_panel.layout(PLAYER)
FACE = cdj_actions.player_face(PLAYER)
CONTROLS = {c["action"]: c for c in FACE["controls"]}
SENT = {name for name, a in ACTIONS.ACTIONS.items() if a.sendable}


def test_every_drawn_control_has_an_action_and_every_action_is_drawn():
    assert len(CONTROLS) == len(FACE["controls"])
    assert set(CONTROLS) == set(ACTIONS.ACTIONS)


def test_a_control_without_a_known_place_sends_nothing():
    assert set(ACTIONS.ACTIONS) - SENT == set(ACTIONS.UNPLACED) == {"mic1_level", "mic2_level", "fx_channel"}
    for name in ACTIONS.UNPLACED:
        a = ACTIONS.resolve(name)
        assert not a.sendable and a.at(1) == a.hold_datagram() == a.release_datagram() == ""


def test_every_field_is_a_control_and_says_how_sure_it_is():
    assert {f["name"] for f in LAY["fields"]} == SENT
    for f in [*LAY["fields"], *LAY["lamps"]["fields"]]:
        assert f["sure"] in ("proven", "order", "guess") and f["why"], f["name"]


def test_each_connected_control_moves_its_own_field_and_no_other():
    start = mixer_relay.initial(LAY)
    fields = {f["name"]: f for f in LAY["fields"]}
    for name in SENT:
        f, a = fields[name], ACTIONS.resolve(name)
        mine = {f["at"]} if "mask" in f else {f["at"], f["at"] + 1}
        seen = set()
        stops = CONTROLS[name].get("positions") or 6
        lines = ([a.at(k / (stops - 1)) for k in range(stops)] if hasattr(a, "at") else
                 [a.hold_datagram(), a.release_datagram()] if hasattr(a, "hold_datagram") else [a.datagram(1), a.datagram(-1)])
        for line in lines:
            after = mixer_relay.moved(start, line)
            changed = {i for i in range(len(start)) if after[i] != start[i]}
            assert changed <= mine, name
            if "mask" in f:
                assert not (after[f["at"]] ^ start[f["at"]]) & ~f["mask"] & 0xFF, name
            seen.add(after)
        assert len(seen) == len(lines), name


def test_no_two_controls_share_a_bit():
    taken = [0] * LAY["controls"]
    for f in LAY["fields"]:
        for at, mask in ((f["at"], f["mask"]),) if "mask" in f else ((f["at"], 0xFF), (f["at"] + 1, 0xFF)):
            assert not taken[at] & mask, f["name"]
            taken[at] |= mask


def test_the_selectors_give_the_readings_the_main_has_for_the_printed_stops():
    """What the main makes of each: the input's note, the effect's number and
    the crossfader's side are its own tables', read there."""
    read = lambda name, n: int(ACTIONS.resolve(name).at(n / (CONTROLS[name]["positions"] - 1)).split(":")[1])
    assert [read("ch3_input", n) for n in range(6)] == [32, 16, 8, 4, 2, 1]
    assert [read("ch1_assign", n) for n in range(3)] == [128, 0, 64]
    assert [read("mic_switch", n) for n in range(3)] == [8, 0, 4]
    effects = [read("beat_fx_select", n) >> 4 for n in range(14)]
    assert effects[:3] == [1, 3, 2] and effects[-1] == 9
    assert all((a ^ b).bit_count() == 1 for a, b in zip(effects, effects[1:]))      # one contact changes a step


def test_a_control_is_drawn_at_rest_where_the_frame_starts():
    start = mixer_relay.initial(LAY)
    for name in SENT:
        a = ACTIONS.resolve(name)
        line = a.at(CONTROLS[name].get("rest", 0.0)) if hasattr(a, "at") else (
            a.release_datagram() if hasattr(a, "release_datagram") else a.datagram(0))
        assert mixer_relay.moved(start, line) == start, name


def test_every_lamp_is_drawn_once_and_shows_no_colour_while_dark():
    keys = {c["action"]: c for c in FACE["controls"] if "lamp" in c}
    assert all(c["lamp"] == name and c["clear"] for name, c in keys.items())
    drawn = [*keys, *(led["lamp"] for led in FACE["leds"])]
    assert sorted(drawn) == sorted(ACTIONS.LAMPS) and not any("rest" in led for led in FACE["leds"])
    assert [m["level"] for m in FACE["meters"]] == list(ACTIONS.METER_LAMPS)
    assert all(m["segments"] == 15 for m in FACE["meters"])


def test_no_two_lamps_or_segments_share_a_bit():
    taken = [0] * LAY["lamps"]["size"]
    for at, mask in [*ACTIONS.LAMPS.values(), *(lamp for bar in ACTIONS.METER_LAMPS.values() for lamp in bar)]:
        assert mask in (0x03, 0x0C, 0x30, 0xC0) and not taken[at] & mask
        taken[at] |= mask
    assert ACTIONS.METER_LAMPS["ch2"][0] == (16, 0x03) and ACTIONS.METER_LAMPS["ch2"][14] == (19, 0x30)


def display_frame(**put):
    f = bytearray(LAY["lamps"]["size"])
    f[4] = 1                            # started
    f[0x2C:0x36] = bytes([2, 0x0E, 120, 0, 0x07, 3, 4 | 0x20, 5, 0, 0])     # the manual's picture
    for at, value in put.items():
        f[int(at[1:], 16)] = value
    return bytes(f)


def test_the_display_shows_what_the_frame_says():
    shows = display.decode(display_frame())
    assert (shows["effect"], shows["auto"], shows["tap"], shows["quantize"], shows["bpm"]) == ("PINGPONG", True, False, True, "120")
    assert shows["cells"] == (("1/2", False), ("3/4", True), ("1", False)) and shows["number"] == ""
    shows = display.decode(display_frame(x2d=0x10, x30=0xA2, x34=0xF4, x35=0x01))
    assert shows["tap"] and not shows["auto"] and shows["bpm"] == "" and (shows["number"], shows["unit"]) == ("500", "ms")
    assert shows["cells"] == (None, ("3/4", True), None)


def test_the_word_beat_stands_under_beats_only():
    foot = (90, 222, 268, 250)
    for effect, cells, beats in ((2, (3, 4 | 0x20, 5), True), (4, (14, 15 | 0x20, 16), False), (9, (0, 20 | 0x20, 24), False)):
        shows = display.decode(display_frame(x2c=effect, x30=0x07 if cells[0] else 0x03, x31=cells[0], x32=cells[1], x33=cells[2]))
        lit = display.draw(shows, display.SIZE).crop(foot).convert("L").getextrema()[1] > 200
        assert (shows["beats"], lit) == (beats, beats), shows


def test_the_display_is_dark_without_a_frame_and_on_a_screen_that_is_not_worked_out():
    assert display.decode(None) is None and display.decode(b"") is None
    assert display.decode(display_frame(x02=2)) is None and display.decode(display_frame(x2c=0x80)) is None


def test_a_mixer_that_could_not_start_says_so_and_shows_nothing():
    failed = display_frame(x04=0x34, x05=0x80)
    assert display.state(failed) == 0x8034 and display.decode(failed) is None
    assert display.state(display_frame()) == display.RUNS and display.state(display_frame(x04=0)) == display.STARTING
    page = types.SimpleNamespace(live=True, pnl=failed)
    screen = display.Display(types.SimpleNamespace(connected=True, state=lambda tag: page))
    assert screen.health() == ("The mixer could not start: error 8034", False)
    page.pnl = display_frame()
    assert screen.health() == ("Running  ·  no sound yet", True)


def test_the_crossfader_reads_full_at_its_a_end():
    x0, _, x1, _ = CONTROLS["crossfader"]["fader"]
    a = next(t[0] for t in FACE["print"] if t[2] == "A" and abs(t[1] - 373.9) < 1)
    assert abs(x1 - a) < abs(x0 - a) and ACTIONS.resolve("crossfader").at(1).endswith(":1023:w10")
    assert ACTIONS.resolve("crossfader").datagram(0).endswith(":1023:w10")      # a controller's 0 is A


def test_the_printed_words_are_the_manuals():
    printed = {re.sub(r"\s+", " ", t[2]) for t in FACE["print"]} | {c.get("label") for c in FACE["controls"]}
    assert {"DELAY", "ECHO", "PING PONG", "SPIRAL", "REVERB", "TRANS", "FILTER", "FLANGER", "PHASER", "PITCH", "SLIP ROLL",
            "ROLL", "VINYL BRAKE", "HELIX", "LEVEL/DEPTH", "BOOTH MONITOR", "CROSS FADER ASSIGN", "FX FREQUENCY",
            "SOUND COLOR FX", "X-PAD", "TAP"} <= printed
    positions = {c: CONTROLS[c]["positions"] for c in ("beat_fx_select", "fx_channel", "ch1_input")}
    assert positions == {"beat_fx_select": 14, "fx_channel": 8, "ch1_input": 6}
