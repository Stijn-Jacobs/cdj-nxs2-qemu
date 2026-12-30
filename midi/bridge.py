#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Any MIDI controller -> two virtual CDJs. Talks to scripts/run/midi_relay.py.

    python midi\\bridge.py --relay 127.0.0.1:7202
    python midi\\bridge.py --controller my-controller --prefix show

Which controller: --controller names a profile in controllers/ (or a path);
without it the bridge picks the profile whose "match" appears in a connected
MIDI port's name, and falls back to the Roland DJ-202. The mapping is
mappings/<controller>.json unless --mapping says otherwise. profiles.py says
what each file holds; learn.py makes both for a new controller.

The bridge reads MIDI and decides what it means; midi_relay.py turns each
decision into a panel key datagram for the machine (hw/dj/common/cdj_panelkeys.h).
The seam is one line of text per press:

    <tag> <off>:<val>:<dur_ms>:<op>        e.g.  show1 0x14:1:150:or

so the relay needs no map knowledge, and a sweep can be driven by hand with
netcat against the same port. The link is TCP because a dropped key press is
worse than a late one: a bit that is set and never cleared leaves a key stuck
down.

Holds: a CDJ key is a bit that is set while held, and dur_ms expires it. The
bridge resends the datagram while the note is down and stops on note_off, so
the bit stays set for as long as the button is held. That is why the loop
polls instead of using mido's callback.

Levels: a Linux player's fader or knob may stand elsewhere than the
controller's, so the controller's moves it only once it has been where the
player's stands, or passed it (Level). A CDJ's tempo slider has no such wait.

Every binding carries a status from cdj_actions.py. An unbound control prints
why the first time it is touched, then stays quiet; guessed bindings are
marked on every send. Nothing is dropped silently.
"""
import argparse
import os
import queue
import select
import socket
import sys
import threading
import time
from pathlib import Path

if __package__ in (None, ""):
    sys.path[: not sys.flags.safe_path] = [str(Path(__file__).resolve().parents[1])]
from midi import backend, cdj_actions, leds, profiles

try:
    import mido
except ImportError:
    sys.exit("mido is missing:  python -m pip install mido python-rtmidi")

HERE = os.path.dirname(os.path.abspath(__file__))
# The DJ-202's platter: ticks a turn, and position-counter pulses a turn.
DJ202_TICKS_PER_TURN = 288
DJ202_PULSES_PER_TURN = 288 * 48


class Relay:
    """The line to the relay. Reconnects, because the machines outlive the bridge."""

    def __init__(self, host, port, dry_run=False):
        self.addr = (host, port)
        self.dry_run = dry_run
        self.sock = None
        self.inbuf = b""

    def connect(self):
        if self.dry_run or self.sock:
            return True
        try:
            self.sock = socket.create_connection(self.addr, timeout=2)
            self.sock.settimeout(None)
            # One short line per key: without this, Nagle holds a press back
            # behind the previous one's ACK.
            self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            print(f"relay connected: {self.addr[0]}:{self.addr[1]}")
            return True
        except OSError as e:
            self.sock = None
            print(f"relay unreachable ({e}); is scripts/run/midi_relay.py running?")
            return False

    def send(self, tag, datagram):
        line = "".join(f"{tag} {part}\n" for part in datagram.split("\n")).encode()
        if self.dry_run:
            return
        if not self.sock and not self.connect():
            return
        try:
            self.sock.sendall(line)
        except OSError:
            self.sock = None
            self.connect()

    def lines(self):
        """Whatever the relay sent back: deck state, one line each."""
        if not self.sock:
            return []
        try:
            while select.select([self.sock], [], [], 0)[0]:
                chunk = self.sock.recv(65536)
                if not chunk:
                    self.sock = None
                    break
                self.inbuf += chunk
        except OSError:
            self.sock = None
        if self.inbuf.startswith(b'{"QMP"'):
            # A player started again can have moved its ports by one. Its QMP port
            # serves one client: kept, it would lock out whoever needs it.
            if self.sock:
                self.sock.close()
                self.sock = None
            sys.exit("port %d is a player's QMP port, not its panel port: start the bridge "
                     "again with the panel port the player's start names" % self.addr[1])
        *done, self.inbuf = self.inbuf.split(b"\n")
        return [d.decode("ascii", "replace") for d in done]


class Binding:
    """One captured control joined to one CDJ action."""

    def __init__(self, name, capture, spec, model=None):
        self.name = name
        self.capture = capture
        self.spec = spec
        self.deck = spec.get("deck")
        self.scale = spec.get("scale", 1)
        self.invert = spec.get("invert", False)
        self.action_name = spec["action"]
        self.is_focus_switch = self.action_name == "set_focus"
        self.action = (None if self.is_focus_switch
                       else cdj_actions.resolve(self.action_name, spec, model))
        if isinstance(self.action_name, list):
            self.action_name = self.action.name
        # A key of the player's that is held around this one, as SHIFT is.
        self.around = cdj_actions.resolve(spec["with"], spec, model) if "with" in spec else None
        self.shift = None           # the Binding with the controller's SHIFT held
        self.layer = None           # the Binding on the controller's second deck layer
        self.counted = 0            # where a knob was at its last "per_step"
        self.warned = False
        self.last_sent = 0.0
        self.last_value = 0
        self.waiting = False

    @property
    def behaviour(self):
        return self.capture["behaviour"]

    @property
    def turns(self):
        """Whether a button here turns a selector or an encoder. "step" on an
        action that is a key says nothing."""
        if hasattr(self.action, "hold_datagram"):
            return False
        return any(word in self.spec for word in ("stop", "step", "per_step"))


class Level:
    """Where a fader or knob of the player stands, in a controller's 128 steps,
    and which control moves it. A control that stands elsewhere takes it over
    when it reaches that place or passes it, so the sound does not jump."""

    NEAR = 2

    def __init__(self, action, share):
        self.action = action
        self.put(share)

    def put(self, share):
        """The player's level is at `share` (0-1), put there by something else."""
        # An action that turns the reading round has its 0 where a controller sends 127.
        self.at = round((1 - share if getattr(self.action, "invert", False) else share) * 127)
        self.holder = None

    def takes(self, binding, before, value):
        """Whether the control, moved from `before` (None at its first message)
        to `value`, moves the level."""
        if self.holder is not binding:
            passed = before is not None and (before - self.at) * (value - self.at) <= 0
            if not passed and abs(value - self.at) > self.NEAR:
                return False
            self.holder = binding
        self.at = value
        return True


