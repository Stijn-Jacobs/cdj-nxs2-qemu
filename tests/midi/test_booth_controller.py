# SPDX-License-Identifier: GPL-2.0-or-later
"""midi/booth.py: one controller on two players and a mixer, through the real
relays, with a made-up MIDI port and no machine."""
import json
import os
import socket
import sys
import threading
import time

import pytest

mido = pytest.importorskip("mido")
EMU = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from midi import booth, cdj_actions as ca  # noqa: E402
from scripts.run import midi_relay  # noqa: E402
from midi import profiles  # noqa: E402
from launcher import mixer_panel, mixer_relay  # noqa: E402

DJ202, DDJ400, FLX4 = "roland-dj-202", "pioneer-ddj-400", "pioneer-ddj-flx4"
NXS2, MX = "cdj2000nxs2", "djm900nxs2"
PAIR = {0: (MX, "mx1"), 1: (NXS2, "booth11"), 2: (NXS2, "booth21")}


def mapped(controller, units):
    b = booth.Booth(units)
    mapping, lacking = booth.derive(profiles.load_json(profiles.booth_mapping(controller), "mapping"), b,
                                    profiles.load_json(profiles.mapping_path(controller), "mapping"))
    return b, mapping, lacking


class Sent:
    def __init__(self):
        self.sent = []

    def send(self, tag, datagram):
        self.sent += [f"{tag} {part}" for part in datagram.split("\n")]


class Unit:
    """A controller on a booth, its controls worked by name."""

    def __init__(self, controller, units=PAIR):
        self.controller = controller
        self.capture = profiles.load_json(profiles.controller_path(controller), "profile")
        b, mapping, self.lacking = mapped(controller, units)
        self.mapping, self.relay = mapping, Sent()
        self.bridge = booth.BoothBridge(self.capture, mapping, self.relay, 150, b)

    def message(self, name, value, layer=False, shifted=False):
        c = self.capture["controls"][name]
        channel = self.capture["layer_channels"][str(c["channel"])] if layer else c["channel"]
        number = c["shifted"] if shifted else c["number"]
        if c["type"] == "note":
            return mido.Message("note_on", channel=channel, note=number, velocity=value)
        return mido.Message("control_change", channel=channel, control=number, value=value)

    def __call__(self, name, *values, **how):
        self.relay.sent = []
        port = self.capture["controls"][name].get("port", "DDJ 0")
        for value in values:
            self.bridge.handle(port, self.message(name, value, **how))
        return self.relay.sent


def control(unit, action):
    """The controller's own name for the control that has `action` on an all-in-one."""
    source = profiles.load_json(profiles.booth_mapping(unit.controller), "mapping")
    return next(n for n, b in source["bindings"].items() if isinstance(b, dict) and b["action"] == action)


def key(tag, model, name, op="hold"):
    a = ca.actions_of(model)[name]
    return f"{tag} {a.hold_datagram() if op == 'hold' else a.release_datagram()}"


@pytest.mark.parametrize("controller", (DJ202, DDJ400, FLX4))
def test_the_deck_half_goes_to_the_players_and_the_mixer_half_to_the_mixer(controller):
    unit = Unit(controller)
    assert unit("deck1/play", 127, 0) == [key("booth11", NXS2, "play_pause"), key("booth11", NXS2, "play_pause", "rel")]
    assert unit("deck2/cue", 127) == [key("booth21", NXS2, "cue")]
    assert unit("deck2/pad_2", 127) == [key("booth21", NXS2, "hot_cue_b")]
    assert unit("mixer/ch2_cue", 127) == [key("mx1", MX, "ch2_cue")]
    assert unit(control(unit, "ch1_eq_hi"), 64, 100) == ["mx1 " + ca.actions_of(MX)["ch1_eq_hi"].datagram(v) for v in (64, 100)]
    assert unit.lacking in ([], ["beat_fx_channel"])


