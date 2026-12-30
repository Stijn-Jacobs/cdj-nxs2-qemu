# SPDX-License-Identifier: GPL-2.0-or-later
"""What the deck face's controls do: panel datagrams, nothing on screen.

Every control here resolves its action in midi/cdj_actions.py, which is the
one table of front-panel report bits, or for a player without the CDJ report
in that player's own actions (cdj_actions.player_actions), and sends through a
`send(datagram)` callable (the relay, for one deck's tag). The drawing and the mouse live in
face_view.py; this module is toolkit-free.
"""

import math
import threading
import time

from midi import cdj_actions as A

LIVE, UNTESTED, INERT = "live", "untested", "inert"


def look_for(action_name, model=None):
    """How a control with this action is drawn and whether it responds.

    confirmed and partial actions work; decoded ones work too but carry the
    'untested' mark, since nothing has pressed them on a running deck yet;
    guesses, unbound actions and controls with no action are drawn inert.
    """
    if not action_name:
        return INERT
    status = A.resolve(action_name, model=model).status
    if status in (A.CONFIRMED, A.PARTIAL):
        return LIVE
    if status == A.DECODED:
        return UNTESTED
    return INERT


def describe(key):
    """One line for the status strip: the control and its keyboard key."""
    parts = [key.name.replace("_", " ").capitalize()]
    if key.keycap:
        parts.append(f"key {key.keycap}")
    return "  ·  ".join(parts)


def key_place(datagram):
    """(field, bit mask) of a key's datagram, however it writes the numbers."""
    field, value = datagram.split(":")[:2]
    return field.lower(), int(value, 0)


class FarKeys:
    """The keys a controller, another client of the relay, holds down: drawn
    down here, but never sent. `places` maps a key's place to its name."""

    def __init__(self, places):
        self.places = places
        self.until = {}                 # name -> when it is up again by itself

    def take(self, datagram, now):
        """The name of the key this is a press or a release of, or None."""
        op = datagram.rpartition(":")[2]
        if op not in ("hold", "rel", "or"):
            return None
        name = self.places.get(key_place(datagram))
        if name is None:
            return None
        if op == "rel":
            self.until.pop(name, None)
        else:
            self.until[name] = float("inf") if op == "hold" else now + int(datagram.split(":")[2]) / 1000
        return name

    def lapsed(self, now):
        """The keys whose timed press has run out."""
        out = [name for name, until in self.until.items() if until <= now]
        for name in out:
            del self.until[name]
        return out

    def __contains__(self, name):
        return name in self.until


class KeyControl:
    """A panel key, down as long as the mouse button is. A key with `tap_s`
    is down at least that long: a click quicker than that is held until then,
    from a timer of its own so a slow frame cannot stretch it, and a button
    held past it is a long push, released with the button."""

    def __init__(self, action_name, send, model=None, tap_s=0.0):
        self.send = send
        self.look = look_for(action_name, model)
        self.action = A.resolve(action_name, model=model) if action_name else None
        self.tap_s = tap_s
        self.down = False
        self.since = 0.0
        self.timer = None

    @property
    def live(self):
        return self.look != INERT and isinstance(self.action, (A.KeyAction, A.FrameKey, A.FramePad))

    def press(self):
        if not self.live or self.down:
            return False
        self._let_go()
        self.down = True
        self.since = time.monotonic()
        self.send(self.action.hold_datagram())
        return True

    def release(self):
        if not self.down:
            return False
        self.down = False
        short = self.tap_s - (time.monotonic() - self.since)
        if short > 0:
            self.timer = threading.Timer(short, self._let_go)
            self.timer.start()
        else:
            self.send(self.action.release_datagram())
        return True

    def _let_go(self):
        """The release a click's timer owes, now."""
        timer, self.timer = self.timer, None
        if timer:
            timer.cancel()
            self.send(self.action.release_datagram())


