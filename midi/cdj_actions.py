# SPDX-License-Identifier: GPL-2.0-or-later
"""The CDJ side of the controller map: what a virtual deck can be told.

This is the set of front panel report bits there is evidence for, and each
entry carries how strong that evidence is. A binding to an invented report bit
would silently do nothing, so every action names its status, bridge.py refuses
to send `unbound` ones, and the learn/bridge tools print the status next to
the binding.

Transport is the panel key channel (hw/dj/common/cdj_panelkeys.h): one UDP datagram
per press, `<off>:<val>:<dur_ms>[:<op>]`. The main ops:

    or    report[off] |= val   for as long as dur_ms lasts   (a held key)
    rot   report[off] += val   permanently, in every frame   (a counter)
    lvl   report[off]  = val   and held                      (an analogue byte)

The select knob is a counter the firmware differences between frames, not a
held bit, which is why it needs its own op.

Evidence status:

    confirmed   seen to move the firmware's own state
    partial     does something, but not the thing its name implies
    decoded     the firmware's panel decoder reads this bit into a setter the
                firmware itself names, but it has not been seen to act on a deck
    guess       ordered from the front panel's layout, not verified at the
                decoder; also every raw key_0xOFF_0xMASK bit with no name yet
    unbound     no report bit is known; the control has nowhere to go

Every bit is mappable. Besides the named actions, `key_0xOFF_0xMASK` names any
single bit of the report, `level_0xOFF` any whole analogue byte and
`rot_0xOFF` any counter byte. `catalogue()` lists every named action plus a raw
key for each unnamed bit of the bytes the decoder tests (KEY_BYTES).
"""

import functools
import importlib
import json
import os
import re

from launcher import units

CONFIRMED = "confirmed"
PARTIAL = "partial"
GUESS = "guess"
UNBOUND = "unbound"
DECODED = "decoded"


class Action:
    """One thing a deck can be told to do, and how sure we are it works."""

    def __init__(self, name, status):
        self.name = name
        self.status = status

    @property
    def sendable(self):
        return self.status != UNBOUND

    def datagram(self, value=1, dur_ms=150):
        """The wire string for the panel key channel. Subclasses define it."""
        raise NotImplementedError


class KeyAction(Action):
    """A report bit held for dur_ms -- an ordinary front panel button."""

    def __init__(self, name, off, mask, status):
        super().__init__(name, status)
        self.off = off
        self.mask = mask

    def datagram(self, value=1, dur_ms=150):
        return f"0x{self.off:02x}:{self.mask}:{dur_ms}:or"

    # A real button is down exactly as long as the finger is. The timed press
    # above merges taps closer than dur_ms and releases up to dur_ms late, so
    # the bridge sends these.
    def hold_datagram(self):
        return f"0x{self.off:02x}:{self.mask}:0:hold"

    def release_datagram(self):
        return f"0x{self.off:02x}:{self.mask}:0:rel"


class RotaryAction(Action):
    """A persistent counter -- the select knob. `value` is the detent delta."""

    def __init__(self, name, off, status):
        super().__init__(name, status)
        self.off = off

    def datagram(self, value=1, dur_ms=0):
        return f"0x{self.off:02x}:{int(value)}:0:rot"


class JogAction(Action):
    """The platter: several bits at one offset, held while the jog moves.

    The CDJ jog is not a position or a delta. It is three level bits the
    decoder polls -- JogMov says the platter is moving, JogRoundFwd says which
    way, JogTouch says a hand is on it -- and all three live at offset 0x0F,
    so one datagram carries the whole state.

    That fits the transport exactly as it is. Datagrams only ever OR bits in
    and dur_ms expires them, so "moving forward" is simply re-sending
    JogMov|JogRoundFwd while the ticks keep coming, and "stopped" is not
    sending anything and letting it lapse. Reverse is JogMov alone -- the
    direction bit is a level, and a level that is never set is the reverse
    direction, which is why an OR-only channel can express it at all.

    A DJ-202 platter emits about 160 ticks a second, so `min_interval_ms`
    coalesces them: the bits only need re-arming faster than they expire.

    JogTouch is deliberately NOT part of this. It is its own key bound to the
    platter's own touch note, so a hand resting on a stationary platter holds
    the touch bit without claiming the deck is moving. Both OR into the same
    byte, which is exactly what the transport is for.
    """

    OFF = 0x0F
    TOUCH = 0x20
    ROUND_FWD = 0x40
    MOV = 0x80

    def __init__(self, name, status, min_interval_ms=40):
        super().__init__(name, status)
        self.min_interval_ms = min_interval_ms

    def datagram(self, value=1, dur_ms=150):
        mask = self.MOV | (self.ROUND_FWD if value > 0 else 0)
        return f"0x{self.OFF:02x}:{mask}:{dur_ms}:or"

    def platter(self, nominal_tps=160.0, pulses_per_tick=48):
        """The per-deck state the bridge feeds this platter's ticks into."""
        return Platter(nominal_tps, pulses_per_tick)