@pytest.mark.parametrize("controller", (DJ202, DDJ400, FLX4))
def test_every_binding_has_a_unit_of_the_booth_that_takes_it(controller):
    unit = Unit(controller)
    decks = {"focus", "mixer", "ch1", "ch2"}
    for binding in unit.bridge.index.values():
        assert binding.deck in decks
        assert binding.action.sendable or binding.action.name == "fx_channel", binding.name
    bound = {b.name for b in unit.bridge.index.values()}
    for side in ("deck1", "deck2"):
        assert {f"{side}/{c}" for c in ("play", "cue", "sync", "tempo", "jog_turn", "jog_touch", "load")} <= bound
    for ch in "12":
        assert {control(unit, f"ch{ch}_{c}") for c in ("trim", "eq_hi", "eq_mid", "eq_low", "color", "fader", "cue")} <= bound
    assert "mixer/crossfader" in bound


def test_load_takes_the_browse_knob_to_its_deck_and_then_loads():
    unit = Unit(DJ202)
    turn = lambda tag: f"{tag} {ca.actions_of(NXS2)['select_turn'].datagram(1)}"  # noqa: E731
    assert unit("browse/encoder", 1) == [turn("booth11")]
    push = ca.actions_of(NXS2)["rotary_push"].datagram(dur_ms=booth.CLICK_MS)
    assert unit("deck1/load", 127, 0) == [f"booth11 {push}"]
    assert unit("deck2/load", 127, 0) == []
    assert unit("browse/encoder", 1) == [turn("booth21")]
    assert unit("deck2/load", 127, 0) == [f"booth21 {push}"]