class Jog:
    """The platter: a drag turns it, a hand on the top plate touches it.

    The firmware's jog engine reads a rolling position counter and a pulse
    period (cdj_actions.Platter), so the drag becomes ticks at the platter's
    own scale: a turn at 33 1/3 rpm (200 degrees a second) is nominal speed.

    The platter moves as the hand does, whatever the mouse reports: 60 to 1000
    moves a second, several in one pass of a busy app, or a gap between two.
    So a move is not turned into a speed. It is laid out evenly over the
    SPREAD_S after it came and the platter turns by what is due of all of
    them, every PUMP_S: it goes exactly as far as the hand, at its speed, and
    stands SPREAD_S after the hand does. That is from a thread of its own
    (start()), so a busy UI thread cannot stall the platter either.
    """

    NOMINAL_DEG_S = 200.0
    PUMP_S = 0.01
    SPREAD_S = 0.08
    NUDGE_S = 0.25                  # a wheel notch is spread over this

    def __init__(self, send, platter=None, **counter):
        self.send = send
        self.platter = platter or A.Platter(**counter)
        self.ticks_per_degree = self.platter.nominal_tps / self.NOMINAL_DEG_S
        self.carry = 0.0                # what is due and not a whole tick yet
        self.angle = 0.0                # degrees turned, for the drawing
        self.moves = []                 # [ticks still due, when they were last taken from, when the last is due]
        self.touched = False
        self.lift_at = None             # the hand left the top plate, and when its last move is done
        self.last_pump = 0.0
        self.lock = threading.Lock()
        self.running = False

    def start(self):
        """Pump from a thread of its own until stop()."""
        self.running = True
        threading.Thread(target=self._run, name="jog", daemon=True).start()

    def stop(self):
        self.running = False

    def settle(self):
        """Stop once the hand's last moves are done and the platter has said it stands."""
        end = time.monotonic() + self.SPREAD_S + 0.3
        while time.monotonic() < end:
            time.sleep(self.PUMP_S)
        self.stop()

    def _run(self):
        while self.running:
            self.pump(time.monotonic())
            time.sleep(self.PUMP_S)

    def touch(self, on):
        """The hand on the top plate, or off it once its moves are done."""
        with self.lock:
            if on:
                self.lift_at = None
            elif self.touched and self.moves:
                self.lift_at = self.lift_at or max(m[2] for m in self.moves)
                return
            if on == self.touched:
                return
            self.touched = on
        self._send_touch(on)

    def _send_touch(self, on):
        key = self.platter.touch_key
        if key:
            self.send(key.hold_datagram() if on else key.release_datagram())

    def turn(self, degrees, now):
        """The hand moved the platter by `degrees` since its last move."""
        self._move(degrees, now, self.SPREAD_S)
        self.pump(now)

    def nudge(self, degrees, now):
        """A short push, as from a wheel notch."""
        self._move(degrees, now, self.NUDGE_S)

    def release(self, now):
        """The hand let go: what is due of its last moves still comes."""
        self.pump(now)

    def _move(self, degrees, now, spread):
        with self.lock:
            self.angle += degrees
            self.moves.append([degrees * self.ticks_per_degree, now, now + spread])

    def pump(self, now):
        """Turn the platter by what is due and send its state; call this often
        (every UI tick)."""
        with self.lock:
            if now - self.last_pump < self.PUMP_S * 0.8:
                return
            self.last_pump = now
            for m in self.moves:
                left, since, end = m
                part = left if now >= end else left * max(0.0, now - since) / (end - since)
                self.carry += part
                m[0], m[1] = left - part, max(since, now)
            self.moves = [m for m in self.moves if now < m[2]]
            whole = round(self.carry) if not self.moves else int(self.carry)
            if whole:
                self.carry -= whole
                self.platter.tick(whole, now)
            out = self.platter.datagrams(now)
            lift = self.lift_at is not None and now >= self.lift_at
            if lift:
                self.lift_at, self.touched = None, False
        for g in out:
            self.send(g)
        if lift:
            self._send_touch(False)


class FarJog:
    """How a controller, another client of the relay, turns a deck's platter:
    by the position counter it reports for it, whose lines come a few hundred a
    second while it turns and not at all while it stands."""

    def __init__(self, platter):
        turns_s = platter.NOMINAL_TURNS_S
        if isinstance(platter, A.FramePlatter):
            self.fields = (platter.position_field,)
            counts = platter.counts_per_tick * platter.nominal_tps / turns_s
        else:                           # high byte, low byte
            self.fields = tuple(f"0x{off:02x}" for off in (platter.pos_off, platter.pos_off + 1))
            counts = platter.pulses_per_tick * platter.nominal_tps / turns_s
        self.degrees = 360 / counts     # a count
        self.words = [None] * len(self.fields)
        self.at = None

    def take(self, datagram):
        """The degrees the platter has turned by this line, or None when it is
        about something else. The first only says where the counter is. A picture
        may fall between the two bytes, so either may come last."""
        field, value, *_ = datagram.split(":")
        if field not in self.fields:
            return None
        self.words[self.fields.index(field)] = int(value, 0)
        if None in self.words:
            return 0.0
        count = self.words[0] if len(self.words) == 1 else self.words[0] << 8 | self.words[1]
        since, self.at = self.at, count
        return 0.0 if since is None else ((count - since + 0x8000) % 0x10000 - 0x8000) * self.degrees


