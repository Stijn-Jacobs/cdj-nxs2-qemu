# SPDX-License-Identifier: GPL-2.0-or-later
"""One controller for a whole booth: its deck sides play the players on the
mixer's channels, its mixer half the mixer. Without a channel 0 there is no
mixer, which is how one player on its own takes a controller.

    bridge.py --controller roland-dj-202 --booth 0:djm900nxs2:mx1:7220
              --booth 1:cdj2000nxs2:booth11:7203 --booth 2:cdj2000nxs2:booth21:7204

Each --booth is <channel>:<model>:<tag>:<port>, channel 0 the mixer, the port
that of its relay (launcher/mixer_relay.py, scripts/run/midi_relay.py).

There is no mapping of its own: `derive` makes one from the controller's
mapping for the all-in-ones, by the names of its actions. What a player on the
side's channel has goes there, the rest to the mixer, which may call it
something else (MIXER_NAMES).

Nothing waits here for a machine or for the controller. Every relay has a
thread that connects when it is there, the controller is looked for every
LOOK_S, and the loop sleeps until something comes in.
"""
import json
import os
import queue
import re
import socket
import sys
import threading
import time

from midi import bridge, cdj_actions as ca, leds, profiles
from launcher import model as machines  # noqa: E402  (cdj_actions puts the tree on the path)

MIXER = "mixer"
LOOK_S = 2.0            # how often the controller is looked for, and that it is still there
RENDER_S = 0.02
TOUCH_S = 0.1           # a unit is said to be touched at most this often
CLICK_MS = 150          # LOAD's push of the browse knob: a player takes a push of a third of a second for its jump mode

# What the players of a booth call the all-in-ones' keys. Their music comes
# from the one stick over Pro DJ Link where it is not their own.
DECK_NAMES = {"usb1": "dev_usb", "usb2": "dev_link"}
# What the mixers call the all-in-ones' controls, beside that name itself.
MIXER_NAMES = (
    (r"(ch\d)_eq_(hi|mid|low)", (r"\1_\2",)),
    (r"(ch\d)_color", (r"\1_filter",)),
    (r"(ch\d|master)_cue", (r"\1_cue_a",)),
    (r"headphones_mixing", ("phones_mixing", "phones_mix", "phones_a_mix")),
    (r"headphones_level", ("phones_level", "phones_a_level")),
    (r"beat_fx_level_depth", ("fx_level_depth", "level_depth", "fx_depth")),
    (r"beat_fx_(channel|ch_select)", ("fx_channel",)),
    (r"beat_fx_on", ("fx_on",)),
)
MIXER_HALF = re.compile(r"ch\d_|crossfader|headphones_|master_cue|beat_fx_|color_fx_")


class Nobody(ca.UnboundAction):
    """What a side does while its channel has no player."""


def channel_id(n):
    return f"ch{n}"


def names_of(action):
    return [action] if isinstance(action, str) else list(action)


def deck_name(names, model):
    """The first of these actions the player can be told, by its own name."""
    actions = ca.actions_of(model)
    return next((n for n in (DECK_NAMES.get(n, n) for n in names) if n in actions and actions[n].sendable), None)


def lamps_of(model):
    """The unit's lamps by role: a one-deck player's are on its face."""
    return leds.face_lamps(model) if ca.face_actions(model) else ca.lamps_of(model)


def mixer_name(names, model):
    """The first of these the mixer has, by its own name: one it takes, else one
    that it only draws. None when it has none."""
    actions, known = ca.actions_of(model), []
    for name in names:
        known += [name] + [m.expand(to) for of, others in MIXER_NAMES if (m := re.fullmatch(of, name)) for to in others]
    known = [n for n in known if n in actions]
    return next((n for n in known if actions[n].sendable), known[0] if known else None)


class Booth:
    """What is where: `units` is {channel: (model, tag)}, 0 the mixer."""

    def __init__(self, units):
        self.units = units
        self.mixer = units[0][0] if 0 in units else None
        self.players = {n: model for n, (model, _tag) in sorted(units.items()) if n}
        strips = [int(m[1]) for m in (re.match(r"ch(\d)_fader$", a) for a in self.mixer and ca.actions_of(self.mixer) or ()) if m]
        self.channels = max([2, *strips, *self.players])
        self.lacks = {n: set() for n in self.players}   # what the mapping asks for and a player has not

    def tags(self):
        return {channel_id(n) if n else MIXER: tag for n, (_model, tag) in self.units.items()}