@pytest.mark.parametrize("model", (NXS2, "cdj2000nxs", "cdj3000"))
def test_a_held_load_is_one_short_push_and_a_held_knob_stays_held(model, monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(booth.time, "time", lambda: clock[0])
    unit = Unit(DJ202, {0: (MX, "mx1"), 1: (model, "booth11"), 2: (model, "booth21")})
    push = ca.actions_of(model)["rotary_push"]
    sent = unit("deck1/load", 127)
    if isinstance(push, ca.FrameKey):
        assert sent == [key("booth11", model, "rotary_push")]
        unit.relay.sent = []
        unit.bridge.flush_later(clock[0] + 0.1)
        assert unit.relay.sent == []
        unit.bridge.flush_later(clock[0] + 0.16)
        assert unit.relay.sent == [key("booth11", model, "rotary_push", "rel")]
    else:
        assert sent == [f"booth11 {push.datagram(dur_ms=booth.CLICK_MS)}"]
    assert booth.CLICK_MS < 300                    # 330 ms is the jump mode of a CDJ-2000NXS2
    assert unit("deck1/load", 0) == []
    unit("deck1/load", 127)
    unit.relay.sent = []
    unit.bridge.let_go()                           # unplugged with LOAD down: nothing stays pushed
    assert unit.relay.sent == ([key("booth11", model, "rotary_push", "rel")] if isinstance(push, ca.FrameKey) else [])
    assert unit("browse/encoder_push", 127) == [key("booth11", model, "rotary_push")]
    assert unit("browse/encoder_push", 0) == [key("booth11", model, "rotary_push", "rel")]


def test_the_jogs_turn_their_own_player():
    unit = Unit(DJ202)
    unit("deck1/jog_turn", 70)
    unit("deck2/jog_turn", 60)
    unit.bridge.refresh_platters(time.time())
    lines = unit.relay.sent
    assert {line.split()[0] for line in lines} == {"booth11", "booth21"}
    forward = {line.split()[0]: int(line.split(":")[1]) & 0x40 for line in lines if line.endswith(":or")}
    assert forward == {"booth11": 0x40, "booth21": 0}


def test_a_fader_elsewhere_than_the_drawn_one_moves_nothing_until_it_meets_it(capsys):
    unit = Unit(DJ202)
    assert unit("mixer/ch1_fader", 20, 90) == []            # drawn fully open
    assert "at 20 of 127" in capsys.readouterr().out
    assert len(unit("mixer/ch1_fader", 126, 50)) == 2
    assert unit("deck1/tempo", 10, 30) == []                # drawn at 0 %
    assert len(unit("deck1/tempo", 63, 100)) == 2
    assert unit("mixer/crossfader", 0) == [] and len(unit("mixer/crossfader", 70)) == 1


def test_a_crossfader_the_window_moved_is_met_at_its_own_end():
    """The DJM-900NXS2 reads its crossfader from B to A, a controller sends A to B."""
    unit = Unit(DJ202)
    fader = ca.actions_of(MX)["crossfader"]
    unit.bridge.moved("mx1", fader.datagram(127))
    assert unit("mixer/crossfader", 3) == []
    assert unit("mixer/crossfader", 126) == ["mx1 " + fader.datagram(126)]


def test_the_tempo_runs_the_way_it_does_on_a_pair_of_cdjs():
    unit = Unit(DJ202)
    assert unit("deck1/tempo", 63, 127)[-1] == "booth11 " + ca.actions_of(NXS2)["tempo"].datagram(127)


def test_shift_reaches_the_mixer_and_the_players():
    unit = Unit(DJ202)
    port = unit.capture["controls"]["shift"].get("port")
    unit.bridge.handle(port, unit.message("shift", 127))
    assert unit("deck2/play", 127) == [key("booth21", NXS2, "track_fwd")]
    assert unit("mixer/ch1_gain", 64)[0] == "mx1 " + ca.actions_of(MX)["phones_mixing"].datagram(64)
    assert unit("mixer/ch1_cue", 127) == [key("booth11", NXS2, "dev_usb")]


FOUR = {**PAIR, 3: (NXS2, "booth31")}


def test_the_deck_switch_goes_to_channels_3_and_4(capsys):
    unit = Unit(DJ202, FOUR)
    assert unit.bridge.sides() == [1, 2]
    assert unit("deck1/deck_switch", 127, 0) == [] and unit.bridge.sides() == [3, 2]
    assert unit("deck1/play", 127, layer=True) == [key("booth31", NXS2, "play_pause")]
    assert unit("mixer/ch1_cue", 127, layer=True) == [key("mx1", MX, "ch3_cue")]
    assert unit("deck2/play", 127) == [key("booth21", NXS2, "play_pause")]
    assert unit("deck2/deck_switch", 127, 0) == [] and unit.bridge.sides() == [3, None]
    capsys.readouterr()
    assert unit("deck2/play", 127, 0, layer=True) == []
    assert "no player on channel 4 takes a controller" in capsys.readouterr().out


def test_a_key_down_while_the_side_changes_comes_up_where_it_went_down():
    unit = Unit(DJ202, FOUR)
    unit("deck1/play", 127)
    unit("deck1/deck_switch", 127, 0)
    assert unit("deck1/play", 0) == [key("booth11", NXS2, "play_pause", "rel")]


def test_the_two_and_the_four_channel_mixer_take_all_of_a_controller():
    for controller in (DJ202, DDJ400, FLX4):
        for mixer in ("djm450", "djm750mk2"):
            assert Unit(controller, {**PAIR, 0: (mixer, "mx1")}).lacking == []


def test_a_mixer_without_a_control_says_so_and_takes_the_rest(monkeypatch, capsys):
    monkeypatch.setitem(ca.actions_of("djm450"), "crossfader", ca.Action("crossfader", ca.UNBOUND))
    unit = Unit(FLX4, {**PAIR, 0: ("djm450", "mx1")})
    assert unit.lacking == ["crossfader"]           # the EQ is not: there it is ch1_hi
    assert unit(control(unit, "ch1_eq_hi"), 64) == ["mx1 " + ca.actions_of("djm450")["ch1_hi"].datagram(64)]
    capsys.readouterr()
    assert unit("mixer/crossfader", 64, 80) == []
    assert "crossfader is not connected on this unit yet" in capsys.readouterr().out


def test_a_stop_the_mixers_switch_does_not_name_is_refused(monkeypatch, capsys):
    """A switch whose stops are not named yet, as one that has them."""
    for stops, sent in (((), []), (("mic", "1", "2"), ["mx1 p0x10:1:f0x03"])):
        switch = ca.FrameField("fx_channel", "p0x10", ca.DECODED, 1, 0, 3, stops=stops)
        monkeypatch.setitem(ca.actions_of(MX), "fx_channel", switch)
        assert Unit(FLX4)("fx/ch1", 127, 0) == sent
    assert "fx_channel is not connected" in capsys.readouterr().out


@pytest.mark.parametrize("mixer", sorted(m for m in os.listdir(os.path.join(EMU, "mixers"))
                                         if os.path.isfile(os.path.join(EMU, "mixers", m, "face.json"))))
@pytest.mark.parametrize("controller", (DJ202, DDJ400, FLX4))
def test_every_mixer_and_controller_make_a_booth(mixer, controller):
    unit = Unit(controller, {**PAIR, 0: (mixer, "mx1")})
    for name, c in unit.capture["controls"].items():
        unit(name, 127, 0)


def test_a_controller_with_a_mapping_for_a_pair_of_cdjs_only_plays_the_decks():
    b = booth.Booth(PAIR)
    mapping, _ = booth.derive(profiles.load_json(profiles.mapping_path(DJ202), "mapping"), b)
    assert mapping["bindings"]["deck2/load"] == {"action": "rotary_push", "deck": "ch2", "load": True}
    assert mapping["bindings"]["browse/encoder"]["deck"] == "focus"
    assert mapping["bindings"]["deck2/pad_7"]["deck"] == "ch2"


# -- with the relays, the port and the window ------------------------------------

class Port:
    def __init__(self, midi, name, callback=None):
        self.midi, self.name, self.callback, self.sent, self.closed = midi, name, callback, [], False

    def send(self, message):
        self.sent.append(message)

    def close(self):
        self.closed = True


class Midi:
    """mido, with the ports a test plugs in."""

    def __init__(self, *names):
        self.names, self.inputs, self.outputs, self.busy = list(names), {}, {}, False

    def get_input_names(self):
        return list(self.names)

    get_output_names = get_input_names

    def open_input(self, name, callback):
        if self.busy:
            raise OSError("in use")
        self.inputs[name] = Port(self, name, callback)
        return self.inputs[name]

    def open_output(self, name):
        self.outputs[name] = Port(self, name)
        return self.outputs[name]


class Machine:
    """A player's panel socket, and what it hears."""

    def __init__(self):
        self.heard = []

    def send(self, tag, payload):
        self.heard.append(f"{tag} {payload}")


@pytest.fixture
def relays():
    """{channel: port} of the mixer's relay and two players', and their insides."""
    ends = []

    def free():
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            return s.getsockname()[1]
    ports, inside = {0: free()}, {}
    panel = free()
    mixer = inside[0] = mixer_relay.Relay(MX, "mx1", ports[0], panel)
    running = threading.Event()
    running.set()

    def turn():
        while running.is_set():
            mixer.step(0.05)
    thread = threading.Thread(target=turn, daemon=True)
    thread.start()
    for n in (1, 2):
        server = midi_relay.Server(("127.0.0.1", 0), midi_relay.Handler)
        server.fanout = Machine()
        server.state = midi_relay.StateIn("booth-test-<tag>-%d" % os.getpid())
        threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True).start()
        ports[n], inside[n] = server.server_address[1], server
        ends.append(server)
    yield ports, inside
    for server in ends:
        server.shutdown()
        server.server_close()
        for s in server.state.socks.values():
            s.close()
    running.clear()
    thread.join()
    for k in list(mixer.sel.get_map().values()):
        k.fileobj.close()
    mixer.sel.close()