class Platter:
    """One deck's platter as the NXS2 panel CPU reports it: position + period.

    The level bits alone never bend the track. The firmware's jog decoder
    (FUN_08443E5C) takes motion and direction from a 16-bit ROLLING POSITION
    COUNTER in report bytes 8-9, and its jog engine (FUN_08444318) takes the
    speed from a PULSE PERIOD P in bytes 10-11: platter speed % = 27778 / P, so
    P = 278 is a platter at nominal speed and 0 means stopped. Both are
    big-endian and both are needed. Measured on the real DSP: 1.060x speed at
    P=278, 1.180x at P=139.

    The DJ-202 reports ticks, so this keeps a counter of its own and turns the
    recent tick rate into a period. `nominal_tps` is the DJ-202 tick rate that
    counts as the platter turning at nominal speed; `pulses_per_tick` scales the
    counter, which must move by >= 42 per 30 firmware passes before the bend
    engages (2000 pulses/s was measured to be enough).

    A board whose jog differs says so in its face.json, `jog.counter`:
    `counts_per_rev` the counter's steps for one turn of the platter,
    `mov_mask` / `fwd_mask` the bits for "moving" and "forward" in the byte of
    `bits_off` (fwd_mask 0: no direction bit, the counter's delta carries the
    direction). The CDJ-400's jog is like that.

    The NXS2's panel link counts the position itself, one count per period
    while JogMov is set and in the direction of the newest bits datagram, so
    there the counter sent here is not reported; the other decks still take it.
    """

    POS = 0x08
    PERIOD = 0x0A
    NOMINAL_PERIOD = 27778 / 100
    NOMINAL_TURNS_S = 100 / 3 / 60
    WINDOW_S = 0.08
    STOP_S = 0.1

    def __init__(self, nominal_tps=160.0, pulses_per_tick=48, pos_off=POS, period_off=PERIOD,
                 bits_off=JogAction.OFF, touch_off=JogAction.OFF, touch_mask=JogAction.TOUCH,
                 nominal_period=NOMINAL_PERIOD, mov_mask=JogAction.MOV, fwd_mask=JogAction.ROUND_FWD,
                 counts_per_rev=None):
        if counts_per_rev:
            pulses_per_tick = 1
            nominal_tps = counts_per_rev * self.NOMINAL_TURNS_S
        self.nominal_tps = nominal_tps
        self.pulses_per_tick = pulses_per_tick
        self.pos_off = pos_off
        self.period_off = period_off
        self.bits_off = bits_off
        self.touch_key = KeyAction("jog_touch", touch_off, touch_mask, CONFIRMED)
        self.nominal_period = nominal_period
        self.mov_mask, self.fwd_mask = mov_mask, fwd_mask
        self.count = 0
        self.rest = 0.0             # the part of a count the ticks have not filled yet
        self.ticks = []            # (time, delta) inside WINDOW_S, and the last one before it
        self.moving = False
        self.last_rate = self.last_period = 0

    def tick(self, delta, now):
        whole, self.rest = divmod(self.rest + delta * self.pulses_per_tick, 1)
        self.count = (self.count + int(whole)) & 0xFFFF
        self.ticks.append((now, delta))

    def motion(self, now):
        """(net ticks, ticks per second) over the recent window, or None once stopped."""
        recent = [(t, d) for t, d in self.ticks if now - t <= self.WINDOW_S]
        before = self.ticks[-len(recent) - 1:][:1] if len(self.ticks) > len(recent) else []
        self.ticks = before + recent
        if not recent or now - recent[-1][0] > self.STOP_S:
            return None
        # A tick is the way since the one before it, so the time they took starts
        # at the last tick outside the window. Without one the motion is new.
        span = self.WINDOW_S
        if before and recent[0][0] - before[0][0] <= self.STOP_S:
            span = max(recent[-1][0] - before[0][0], self.WINDOW_S / 2)
        return sum(d for _, d in recent), sum(abs(d) for _, d in recent) / span

    def datagrams(self, now, dur_ms=150):
        """The report fields to (re)send now, or [] when nothing changed."""
        motion = self.motion(now)
        if motion is None:
            if not self.moving:
                return []
            self.moving = False
            return [f"0x{self.period_off:02x}:0:0:lvl",
                    f"0x{self.period_off + 1:02x}:0:0:lvl"]
        self.moving = True
        net, rate = motion
        period = int(round(self.nominal_period * self.nominal_tps / max(rate, 1e-3)))
        period = max(1, min(0xFFFE, period))
        self.last_rate, self.last_period = rate, period
        bits = self.mov_mask | (self.fwd_mask if net >= 0 else 0)
        return [f"0x{self.pos_off:02x}:{self.count >> 8}:0:lvl",
                f"0x{self.pos_off + 1:02x}:{self.count & 0xFF}:0:lvl",
                f"0x{self.period_off:02x}:{period >> 8}:0:lvl",
                f"0x{self.period_off + 1:02x}:{period & 0xFF}:0:lvl",
                f"0x{self.bits_off:02x}:{bits}:{dur_ms}:or"]


class LevelAction(Action):
    """An analogue field: one whole report byte, assigned and held.

    The panel decoder reads two bytes as values rather than bits and hands
    them to their setters zero-extended -- byte 0x02 is the release/start pot
    and byte 0x04 the tempo slider. A key op cannot carry either: "or" only
    ever sets bits and then expires, so it can neither lower a value nor hold
    a midpoint. The machine's `lvl` op assigns the byte and keeps it.

    MIDI gives 7 bits and the field is 8, so the value is doubled. Whether the
    firmware's usable range really is the full 0..254 is not established --
    what IS established is which byte carries it and that the byte arrives as
    a value.
    """

    def __init__(self, name, off, status, full_scale=254):
        super().__init__(name, status)
        self.off = off
        self.full_scale = full_scale

    def datagram(self, value=0, dur_ms=0):
        scaled = int(round(max(0, min(127, value)) * self.full_scale / 127))
        return f"0x{self.off:02x}:{scaled}:0:lvl"

    def at(self, share):
        """The byte at `share` (0-1) of its travel."""
        return self.datagram(share * 127)


class WordLevel(Action):
    """An older player's tempo slider: a 16-bit word, high byte first, which its
    firmware reads against the centre in the word after it. `invert` is for a
    player whose word runs the other way round."""

    CENTRE = 0x8000

    def __init__(self, name, off, status, invert=False):
        super().__init__(name, status)
        self.off = off
        self.invert = invert

    def datagram(self, value=64, dur_ms=0):
        # MIDI's middle is 64 and not 63.5, and it is 0 %.
        value = max(0, min(127, value))
        return self.at(value / 128 if value <= 64 else 0.5 + (value - 64) / 126)

    def at(self, share):
        """The word at `share` (0-1) of its travel, with the centre."""
        word = min(0xFFFF, round((1 - share if self.invert else share) * 0x10000))
        return "\n".join(f"0x{self.off + n:02x}:{byte}:0:lvl" for n, byte in enumerate(
            (word << 16 | self.CENTRE).to_bytes(4, "big")))


class DeckJog(JogAction):
    """The jog of a player whose face says where its report has it (`counter`,
    the arguments of Platter at the app's own tick)."""

    def __init__(self, name, status, counter):
        super().__init__(name, status)
        self.counter = counter
        self.pulses_per_turn = counter.get("counts_per_rev") or (
            counter.get("pulses_per_tick", 48) * counter.get("nominal_tps", 160.0) / Platter.NOMINAL_TURNS_S)

    def platter(self, nominal_tps=160.0, pulses_per_tick=48):
        """The controller's ticks on this player's counter: a turn is a turn."""
        own = {k: v for k, v in self.counter.items() if k not in ("nominal_tps", "pulses_per_tick", "counts_per_rev")}
        ticks = nominal_tps / Platter.NOMINAL_TURNS_S
        return Platter(nominal_tps, self.pulses_per_turn / ticks, **own)


class TouchTapAction(Action):
    """A tap on the deck's touch screen at one pixel, for a pad or button.

    The panel key socket also carries the touch screen (cdj_panelkeys.h:
    `<x>:<y>:<ms>:tap`, x 0..799, y 0..479). x goes out in hex because the
    relay's line format wants the first field as 0x..; the machine reads it
    with %i, which takes either. The pixel comes from the mapping entry:
    {"action": "touch_tap", "x": 400, "y": 240}.
    """

    def __init__(self, name, status, x=400, y=240):
        super().__init__(name, status)
        self.x = max(0, min(799, int(x)))
        self.y = max(0, min(479, int(y)))

    def datagram(self, value=1, dur_ms=150):
        return f"0x{self.x:x}:{self.y}:{max(int(dur_ms), 1)}:tap"