class Selector:
    """The stop a selector of the player's is on, for the keys that turn it."""

    def __init__(self, action, share):
        self.action = action
        self.put(share)

    def put(self, share):
        self.stop = round(share * (self.action.positions - 1))

    def turn(self, spec):
        """The datagram that puts it on the binding's "stop", or "step" stops
        on, going round at the ends."""
        if "stop" in spec:
            self.stop = self.action.stops.index(spec["stop"])
        else:
            self.stop = (self.stop + spec["step"]) % self.action.positions
        return self.action.at(self.stop / (self.action.positions - 1))


class DeckLayer:
    """The two decks of one side of the controller, changed by its deck switch
    as DECK SELECT does on a player with four decks. "swap" says what the
    side's mixer strip and LOAD become (action name or its start -> the
    other's), "keys" the player's own keys for the two decks."""

    def __init__(self, switch, spec, player):
        self.switch = switch
        self.controls = tuple(spec["controls"])
        self.deck = spec["deck"]
        self.keys = [player.ACTIONS.get(name) for name in spec["keys"]]
        self.key_names = spec["keys"]
        self.swap = spec["swap"]
        self.on = False
        self.lamp = None            # whether the player's second key was last lit

    def other(self, name):
        """The action `name` becomes on the second layer, or None."""
        return next((there + name[len(here):] for here, there in self.swap.items() if name.startswith(here)), None)