def derive(mapping, booth, plain=None):
    """The controller's `mapping` for the all-in-ones, or its own for a pair of
    CDJs, as one for `booth`: every binding names one deck and one action, its
    "shift" and its second "layer" are whole bindings. `plain` is the mapping for
    a pair of CDJs, which knows which way the tempo faders run on them.
    Also the actions the mixer lacks."""
    ids = [k for k in mapping["decks"] if not k.startswith("_")]
    linux = "models" in mapping or "model" in mapping
    faders = ((plain or {}) if linux else mapping).get("bindings", {})
    lacking = set()

    def one(name, spec, side, first):
        """`spec` on the player on channel `side` (None: the one the browse knob
        is on), or on the mixer with its channel `first` for the left side's 1."""
        names = names_of(spec["action"])
        rest = {k: v for k, v in spec.items() if k not in ("action", "deck", "shift", "needs")}
        load = names[0] == "set_focus" or re.fullmatch(r"load_\d", names[0])
        if load:
            if side is None:
                side = ids.index(spec["deck"]) + 1 if names[0] == "set_focus" else int(names[0][-1])
                side += first
            return ({"action": "rotary_push", "deck": channel_id(side), "load": True} if side in booth.players
                    else {"deck": channel_id(side), "absent": side})
        model = booth.players.get(side) or next(iter(booth.players.values()), None)
        found = model and deck_name(names, model)
        if found:
            if "with" in rest and not deck_name([rest["with"]], model):
                return None
            if side is None:
                return {**rest, "action": names, "deck": "focus"}
            if side not in booth.players:
                return {"deck": channel_id(side), "absent": side}
            if found == "tempo" and linux:
                rest.pop("invert", None)
                if faders.get(name, {}).get("invert"):
                    rest["invert"] = True
            return {**rest, "action": found, "deck": channel_id(side)}
        if not booth.mixer:
            if side in booth.lacks and not any(MIXER_HALF.match(n) for n in names):
                booth.lacks[side].add(names[0])
            return None
        strips = [re.sub(r"^ch([12])_", lambda m: f"ch{int(m[1]) + first}_", n) for n in names]
        found = mixer_name(strips, booth.mixer)
        if not found or not ca.actions_of(booth.mixer)[found].sendable:
            if any(MIXER_HALF.match(n) for n in strips):
                lacking.add(strips[0])
            elif side in booth.lacks:
                booth.lacks[side].add(names[0])
        return {**rest, "action": found, "deck": MIXER} if found else None

    def whole(name, spec, first=0):
        if isinstance(spec["action"], dict):
            return None                 # a pad mode key; the players of a booth have none
        m = re.match(r"deck([12])/", name)
        side = (int(m[1]) if m else None) if linux else (ids.index(spec["deck"]) + 1 if spec["deck"] in ids else None)
        side = side and side + first
        shift = spec.get("shift")
        shift = shift and (shift if isinstance(shift, dict) else {"action": shift})
        model = booth.players.get(side)
        if "needs" in spec and not (model and deck_name([spec["needs"]], model)):
            if not shift:
                return None
            spec, shift = shift, None
        out = one(name, spec, side, first)
        other = shift and one(name, shift, side, first)
        if other and out:
            out["shift"] = other
        return out or other

    layers = mapping.get("layers", {}) if booth.channels > 2 else {}
    above = tuple(c for spec in layers.values() for c in spec["controls"])
    bindings = {}
    for name, spec in mapping["bindings"].items():
        if name.startswith("_"):
            continue
        out = whole(name, spec)
        if out and name.startswith(above) and above:
            # A mixer of three channels has no strip there.
            layer = whole(name, spec, 2) or {"deck": channel_id(4), "absent": 4}
            if layer and layer != out:
                out["layer"] = layer
        if out:
            bindings[name] = out
    return {"decks": booth.tags(), "focus": channel_id(next(iter(booth.players), 1)), "bindings": bindings,
            "layers": {switch: {**spec, "keys": [], "swap": {}} for switch, spec in layers.items()},
            "leds": mapping.get("leds", {}), "sides": ids}, sorted(lacking)


