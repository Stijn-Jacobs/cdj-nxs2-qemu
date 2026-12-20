# SPDX-License-Identifier: GPL-2.0-or-later
"""What the deck face's controls do: panel datagrams, nothing on screen.

Every control here resolves its action in midi/cdj_actions.py, which is the
one table of front-panel report bits, or for a player without the CDJ report
in that player's own actions (cdj_actions.player_actions), and sends through a
`send(datagram)` callable (the relay, for one deck's tag). The drawing and the mouse live in
deck_view.py; this module is toolkit-free.
"""

import math
import os
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "midi"))

import cdj_actions as A  # noqa: E402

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
        return self.look != INERT and isinstance(self.action, (A.KeyAction, A.FrameKey))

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

    Mouse events come unevenly, and more so on a busy host; fed straight to
    the Platter, a gap between two of them reads as the platter stopping. So
    the drag sets a velocity and ticks go out at a steady PUMP_S from it, until
    the hand has been still for HOLD_S. The ticks go out from a thread of
    their own (start()), so a busy UI thread cannot stall the platter either.
    """

    NOMINAL_DEG_S = 200.0
    PUMP_S = 0.01
    HOLD_S = 0.25
    FIRST_EVENT_S = 0.03            # the gap assumed before a drag's first move

    def __init__(self, send, platter=None, **counter):
        self.send = send
        # A board whose jog differs from the NXS2's says so in the face:
        # `counts_per_rev` the counter's steps for one turn of the platter,
        # `mov_mask` / `fwd_mask` the bits for "moving" and "forward" in the
        # byte of `bits_off` (fwd_mask 0: no direction bit, the counter's
        # delta carries the direction). The CDJ-400's jog is like that.
        counts = counter.pop("counts_per_rev", None)
        self.mov_mask = counter.pop("mov_mask", None)
        self.fwd_mask = counter.pop("fwd_mask", None)
        if counts:
            counter["pulses_per_tick"] = 1
            counter["nominal_tps"] = counts * self.NOMINAL_DEG_S / 360.0
        self.platter = platter or A.Platter(**counter)
        self.ticks_per_degree = self.platter.nominal_tps / self.NOMINAL_DEG_S
        self.carry = 0.0
        self.angle = 0.0                # degrees turned, for the drawing
        self.velocity = 0.0             # degrees a second
        self.touched = False
        self.last_move = float("-inf")
        self.last_pump = 0.0
        self.lock = threading.Lock()
        self.running = False

    def start(self):
        """Pump from a thread of its own until stop()."""
        self.running = True
        threading.Thread(target=self._run, name="jog", daemon=True).start()

    def stop(self):
        self.running = False

    def _run(self):
        while self.running:
            self.pump(time.monotonic())
            time.sleep(self.PUMP_S)

    def touch(self, on):
        if on == self.touched:
            return
        self.touched = on
        key = self.platter.touch_key
        if key:
            self.send(key.hold_datagram() if on else key.release_datagram())

    def turn(self, degrees, now):
        """The hand moved the platter by `degrees` since its last move."""
        with self.lock:
            self._turn(degrees, now)
        self.pump(now, force=True)

    def _turn(self, degrees, now):
        self.angle += degrees
        gap = now - self.last_move
        inst = degrees / max(gap if gap < self.HOLD_S else self.FIRST_EVENT_S, 0.004)
        self.velocity = inst if gap >= self.HOLD_S else 0.6 * self.velocity + 0.4 * inst
        self.last_move = now

    def nudge(self, degrees, now):
        """A short push, as from a wheel notch: `degrees` over HOLD_S."""
        with self.lock:
            self.angle += degrees
            self.velocity = degrees / self.HOLD_S
            self.last_move = now

    def release(self, now):
        """The hand let go: a CDJ platter stops with it."""
        with self.lock:
            self.last_move = float("-inf")
        self.pump(now, force=True)

    def pump(self, now, force=False):
        """Send the platter's state; call this often (every UI tick)."""
        with self.lock:
            dt = now - self.last_pump
            if not force and dt < self.PUMP_S * 0.8:
                return
            self.last_pump = now
            if now - self.last_move > self.HOLD_S:
                self.velocity = 0.0
            if self.velocity:
                self.carry += self.velocity * min(dt, 0.05) * self.ticks_per_degree
                whole = int(self.carry)
                if whole:
                    self.carry -= whole
                    self.platter.tick(whole, now)
            out = self.platter.datagrams(now)
        for g in out:
            self.send(self._bits(g))

    def _bits(self, datagram):
        """The platter's motion bits as this face names them."""
        if self.mov_mask is None and self.fwd_mask is None:
            return datagram
        off, val, dur, op = datagram.split(":")
        if op != "or" or int(off, 16) != self.platter.bits_off:
            return datagram
        val = int(val)
        bits = 0
        if val & A.JogAction.MOV:
            bits |= A.JogAction.MOV if self.mov_mask is None else self.mov_mask
        if val & A.JogAction.ROUND_FWD:
            bits |= A.JogAction.ROUND_FWD if self.fwd_mask is None else self.fwd_mask
        return f"{off}:{bits}:{dur}:{op}"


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