class TouchKeyAction(TouchTapAction):
    """A key the player draws on its touch screen: a finger on that pixel for
    as long as the control is held."""

    def hold_datagram(self):
        return f"0x{self.x:x}:{self.y}:1:touch"

    def release_datagram(self):
        return f"0x{self.x:x}:{self.y}:0:touch"


class UnboundAction(Action):
    """A DJ-202 control with no known CDJ target. Kept so the map is honest."""

    def __init__(self, name):
        super().__init__(name, UNBOUND)


# A Linux player has no CDJ panel report: its player reads frames from its
# sub-microcontrollers, and its actions name fields in them. The virtual
# machine's panel port (linux/standin/kinds/framelink.c) applies one line per
# change to the frame the player reads next:
#
#     <tag> <field>:<val>:<op>        e.g.  az1 e2:0x02:hold
#
# The tag's last digit is the deck (1 left, 2 right). A field is a letter and
# a byte offset; the player's panel row in its family's standins.tbl says which
# MCU each letter is and where each deck's bytes start in it. Ops: hold/rel set
# and clear the bits of val, w8 assigns a byte, add8 adds to one (stopping at 0
# and 0xff), w10 a 10-bit field (low byte, then two high bits), w16 a
# little-endian word, add16 adds to one, add16be adds to a big-endian one,
# f<mask> writes val into the bits of the mask (f0x30) and leaves the rest of
# the byte.
# players/<model>/actions.py holds a player's fields as instances of these.

class FrameKey(Action):
    """A front-panel button: its bit is set while held."""

    def __init__(self, name, field, mask, status):
        super().__init__(name, status)
        self.field = field
        self.mask = mask

    def hold_datagram(self):
        return f"{self.field}:0x{self.mask:02x}:hold"

    def release_datagram(self):
        return f"{self.field}:0x{self.mask:02x}:rel"


class FramePad(Action):
    """A performance pad read from two 16-bit sensor words of the panel frame:
    the player sees a pad only when both read over their threshold, so a
    press writes both and a release zeroes both."""

    def __init__(self, name, first, second, press, status, op="w16"):
        super().__init__(name, status)
        self.field = first
        self.second = second
        self.press = press
        self.op = op

    def hold_datagram(self):
        return f"{self.field}:{self.press[0]}:{self.op}\n{self.second}:{self.press[1]}:{self.op}"

    def release_datagram(self):
        return f"{self.field}:0:{self.op}\n{self.second}:0:{self.op}"


def frame_bits(field, names):
    """The keys on a frame byte's bits, bit 0 first: each entry is (name, status),
    or None / a nameless entry for a bit nothing reads."""
    return [FrameKey(entry[0], field, 1 << bit, entry[1])
            for bit, entry in enumerate(names) if entry and entry[0]]


def pad_rgb(frame, off):
    """The (r, g, b) the three lamp bytes at `off` hold, black off the frame."""
    return tuple(frame[off:off + 3]) if off + 3 <= len(frame) else (0, 0, 0)


class FrameEncoder(Action):
    """A rotary encoder: a 16-bit counter the player differences between frames.

    The first frame after the player starts only sets the reference, so every
    detent sent after that moves it. `big_endian` is for a counter the MCU
    reads most significant byte first.
    """

    def __init__(self, name, field, status, big_endian=False):
        super().__init__(name, status)
        self.field = field
        self.op = "add16be" if big_endian else "add16"

    def datagram(self, value=1, dur_ms=0):
        return f"{self.field}:{int(value)}:{self.op}"


class FrameByte(Action):
    """A fader or knob whose reading the player takes from one byte (the top
    eight bits of a 10-bit reading, say): MIDI's 7 bits over the byte's 8.
    `invert` as FrameSlider has it."""

    def __init__(self, name, field, status, invert=False):
        super().__init__(name, status)
        self.field = field
        self.invert = invert

    def datagram(self, value=64, dur_ms=0):
        value = max(0, min(127, value))
        return self.at((127 - value if self.invert else value) / 127)

    def at(self, share):
        """The byte at `share` (0-1) of its travel, at the byte's own resolution."""
        return f"{self.field}:{round(share * 0xFF)}:w8"

    def step(self, delta):
        """The byte moved by `delta`, held at its ends."""
        return f"{self.field}:{int(delta)}:add8"


class FrameField(Action):
    """A selector or slide switch in bits `hi`..`lo` of a byte shared with
    other controls, with `positions` stops: the stop k of a control that calls
    at(k / (positions - 1)) writes k and leaves the byte's other bits, or
    `values`[k], for a switch whose printed order is not the order of its
    readings. `stops` names them, for a mapping that puts the switch on one."""

    def __init__(self, name, field, status, hi, lo, positions, values=None, stops=()):
        super().__init__(name, status)
        self.field = field
        self.mask = (1 << hi + 1) - (1 << lo)
        self.positions = positions
        self.values = values or range(positions)
        self.stops = stops

    def datagram(self, value=0, dur_ms=0):
        value = self.values[max(0, min(self.positions - 1, int(value)))]
        return f"{self.field}:{value}:f0x{self.mask:02x}"

    def at(self, share):
        """The stop nearest `share` (0-1) of the switch's travel."""
        return self.datagram(round(share * (self.positions - 1)))


class FrameSlider(Action):
    """A 10-bit reading, such as a tempo slider: MIDI's 7 bits spread over the
    10, and `invert` turns the slider round for a controller whose minus end
    sends 127."""

    def __init__(self, name, field, status, invert=False):
        super().__init__(name, status)
        self.field = field
        self.invert = invert

    def datagram(self, value=64, dur_ms=0):
        value = max(0, min(127, value))
        if self.invert:
            value = 127 - value
        return self.at(value / 127)

    def at(self, share):
        """The reading at `share` (0-1) of the slider's travel, all 10 bits of it."""
        return f"{self.field}:{round(share * 0x3FF)}:w10"


class FrameStrip(Action):
    """A touch strip: where the finger is along it, 0 to `full` in one byte,
    and a bit, `touch` (field, mask), set while it is there. MIDI's 7 bits
    are the place only, and a note bound to the strip is the finger."""

    def __init__(self, name, field, touch, status, full=0x7F):
        super().__init__(name, status)
        self.field = field
        self.touch = touch
        self.full = full

    def datagram(self, value=64, dur_ms=0):
        return self.at(max(0, min(127, value)) / 127)

    def at(self, share):
        """The place at `share` (0-1) of the strip."""
        return f"{self.field}:{round(share * self.full)}:w8"

    def hold_datagram(self):
        return f"{self.touch[0]}:0x{self.touch[1]:02x}:hold"

    def release_datagram(self):
        return f"{self.touch[0]}:0x{self.touch[1]:02x}:rel"