class Rig:
    def __init__(self, ports, midi, line_port=0):
        self.midi = midi
        self.capture = profiles.load_json(profiles.controller_path(DJ202), "profile")
        b, mapping, _ = mapped(DJ202, PAIR)
        self.desk = booth.Desk(self.capture, DJ202, mapping, b, ports, line_port, midi=midi)

    def until(self, true, why="", within=10):
        end = time.time() + within
        while not true():
            assert time.time() < end, why
            self.desk.step()

    def message(self, name, value):
        c = self.capture["controls"][name]
        kind = {"note": "note", "cc": "control"}[c["type"]]
        port = next(iter(self.midi.inputs.values()))
        port.callback(mido.Message("note_on" if kind == "note" else "control_change", channel=c["channel"],
                                   **{kind: c["number"], "velocity" if kind == "note" else "value": value}))


@pytest.fixture
def rig(relays):
    ports, inside = relays
    rigs = []

    def readers():
        return [len(end.apps if n == 0 else end.state.clients) for n, end in inside.items()]

    def make(midi, line_port=0):
        before = readers()
        rigs.append(Rig(ports, midi, line_port))
        r = rigs[-1]
        r.inside = inside
        r.until(lambda: all(link.sock for link in r.desk.bridge.relay.by_tag.values()), "the relays")
        # A relay sends its lines only to the readers it has taken in, which is
        # after the desk's end is connected. A machine says its state again
        # every second; these say it once.
        r.until(lambda: all(now > then for now, then in zip(readers(), before)), "the relays' own ends")
        r.desk.step()
        return r
    yield make
    for r in rigs:
        r.desk.close()


