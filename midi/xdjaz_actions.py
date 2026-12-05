#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""The XDJ-AZ side of the controller map: its front panel as the player reads it.

The XDJ-AZ has no CDJ panel report. Its player (EP147) reads four
sub-microcontroller frames over SPI: the ErP frame carries each deck's buttons,
the MIXER_CONT frame the browse section and the LOAD keys, and each deck's own
frame its jog and tempo slider. An action here names a field in one of them,
and the virtual machine's panel port (linux/standin/kinds/framelink.c) applies
it to the frame the player reads next.
One line per change:

    <tag> <field>:<val>:<op>        e.g.  az1 e2:0x02:hold

The tag's last digit is the deck (1 left, 2 right). The field is e<n> (that
deck's ErP button byte n, frame byte 0x08+n left, 0x10+n right), d<off> (that
deck's own frame) or m<off> (the mixer frame, shared by both decks). Ops:
hold/rel set and clear the bits of val, w8 assigns a byte, w10 assigns a 10-bit
field (low byte, then two high bits), w16 a little-endian word, add16 adds to
one.

Every bit is one the player's own parsers read into a control registered under
a hash of its name (firmware v2.00 addresses): the ErP button parser 0x22B0650,
the mixer parser 0x22C1BD0 (LOAD 0x22C19B8..0x22C1970, the browse encoder and
its push 0x22C1A40, the analogue groups 0x22C10E8..0x22C13D0 and the loop at
0x22C1D74), the deck parser 0x22A4A70 (jog) and 0x22A4D20 (tempo).
cdj_actions.py defines the statuses.
"""

from cdj_actions import CONFIRMED, DECODED, GUESS, Action, JogAction, Platter


class AzKey(Action):
    """A front-panel button: its bit is set while held."""

    def __init__(self, name, field, mask, status):
        super().__init__(name, status)
        self.field = field
        self.mask = mask

    def hold_datagram(self):
        return f"{self.field}:0x{self.mask:02x}:hold"

    def release_datagram(self):
        return f"{self.field}:0x{self.mask:02x}:rel"


class AzEncoder(Action):
    """A rotary encoder: a 16-bit counter the player differences between frames.

    The first frame after the player starts only sets the reference, so every
    detent sent after that moves it.
    """

    def __init__(self, name, field, status):
        super().__init__(name, status)
        self.field = field

    def datagram(self, value=1, dur_ms=0):
        return f"{self.field}:{int(value)}:add16"


class AzTempo(Action):
    """The tempo slider: a 10-bit reading at deck frame 0x10, 0x200 at the centre
    and 0 at the minus end (-10.00 % on the +-10 range).

    The deck parser reads a second 10-bit value at 0x12 alongside it, which
    does not move the tempo. MIDI's 7 bits are spread over the 10, and
    `invert` turns the slider round for a controller whose minus end sends 127.
    """

    FIELD = "d0x10"

    def __init__(self, name, status, invert=False):
        super().__init__(name, status)
        self.invert = invert

    def datagram(self, value=64, dur_ms=0):
        value = max(0, min(127, value))
        if self.invert:
            value = 127 - value
        return f"{self.FIELD}:{round(value * 0x3FF / 127)}:w10"


class AzMixerLevel(Action):
    """A mixer fader or knob: a 10-bit reading whose top eight bits are the byte
    at `msb`, its two low bits packed four to a byte elsewhere. MIDI's 7 bits
    only reach the top byte, so the low bits stay 0 (full travel is 1020 of
    1023, the centre 516)."""

    def __init__(self, name, msb, status):
        super().__init__(name, status)
        self.msb = msb

    def datagram(self, value=64, dur_ms=0):
        value = max(0, min(127, value))
        return f"m0x{self.msb:02x}:{round(value * 0xFF / 127)}:w8"


class AzPlatter(Platter):
    """One deck's jog as the AZ deck frame reports it.

    The player's jog converter takes a position counter (u16 at 0x0a, 3240
    counts per turn), a pulse period (u16 at 0x0c; speed = 555.556 / period,
    so 555.6 is the platter at 33 1/3 rpm and 0xffff is stopped) and the
    direction (0x09 bit 2, set = forward). The controller reports ticks, so
    the tick rate `nominal_tps` counts as 33 1/3 rpm and each tick moves the
    counter by the matching share of a turn.
    """

    COUNTS_PER_TURN = 3240
    NOMINAL_TURNS_S = 100 / 3 / 60
    NOMINAL_PERIOD = 555.5556
    STOPPED = 0xFFFF
    FORWARD = 0x04

    def __init__(self, nominal_tps):
        super().__init__(nominal_tps)
        self.position = 0.0
        self.counts_per_tick = self.COUNTS_PER_TURN * self.NOMINAL_TURNS_S / nominal_tps

    def tick(self, delta, now):
        self.position += delta * self.counts_per_tick
        self.ticks.append((now, delta))

    def datagrams(self, now, dur_ms=0):
        motion = self.motion(now)
        if motion is None:
            if not self.moving:
                return []
            self.moving = False
            return [f"d0x0c:{self.STOPPED}:w16", f"d0x09:0x{self.FORWARD:02x}:hold"]
        self.moving = True
        net, rate = motion
        period = int(round(self.NOMINAL_PERIOD * self.nominal_tps / max(rate, 1e-3)))
        period = max(1, min(self.STOPPED - 1, period))
        self.last_rate, self.last_period = rate, period
        return [f"d0x0a:{int(self.position) & 0xFFFF}:w16",
                f"d0x0c:{period}:w16",
                f"d0x09:0x{self.FORWARD:02x}:{'hold' if net >= 0 else 'rel'}"]


class AzJog(JogAction):
    def platter(self, nominal_tps=160.0, pulses_per_tick=48):
        return AzPlatter(nominal_tps)


def _deck_keys(n, names):
    """ErP deck byte n's named bits, bit 0 first."""
    return [AzKey(name, f"e{n}", 1 << bit, status)
            for bit, (name, status) in enumerate(names) if name]