class FramePlatter(Platter):
    """One deck's jog as a position counter (u16 at `position`, `counts_per_turn`
    a turn), a pulse period (u16 at `period`; `nominal_period` is the platter at
    33 1/3 rpm and `stopped` none turning) and a direction bit (`direction`,
    (field, mask), set = forward, or set = reverse with `set_is_reverse`), and
    where the player reads one, a touch bit (`touch`, (field, mask), set while a
    hand is on the top plate). `big_endian` words are high byte first. The
    controller reports ticks, so the tick rate `nominal_tps` counts as 33 1/3
    rpm and each tick moves the counter by the matching share of a turn.
    """

    def __init__(self, nominal_tps, position, period, direction, counts_per_turn, nominal_period, stopped=0xFFFF,
                 set_is_reverse=False, touch=None, big_endian=False):
        super().__init__(nominal_tps)
        self.word = "w16be" if big_endian else "w16"
        self.touch_key = FrameKey("jog_touch", *touch, CONFIRMED) if touch else None
        self.position_field, self.period_field = position, period
        self.direction_field, self.forward = direction
        self.nominal_period = nominal_period
        self.stopped = stopped
        self.set_is_reverse = set_is_reverse
        self.position = 0.0
        self.counts_per_tick = counts_per_turn * self.NOMINAL_TURNS_S / nominal_tps

    def tick(self, delta, now):
        self.position += delta * self.counts_per_tick
        self.ticks.append((now, delta))

    def direction(self, forward):
        """The direction bit's datagram for turning forward or back."""
        op = "hold" if forward != self.set_is_reverse else "rel"
        return f"{self.direction_field}:0x{self.forward:02x}:{op}"

    def datagrams(self, now, dur_ms=0):
        motion = self.motion(now)
        if motion is None:
            if not self.moving:
                return []
            self.moving = False
            return [f"{self.period_field}:{self.stopped}:{self.word}", self.direction(True)]
        self.moving = True
        net, rate = motion
        period = int(round(self.nominal_period * self.nominal_tps / max(rate, 1e-3)))
        period = max(1, min(self.stopped - 1, period))
        self.last_rate, self.last_period = rate, period
        return [f"{self.position_field}:{int(self.position) & 0xFFFF}:{self.word}",
                f"{self.period_field}:{period}:{self.word}",
                self.direction(net >= 0)]


class FrameJog(JogAction):
    """The platter of a FramePlatter layout (its keyword arguments)."""

    def __init__(self, name, status, **layout):
        super().__init__(name, status)
        self.layout = layout

    def platter(self, nominal_tps=160.0, pulses_per_tick=48):
        return FramePlatter(nominal_tps, **self.layout)

    def nudge(self, direction, tick_ms, hard=False):
        """The platter turned by hand at 33 1/3 rpm (twice that `hard`), -1
        back or 1 forward: the datagrams of one tick of `tick_ms`, and those
        that stop it."""
        lay = self.layout
        platter = self.platter()
        speed = 2 if hard else 1
        step = round(lay["counts_per_turn"] * FramePlatter.NOMINAL_TURNS_S * tick_ms / 1000) * speed
        add = platter.word.replace("w16", "add16")
        return ([f"{lay['position']}:{step * direction}:{add}",
                 f"{lay['period']}:{round(lay['nominal_period'] / speed)}:{platter.word}",
                 platter.direction(direction > 0)],
                [f"{lay['period']}:0xffff:{platter.word}", platter.direction(True)])


def share_of(action, datagram, stops=0):
    """The share (0-1) of its travel, or the nearest of its `stops`, that
    `action` sends `datagram` for, or None when that is another field's."""
    def parts(sent):
        field, _, rest = sent.partition(":")
        value, _, op = rest.partition(":")
        return (field, op), value

    place, value = parts(datagram)
    if parts(action.at(0))[0] != place:
        return None
    last = (stops or 256) - 1
    return min(range(last + 1), key=lambda k: abs(int(parts(action.at(k / last))[1]) - int(value, 0))) / last


def player_face(model):
    """The player's face, its face.json."""
    with open(os.path.join(units.folder(model), "face.json"), encoding="utf-8") as f:
        return json.load(f)


def _module(model):
    """The model's own actions.py, or None for a model without one."""
    if not model or not os.path.isfile(os.path.join(units.folder(model), "actions.py")):
        return None
    return importlib.import_module(units.package(model) + ".actions")


def player_actions(model):
    """The action module of a player without the CDJ panel report, its
    players/<model>/actions.py with ACTIONS of its own, or None for a CDJ."""
    module = _module(model)
    return module if hasattr(module, "ACTIONS") else None


def actions_of(model):
    """What a model can be told, by name: a Linux player's or mixer's own
    ACTIONS, a one-deck player's from its face, else the CDJ-2000NXS2's."""
    module = _module(model)
    if hasattr(module, "ACTIONS"):
        return module.ACTIONS
    return face_actions(model) or ACTIONS