class BoothBridge(bridge.Bridge):
    """The bridge with a player or mixer of its own behind each deck of the
    mapping."""

    def __init__(self, capture, mapping, relay, dur_ms, booth, verbose=False):
        self.booth = booth
        self.focused = []           # the bindings that go to the deck with the browse knob
        self.picking = set()        # LOAD keys that are down to pick their deck
        self.changed = lambda: None
        super().__init__(capture, mapping, relay, dur_ms, verbose)

    # -- the bindings -------------------------------------------------------

    def _model(self, binding):
        if binding.deck == MIXER:
            return self.booth.mixer
        return self.booth.players.get(int((self.focus if binding.deck == "focus" else binding.deck)[2:]))

    def _build_index(self, capture, mapping):
        for switch, spec in mapping["layers"].items():
            self.layers[switch] = bridge.DeckLayer(switch, spec, None)
        self.taps_shift = mapping["bindings"].get(capture.get("shift_control"), {}).get("tap", False)
        for name, spec in mapping["bindings"].items():
            c = capture["controls"].get(name)
            if not c:
                continue
            address = (c.get("port"), c["type"], c["channel"], c["number"])
            binding = self.index[address] = self._bind(name, c, spec)
            if binding.shift and "shifted" in c:
                self.other_address[address[:3] + (c["shifted"],)] = address, True, False
            layer = self._layer_of(name)
            if not layer:
                continue
            if "layer" in spec:
                binding.layer = self._bind(name, c, spec["layer"])
            channel = capture.get("layer_channels", {}).get(str(c["channel"]), c["channel"])
            number = c.get("layered", c["number"])
            if (channel, number) != address[2:] and name != layer.switch:
                self.other_address[address[:2] + (channel, number)] = address, False, True
                if "shifted" in c:
                    self.other_address[address[:2] + (channel, c["shifted"])] = address, True, True

    def _bind(self, name, capture, spec):
        """The Binding for one of derive()'s, with its SHIFT's."""
        absent = spec.get("absent")
        model = self.booth.mixer if spec["deck"] == MIXER else self.booth.players.get(
            int((self.focus if spec["deck"] == "focus" else spec["deck"])[2:]))
        action = spec.get("action", "tempo")
        action = deck_name(names_of(action), model) or "tempo" if spec["deck"] == "focus" else action
        binding = bridge.Binding(name, capture, {**spec, "action": action}, model)
        binding.load = spec.get("load", False)
        if absent:
            binding.action = Nobody(f"channel {absent}")
        if spec["deck"] == "focus":
            binding.names = names_of(spec["action"])
            self.focused.append(binding)
        else:
            self._place(binding, self._rest(model))
        if "shift" in spec:
            binding.shift = self._bind(name, capture, spec["shift"])
        return binding

    @staticmethod
    def _rest(model):
        """{action: where its control stands at the start}, as drawn; a CDJ's
        tempo slider starts at its middle."""
        try:
            controls = ca.player_face(model).get("controls", ()) if model else ()
        except FileNotFoundError:       # the CDJ-2000NXS2's face is no face.json
            controls = ()
        return {c["action"]: c.get("rest", 0) for c in controls if "action" in c} or {"tempo": 0.5}

    def _now(self, binding, shift):
        layer = self._layer_of(binding.name)
        binding = binding.layer if layer and layer.on and binding.layer else binding
        return binding.shift if shift and binding.shift else binding

    def set_layer(self, layer, on, press=True):
        if on == layer.on:
            return
        layer.on = on
        side = 1 + list(self.layers.values()).index(layer)
        print(f"{layer.switch}: now on channel {side + 2 * on}")
        if self.lamps:
            self.lamps.switched(layer.switch, side, on)
        self.changed()

    def sides(self):
        """The channel each side of the controller plays now, None for one
        without a player."""
        on = [layer.on for layer in self.layers.values()] or [False, False]
        return [n if (n := side + 2 * up) in self.booth.players else None for side, up in enumerate(on, 1)]

    # -- what they do -------------------------------------------------------

    def _refuse(self, binding):
        if not binding.warned:
            binding.warned = True
            print(f"  {binding.name}: no player on {binding.action.name} takes a controller" if isinstance(binding.action, Nobody)
                  else f"  {binding.name}: {binding.action.name} is not connected on this unit yet")
        return True

    def _button(self, binding, key, down):
        """LOAD puts the browse knob on its deck; there already, it loads: one
        short push of the knob, however long LOAD is held."""
        stop = binding.spec.get("stop")
        if not binding.action.sendable or stop and stop not in getattr(binding.action, "stops", ()):
            if down:
                self._refuse(binding)
        elif not binding.load:
            super()._button(binding, key, down)
        elif down and self.focus != binding.deck:
            self.picking.add(key)
            self.pick(binding.deck)
        elif key in self.picking:
            self.picking.discard(key)
        elif down:
            self._click(binding)

    def _click(self, binding):
        action = binding.action
        if isinstance(action, ca.FrameKey):     # has no timed press
            self._fire(binding, datagram=action.hold_datagram())
            self.later.append((time.time() + CLICK_MS / 1000, self._tag(binding)[1], action.release_datagram()))
            self.later.sort(key=lambda one: one[0])
        else:
            self._fire(binding, dur_ms=CLICK_MS)

    def pick(self, deck):
        """The browse knob to this deck."""
        for key, binding in list(self.down.items()):
            if binding.deck == "focus":
                super()._button(self.down.pop(key), key, False)
        self.focus = deck
        print(f"the browse knob is on channel {deck[2:]}")
        for binding in self.focused:
            name = deck_name(binding.names, self._model(binding))
            binding.action = ca.resolve(name, binding.spec, self._model(binding)) if name else ca.UnboundAction(binding.names[0])

    def _relative(self, binding, value):
        if binding.action.sendable:
            super()._relative(binding, value)
        else:
            self._refuse(binding)

    def let_go(self):
        """The controller is gone: its keys come up, and each of its faders has
        to meet the drawn one again."""
        for key, binding in list(self.down.items()):
            self._button(binding, key, False)
        self.flush_later()
        self.down.clear()
        self.held.clear()
        self.picking.clear()
        self.shift_since = None
        self.driven.clear()
        for level in self.levels.values():
            level.holder = None
        for binding in self.index.values():
            if binding.behaviour == "absolute":
                binding.last_value = None

    def started(self, tag):
        """This unit's relay is new to us: its levels are where they start, until
        it says otherwise."""
        for (at, name), control in [*self.levels.items(), *self.selectors.items()]:
            if at == tag:
                deck = next(d for d, t in self.decks.items() if t == tag)
                control.put(self._rest(self.booth.mixer if deck == MIXER else self.booth.players[int(deck[2:])])[name])

    @property
    def turning(self):
        return any(p.moving or p.ticks for p in self.platters.values())