def test_a_key_and_a_fader_reach_their_units(rig):
    r = rig(Midi("DJ-202"))
    r.until(lambda: r.desk.controller.connected)
    r.message("deck2/play", 127)
    r.message("mixer/ch1_eq_low", 64)
    r.message("mixer/ch1_eq_low", 0)
    r.until(lambda: r.inside[2].fanout.heard and r.desk.bridge.relay)
    assert r.inside[2].fanout.heard == [key("booth21", NXS2, "play_pause")]
    spec = next(f for f in mixer_panel.layout(MX)["fields"] if f["name"] == "ch1_eq_low")
    r.until(lambda: r.inside[0].controls[spec["at"]:spec["at"] + 2] == b"\0\0", "the mixer's frame")


def test_the_window_and_the_controller_follow_each_other_whoever_came_first(rig, relays):
    r = rig(Midi("DJ-202"))
    r.until(lambda: r.desk.controller.connected)
    window = socket.create_connection(("127.0.0.1", relays[0][0]), timeout=5)
    lines = window.makefile("rb")
    fader = ca.actions_of(MX)["ch1_fader"]
    window.sendall(f"mx1 {fader.at(0)}\n".encode())
    level = r.desk.bridge.levels["mx1", "ch1_fader"]
    r.until(lambda: level.at == 0, "the bridge hears of the window's fader")
    r.message("mixer/ch1_fader", 1)
    r.message("mixer/ch1_fader", 90)
    r.desk.step()
    assert lines.readline() == f"mx1 sent {fader.datagram(1)}\n".encode()
    assert lines.readline() == f"mx1 sent {fader.datagram(90)}\n".encode()
    later = socket.create_connection(("127.0.0.1", relays[0][0]), timeout=5)
    assert later.makefile("rb").readline() == f"mx1 sent {fader.datagram(90)}\n".encode()
    window.close()
    later.close()


