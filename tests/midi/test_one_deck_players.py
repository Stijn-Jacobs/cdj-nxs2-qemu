# SPDX-License-Identifier: GPL-2.0-or-later
"""One controller on the players with one deck of an older kind: their keys, jog,
slider and lamps are where their own face.json has them. No machine: its panel is
a UDP port that notes what it hears."""
import os
import socket
import sys
import threading
import time

import pytest

mido = pytest.importorskip("mido")
EMU = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import controls, relay_link  # noqa: E402
from launcher import model  # noqa: E402
from midi import booth, cdj_actions as ca, leds, profiles  # noqa: E402
from scripts.run import midi_relay  # noqa: E402

DJ202 = "roland-dj-202"
CAPTURE = profiles.load_json(profiles.controller_path(DJ202), "profile")
OLDER = [m for m in model.list_models() if ca.face_actions(m) and not model.load(m).is_rig]
ONE_DECK = OLDER + ["cdj3000", "cdj3000x", "cdj1500x"]


def mapped(units):
    b = booth.Booth(units)
    mapping, _ = booth.derive(profiles.load_json(profiles.booth_mapping(DJ202), "mapping"), b,
                              profiles.load_json(profiles.mapping_path(DJ202), "mapping"))
    return b, mapping


def message(name, value):
    c = CAPTURE["controls"][name]
    if c["type"] == "note":
        return mido.Message("note_on", channel=c["channel"], note=c["number"], velocity=value)
    return mido.Message("control_change", channel=c["channel"], control=c["number"], value=value)


def control(mapping, action, deck="ch1"):
    return next(n for n, b in mapping["bindings"].items() if action in booth.names_of(b.get("action", ())) and b["deck"] in (deck, "focus"))


class Bridge:
    """The bridge on units without a mixer, and the lines it sends."""

    def __init__(self, units):
        self.sent = []
        self.booth, self.mapping = mapped(units)
        self.bridge = booth.BoothBridge(CAPTURE, self.mapping, self, 150, self.booth)

    def send(self, tag, datagram):
        self.sent += [f"{tag} {part}" for part in datagram.split("\n")]

    def __call__(self, action, *values):
        self.sent = []
        name = control(self.mapping, action)
        for value in values:
            self.bridge.handle(CAPTURE["controls"][name].get("port", "DJ-202 0"), message(name, value))
        return self.sent


def test_the_older_players_all_have_a_face_the_actions_come_from():
    assert set(OLDER) == {"cdj2000", "cdj2000nxs", "cdj350", "cdj400", "cdj850", "cdj900", "cdj900nxs",
                          "xdj1000", "xdj1000mk2", "xdj700"}
    assert all(model.load(m).supports("midi") for m in ONE_DECK)


@pytest.mark.parametrize("player", OLDER)
def test_every_key_of_a_face_has_an_action_at_its_own_place(player):
    named = {called: action for action, keys in ca.FACE_KEYS.items() for called in keys}
    actions = ca.actions_of(player)
    for key in ca.player_face(player)["keys"]:
        if "off" in key:
            action = actions[named[key["name"]]]
            assert (action.off, action.mask) == (int(key["off"], 16), key["mask"]), key["name"]


@pytest.mark.parametrize("player", ["xdj1000", "xdj1000mk2", "xdj700"])
def test_a_key_on_the_touch_screen_is_a_finger_there_while_it_is_held(player):
    unit = Bridge({1: (player, "show1")})
    assert unit("sync", 127, 0) == ["show1 0x2a3:360:1:touch", "show1 0x2a3:360:0:touch"]
    # SHIFT and the browse knob's push open the stick, which only the screen can.
    for name, value in (("shift", 127), ("browse/encoder_push", 127), ("browse/encoder_push", 0), ("shift", 0)):
        unit.bridge.handle("DJ-202 0", message(name, value))
    assert unit.sent[2:4] == ["show1 0x32:270:1:touch", "show1 0x32:270:0:touch"]
    assert all(midi_relay.LINE.match(line) for line in unit.sent)


@pytest.mark.parametrize("player", ONE_DECK)
def test_a_controller_plays_a_player_on_its_own(player):
    unit = Bridge({1: (player, "show1")})
    actions = ca.actions_of(player)
    assert unit("play_pause", 127, 0) == [f"show1 {actions['play_pause'].hold_datagram()}",
                                          f"show1 {actions['play_pause'].release_datagram()}"]
    assert unit("cue", 127)[0] == f"show1 {actions['cue'].hold_datagram()}"
    assert unit("jog_touch", 127) and unit("select_turn", 1)
    # Nothing goes to a mixer or to the side without a player.
    assert {b["deck"] for b in unit.mapping["bindings"].values()} <= {"ch1", "ch2", "focus"}
    for name, b in unit.mapping["bindings"].items():
        if b["deck"] in ("ch1", "focus") and "action" in b and b["action"] not in ("load", "set_focus"):
            assert booth.deck_name(booth.names_of(b["action"]), player), name