class BoothLeds(leds.Leds):
    """The controller's lamps: each side shows the player it is on, the mixer
    half the mixer. The port comes and goes with the controller (`surface.port`)."""

    def __init__(self, capture, mapping, booth, layers, show=False):
        controls = capture["controls"]
        self.surface = leds.LedSurface(controls, "", True, show, capture.get("layer_channels") if layers else None)
        self.lamps = lamps_of(booth.mixer) if booth.mixer else {}
        self.in_mixer, self.panel_diff = (), False
        self.color_fx = [role for role in self.lamps if role.startswith("color_fx_")]
        self.color_fx_seen = None
        self.switches = dict.fromkeys(layers, False)
        self.first = booth.units[0][1] if booth.mixer else "no mixer"
        self.by_tag, self.on_side = {}, {}
        roles = [mapping["leds"].get(side, {}) for side in mapping["sides"]]
        both = {role: name for side in reversed(roles) for role, name in side.items()}
        self.by_tag[self.first] = leds.DeckLeds(MIXER, self.first, {r: n for r, n in both.items() if r in self.lamps},
                                                self.surface, [], self.lamps)
        for n in range(1, booth.channels + booth.channels % 2 + 1):     # both sides have a second one, or neither
            table = lamps_of(booth.players[n]) if n in booth.players else {}
            side = (n - 1) % 2
            at = "layer" if n > 2 else None
            bound = {name: s.get(at, s) if at else s for name, s in mapping["bindings"].items()}
            pads = [name for name, s in bound.items() if s["deck"] == channel_id(n) and "/pad_" in name
                    and "absent" not in s and controls.get(name, {}).get("led")] if n in booth.players else []
            tag = booth.units[n][1] if n in booth.players else f"no player {n}"
            deck = leds.DeckLeds(channel_id(n), tag, {r: name for r, name in roles[side].items()
                                                      if r in table or r == "beat"}, self.surface, pads, table)
            self.on_side.setdefault(side + 1, []).append(deck)
            self.by_tag[tag] = deck
        self.hidden = {deck.tag for decks in self.on_side.values() for deck in decks[1:]}

    def switched(self, switch, side, on):
        """One side changed channels: its lamps are the other player's, and its
        strip's the other channel's."""
        self.switches[switch] = on
        decks = self.on_side[side]
        shown, gone = decks[on], decks[not on]
        self.hidden = self.hidden - {shown.tag} | {gone.tag}
        for name in [*gone.pads, *(n for r, n in gone.roles.items() if r != "beat"), *gone.roles.get("beat", ())]:
            self.surface.set(name, False)
        mixer = self.by_tag[self.first]
        for role in mixer.roles:
            if role.startswith(f"ch{side}_"):
                mixer.shows[role] = f"ch{side + 2 * on}_{role[4:]}"

    def render(self):
        now = time.time()
        for switch, on in self.switches.items():
            self.surface.set(switch, on)
        for tag, deck in self.by_tag.items():
            if tag not in self.hidden:
                deck.render(now)