class Bridge:
    TAP_S = 0.5                     # SHIFT let go sooner, with nothing else used, is a press of its own
    CHORD_S = 0.03                  # a player reads its panel every 10 ms; the key around comes first

    def __init__(self, capture, mapping, relay, dur_ms, verbose):
        self.relay = relay
        self.dur_ms = dur_ms
        self.verbose = verbose
        self.decks = {k: v for k, v in mapping["decks"].items()
                      if not k.startswith("_")}
        self.focus = mapping.get("focus") or next(iter(self.decks))
        self.index = {}
        # What the unit sends for a control with SHIFT held or on its second
        # deck layer: address -> (the control's own address, SHIFT, layer).
        self.other_address = {}
        self.held = {}
        self.down = {}              # address -> the Binding its key went down for
        self.later = []             # (when, tag, datagram)
        shift = capture.get("shift_control")
        c = capture["controls"].get(shift)
        self.shift_address = (c.get("port"), c["type"], c["channel"], c["number"]) if c else None
        self.shift_since = None     # while SHIFT is held
        self.shift_used = False
        self.unknown = set()        # addresses said to be none of the controls
        self.layers = {}            # deck switch -> DeckLayer
        self.driven = {}            # control name -> the Level it moved last
        self.lamps = None           # leds.Leds
        self.woke = 0.0
        self.model = mapping.get("model")
        self.levels = {}            # (tag, action name) -> Level
        self.selectors = {}         # (tag, action name) -> Selector
        self.platters = {}          # deck -> cdj_actions.Platter
        self.platter_args = {}
        self.jog_debug = False
        self.next_jog_print = 0.0
        self.seen_beside = {other for c in capture["controls"].values() for other in c.get("also_seen", ())}
        self._build_index(capture, mapping)

    def _build_index(self, capture, mapping):
        controls = capture["controls"]
        model = mapping.get("model")
        rest, player = {}, cdj_actions.player_actions(model)
        if player:
            face = cdj_actions.player_face(model)
            rest = {c["action"]: c.get("rest", 0) for c in face["controls"] if "action" in c}
            for switch, spec in mapping.get("layers", {}).items():
                layer = DeckLayer(switch, spec, player)
                if all(layer.keys) or any(a.startswith(tuple(layer.swap.values())) for a in player.ACTIONS):
                    self.layers[switch] = layer
        self.taps_shift = mapping["bindings"].get(capture.get("shift_control"), {}).get("tap", False)
        lacking = []
        for name, spec in mapping["bindings"].items():
            if name.startswith("_"):
                continue
            if name not in controls:
                print(f"  {name}: in the map but never learned -- ignored")
                continue
            if "needs" in spec and spec["needs"] not in player.ACTIONS:
                lacking.append(name)
                continue
            c = controls[name]
            address = (c.get("port"), c["type"], c["channel"], c["number"])
            try:
                if isinstance(spec["action"], dict):
                    # One note whose velocity says which key it is.
                    keys = {}
                    for velocity, action in spec["action"].items():
                        if player is None or action in player.ACTIONS:
                            keys[int(velocity)] = Binding(name, c, {**spec, "action": action}, model)
                    if not keys:
                        raise KeyError(name)
                    self.index[address] = keys
                    continue
                binding = self.index[address] = Binding(name, c, spec, model)
            except KeyError:
                if "models" not in mapping:
                    raise
                lacking.append(name)
                continue
            if binding.is_focus_switch:
                continue
            self._place(binding, rest)
            if "shift" in spec:
                self._add_shift(binding, address, spec["shift"], model, rest)
            self._add_layer(binding, address, capture, model, rest)
        if lacking:
            print(f"  {len(lacking)} control(s) for keys the {face['title']} does not have: "
                  f"{', '.join(lacking[:8])}{' ...' if len(lacking) > 8 else ''}")

        bound = {n for n in mapping["bindings"] if not n.startswith("_")}
        extra = sorted(set(controls) - bound)
        if extra:
            print(f"  {len(extra)} learned control(s) not in the map "
                  f"(they do nothing): {', '.join(extra[:8])}"
                  f"{' ...' if len(extra) > 8 else ''}")

    def _place(self, binding, rest):
        """Where the player's level or selector that the binding moves stands at the start."""
        name = binding.action.name
        if name not in rest:
            return
        key = self._tag(binding)[1], name
        if binding.turns:
            if isinstance(binding.action, cdj_actions.FrameEncoder):
                return
            self.selectors.setdefault(key, Selector(binding.action, rest[name]))
        elif binding.behaviour == "absolute":
            self.levels.setdefault(key, Level(binding.action, rest[name]))
            binding.last_value = None

    def _add_shift(self, binding, address, spec, model, rest):
        """The binding's other action, with SHIFT held. Most units send another
        number for it, "shifted" in the profile; the rest is SHIFT's own note."""
        spec = spec if isinstance(spec, dict) else {"action": spec}
        try:
            binding.shift = Binding(binding.name, binding.capture, {"deck": binding.deck, **spec}, model)
        except KeyError:
            return
        self._place(binding.shift, rest)
        if "shifted" in binding.capture:
            self.other_address[address[:3] + (binding.capture["shifted"],)] = address, True, False

    def _add_layer(self, binding, address, capture, model, rest):
        """The binding's action on the controller's second deck layer, and
        where the unit sends it from then."""
        layer = self._layer_of(binding.name)
        if not layer:
            return
        other = layer.other(binding.action.name)
        if other:
            try:
                binding.layer = Binding(binding.name, binding.capture, {**binding.spec, "action": other}, model)
                self._place(binding.layer, rest)
            except KeyError:
                pass
        port, kind, channel, number = address
        channel = capture.get("layer_channels", {}).get(str(channel), channel)
        number = binding.capture.get("layered", number)
        if (channel, number) != address[2:] and binding.name != layer.switch:
            self.other_address[port, kind, channel, number] = address, False, True
            if binding.shift and "shifted" in binding.capture:
                self.other_address[port, kind, channel, binding.capture["shifted"]] = address, True, True

    def _layer_of(self, name):
        return next((layer for layer in self.layers.values() if name.startswith(layer.controls)), None)

    def _now(self, binding, shift):
        """What the control does now: with SHIFT, on its side's deck layer, or as it is."""
        if shift and binding.shift:
            return binding.shift
        layer = self._layer_of(binding.name)
        return binding.layer if layer and layer.on and binding.layer else binding

    def set_layer(self, layer, on, press=True):
        """Put one side of the controller on its first or second pair of deck and channel."""
        if on == layer.on:
            return
        layer.on = on
        key = layer.keys[on]
        if press and key:
            tag = self.decks[layer.deck]
            self.relay.send(tag, key.hold_datagram())
            self.relay.send(tag, key.release_datagram())
        print(f"{layer.switch}: the {layer.deck} side is on its {'second' if on else 'first'} deck and channel")
        if self.lamps:
            self.lamps.layer(layer.switch, layer.swap, on)

    def follow_layers(self):
        """DECK SELECT pressed on the player itself takes the controller's side
        along. Only a change of the player's lamp says so: right after the
        controller's own press the lamp is still the old one."""
        for layer in self.layers.values():
            lit = self.lamps.lit(self.decks[layer.deck], layer.key_names[1])
            if lit is not None and lit != layer.lamp:
                before, layer.lamp = layer.lamp, lit
                if before is not None or lit:
                    self.set_layer(layer, lit, press=False)

    def _find(self, key):
        """The binding at this address: on its own port, or one that names no
        port, which is any of the controller's."""
        return self.index.get(key) or self.index.get((None,) + key[1:])

    # -- resolving ---------------------------------------------------------

    def _tag(self, binding):
        deck = self.focus if binding.deck == "focus" else binding.deck
        tag = self.decks.get(deck)
        if tag is None:
            raise KeyError(f"{binding.name} names deck {deck!r}, "
                           f"which is not in 'decks'")
        return deck, tag

    def _refuse(self, binding):
        """An unbound action: say why once, then stay out of the way."""
        if not binding.warned:
            binding.warned = True
            print(f"  {binding.name} -> {binding.action_name}: NOT SENT, "
                  f"no report bit is known for it")
        return True

    def _fire(self, binding, value=1, dur_ms=None, datagram=None):
        if not binding.action.sendable:
            return self._refuse(binding)
        deck, tag = self._tag(binding)
        datagram = datagram or binding.action.datagram(value, dur_ms or self.dur_ms)
        self.relay.send(tag, datagram)
        if self.verbose:
            # Print the action's own caveat, once per binding (a fader sends
            # hundreds of messages).
            caveat = ""
            if binding.action.status == cdj_actions.GUESS:
                caveat = "  [UNVERIFIED map]"
            elif binding.action.status == cdj_actions.DECODED and not binding.warned:
                binding.warned = True
                caveat = "  [decoder name only, never pressed here]"
            elif binding.action.status == cdj_actions.PARTIAL and not binding.warned:
                binding.warned = True
                caveat = "  [partial: does something, but not the thing its name implies]"
            print(f"{binding.name:<20} -> {deck}/{binding.action_name:<12} "
                  f"{datagram}{caveat}")
        return True

    # -- MIDI --------------------------------------------------------------

    def handle(self, port_name, msg):
        if msg.type in ("note_on", "note_off"):
            key = (port_name, "note", msg.channel, msg.note)
            down = msg.type == "note_on" and msg.velocity > 0
        elif msg.type == "control_change":
            key = (port_name, "cc", msg.channel, msg.control)
            down = None
        elif msg.type == "pitchwheel":
            # A 14-bit fader (many controllers send their tempo slider this
            # way). Scaled to the 7 bits every other absolute control uses.
            key = (port_name, "pitch", msg.channel, 0)
            binding = self._find(key)
            if binding is not None:
                self._absolute(binding, (msg.pitch + 8192) >> 7)
            return
        else:
            return

        if key not in self.index:
            anywhere = (None,) + key[1:]
            key, shift, second = self.other_address.get(key) or self.other_address.get(anywhere) or (key, False, False)
        else:
            shift = second = False
        binding = self._find(key)
        if key == self.shift_address:
            self._shift_key(binding, key, down)
            return
        if binding is None:
            self._say_unknown(key)
            return
        self.shift_used = True
        shift = shift or self.shift_since is not None
        if isinstance(binding, dict):
            binding = binding.get(msg.velocity) if down else None
            if binding is not None:
                # The unit sends no release for it.
                self._button(binding, key, True)
                self._button(binding, key, False)
            return

        layer = self._layer_of(binding.name)
        if binding.name in self.layers:
            if down:
                self.set_layer(layer, not layer.on)
            return
        if second and down:
            # The unit is on its second layer, whatever we saw of the switch. A
            # key let go or a platter running out may be from before a change.
            self.set_layer(layer, True)
        if down is not None:
            # A key goes up as what it went down as, though SHIFT or the layer changed.
            if down:
                self.down[key] = self._now(binding, shift)
            self._button(self.down.get(key) or binding if down else self.down.pop(key, None) or binding, key, down)
        elif binding.behaviour in ("relative", "relative_offset", "relative_signbit"):
            self._relative(self._now(binding, shift), msg.value)
        else:
            self._absolute(self._now(binding, shift), msg.value, binding)

    def _say_unknown(self, key):
        """A message no control has, once: the unit may send a number that its
        profile lacks. The low half of a 14-bit control is not worth a line."""
        _port, kind, channel, number = key
        if key in self.unknown or f"{kind}:{channel}:{number}" in self.seen_beside:
            return
        self.unknown.add(key)
        print(f"nothing is on {kind} channel {channel} number {number}"
              f"{', sent with SHIFT held' if self.shift_since is not None else ''}")

    def _shift_key(self, binding, key, down):
        """SHIFT: what the other controls do while it is held, and with "tap" a
        key of its own when it is let go at once."""
        if binding and not self.taps_shift:
            self._button(binding, key, down)
        if down:
            self.shift_since, self.shift_used = time.time(), False
            return
        tapped = self.shift_since is not None and not self.shift_used and time.time() - self.shift_since < self.TAP_S
        self.shift_since = None
        if binding and self.taps_shift and tapped:
            self._button(binding, key, True)
            self._button(binding, key, False)

    def flush_later(self, now=float("inf")):
        """Send what waited until `now`."""
        while self.later and self.later[0][0] <= now:
            _when, tag, datagram = self.later.pop(0)
            self.relay.send(tag, datagram)

    def _chord(self, binding, down):
        """A key pressed with another of the player's held around it."""
        _deck, tag = self._tag(binding)
        if down:
            self._fire(binding, datagram=binding.around.hold_datagram())
            self.later.append((time.time() + self.CHORD_S, tag, binding.action.hold_datagram()))
        else:
            self.flush_later()
            self.relay.send(tag, binding.action.release_datagram())
            self.relay.send(tag, binding.around.release_datagram())

    def _button(self, binding, key, down):
        if binding.is_focus_switch:
            if down:
                self.focus = binding.deck
                print(f"focus -> {self.focus} ({self.decks[self.focus]})")
            return
        if binding.around:
            self._chord(binding, down)
            return
        if binding.turns:
            if down and isinstance(binding.action, cdj_actions.FrameEncoder):
                self._fire(binding, value=binding.spec["step"])
            elif down:
                selector = self.selectors[self._tag(binding)[1], binding.action.name]
                self._fire(binding, datagram=selector.turn(binding.spec))
            return
        # Keys that can be held for real go down on note_on and up on note_off,
        # so a tap is exactly as long as the finger; the rest keep the re-armed
        # timed press (refresh_holds).
        if hasattr(binding.action, "hold_datagram"):
            if down:
                self._fire(binding, datagram=binding.action.hold_datagram())
            else:
                self._fire(binding, datagram=binding.action.release_datagram())
            return
        if down:
            if self._fire(binding):
                self.held[key] = binding
        else:
            self.held.pop(key, None)

    def _relative(self, binding, value):
        """Decode a detent, in whichever of the two encodings this control uses.

        The browse encoder is signed 7-bit and the platters are offset-64, so
        the capture's own `behaviour` decides. Reading a jog's 65 as signed
        would hand the firmware a 65-row jump per tick.
        """
        if binding.behaviour == "relative_offset":
            delta = value - 64
        elif binding.behaviour == "relative_signbit":
            # sign and magnitude: 1 = +1, 65 = -1 (another common encoding)
            delta = -(value - 64) if value >= 64 else value
        else:
            delta = value if value < 64 else value - 128
        if not delta:
            return

        if isinstance(binding.action, cdj_actions.JogAction):
            deck, _ = self._tag(binding)
            platter = self.platters.get(deck)
            if platter is None:
                platter = self.platters[deck] = binding.action.platter(**self.platter_args)
            platter.tick(delta * binding.scale, time.time())
            return

        # A platter sends ~160 ticks a second and its bits are levels, so
        # coalesce; a direction change goes through immediately.
        interval = getattr(binding.action, "min_interval_ms", 0)
        if interval:
            now = time.time()
            same_way = (delta > 0) == (binding.last_value > 0)
            if same_way and (now - binding.last_sent) * 1000 < interval:
                return
            binding.last_sent, binding.last_value = now, delta

        self._fire(binding, value=delta * binding.scale)

    def _absolute(self, binding, value, control=None):
        """A fader or pot: assign the field, and only when it actually moves.

        The DJ-202 sends its faders as an MSB/LSB pair, so the same 7-bit
        position arrives repeatedly; sending each one would be a datagram per
        message for no change in what the deck sees. `control` is the binding
        that knows where the fader was, when this one is its SHIFT's or its
        second layer's.
        """
        control = control or binding
        if not binding.action.sendable:
            return self._refuse(binding)
        if binding.invert:
            value = 127 - value
        if value == control.last_value:
            return
        before, control.last_value = control.last_value, value
        if binding.turns:
            self._turn(binding, control, value, before)
            return
        level = self.levels.get((self._tag(binding)[1], binding.action.name))
        if self.driven.get(control.name) is not level:
            # It moved another level meanwhile, so the one it had is to be met again.
            left = self.driven.get(control.name)
            if isinstance(left, Level) and left.holder and left.holder.name == control.name:
                left.holder = None
            self.driven[control.name] = level
            binding.waiting = False
        if level and not level.takes(binding, before, value):
            if not binding.waiting:
                binding.waiting = True
                print(f"{binding.name}: at {value} of 127, the player's {binding.action.name} is at "
                      f"{level.at}; move it there to take it over")
            return
        binding.waiting = False
        if "wakes" in binding.spec and self.lamps:
            self._wake(binding)
        self._fire(binding, value=value, dur_ms=0)

    def _turn(self, binding, control, value, before):
        """A knob that turns a selector: a stop for every "per_step" it moves,
        from where the knob is, so nothing has to be met."""
        selector = self.selectors.get((self._tag(binding)[1], binding.action.name))
        if selector is None:
            return
        if self.driven.get(control.name) is not selector:
            left = self.driven.get(control.name)
            if isinstance(left, Level) and left.holder and left.holder.name == control.name:
                left.holder = None
            self.driven[control.name] = selector
            binding.counted = value if before is None else before
        steps = int((value - binding.counted) / binding.spec["per_step"])
        if steps:
            binding.counted += steps * binding.spec["per_step"]
            self._fire(binding, datagram=selector.turn({"step": steps}), dur_ms=0)

    def _model(self, _binding):
        """The player the binding is on."""
        return self.model

    def _wake(self, binding):
        """A FILTER knob on a player whose COLOR knobs do nothing until a SOUND
        COLOR FX is on: press the one it "wakes" when every one of their lamps
        is dark. A player that does not send those lamps is left alone."""
        now = time.time()
        if now < self.woke + 2.0 or not self.lamps.color_fx_dark():
            return
        self.woke = now             # the lamp takes a moment to come on
        key = cdj_actions.resolve(binding.spec["wakes"], binding.spec, self._model(binding))
        self.relay.send(self._tag(binding)[1], key.hold_datagram())
        self.relay.send(self._tag(binding)[1], key.release_datagram())
        print(f"{binding.name}: no SOUND COLOR FX was on, so {key.name} was pressed")

    def moved(self, tag, datagram):
        """The app on the same panel port has sent this: a level or selector it
        put somewhere is there now, and the controller's has to meet it again."""
        for (at, _name), control in [*self.levels.items(), *self.selectors.items()]:
            share = None
            if at == tag:
                share = cdj_actions.share_of(control.action, datagram,
                                             control.action.positions if isinstance(control, Selector) else 0)
            if share is not None:
                control.put(share)

    def refresh_platters(self, now):
        """Report every turning platter's counter, period and level bits."""
        for deck, platter in self.platters.items():
            grams = platter.datagrams(now, self.dur_ms)
            if not grams:
                continue
            tag = self.decks[deck]
            # In one write, so the player's next frame has all of them.
            self.relay.send(tag, "\n".join(grams))
            if self.jog_debug and platter.moving and now >= self.next_jog_print:
                self.next_jog_print = now + 0.5
                print(f"jog {deck}: {platter.last_rate:6.0f} ticks/s  "
                      f"P={platter.last_period}  platter "
                      f"{100 * platter.nominal_period / platter.last_period:5.0f} %")

    def refresh_holds(self):
        """Re-arm every held key before its dur_ms runs out."""
        for binding in list(self.held.values()):
            if binding.action.sendable:
                deck, tag = self._tag(binding)
                self.relay.send(tag, binding.action.datagram(1, self.dur_ms))