def test_a_players_window_hears_the_controller_and_the_keys_of_one_that_leaves_come_up(rig, relays):
    r = rig(Midi("DJ-202"))
    r.until(lambda: r.desk.controller.connected)
    window = socket.create_connection(("127.0.0.1", relays[0][1]), timeout=5)
    end = time.time() + 5
    while len(r.inside[1].state.clients) < 2 and time.time() < end:
        time.sleep(0.01)
    r.message("deck1/cue", 127)
    r.desk.step()
    assert window.makefile("rb").readline() == key("booth11", NXS2, "cue").replace(" ", " sent ", 1).encode() + b"\n"
    window.sendall(key("booth11", NXS2, "play_pause").encode() + b"\n")
    window.shutdown(socket.SHUT_RDWR)
    window.close()
    up = key("booth11", NXS2, "play_pause", "rel")
    r.until(lambda: up in r.inside[1].fanout.heard, "the window's key comes up")


def test_the_lamps_come_from_each_player_and_the_mixer(rig):
    r = rig(Midi("DJ-202"))
    r.until(lambda: r.desk.controller.connected)
    r.inside[2].state._broadcast(b"booth21 state pnl " + bytes([1] + [0] * 39).hex().encode() + b"\n")
    at, mask = ca.lamps_of(MX)["ch1_cue"]
    frame = bytearray(mixer_panel.layout(MX)["lamps"]["size"])
    frame[at] = mask
    r.desk.events.put(("lines", "mx1", [b"mx1 state pnl " + frame.hex().encode()]))
    lit = r.desk.lamps.surface.lit
    address = r.desk.lamps.surface.address
    r.until(lambda: lit.get(address("deck2/play")) == 127 and lit.get(address("mixer/ch1_cue")) == 127, "the lamps")
    assert lit.get(address("deck1/play"), 0) == 0 and lit.get(address("mixer/ch2_cue"), 0) == 0
    c = r.capture["controls"]["deck2/play"]
    assert any(m.type == "note_on" and (m.channel, m.note, m.velocity) == (c["channel"], c["number"], 127)
               for m in r.midi.outputs["DJ-202"].sent)


def test_a_side_on_its_second_channel_shows_that_players_lamps():
    b, mapping, _ = mapped(DJ202, FOUR)
    capture = profiles.load_json(profiles.controller_path(DJ202), "profile")
    lamps = booth.BoothLeds(capture, mapping, b, mapping["layers"])
    lit = lambda name: lamps.surface.lit.get(lamps.surface.address(name))  # noqa: E731
    lamps.feed("booth11", "pnl " + bytes([1] + [0] * 39).hex())
    lamps.render()
    assert lit("deck1/play") == 127 and lit("deck1/pad_1") == 127
    lamps.switched("deck1/deck_switch", 1, True)
    lamps.render()
    assert lit("deck1/play") == 0 and lit("deck1/deck_switch") == 127
    lamps.switched("deck2/deck_switch", 2, True)
    lamps.render()
    assert lit("deck2/pad_1") == 0              # nobody on channel 4
    lamps.switched("deck1/deck_switch", 1, False)
    lamps.render()
    assert lit("deck1/play") == 127


def test_the_side_without_a_strip_on_a_three_channel_mixer_does_nothing(capsys):
    unit = Unit(DJ202, {0: ("djmv5", "mx1"), 1: (NXS2, "booth11"), 2: (NXS2, "booth21")})
    unit.bridge.lamps = booth.BoothLeds(unit.capture, unit.mapping, unit.bridge.booth, unit.bridge.layers)
    assert unit("deck2/deck_switch", 127, 0) == [] and unit.bridge.sides() == [1, None]
    assert unit("mixer/ch2_fader", 127, 0, 64) == []
    assert "no player on channel 4" in capsys.readouterr().out


def test_a_lamp_that_changes_right_after_a_render_does_not_wait_for_the_next_event(rig):
    r = rig(Midi())
    r.desk.next["look"] = time.time() + 60
    r.desk.events.put(("midi", "x", mido.Message("clock")))
    r.desk.next["render"] = time.time() + 0.05      # just rendered
    r.desk.step()
    assert r.desk.stale
    began = time.time()
    while r.desk.stale:
        r.desk.step()
    assert time.time() - began < 0.3