# What the key of an action is called on the faces of the one-deck players. Each
# face.json has where its player's panel report holds that key, which is not the
# CDJ-2000NXS2's place on most of them. A DIRECTION lever is REV while its key is
# held, as the push button of the later ones.
FACE_KEYS = {
    "play_pause": ("PLAY/PAUSE",), "cue": ("CUE",),
    "loop_in": ("LOOP IN",), "loop_out": ("LOOP OUT",), "reloop_exit": ("RELOOP/EXIT", "RELOOP / EXIT"),
    "four_beat_loop": ("4-BEAT LOOP", "AUTO BEAT LOOP 4", "LOOP CUTTER"), "one_beat_loop": ("AUTO BEAT LOOP 1",),
    "two_beat_loop": ("AUTO BEAT LOOP 2",), "eight_beat_loop": ("AUTO BEAT LOOP 8",),
    "beat_select": ("BEAT SELECT",), "loop_divide_left": ("LOOP DIVIDE LEFT",),
    "loop_divide_right": ("LOOP DIVIDE RIGHT",), "loop_mode": ("LOOP MODE",),
    **{"beat_divide_" + n.replace("/", "_"): ("BEAT DIVIDE " + n,) for n in ("3/4", "1/3", "1/2", "1/4", "1/8")},
    "rotary_push": ("ROTARY PUSH",), "browse": ("BROWSE",), "taglist": ("TAG LIST",), "playlist": ("PLAYLIST",),
    "information": ("INFO",), "back": ("BACK",), "tagtrack": ("TAG TRACK",),
    "menu_utility": ("MENU", "DISPLAY / UTILITY", "TEXT MODE / UTILITY"),
    "track_filter": ("TRACK FILTER", "TRACK FILTER EDIT"), "shortcut": ("SHORTCUT", "SHORT CUT"),
    "slip_mode": ("SLIP",), "direction_rev": ("DIRECTION REV", "DIRECTION"), "slip_reverse": ("SLIP REV",),
    "track_rev": ("TRACK -",), "track_fwd": ("TRACK +",), "scan_rev": ("SEARCH -",), "scan_fwd": ("SEARCH +",),
    "dev_rekordbox": ("REKORDBOX", "PC", "COMPUTER"), "dev_link": ("LINK",), "dev_usb": ("USB",),
    "dev_sd": ("SD",), "dev_disc": ("DISC",), "usb_stop": ("USB STOP", "STOP"), "eject": ("DISC EJECT",),
    "time_a_cue": ("TIME MODE", "TIME MODE / AUTO CUE", "TIME MODE/AUTO CUE"), "quantize": ("QUANTIZE",), "bpm_lock": ("BPM LOCK",),
    "jog_mode": ("JOG MODE", "JOG MODE VINYL", "VINYL MODE", "VINYL"), "sync": ("SYNC",), "master": ("MASTER",),
    "tempo_range": ("TEMPO RANGE",), "master_tempo": ("MASTER TEMPO",), "tempo_reset": ("TEMPO RESET",),
    "hot_cue_a": ("HOT CUE A",), "hot_cue_b": ("HOT CUE B",), "hot_cue_c": ("HOT CUE C",),
    "hot_cue_d": ("HOT CUE D",), "rec_mode": ("HOT CUE REC", "CALL DELETE"), "hot_cue_bank_1": ("BANK -",), "hot_cue_bank_2": ("BANK +",), "unlock": ("UNLOCK/LOCK",),
    "call_rev": ("CALL 1/2X", "CALL PREV"), "call_fwd": ("CALL 2X", "CALL NEXT", "CALL"),
    "delete": ("DELETE",), "memory": ("MEMORY",),
    "effect_jet": ("JET / BUBBLE",), "effect_roll": ("ROLL / TRANS",), "effect_wah": ("WAH",), "effect_hold": ("HOLD",),
}


@functools.lru_cache(maxsize=None)
def face_actions(model):
    """The actions of a one-deck player, from its face: the keys it has, its
    rotary, its jog and its tempo slider, each where the player's own report
    holds it, and the keys its touch screen always shows ("touch": "keys"). A
    key the face only draws is not among them; None for a model without such a
    face, or whose face names the actions of this table."""
    try:
        face = player_face(model)
    except (FileNotFoundError, TypeError):
        return None
    if "keys" not in face or any("action" in key for key in face["keys"]):
        return None
    names = {called: action for action, keys in FACE_KEYS.items() for called in keys}
    out = {}
    for key in face["keys"]:
        if key["name"] in names and "off" in key:
            name = names[key["name"]]
            out[name] = KeyAction(name, int(key["off"], 16), key["mask"], CONFIRMED)
    for called, at in (face.get("touch") or {}).get("keys", {}).items():
        out[names[called]] = TouchKeyAction(names[called], CONFIRMED, *at)
    if "turn_off" in face.get("rotary", {}):
        out["select_turn"] = RotaryAction("select_turn", int(face["rotary"]["turn_off"], 16), CONFIRMED)
    counter = face.get("jog", {}).get("counter")
    if counter:
        jog = out["jog"] = DeckJog("jog", CONFIRMED, counter)
        out["jog_touch"] = jog.platter().touch_key
    slider = face.get("slider", {})
    if "report" in slider:
        out["tempo"] = WordLevel("tempo", int(slider["report"], 16), CONFIRMED, slider.get("invert", False))
    elif slider:
        out["tempo"] = ACTIONS["tempo"]
    return out


def lamps_of(model):
    """The lamps a model tells of, by role: (byte, mask) of its panel frame."""
    return getattr(_module(model), "LAMPS", LAMPS)


# The CDJ's lamps, by role: pnl byte, mask. A lamp is lit while any masked bit is set. A role mapped in
# the mapping but missing here stays dark.
#
# The jog ring (JOGILM_W / JOGILM_R on the schematic) is two 2-bit levels in
# byte 2: bits 3:2 from slot 0x0B54C09C, bits 1:0 from 0x0B54C0A0 (getters
# 0x084DC640 / 0x084DC64A, packed at 0x0844F990). FUN_084DC768 sets them from
# the JOG BRIGHTNESS setting (*0x0A35F6E0). Bits 3:2 read 3 whenever a deck is
# up and flash on SLIP (the SLIP FLASHING setting); bits 1:0 have never been
# seen lit, so which field is white and which red is by behaviour. The
# headphone CUE LED has one colour, so it shows the ring lit at any level.
LAMPS = {
    "play": (0x00, 0x01),
    "cue": (0x00, 0x02),
    "slip": (0x00, 0x80),           # on at the 1st SLIP press, off at the 2nd
    "master_tempo": (0x01, 0x04),   # on at the 1st MT press, off at the 2nd
    "ring": (0x02, 0x0F),
    "source_sd": (0x03, 0x02),      # dev_sd
    "source_link": (0x03, 0x20),    # dev_link
    "source_pc": (0x03, 0x80),      # dev_rekordbox
    "source_usb": (0x03, 0x08),     # dev_usb; blinks once a track from the stick is loaded
    "source_disc": (0x04, 0x80),    # dev_disc
    "sync": (0x04, 0x08),
    "master": (0x04, 0x02),
    "loop_in": (0x00, 0x10),        # this and the next blink in a loop
    "loop_out": (0x00, 0x20),
    "reloop": (0x00, 0x40),
    "rev": (0x00, 0x04),
    "vinyl": (0x01, 0x02),          # the jog mode, one of these two
    "cdj": (0x01, 0x01),
    "quantize": (0x02, 0x80),
    "hot_cue_bank_1": (0x01, 0x80),
    "hot_cue_bank_2": (0x01, 0x40),
    "tempo_reset": (0x02, 0x10),
    "eject": (0x02, 0x20),          # lit with a disc in, blinks while one loads
    "browse": (0x05, 0x80),
    "tag_list": (0x05, 0x20),
    "info": (0x05, 0x08),
    "menu": (0x05, 0x02),
    "usb_indicator": (0x16, 0xFCFCFC),  # any of the three above the grey
}
# usb_indicator is the light of the port, not the source key's (source_usb).