class Level:
    """A fader or knob of a player that reads it from a frame field: `pos` is
    its share of the travel, 0 to 1, sent at the field's whole resolution. A
    `center` one (a tempo slider, an EQ knob) snaps to its middle within a
    detent or when moved across it, as the hardware's detent catches it.
    One with `stops` (a slide switch, a multi-position selector) rests only
    on them, evenly spread from 0 to 1."""

    DETENT = 0.015

    def __init__(self, action, send, pos=0.0, center=False, stops=0):
        self.action = action
        self.send = send
        self.center = center
        self.stops = stops
        self.pos = self._snap(pos)
        self.sent = None

    def _snap(self, pos):
        pos = max(0.0, min(1.0, pos))
        if self.stops > 1:
            pos = round(pos * (self.stops - 1)) / (self.stops - 1)
        return pos

    def follow(self, datagram):
        """Stand where a controller has put this level, sending nothing.
        Whether the datagram is this level's."""
        pos = A.share_of(self.action, datagram, self.stops)
        if pos is None:
            return False
        self.pos, self.sent = self._snap(pos), None
        return True

    def nudge(self, delta):
        """Move by `delta` of the travel, or one stop in its direction."""
        if self.stops > 1 and delta:
            delta = math.copysign(1 / (self.stops - 1), delta)
        self.set(self.pos + delta)

    def set(self, pos):
        pos = self._snap(pos)
        if self.center and (abs(pos - 0.5) < self.DETENT or (pos - 0.5) * (self.pos - 0.5) < 0):
            pos = 0.5
        self.pos = pos
        datagram = self.action.at(self.pos)
        if datagram != self.sent:
            self.sent = datagram
            self.send(datagram)


class Strip:
    """A touch strip: a finger on it while the mouse button is down, at the
    place it was put first, then wherever the mouse takes it."""

    def __init__(self, action, send):
        self.action = action
        self.send = send
        self.sent = None

    def touch(self, pos):
        datagram = self.action.at(pos)
        if datagram == self.sent:
            return
        down, self.sent = self.sent is not None, datagram
        self.send(datagram)
        if not down:
            self.send(self.action.hold_datagram())

    def release(self):
        if self.sent is not None:
            self.sent = None
            self.send(self.action.release_datagram())


class DoubleClick:
    """Tells a second click on the same control at the same spot, soon after
    the first, from a new one."""

    WINDOW_S = 0.4
    SLOP_PX = 4

    def __init__(self):
        self.last = (None, (0, 0), float("-inf"))

    def hit(self, target, pos, now):
        prev, (px, py), at = self.last
        double = (target is prev and now - at < self.WINDOW_S
                  and abs(pos[0] - px) <= self.SLOP_PX and abs(pos[1] - py) <= self.SLOP_PX)
        self.last = (None, (0, 0), float("-inf")) if double else (target, pos, now)
        return double


class Selector:
    """The rotary selector: turned by detents, pushed to enter or load."""

    def __init__(self, send):
        self.send = send
        self.turn_action = A.ACTIONS["select_turn"]
        self.push = KeyControl("rotary_push", send)
        self.detents = 0

    def turn(self, detents):
        if detents:
            self.detents += detents
            self.send(self.turn_action.datagram(detents))


class TempoSlider:
    """The tempo fader. `pos` runs 0 (top, the '-' end) to 1 (bottom, '+').

    The report byte (0x04) is PARTIAL in cdj_actions: the firmware takes it
    into its tempo word, but the TEMPO readout has not been seen to follow.
    Which end is which byte value is not established either.
    """

    DETENT = 0.015

    def __init__(self, send):
        self.send = send
        self.action = A.ACTIONS["tempo"]
        self.pos = 0.5
        self.sent = None

    def follow(self, field, value):
        """Stand where a controller has put it; whether that was this field."""
        if field != self.action.off:
            return False
        self.pos, self.sent = min(1.0, value / self.action.full_scale), None
        return True

    def set(self, pos):
        pos = max(0.0, min(1.0, pos))
        if abs(pos - 0.5) < self.DETENT:
            pos = 0.5
        self.pos = pos
        value = round(pos * 127)
        if value != self.sent:
            self.sent = value
            self.send(self.action.datagram(value))


class WordSlider:
    """An older player's tempo fader, `pos` running 0 (top, '-') to 1 (bottom, '+').

    The position is a 16-bit word in report bytes `off` and `off + 1`, and the
    firmware converts it to a tempo only against the centre reference in the
    word after it, so the first move sends that too. On the CDJ-2000 the ends
    of the word read -10.00 % and +10.00 % and 0x8000 reads 0.00 %.
    """

    DETENT = 0.015
    CENTRE = 0x8000

    def __init__(self, send, off, invert=False):
        self.send = send
        self.off = off
        self.invert = invert
        self.pos = 0.5
        self.sent = None

    def follow(self, field, value):
        """Stand where a controller has put it, by the word's high byte."""
        if field != self.off:
            return False
        pos = value / 0xFF
        self.pos, self.sent = 1.0 - pos if self.invert else pos, None
        return True

    def set(self, pos):
        pos = max(0.0, min(1.0, pos))
        if abs(pos - 0.5) < self.DETENT:
            pos = 0.5
        self.pos = pos
        eff = 1.0 - pos if self.invert else pos
        word = round(eff * 0xFFFF)
        if word == self.sent:
            return
        if self.sent is None:
            self._send_word(self.off + 2, self.CENTRE)
        self.sent = word
        self._send_word(self.off, word)

    def _send_word(self, off, word):
        self.send(f"0x{off:02x}:{word >> 8}:0:lvl")
        self.send(f"0x{off + 1:02x}:{word & 0xFF}:0:lvl")