def _mixer_channel(n):
    """Mixer channel n's strip: TRIM and the three ISO EQs share the 5-byte
    group at 0x24 + 5(n-1), COLOR is in the group at 0x3d, the fader in the
    one at 0x0a."""
    group = 0x24 + 5 * (n - 1)
    return [AzMixerLevel(f"ch{n}_trim", group, DECODED),
            AzMixerLevel(f"ch{n}_eq_hi", group + 1, DECODED),
            AzMixerLevel(f"ch{n}_eq_mid", group + 2, DECODED),
            AzMixerLevel(f"ch{n}_eq_low", group + 3, DECODED),
            AzMixerLevel(f"ch{n}_color", 0x3d + n - 1, DECODED),
            AzMixerLevel(f"ch{n}_fader", 0x0a + n - 1, DECODED)]


_D = DECODED
ACTIONS = {a.name: a for a in [
    *_deck_keys(0, [("deck_select", _D), ("sync", _D), ("slip_mode", _D),
                    ("master_tempo", _D), ("master", _D), ("loop_out", _D),
                    ("loop_in", _D), ("slip_reverse", _D)]),
    *_deck_keys(1, [("deck_select_3_4", _D), ("key_sync", _D), ("tempo_reset", _D),
                    ("reloop_exit", _D), ("tempo_range", _D), ("beat_jump_fwd", _D),
                    ("beat_jump_rev", _D), ("shift", _D)]),
    # Bit 0 is QUANTIZE, read from the left deck's byte only and applied to both.
    *_deck_keys(2, [("quantize", _D), ("play_pause", CONFIRMED), ("cue", CONFIRMED)]),
    *_deck_keys(3, [("scan_fwd", _D), ("scan_rev", _D), ("track_fwd", _D), ("track_rev", _D)]),
    *_deck_keys(4, [("vinyl_speed_adjust", _D), ("jog_mode", _D), ("four_beat_loop", _D),
                    ("eight_beat_loop", _D), ("call_fwd", _D), ("call_rev", _D),
                    ("delete", _D), ("memory", _D)]),
    *_deck_keys(5, [("pad_mode_hot_cue", _D), ("pad_mode_beat_loop", _D),
                    ("pad_mode_slip_loop", _D), ("pad_mode_beat_jump", _D)]),
    *_deck_keys(6, [(f"pad_{i}", _D) for i in range(1, 9)]),

    AzKey("load_1", "m0x21", 0x08, CONFIRMED),
    AzKey("load_2", "m0x21", 0x04, CONFIRMED),
    AzKey("load_3", "m0x21", 0x02, _D),
    AzKey("load_4", "m0x21", 0x01, _D),
    AzKey("shortcut", "m0x21", 0x10, _D),
    AzKey("track_filter", "m0x21", 0x20, _D),
    AzKey("tagtrack", "m0x21", 0x40, _D),
    AzKey("back", "m0x21", 0x80, CONFIRMED),
    AzKey("source", "m0x20", 0x80, _D),
    AzKey("browse", "m0x20", 0x40, CONFIRMED),
    AzKey("taglist", "m0x20", 0x20, _D),
    AzKey("playlist", "m0x20", 0x10, _D),
    AzKey("search", "m0x20", 0x08, _D),
    AzKey("menu_utility", "m0x20", 0x04, _D),
    # The rotary selector is the counter at 0x22 and its push 0x1f bit 0, both
    # read by the handler that reads the browse keys at 0x20-0x21. The counter
    # at 0x1a is BEAT FX TIME.
    AzEncoder("select_turn", "m0x22", _D),
    AzKey("rotary_push", "m0x1f", 0x01, _D),
    AzEncoder("beat_fx_time", "m0x1a", _D),

    *_mixer_channel(1), *_mixer_channel(2), *_mixer_channel(3), *_mixer_channel(4),
    # Its low bits are 0x10 bits 1:0, not a 5-byte group.
    AzMixerLevel("crossfader", 0x0f, _D),
    AzMixerLevel("master_level", 0x38, _D),
    AzMixerLevel("master_eq_hi", 0x39, _D),
    AzMixerLevel("master_eq_mid", 0x3a, _D),
    AzMixerLevel("master_eq_low", 0x3b, _D),
    AzMixerLevel("beat_fx_level_depth", 0x45, _D),
    AzMixerLevel("booth_monitor", 0x4a, _D),
    AzMixerLevel("headphones_mixing", 0x4c, _D),
    AzMixerLevel("headphones_level", 0x4d, _D),
    AzMixerLevel("color_fx_parameter", 0x4e, _D),

    AzJog("jog", CONFIRMED),
    # The jog converter's first flag, which the jog control keeps as its first
    # state and reports with its own change flag; that it is touch is inferred.
    AzKey("jog_touch", "d0x09", 0x02, GUESS),
    AzTempo("tempo", CONFIRMED),
    AzTempo("tempo_inverted", CONFIRMED, invert=True),
]}


# The lamps, as the player sends them to the ErP sub-CPU (TX builder 0x22B6018):
# each deck has a 0x38-byte block, frame 0x08 left and 0x40 right, which the
# panel port sends back as that deck's `pnl` state. Lamps are 2-bit levels (0 off,
# 1 dim, 2 lit), so a role masks both bits. After them come 3-byte colours: the
# four pad-mode keys at 0x06, 0x0a, 0x0e and 0x12, and pads 1-8 at 0x16 + 4(i-1).
LAMPS = {
    "slip": (0x00, 0x03),
    "master_tempo": (0x00, 0x0C),
    "reloop": (0x01, 0x03),
    "tempo_reset": (0x01, 0x30),
    "sync": (0x01, 0xC0),
    "loop_out": (0x02, 0x30),
    "loop_in": (0x02, 0xC0),
    "play": (0x03, 0x03),
    "cue": (0x03, 0x0C),
    "jog_mode": (0x04, 0x30),
}


def resolve(name):
    if name in ACTIONS:
        return ACTIONS[name]
    raise KeyError(f"unknown XDJ-AZ action {name!r}; known: {', '.join(sorted(ACTIONS))}")