def platter_args(capture, args):
    """What a platter tick is worth: the profile's "jog_ticks_per_turn", or the
    DJ-202's, unless the command line says otherwise."""
    ticks = capture.get("jog_ticks_per_turn", DJ202_TICKS_PER_TURN)
    return {"nominal_tps": args.jog_nominal or ticks * cdj_actions.Platter.NOMINAL_TURNS_S,
            "pulses_per_tick": args.jog_pulses or max(1, round(DJ202_PULSES_PER_TURN / ticks))}


class SysEx:
    """The message a controller wants from the program that opens it, from the
    profile's "sysex": sent once, and every "repeat_ms" when it has one."""

    def __init__(self, spec, port):
        self.port = port
        self.message = mido.Message("sysex", data=bytes.fromhex(spec["hello"])[1:-1])
        self.every = spec.get("repeat_ms", 0) / 1000.0
        self.due = 0.0

    def tick(self, now):
        if self.due is not None and now >= self.due:
            self.port.send(self.message)
            self.due = now + self.every if self.every else None


class MidiFile:
    """A file of MIDI messages in place of a controller, one a line as mido
    writes them, each `time` seconds after the one before:

        note_on channel=0 note=11 velocity=127 time=0.5

    A named pipe works too: its lines play as they are written."""

    def __init__(self, path):
        self.path = path
        self.messages = queue.SimpleQueue()
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()

    def _read(self):
        with open(self.path, encoding="utf-8") as lines:
            for line in lines:
                text = line.partition("#")[0].strip()
                if text:
                    message = mido.Message.from_str(text)
                    time.sleep(message.time)
                    self.messages.put(message)

    @property
    def done(self):
        return not self.reader.is_alive() and self.messages.empty()

    def iter_pending(self):
        while not self.messages.empty():
            yield self.messages.get()

    def close(self):
        """As a port's; the reader ends with the program."""