# The CDJ's lamps MAIN mixes a colour for: the first of their three bytes (red,
# green, blue) in the panel frame and what one holds at full brightness. MAIN
# scales its colour table to these; an empty pad or port is its grey, a tenth.
LAMP_COLOURS = {"sd_indicator": (0x13, 30), "usb_indicator": (0x16, 40),
                **{f"hot_cue_{pad}": (0x19 + 3 * i, 40) for i, pad in enumerate("abcd")}}


def lamp_colour(frame, off, full):
    """The colour, 0-255 a channel, the panel `frame` lights such a lamp in, or
    None while it is unlit."""
    rgb = pad_rgb(frame, off) if frame else (0, 0, 0)
    return tuple(min(255, v * 255 // full) for v in rgb) if max(rgb) * 10 > full else None


def dim_levels(lamps, *without):
    """DIM_LAMPS for the `lamps` of two-bit levels whose upper bit is lit: the
    lower one alone is dim. `without`: the roles that are one bit."""
    return {role: (byte, mask >> 1) for role, (byte, mask) in lamps.items() if role not in without}


# The CDJ's lamps with a dim level: MAIN sends these as two bits, 3 lit and 1 dim.
DIM_LAMPS = dim_levels({role: LAMPS[role] for role in (
    "source_sd", "source_usb", "source_link", "source_pc", "source_disc", "browse", "tag_list", "info", "menu",
    "sync", "master")})


# A Linux player's keyboard: the guest's stand-in reads the virtual machine's
# keyboard and sends each key's datagrams to the panel as the bridge's would,
# so the plain window and the app's VNC view both play the deck. Rows are
# (key, deck, action[, value]): deck 1 is the left one (or the only one), 2
# the right, and a value is an encoder's detents, a level's 0-127 or a Step of
# a level's byte. A player takes the rows whose action it has.


class Step(int):
    """A key row's value that moves a level by this much of its byte, rather
    than setting it."""


# A tenth of a level's travel.
FADER_STEP = 26
#
# One deck: the CDJ keyboard table (docs/using-the-deck.md#keyboard).
KEYS = [
    ("SPACE", 1, "play_pause"), ("C", 1, "cue"),
    ("UP", 1, "select_turn", -1), ("DOWN", 1, "select_turn", 1),
    ("PAGEUP", 1, "select_turn", -10), ("PAGEDOWN", 1, "select_turn", 10),
    ("ENTER", 1, "rotary_push"), ("RIGHT", 1, "rotary_push"),
    ("ESC", 1, "back"), ("LEFT", 1, "back"), ("BACKSPACE", 1, "back"),
    ("COMMA", 1, "track_rev"), ("DOT", 1, "track_fwd"),
    ("LEFTBRACE", 1, "scan_rev"), ("RIGHTBRACE", 1, "scan_fwd"),
    ("MINUS", 1, "jog", -1), ("EQUAL", 1, "jog", 1),
    ("Q", 1, "loop_in"), ("W", 1, "loop_out"), ("E", 1, "reloop_exit"),
    ("B", 1, "browse"), ("M", 1, "menu_utility"), ("U", 1, "source"), ("T", 1, "taglist"),
    ("S", 1, "sync"), ("A", 1, "master"), ("K", 1, "master_tempo"), ("P", 1, "tempo_range"),
    ("V", 1, "slip_mode"), ("J", 1, "jog_mode"),
]


def _deck_hand(deck, cue, play, sync, master, nudge, track, loop, slip):
    """One deck's keys under one hand, each pair or row of keys left to right."""
    return [(cue, deck, "cue"), (play, deck, "play_pause"), (sync, deck, "sync"),
            (master, deck, "master"), (slip, deck, "slip_mode"),
            (nudge[0], deck, "jog", -1), (nudge[1], deck, "jog", 1),
            (track[0], deck, "track_rev"), (track[1], deck, "track_fwd"),
            (loop[0], deck, "loop_in"), (loop[1], deck, "loop_out"), (loop[2], deck, "reloop_exit")]


# Two decks in one window (an all-in-one): one Space cannot say which deck, so
# each side's deck has a hand of its own and both play at once. The browse
# keys are the CDJ table's; 1-4 LOAD decks 1-4, F1-F4 select decks 1-4 on a
# four-deck player's sides (1 and 3 left, 2 and 4 right), 5/6/7 put the
# crossfader left, centre and right, T/G and Y/N move channel faders 1 and 2
# up and down, and Tab is TIME MODE, which held turns AUTO CUE on or off.
TWO_DECK_KEYS = [
    *_deck_hand(1, "Z", "X", "C", "V", ("A", "S"), ("D", "F"), ("Q", "W", "E"), "R"),
    *_deck_hand(2, "COMMA", "DOT", "SLASH", "M", ("K", "L"), ("H", "J"), ("U", "I", "O"), "P"),
    ("UP", 1, "select_turn", -1), ("DOWN", 1, "select_turn", 1),
    ("PAGEUP", 1, "select_turn", -10), ("PAGEDOWN", 1, "select_turn", 10),
    ("ENTER", 1, "rotary_push"), ("RIGHT", 1, "rotary_push"),
    ("ESC", 1, "back"), ("LEFT", 1, "back"), ("BACKSPACE", 1, "back"), ("B", 1, "browse"),
    # The XDJ-RX3's BROWSE shows nothing until SOURCE has picked a medium.
    ("0", 1, "source"),
    ("1", 1, "load_1"), ("2", 1, "load_2"), ("3", 1, "load_3"), ("4", 1, "load_4"),
    ("F1", 1, "deck_select"), ("F3", 1, "deck_select_3_4"),
    ("F2", 2, "deck_select"), ("F4", 2, "deck_select_3_4"),
    ("5", 1, "crossfader", 0), ("6", 1, "crossfader", 64), ("7", 1, "crossfader", 127),
    ("T", 1, "ch1_fader", Step(FADER_STEP)), ("G", 1, "ch1_fader", Step(-FADER_STEP)),
    ("Y", 1, "ch2_fader", Step(FADER_STEP)), ("N", 1, "ch2_fader", Step(-FADER_STEP)),
    ("TAB", 1, "time_mode"),
]

# Linux input key codes (linux/input-event-codes.h).
KEY_CODES = {"ESC": 1, **{str(n): n + 1 for n in range(1, 10)}, "0": 11, "MINUS": 12, "EQUAL": 13,
             "BACKSPACE": 14, "TAB": 15, **{c: 16 + i for i, c in enumerate("QWERTYUIOP")},
             "LEFTBRACE": 26, "RIGHTBRACE": 27, "ENTER": 28, **{c: 30 + i for i, c in enumerate("ASDFGHJKL")},
             **{c: 44 + i for i, c in enumerate("ZXCVBNM")}, "COMMA": 51, "DOT": 52, "SLASH": 53,
             "SPACE": 57, **{f"F{n}": 58 + n for n in range(1, 11)},
             "UP": 103, "PAGEUP": 104, "LEFT": 105, "RIGHT": 106, "DOWN": 108, "PAGEDOWN": 109}

# A held nudge key turns the platter one tick this often.
NUDGE_TICK_MS = 40


def _key_datagrams(action, value):
    """(when, key prefix, datagram) of one key: `down` on the press and the
    key's repeats, `up` on the release, `held` on the press and every
    NUDGE_TICK_MS while it is held; a `shift+` key is the one with Shift down."""
    if isinstance(action, FrameKey):
        return [("down", "", action.hold_datagram()), ("up", "", action.release_datagram())]
    if isinstance(action, FrameByte) and isinstance(value, Step):
        return [("down", "", action.step(value))]
    if isinstance(action, (FrameEncoder, FrameByte)):
        return [("down", "", action.datagram(value))]
    if isinstance(action, FrameJog):
        out = []
        for prefix, hard in (("", False), ("shift+", True)):
            held, stop = action.nudge(value, NUDGE_TICK_MS, hard)
            out += [("held", prefix, d) for d in held] + [("up", prefix, d) for d in stop]
        return out
    return []


def key_table(model):
    """The stand-in's key table for a Linux player, one line per datagram,
    "<[shift+]code> <down|up|held> <tag><deck> <datagram>": its actions module's
    KEYS rows (KEYS by default) whose action it has. Empty for a CDJ."""
    player = player_actions(model)
    if not player:
        return ""
    lines = []
    for key, deck, name, *value in getattr(player, "KEYS", KEYS):
        action = player.ACTIONS.get(name)
        if action:
            lines += [f"{prefix}{KEY_CODES[key]} {when} kb{deck} {datagram}"
                      for when, prefix, datagram in _key_datagrams(action, value[0] if value else None)]
    return "".join(line + "\n" for line in lines)


# Key bits and names come from the firmware: the service console's key table
# at 0x0809137C, inject_key's jump table at 0x08201316 and the panel decoder at
# 0x0844D400. The names are the firmware's, not the panel silkscreen's; e.g.
# 0x12:0x10 is ScanRev and the real Cue is 0x10:0x02.
ACTIONS = {a.name: a for a in [
    RotaryAction("select_turn", 0x0E, CONFIRMED),

    KeyAction("play_pause", 0x10, 0x01, PARTIAL),
    KeyAction("cue", 0x10, 0x02, CONFIRMED),
    KeyAction("reloop_exit", 0x10, 0x04, CONFIRMED),
    KeyAction("loop_out", 0x10, 0x08, CONFIRMED),
    KeyAction("loop_in", 0x10, 0x10, CONFIRMED),

    KeyAction("rotary_push", 0x11, 0x01, CONFIRMED),
    KeyAction("slip_mode", 0x11, 0x02, CONFIRMED),
    KeyAction("direction_rev", 0x11, 0x04, CONFIRMED),
    KeyAction("slip_reverse", 0x11, 0x08, CONFIRMED),

    KeyAction("track_rev", 0x12, 0x04, CONFIRMED),
    KeyAction("track_fwd", 0x12, 0x08, CONFIRMED),
    KeyAction("scan_rev", 0x12, 0x10, CONFIRMED),
    KeyAction("scan_fwd", 0x12, 0x20, CONFIRMED),

    KeyAction("dev_usb", 0x13, 0x04, CONFIRMED),
    # USB STOP is not in the report: it pulls port H bit 4 (0xA405012E) low,
    # and the board takes it on the key socket past the report's end
    # (CDJ_PNL_LINK_PINS).
    KeyAction("usb_stop", 0x100, 0x01, CONFIRMED),

    # HotCueBank2 and HotCueBank1 in the key-state dump at 0x0844B434.
    KeyAction("hot_cue_bank_2", 0x11, 0x10, CONFIRMED),
    KeyAction("hot_cue_bank_1", 0x11, 0x20, CONFIRMED),
    KeyAction("track_filter", 0x11, 0x40, CONFIRMED),
    KeyAction("shortcut", 0x11, 0x80, CONFIRMED),
    KeyAction("quantize", 0x12, 0x01, CONFIRMED),

    KeyAction("browse", 0x14, 0x01, CONFIRMED),
    KeyAction("taglist", 0x14, 0x02, CONFIRMED),
    KeyAction("information", 0x14, 0x04, CONFIRMED),
    KeyAction("menu_utility", 0x14, 0x08, CONFIRMED),
    KeyAction("back", 0x14, 0x10, CONFIRMED),
    KeyAction("tagtrack", 0x14, 0x20, CONFIRMED),

    KeyAction("sync", 0x15, 0x02, CONFIRMED),
    KeyAction("tempo_range", 0x15, 0x08, CONFIRMED),
    KeyAction("master_tempo", 0x15, 0x10, CONFIRMED),
    # Jog mode (VINYL/CDJ): report 0x15 bit 0x01, read at 0x0844D968 into the
    # setter 0x084E16E0 (JogModeVinyl). Only in VINYL mode does a touched
    # platter hold/scratch; in CDJ mode the top bends like the rim.
    KeyAction("jog_mode", 0x15, 0x01, PARTIAL),

    KeyAction("memory", 0x0C, 0x08, CONFIRMED),

    # The jog, as its three separate bits, for anything that wants them raw.
    KeyAction("jog_touch", 0x0F, 0x20, CONFIRMED),
    KeyAction("jog_round_fwd", 0x0F, 0x40, CONFIRMED),
    KeyAction("jog_mov", 0x0F, 0x80, CONFIRMED),

    # ...and as one thing a platter can be bound to.
    JogAction("jog", CONFIRMED),

    # The two analogue pots, from the decoder's value-read sites. The tempo
    # slider field moves a real word (setter TempoSliderMax), but the tempo
    # readout has not been seen to follow it. The tempo keys do work:
    # TempoRange 0x15:0x08 cycles the range badge, MasterTempo 0x15:0x10
    # lights the MT badge.
    LevelAction("tempo", 0x04, PARTIAL),
    # VINYL SPEED ADJUST: at 255 the deck runs on for 5 s after PAUSE, and
    # takes 3 s to come up to speed after PLAY.
    LevelAction("touch_brake", 0x02, CONFIRMED),
    LevelAction("release_start", 0x1C, CONFIRMED),

    # The rest of the panel decoder (0x0844D400), named after the firmware's
    # key table. Decoded, not verified on a running deck. The NXS2 decodes
    # keys the firmware itself marks "(2000 only)" anyway.
    KeyAction("sd_door_open", 0x10, 0x40, DECODED),
    # The CALL/DELETE key between the BANK keys: HotCueDelete in the key-state
    # dump at 0x0844B434, and the CDJ-2000's REC MODE bit.
    KeyAction("rec_mode", 0x12, 0x02, CONFIRMED),
    KeyAction("dev_rekordbox", 0x13, 0x01, DECODED),
    KeyAction("dev_link", 0x13, 0x02, DECODED),
    KeyAction("dev_sd", 0x13, 0x08, DECODED),
    KeyAction("dev_disc", 0x13, 0x10, DECODED),
    KeyAction("time_a_cue", 0x13, 0x20, DECODED),
    KeyAction("master", 0x15, 0x04, DECODED),
    KeyAction("tempo_reset", 0x15, 0x20, DECODED),
    # The decoder hands this same bit to LoopCut on another branch.
    KeyAction("call_rev", 0x0C, 0x01, DECODED),
    # The decoder hands this same bit to LoopDouble on another branch.
    KeyAction("call_fwd", 0x0C, 0x02, DECODED),
    KeyAction("delete", 0x0C, 0x04, DECODED),
    KeyAction("eject", 0x0C, 0x10, DECODED),
    KeyAction("four_beat_loop", 0x1A, 0x80, DECODED),
    # The four pads: the decoder's only tests of 0x1A below 0x80, each calling
    # the HotCue setter 0x084E1974 with its pad index. The bits run backwards:
    # the decoder 0x0844D690 takes the pad for 0x01/0x02/0x04/0x08 from the
    # table at 0xA80EA828 as 4/3/2/1, and 0x08 recalled a stick's hot cue A.
    # Each pad sets a cue on an empty slot and recalls a set one. The firmware
    # also names HotCue E-H, which no decoder bit reaches.
    KeyAction("hot_cue_a", 0x1A, 0x08, CONFIRMED),
    KeyAction("hot_cue_b", 0x1A, 0x04, CONFIRMED),
    KeyAction("hot_cue_c", 0x1A, 0x02, CONFIRMED),
    KeyAction("hot_cue_d", 0x1A, 0x01, CONFIRMED),

    # The touch screen, one pixel per binding (see TouchTapAction).
    TouchTapAction("touch_tap", PARTIAL),

    # Named by the firmware, with no known report field.
    UnboundAction("needle_search"),
]}

# The bytes the panel decoder tests bit by bit. Every bit of these is listed
# by catalogue() as a mappable key_0xOFF_0xMASK action, named or not.
KEY_BYTES = (0x0C, 0x0F, 0x10, 0x11, 0x12, 0x13, 0x14, 0x15, 0x1A)

# The three names the older notes used, kept working so nothing silently
# stops firing when a map file predates the firmware-table rewrite.
for _old, _new in (("select_push", "rotary_push"), ("menu", "menu_utility"),
                   ("usb", "dev_usb")):
    ACTIONS[_old] = ACTIONS[_new]


_RAW = re.compile(r"^(?:key|raw)_0x([0-9a-f]{1,2})_0x([0-9a-f]{1,2})$", re.I)
_LEVEL = re.compile(r"^level_0x([0-9a-f]{1,2})$", re.I)
_ROT = re.compile(r"^rot_0x([0-9a-f]{1,2})$", re.I)


def named_bit(off, mask):
    """The named key action on exactly this bit, if there is one."""
    for name, a in ACTIONS.items():
        if type(a) is KeyAction and a.name == name and a.off == off and a.mask == mask:
            return a
    return None


def resolver(title, actions):
    """A Linux player's resolve(name): its action from `actions`, or a KeyError
    that lists them."""
    def resolve(name):
        if name in actions:
            return actions[name]
        raise KeyError(f"unknown {title} action {name!r}; known: {', '.join(sorted(actions))}")
    return resolve


def resolve(name, spec=None, model=None):
    """Look an action up by mapping-file name, or raise with a usable message.
    A list of names is the first of them that this Linux player has.

    `spec` is the mapping entry, for the actions that take a parameter from it
    (touch_tap's pixel). The raw names build an action for any bit or byte.
    `model` is the player (default $CDJ_MODEL), for the keys an older deck
    reports elsewhere, or a Linux player's own actions (actions_of).
    """
    spec = spec or {}
    model = model or os.environ.get("CDJ_MODEL", "")
    actions = actions_of(model)
    player = player_actions(model)
    if player:
        names = [name] if isinstance(name, str) else name
        return player.resolve(next((n for n in names if n in actions), names[0]))
    if name == "touch_tap":
        base = ACTIONS[name]
        return TouchTapAction(name, base.status,
                              spec.get("x", 400), spec.get("y", 240))
    if name in actions:
        return actions[name]
    m = _RAW.match(name)
    if m:
        off, mask = int(m.group(1), 16), int(m.group(2), 16)
        known = named_bit(off, mask)
        return KeyAction(name, off, mask, known.status if known else GUESS)
    m = _LEVEL.match(name)
    if m:
        return LevelAction(name, int(m.group(1), 16), GUESS)
    m = _ROT.match(name)
    if m:
        return RotaryAction(name, int(m.group(1), 16), GUESS)
    raise KeyError(
        f"unknown action {name!r}; known: {', '.join(sorted(actions))}, "
        "or key_0xOFF_0xMASK / level_0xOFF / rot_0xOFF for a raw field")


def catalogue():
    """Every mappable action: [(name, kind, where, status)].

    The named ones first, then a key_0xOFF_0xMASK for every bit of KEY_BYTES
    that no named action covers.
    """
    rows, taken = [], set()
    for name, a in ACTIONS.items():
        if a.name != name:          # an old alias
            continue
        if isinstance(a, KeyAction):
            where = f"0x{a.off:02x}:0x{a.mask:02x}"
            taken.add((a.off, a.mask))
        elif isinstance(a, (LevelAction, RotaryAction)):
            where = f"0x{a.off:02x}"
        elif isinstance(a, JogAction):
            where = f"0x{a.OFF:02x} + 0x08..0x0b"
        elif isinstance(a, TouchTapAction):
            where = "x,y"
        else:
            where = "-"
        rows.append((name, type(a).__name__.replace("Action", "").lower(),
                     where, a.status))
    for off in KEY_BYTES:
        for bit in range(8):
            mask = 1 << bit
            if (off, mask) not in taken:
                rows.append((f"key_0x{off:02x}_0x{mask:02x}", "key",
                             f"0x{off:02x}:0x{mask:02x}", GUESS))
    return rows


def raw_action(off, mask, dur_ms=150):
    """An escape hatch for sweeping: bind a DJ-202 control to any report bit.

    Marked `guess` on purpose -- a raw binding is by definition unverified,
    and the bridge should say so every time it fires one.
    """
    return KeyAction(f"raw_0x{off:02x}_0x{mask:02x}", off, mask, GUESS)