@pytest.mark.parametrize("player, off, inverted", [("cdj2000nxs", 4, False), ("cdj850", 5, True)])
def test_the_tempo_slider_is_the_players_own_word(player, off, inverted):
    tempo = ca.actions_of(player)["tempo"]
    assert (tempo.off, tempo.invert) == (off, inverted)

    def word(value):
        parts = [part.split(":") for part in tempo.datagram(value).split("\n")]
        assert [int(p[0], 16) for p in parts] == [off, off + 1, off + 2, off + 3] and {p[3] for p in parts} == {"lvl"}
        high, low, *centre = (int(p[1]) for p in parts)
        assert centre == [0x80, 0]
        return high << 8 | low
    assert word(64) == 0x8000
    assert [word(0), word(127)] == ([0xFFFF, 0] if inverted else [0, 0xFFFF])


@pytest.mark.parametrize("player", OLDER)
def test_a_turn_of_the_controllers_jog_is_a_turn_of_the_drawn_one(player, monkeypatch):
    """By the lines the bridge sends, on the platter the app draws, which reads
    the place and the scale of the player's own counter."""
    unit = Bridge({1: (player, "show1")})
    unit.bridge.platter_args = {"nominal_tps": 288 * ca.Platter.NOMINAL_TURNS_S, "pulses_per_tick": 48}
    counter = ca.player_face(player)["jog"]["counter"]
    drawn = controls.FarJog(ca.Platter(**counter))
    now, turned = [100.0], 0.0
    monkeypatch.setattr(time, "time", lambda: now[0])
    monkeypatch.setattr(time, "monotonic", lambda: now[0])
    unit.bridge.refresh_platters(now[0])
    ticks, per_message = 289, CAPTURE["controls"][control(unit.mapping, "jog")]
    forward = {"relative": 1, "relative_offset": 65, "relative_signbit": 1}[per_message["behaviour"]]
    lines = []
    for _ in range(ticks):
        now[0] += 0.005
        unit("jog", forward)
        unit.bridge.refresh_platters(now[0])
        lines += [line.split(" ", 1)[1] for line in unit.sent]
    for line in lines:
        turned += drawn.take(line) or 0.0
    # The first tick only says where the counter is.
    assert turned == pytest.approx(360, abs=0.5)
    places = {int(line.split(":")[0], 16) for line in lines}
    pos, period = counter.get("pos_off", 8), counter.get("period_off", 10)
    assert places == {pos, pos + 1, period, period + 1, counter.get("bits_off", 0x0F)}


def test_the_face_gives_a_booths_lamps_and_their_page():
    b, mapping = mapped({1: ("cdj850", "show1"), 2: ("xdj1000mk2", "show2")})
    lamps = booth.BoothLeds(CAPTURE, mapping, b, {})
    table = leds.face_lamps("cdj850")
    byte, mask, page = table["play"]
    assert page > 1
    frame = bytearray(40)
    frame[byte] = mask
    lamps.feed("show1", "pnl " + bytes(40).hex())
    lamps.feed("show1", "pnl%d %s" % (page, frame.hex()))
    lamps.render()
    assert lamps.surface.lit[lamps.surface.address("deck1/play")]


# -- through the relay, as a start sets it up ---------------------------------

class Panel:
    """A player's panel: the UDP port its MAIN emulator would bind, and the one
    it sends its lamps to."""

    def __init__(self, player, tag):
        self.player, self.tag, self.heard = player, tag, []
        self.keys = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.keys.bind(("127.0.0.1", 0))
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.bind(("127.0.0.1", 0))
            self.state = s.getsockname()[1]
        self.relay = midi_relay.Server(("127.0.0.1", 0), midi_relay.Handler)
        self.relay.fanout = midi_relay.Fanout(str(self.keys.getsockname()[1]), False)
        self.relay.state = midi_relay.StateIn(str(self.state))
        self.relay.state.ensure(tag)
        threading.Thread(target=self.relay.state.run, daemon=True).start()
        threading.Thread(target=self.relay.serve_forever, args=(0.05,), daemon=True).start()
        threading.Thread(target=self._listen, daemon=True).start()
        self.port = self.relay.server_address[1]

    def _listen(self):
        while True:
            try:
                self.heard.append(self.keys.recv(200).decode())
            except OSError:
                return

    def lamps(self, *names):
        """MAIN's frame to the panel with these lamps lit."""
        table, frame = leds.face_lamps(self.player), bytearray(40)
        for name in names:
            byte, mask, _page = table[name]
            frame[byte] |= mask
        self.keys.sendto(b"pnl " + frame.hex().encode(), ("127.0.0.1", self.state))

    def close(self):
        self.relay.shutdown()
        self.relay.server_close()
        self.keys.close()