class Link:
    """The line to one unit's relay. Its thread connects, and connects again:
    a unit takes a minute to start, and connecting to nobody takes Windows
    seconds."""

    def __init__(self, tag, port, events):
        self.tag, self.addr, self.events = tag, ("127.0.0.1", port), events
        self.sock = None
        threading.Thread(target=self._run, name=f"relay {tag}", daemon=True).start()

    def send(self, data):
        sock = self.sock
        if sock:
            try:
                sock.sendall(data)
            except OSError:
                pass                    # its thread sees it close

    def _run(self):
        while True:
            try:
                sock = socket.create_connection(self.addr, timeout=2)
            except OSError:
                time.sleep(1)
                continue
            sock.settimeout(None)
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            self.events.put(("up", self.tag, None))
            self.sock = sock
            left = b""
            try:
                while data := sock.recv(65536):
                    *lines, left = (left + data).split(b"\n")
                    if lines:
                        self.events.put(("lines", self.tag, lines))
            except OSError:
                pass
            self.sock = None
            sock.close()
            self.events.put(("down", self.tag, None))


class Links:
    """Every unit's line, as the one relay the bridge knows."""

    def __init__(self, units, ports, events, touched):
        self.channel = {tag: n for n, (_model, tag) in units.items()}
        self.by_tag = {tag: Link(tag, ports[n], events) for tag, n in self.channel.items()}
        self.touched = touched

    def send(self, tag, datagram):
        self.by_tag[tag].send("".join(f"{tag} {part}\n" for part in datagram.split("\n")).encode())
        self.touched(self.channel[tag])


class Status:
    """What the booth's window asks of the controller, on a port of its own: a
    JSON object a line, the whole state when the window connects and after each
    change, and {"touched": <channel>} when a control moves something."""

    def __init__(self, port, state):
        self.state, self.last = state, None
        self.clients, self.lock = set(), threading.Lock()
        self.said = {}
        self.listener = None
        if port:
            self.listener = socket.create_server(("127.0.0.1", port))
            threading.Thread(target=self._accept, name="booth line", daemon=True).start()

    def _accept(self):
        while True:
            try:
                client, _ = self.listener.accept()
            except OSError:
                return
            client.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            with self.lock:
                self.clients.add(client)
                self._send([client], self.state())
            threading.Thread(target=self._drain, args=(client,), daemon=True).start()

    def _drain(self, client):
        """Nothing the window says is used yet; its end is."""
        try:
            while client.recv(4096):
                pass
        except OSError:
            pass
        with self.lock:
            self.clients.discard(client)
        client.close()

    def _send(self, clients, what):
        line = json.dumps(what).encode() + b"\n"
        for client in list(clients):
            try:
                client.sendall(line)
            except OSError:
                self.clients.discard(client)

    def changed(self):
        state = self.state()
        if state != self.last:
            self.last = state
            with self.lock:
                self._send(self.clients, state)

    def touched(self, channel):
        now = time.monotonic()
        if self.clients and now - self.said.get(channel, 0) >= TOUCH_S:
            self.said[channel] = now
            with self.lock:
                self._send(self.clients, {"touched": channel})

    def close(self):
        if self.listener:
            self.listener.close()
        for client in list(self.clients):
            client.close()


class Out:
    """The controller's own MIDI input. A send to one that was just pulled out
    fails (on Windows); Controller.look() finds out by itself."""

    def __init__(self, port):
        self.port, self.close = port, port.close

    def send(self, message):
        try:
            self.port.send(message)
        except (OSError, RuntimeError):
            pass