def load(path, what):
    return profiles.load_json(path, what)


def choose_controller(args, input_names):
    """(profile path, profile name) from --capture / --controller / the ports."""
    if args.capture:
        return args.capture, profiles.name_of(args.capture)
    if args.controller:
        return profiles.controller_path(args.controller), profiles.name_of(args.controller)
    found, hits = profiles.detect(input_names)
    if len(hits) > 1:
        print(f"  several known controllers are connected ({', '.join(hits)}); "
              f"using {found} -- pick one with --controller")
    name = found or profiles.DEFAULT
    return profiles.controller_path(name), name


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--relay", default="127.0.0.1:7202",
                    help="host:port of midi_relay.py, or of a Linux player's panel port")
    ap.add_argument("--controller", default=None,
                    help="profile name in controllers/ (or a path); default: "
                         "the one whose ports are connected, else "
                         + profiles.DEFAULT)
    ap.add_argument("--mapping", "--map", dest="mapfile", default=None,
                    help="mapping name in mappings/ (or a path); default: "
                         "mappings/<controller>.json")
    ap.add_argument("--model", default=None,
                    help="the Linux player to play (its folder in players/), "
                         "for a mapping made for several")
    ap.add_argument("--midi-file", default=None,
                    help="play the MIDI messages in this file instead of a "
                         "controller's, and print the lights it would get")
    ap.add_argument("--capture", default=None,
                    help="the controller profile by path (the older spelling "
                         "of --controller)")
    ap.add_argument("--prefix", default=None,
                    help="rig name the decks run under (tags <prefix>1, <prefix>2); "
                         "default: the map's own tags")
    ap.add_argument("--match", default=None,
                    help="substring of the MIDI port names to open; default: "
                         "the profile's own \"match\"")
    ap.add_argument("--dur", type=int, default=150,
                    help="ms a key bit stays set per datagram")
    ap.add_argument("--dry-run", action="store_true",
                    help="decode and print, send nothing")
    ap.add_argument("--seconds", type=float, default=0,
                    help="stop after this long; 0 runs until Ctrl-C")
    ap.add_argument("--jog-nominal", type=float, default=None,
                    help="jog ticks/s that count as the platter at nominal "
                         "speed (a 1.06x bend in CDJ mode); default: the "
                         "profile's ticks per turn at 33 1/3 rpm")
    ap.add_argument("--jog-debug", action="store_true",
                    help="print each turning platter's tick rate and period "
                         "twice a second, to calibrate --jog-nominal")
    ap.add_argument("--jog-pulses", type=int, default=None,
                    help="position-counter pulses per jog tick")
    ap.add_argument("-q", "--quiet", action="store_true")
    ap.add_argument("--no-leds", action="store_true",
                    help="leave the controller's LEDs alone")
    ap.add_argument("--panel-diff", action="store_true",
                    help="print every change in MAIN's frames to the panel "
                         "micro -- for decoding the NXS2's own lamps")
    ap.add_argument("--face", default=None,
                    help="the player's face in players/, whose measured lamps "
                         "the LEDs mirror (default: the NXS2's)")
    ap.add_argument("--booth", action="append", metavar="CHANNEL:MODEL:TAG:PORT",
                    help="play a booth instead of one player: a unit of it each "
                         "time, channel 0 the mixer (booth.py)")
    ap.add_argument("--booth-line", type=int, default=0, metavar="PORT",
                    help="with --booth: tell the booth's window of the controller here")
    args = ap.parse_args()
    if args.booth:
        from midi import booth
        return booth.main(args)

    capture_path, controller = choose_controller(args, [] if args.midi_file else mido.get_input_names())
    capture = load(capture_path, "controller profile")
    mapfile = args.mapfile or (args.model and profiles.mapping_for(controller, args.model)) or controller
    mapping = load(profiles.mapping_path(mapfile), "mapping")
    if "models" in mapping:
        if args.model not in mapping["models"]:
            sys.exit(f"{mapfile} plays several players; say which with --model: {', '.join(mapping['models'])}")
        mapping = profiles.for_model(mapping, args.model, cdj_actions.player_face(args.model)["tag"],
                                     cdj_actions.player_actions(args.model).ACTIONS)
    match = args.match or capture.get("match") or "DJ-202"
    print(f"controller: {capture.get('name', controller)} ({capture_path})")
    if capture.get("status"):
        print(f"  {capture['status']}")
    if args.prefix:
        mapping["decks"] = {"cdjA": f"{args.prefix}1", "cdjB": f"{args.prefix}2"}

    host, _, port = args.relay.partition(":")
    relay = Relay(host, int(port), args.dry_run)

    print("binding:")
    bridge = Bridge(capture, mapping, relay, args.dur, not args.quiet)
    bridge.platter_args = platter_args(capture, args)
    bridge.jog_debug = args.jog_debug
    print(f"  {len(bridge.index)} control(s) live, "
          f"decks: {', '.join(f'{k}={v}' for k, v in bridge.decks.items())}, "
          f"focus {bridge.focus}")

    names = [] if args.midi_file else [n for n in mido.get_input_names() if match.lower() in n.lower()]
    if not names and args.dry_run and not args.midi_file:
        # With nothing plugged in, a dry run still proves the profile and the
        # mapping load and every binding resolves -- which is what it is for.
        print(f"no MIDI input matching {match!r}; dry run ends after the binding check")
        return
    if not names and not args.midi_file:
        sys.exit(f"no MIDI input matching {match!r} -- "
                 "is the controller plugged in and on?")
    ports = [(called, mido.open_input(n)) for n, called in profiles.input_ports(capture, names).items()]
    if args.midi_file:
        # Its messages come from the port the profile names first.
        ports = [(next((c["port"] for c in capture["controls"].values() if "port" in c), None),
                  MidiFile(args.midi_file))]
    print(f"  reading {len(ports)} MIDI port(s)")
    if not args.dry_run:
        relay.connect()

    lamps = None
    outputs = [] if args.midi_file else mido.get_output_names()
    led_port = profiles.output_port(capture, match, outputs)
    no_port = args.dry_run or bool(args.midi_file)
    player = cdj_actions.player_actions(mapping.get("model"))
    if not args.no_leds:
        dark = not no_port and led_port not in outputs
        # A Linux player's lamps also say what its keys would do, so they are read without lights too.
        if player or not dark:
            if args.face:
                table = leds.face_lamps(args.face)
            elif player:
                table = player.LAMPS
            else:
                table = leds.LAMPS
            lamps = leds.Leds(capture["controls"], mapping, led_port,
                              no_port or dark, args.panel_diff, table, player, show=bool(args.midi_file),
                              layer_channels=capture.get("layer_channels") if bridge.layers else None)
            bridge.lamps = lamps
            for layer in bridge.layers.values():
                lamps.layer(layer.switch, layer.swap, layer.on)
            if not no_port and not dark:
                lamps.hello()
        if not dark:
            print(f"  LEDs on {'this output' if no_port else led_port}")
        else:
            print(f"  no MIDI output {led_port!r}: LEDs stay off")
    sysex = out = None
    if capture.get("sysex") and led_port and not no_port:
        # One output cannot be opened twice on Windows, so the lamps' own is used.
        out = None if lamps and lamps.surface.port else mido.open_output(led_port)
        sysex = SysEx(capture["sysex"], out or lamps.surface.port)
    print("\nrunning; Ctrl-C to stop\n")

    # Re-arm holds at 60% of dur so a bit never lapses between datagrams.
    refresh_every = max(args.dur / 1000.0 * 0.6, 0.02)
    next_refresh = time.time() + refresh_every
    next_platter = 0.0
    next_reconnect = 0.0
    stop_at = time.time() + args.seconds if args.seconds else None
    try:
        while stop_at is None or time.time() < stop_at:
            for name, port in ports:
                for msg in port.iter_pending():
                    bridge.handle(name, msg)
                    if lamps and msg.type in ("note_on", "note_off"):
                        lamps.surface.forget(msg.channel, msg.note)
            now = time.time()
            if args.midi_file and ports[0][1].done and stop_at is None:
                # Long enough for the platters to be seen to stop.
                stop_at = now + 1.0
            bridge.flush_later(now)
            if sysex:
                sysex.tick(now)
            if bridge.platters and now >= next_platter:
                bridge.refresh_platters(now)
                next_platter = now + 0.01
            if bridge.held and now >= next_refresh:
                bridge.refresh_holds()
                next_refresh = now + refresh_every
            # The relay only talks back on a live connection, so a bridge
            # that listens cannot wait for the next key press to reconnect.
            # One without lamps listens too: the relay hangs up on a client
            # that does not read.
            if not relay.sock and not args.dry_run and now >= next_reconnect:
                next_reconnect = now + 2.0
                relay.connect()
            for line in relay.lines():
                tag, word, payload = (line.split(" ", 2) + ["", ""])[:3]
                if word == "state" and lamps:
                    lamps.feed(tag, payload)
                elif word == "sent":
                    bridge.moved(tag, payload)
            if lamps:
                if bridge.layers:
                    bridge.follow_layers()
                lamps.render()
            time.sleep(0.002)
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        # A message that arrives while Python ends holds its thread, and with it the end, for good.
        for _name, port in ports:
            port.close()
        if lamps:
            lamps.close()
        if out:
            out.close()


if __name__ == "__main__":
    sys.exit(backend.run(main))