class Midi:
    """mido with a DJ-202 plugged in."""

    def __init__(self):
        self.callback, self.sent = None, []

    def get_input_names(self):
        return ["DJ-202"]

    get_output_names = get_input_names

    def open_input(self, name, callback):
        self.callback = callback
        return self

    def open_output(self, name):
        return self

    def send(self, m):
        self.sent.append(m)

    def close(self):
        pass


@pytest.mark.parametrize("units", [{1: "cdj2000nxs"}, {1: "xdj1000mk2"}, {1: "cdj2000nxs", 2: "xdj1000mk2"},
                                   {0: "djm450", 1: "xdj1000mk2", 2: "cdj2000nxs"}],
                         ids=["cdj2000nxs", "xdj1000mk2", "pair", "booth"])
def test_keys_go_out_and_lamps_come_back_and_the_drawn_deck_follows(units):
    panels = {n: Panel(player, f"booth{n}1") for n, player in units.items() if n}
    tags = {n: (player, panels[n].tag if n else "mx1") for n, player in units.items()}
    ports = {n: p.port for n, p in panels.items()} | ({0: 1} if 0 in units else {})
    b, mapping = mapped(tags)
    midi, desk = Midi(), None
    windows = {n: relay_link.RelayLink("127.0.0.1", p.port) for n, p in panels.items()}
    try:
        desk = booth.Desk(CAPTURE, DJ202, mapping, b, ports, midi=midi)

        def until(true, why):
            end = time.time() + 10
            while not true():
                assert time.time() < end, why
                desk.step()
        for w in windows.values():
            w.start()
        until(lambda: midi.callback and all(desk.bridge.relay.by_tag[p.tag].sock for p in panels.values())
              and all(w.connected for w in windows.values())
              # A relay takes a connection a moment after it stands: then come the bridge and the window.
              and all(len(p.relay.state.clients) == 2 for p in panels.values()), "the relays")
        for n, panel in panels.items():
            link = relay_link.DeckLink(windows[n], panel.tag)
            play = ca.actions_of(panel.player)["play_pause"].hold_datagram()
            midi.callback(message(control(mapping, "play_pause", f"ch{n}"), 127))
            until(lambda: play in panel.heard, f"{play} on {panel.player}: {panel.heard}")
            until(lambda: play in link.take(panel.tag), "the drawn key")
            panel.lamps("play")
            lamp = CAPTURE["controls"][mapping["leds"][mapping["sides"][(n - 1) % 2]]["play"]]
            until(lambda: any(getattr(m, "note", None) == lamp["number"] and m.channel == lamp["channel"] and m.velocity
                              for m in midi.sent), "the lamp")
            byte, mask, page = leds.face_lamps(panel.player)["play"]
            until(lambda: link.lit(byte, mask, page), "the drawn lamp")
            other = [p for k, p in panels.items() if k != n]
            assert not any(play in p.heard for p in other if p.player != panel.player and n == 1)
    finally:
        for w in windows.values():
            w.close()
        if desk:
            desk.close()
        for p in panels.values():
            p.close()


def test_a_linux_player_on_its_own_takes_the_lines_itself(monkeypatch, capsys):
    from midi import bridge
    monkeypatch.setattr(sys, "argv", ["bridge.py", "--controller", DJ202, "--dry-run", "--booth", "1:cdj3000:x31:0",
                                      "--relay", "127.0.0.1:7399"])
    asked = []
    monkeypatch.setattr(booth, "Link", lambda tag, port, events: asked.append((tag, port)))
    monkeypatch.setattr(sys.stdout, "reconfigure", lambda **k: None, raising=False)
    bridge.main()
    assert asked == [("x31", 7399)] and "takes no controller" not in capsys.readouterr().out


def test_the_manual_says_what_each_player_has_not():
    """midi/README.md's table has every one-deck player, and says nothing of a
    player that has all of the DJ-202's keys."""
    with open(os.path.join(EMU, "midi", "README.md"), encoding="utf-8") as f:
        table = f.read().split("## What a player has not")[1].split("\n## ")[0]
    rows = [r.split("|")[1:3] for r in table.splitlines() if r.startswith("| ")][1:]
    said = {name.strip(): text.strip() for names, text in rows for name in names.split(",")}
    for player in ONE_DECK + ["cdj2000nxs2"]:
        b, _ = mapped({1: (player, "show1")})
        title = model.load(player).title
        assert (said[title] == "nothing") == (not b.lacks[1]), title
        for word, action in (("SYNC", "sync"), ("SLIP", "slip_mode"), ("QUANTIZE", "quantize"), ("MASTER", "master"),
                             ("MENU", "menu_utility"), ("BROWSE", "browse"), ("reverse", "slip_reverse")):
            if title in ("XDJ-1000", "XDJ-700"):
                break                   # "the same, and": the row above has the rest
            assert (word in said[title].split(", ")) == (action in b.lacks[1]), (title, word)