class Controller:
    """The controller, plugged in or not. `midi` is mido, or a test's."""

    def __init__(self, capture, match, events, midi):
        self.capture, self.match, self.events, self.midi = capture, match.lower(), events, midi
        self.ports, self.names, self.out, self.sysex = [], [], None, None
        self.trouble = ""

    @property
    def connected(self):
        return bool(self.ports)

    def look(self):
        """Whether it came or went."""
        try:
            names = [n for n in self.midi.get_input_names() if self.match in n.lower()]
        except (OSError, RuntimeError) as e:
            if str(e) != self.trouble:
                self.trouble = str(e)
                print(f"this computer's MIDI does not answer: {e}")
            return False
        if self.ports and not set(self.names) <= set(names):
            self.close()
            print("the controller is gone; it plays again when it is back")
            return True
        if self.ports or not names:
            if not names:
                self.trouble = ""
            return False
        try:
            self._open(names)
        except (OSError, RuntimeError, ValueError) as e:     # python-rtmidi's own are RuntimeErrors
            self.close()
            if str(e) != self.trouble:
                self.trouble = str(e)
                print(f"the controller is there but does not open, another program may have it: {e}")
            return False
        self.trouble = ""
        return True

    def _open(self, names):
        def heard(called):
            return lambda message: self.events.put(("midi", called, message))

        self.names = names
        for name, called in profiles.input_ports(self.capture, names).items():
            self.ports.append(self.midi.open_input(name, callback=heard(called)))
        outputs = self.midi.get_output_names()
        port = profiles.output_port(self.capture, self.match, outputs)
        if port in outputs:
            self.out = Out(self.midi.open_output(port))
            if self.capture.get("sysex"):
                self.sysex = bridge.SysEx(self.capture["sysex"], self.out)

    def close(self):
        ports, self.ports = self.ports + [self.out] * bool(self.out), []
        self.names, self.out, self.sysex = [], None, None

        def end():
            for port in ports:
                try:
                    port.close()
                except (OSError, RuntimeError):
                    pass
        # The driver may take its time over a unit that was pulled out.
        thread = threading.Thread(target=end, daemon=True)
        thread.start()
        thread.join(1)


class Desk:
    """All of it, running."""

    def __init__(self, capture, name, mapping, booth, ports, line_port=0, midi=None, match="", platter=None, dur_ms=150,
                 show=False):
        self.events = queue.SimpleQueue()
        self.title, self.name = capture.get("name", name), name
        self.controller = Controller(capture, match or capture.get("match") or name, self.events, midi or bridge.mido)
        self.status = Status(0, self.state)
        self.bridge = BoothBridge(capture, mapping, None, dur_ms, booth)
        self.bridge.platter_args = platter or {}
        self.lamps = self.bridge.lamps = BoothLeds(capture, mapping, booth, self.bridge.layers, show)
        self.status = Status(line_port, self.state)
        self.bridge.changed = self.status.changed
        self.bridge.relay = Links(booth.units, ports, self.events, self.status.touched)
        self.dur_ms = dur_ms
        self.stale = False          # something came since the lamps were last set
        self.next = dict.fromkeys(("look", "render", "holds", "platters"), 0.0)

    def state(self):
        return {"controller": self.title if self.controller.connected else None, "wanted": self.name,
                "sides": self.bridge.sides(), "trouble": self.controller.trouble}

    def look(self):
        if self.controller.look():
            surface = self.lamps.surface
            surface.lit.clear()
            surface.port = self.controller.out
            if self.controller.connected:
                print(f"{self.title}: connected")
            else:
                self.bridge.let_go()
        self.status.changed()

    def take(self, event):
        kind, whose, what = event
        if kind == "midi":
            self.bridge.handle(whose, what)
            if what.type in ("note_on", "note_off"):
                self.lamps.surface.forget(what.channel, what.note)
        elif kind == "lines":
            for line in what:
                tag, _, rest = line.decode("ascii", "replace").strip().partition(" ")
                word, _, payload = rest.partition(" ")
                if word == "state":
                    self.lamps.feed(tag, payload)
                elif word == "sent":
                    self.bridge.moved(tag, payload)
        elif kind == "up":
            self.bridge.started(whose)
            print(f"{whose}: connected")
        elif kind == "down":
            print(f"{whose}: gone")

    def _due(self, what, now, every):
        if now < self.next[what]:
            return False
        self.next[what] = now + every
        return True

    def step(self):
        """Sleep until something is to do, and do it."""
        now, wait = time.time(), 0.5
        wait = min(wait, self.next["look"] - now)
        if self.stale:
            wait = min(wait, self.next["render"] - now)
        if self.controller.sysex and self.controller.sysex.due is not None:
            wait = min(wait, self.controller.sysex.due - now)
        if self.bridge.turning:
            wait = min(wait, self.next["platters"] - now)
        if self.bridge.held:
            wait = min(wait, self.next["holds"] - now)
        if self.bridge.later:
            wait = min(wait, self.bridge.later[0][0] - now)
        try:
            event = self.events.get(timeout=max(wait, 0)) if wait > 0 else self.events.get_nowait()
            self.stale = True
            self.take(event)
            while not self.events.empty():
                self.take(self.events.get_nowait())
        except queue.Empty:
            pass
        now = time.time()
        if self._due("look", now, LOOK_S):
            self.look()
        self.bridge.flush_later(now)
        if self.controller.sysex:
            self.controller.sysex.tick(now)
        if self.bridge.turning and self._due("platters", now, 0.01):
            self.bridge.refresh_platters(now)
        if self.bridge.held and self._due("holds", now, self.dur_ms * 0.0006):
            self.bridge.refresh_holds()
        if self._due("render", now, RENDER_S):
            self.lamps.render()
            self.stale = False

    def close(self):
        self.bridge.let_go()
        if self.lamps.surface.port:
            self.lamps.surface.all_off()
        self.controller.close()
        self.status.close()