def test_a_controller_pulled_out_while_lamps_change_ends_nothing(rig, monkeypatch):
    r = rig(Midi("DJ-202"))
    r.until(lambda: r.desk.controller.connected, "the controller")

    def gone(*_):
        raise OSError("sendMessage: error sending MIDI message.")
    monkeypatch.setattr(r.midi.outputs["DJ-202"], "send", gone)
    r.desk.lamps.surface.set("deck1/play", not r.desk.lamps.surface.lit.get(r.desk.lamps.surface.address("deck1/play")))
    monkeypatch.setattr(r.midi, "get_input_names", gone)
    r.desk.next["look"] = 0
    r.desk.step()
    assert "sendMessage" in r.desk.controller.trouble


def test_the_window_is_told_of_a_controller_that_comes_and_goes(rig):
    with socket.create_server(("127.0.0.1", 0)) as s:
        port = s.getsockname()[1]
    r = rig(Midi(), port)
    line = socket.create_connection(("127.0.0.1", port), timeout=5).makefile("rb")
    assert json.loads(line.readline()) == {"controller": None, "wanted": DJ202, "sides": [1, 2], "trouble": ""}
    r.midi.names, r.midi.busy = ["DJ-202"], True
    r.desk.next["look"] = 0
    r.desk.step()
    assert json.loads(line.readline())["trouble"] == "in use"
    r.midi.busy = False
    r.desk.next["look"] = 0
    r.desk.step()
    assert json.loads(line.readline())["controller"] == r.capture["name"]
    r.message("deck2/cue", 127)
    r.desk.step()
    assert json.loads(line.readline()) == {"touched": 2}
    port, r.midi.names = r.midi.inputs["DJ-202"], []
    r.desk.next["look"] = 0
    r.desk.step()
    up = key("booth21", NXS2, "cue", "rel")
    r.until(lambda: up in r.inside[2].fanout.heard, "a key held when it was pulled out comes up")
    assert port.closed
    told = [json.loads(line.readline())]
    while "touched" in told[-1]:
        told.append(json.loads(line.readline()))
    assert told[-1]["controller"] is None


def test_a_relay_that_comes_back_starts_with_the_drawn_levels():
    unit = Unit(DJ202)
    unit("mixer/ch1_fader", 127, 10)
    assert unit.bridge.levels["mx1", "ch1_fader"].at == 10
    unit.bridge.started("mx1")
    assert unit.bridge.levels["mx1", "ch1_fader"].at == 127


def test_a_player_that_takes_no_controller_is_named_and_left_out(monkeypatch, capsys):
    from midi import bridge
    monkeypatch.setattr(sys, "argv", ["bridge.py", "--controller", DJ202, "--dry-run", "--booth", "0:djm450:mx1:1",
                                      "--booth", "1:cdj800mk2:booth11:0", "--booth", "2:cdj2000nxs2:booth21:2"])
    asked = []
    monkeypatch.setattr(booth, "Link", lambda *a: asked.append(a))
    monkeypatch.setattr(sys.stdout, "reconfigure", lambda **k: None, raising=False)
    bridge.main()
    assert "channel 1: the CDJ-800MK2 takes no controller" in capsys.readouterr().out
    assert len(asked) == 2


def test_a_dry_run_from_the_command_line_binds_a_booth(monkeypatch, capsys):
    from midi import bridge
    monkeypatch.setattr(sys, "argv", ["bridge.py", "--controller", DJ202, "--dry-run", "--booth", "0:djm900nxs2:mx1:1",
                                      "--booth", "1:cdj2000nxs2:booth11:2"])
    monkeypatch.setattr(booth, "Link", lambda *a: None)
    monkeypatch.setattr(sys.stdout, "reconfigure", lambda **k: None, raising=False)
    bridge.main()
    out = capsys.readouterr().out
    assert "takes no: " in out and "beat_fx_channel" in out and "control(s) bound" in out