def unit(text):
    """(channel, model, tag, port) of one --booth."""
    n, model, tag, port = text.split(":")
    return int(n), model, tag, int(port)


def main(args):
    sys.stdout.reconfigure(line_buffering=True)
    rows = [unit(text) for text in args.booth]
    if len(rows) == 1 and not rows[0][3]:       # one player, which takes its lines at --relay itself
        rows = [(*rows[0][:3], int(args.relay.rpartition(":")[2]))]
    for n, model, _tag, port in rows:
        if not port:
            print(f"channel {n}: the {machines.load(model).title} takes no controller, only its keys on "
                  "the keyboard and the drawn ones")
    rows = [row for row in rows if row[3]]
    booth = Booth({n: (model, tag) for n, model, tag, _port in rows})
    name = profiles.name_of(args.controller or profiles.DEFAULT)
    capture = profiles.load_json(profiles.controller_path(args.controller or name), "controller profile")
    path = args.mapfile and profiles.mapping_path(args.mapfile) or profiles.booth_mapping(name)
    if not path:
        sys.exit(f"{name} has no mapping to play a booth with")
    plain = profiles.mapping_path(name)
    mapping, lacking = derive(profiles.load_json(path, "mapping"), booth,
                              profiles.load_json(plain, "mapping") if os.path.isfile(plain) else None)
    print(f"controller: {capture.get('name', name)}")
    if capture.get("status"):
        print(f"  {capture['status']}")
    if lacking:
        print(f"  the {ca.player_face(booth.mixer)['title']} takes no: {', '.join(lacking)}")
    for n, lacks in booth.lacks.items():
        if lacks:
            print(f"  the {machines.load(booth.players[n]).title} has no: {', '.join(sorted(lacks))}")
    reach = 4 if mapping["layers"] else 2
    for n in booth.players:
        if n > reach:
            print(f"  channel {n} is out of this controller's reach: it has no deck switch")
    desk = Desk(capture, name, mapping, booth, {n: port for n, _model, _tag, port in rows}, args.booth_line,
                match=args.match, platter=bridge.platter_args(capture, args), dur_ms=args.dur)
    if args.dry_run:
        print(f"  {len(desk.bridge.index)} control(s) bound")
        return
    stop_file = os.environ.get("LAUNCHER_STOP_FILE", "")
    stop_at = time.time() + args.seconds if args.seconds else None
    checked = 0.0
    try:
        while stop_at is None or time.time() < stop_at:
            desk.step()
            if stop_file and time.time() - checked > 0.5:
                checked = time.time()
                if os.path.exists(stop_file):
                    break
    except KeyboardInterrupt:
        pass
    finally:
        desk.close()
