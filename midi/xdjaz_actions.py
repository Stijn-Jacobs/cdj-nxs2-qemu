#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""The XDJ-AZ side of the controller map: its front panel as the player reads it.

The XDJ-AZ's player (EP147) reads four sub-microcontroller frames over SPI:
the ErP frame carries each deck's buttons, the MIXER_CONT frame the browse
section and the LOAD keys, and each deck's own frame its jog and tempo slider.
Its panel row (linux/families/rk3399-pdj/standins.tbl) names the fields: e<n>
is that deck's ErP button byte n (frame byte 0x08+n left, 0x10+n right),
d<off> the deck's own frame and m<off> the mixer frame, shared by both decks.
cdj_actions.py defines the frame actions, the line format and the statuses.

Every bit is one the player's own parsers read into a control registered under
a hash of its name (firmware v2.00 addresses): the ErP button parser 0x22B0650,
the mixer parser 0x22C1BD0 (LOAD 0x22C19B8..0x22C1970, the browse encoder and
its push 0x22C1A40, the analogue groups 0x22C10E8..0x22C13D0 and the loop at
0x22C1D74), the deck parser 0x22A4A70 (jog) and 0x22A4D20 (tempo).
"""

from cdj_actions import (CONFIRMED, DECODED, GUESS, TWO_DECK_KEYS, FrameByte, FrameEncoder, FrameJog,
                         FrameKey, FrameSlider)

KEYS = TWO_DECK_KEYS

# The jog converter takes a position counter (u16 at 0x0a, 3240 counts per
# turn), a pulse period (u16 at 0x0c; speed = 555.556 / period, so 555.6 is the
# platter at 33 1/3 rpm and 0xffff is stopped) and the direction (0x09 bit 2,
# set = forward).
JOG = {"position": "d0x0a", "period": "d0x0c", "direction": ("d0x09", 0x04),
       "counts_per_turn": 3240, "nominal_period": 555.5556}


def _tempo(name, invert=False):
    """The tempo slider: a 10-bit reading at deck frame 0x10, 0x200 at the
    centre and 0 at the minus end (-10.00 % on the +-10 range). The deck parser
    reads a second 10-bit value at 0x12 alongside it, which does not move the
    tempo."""
    return FrameSlider(name, "d0x10", CONFIRMED, invert)


def _level(name, msb, status):
    """A mixer fader or knob: a 10-bit reading whose top eight bits are the
    byte at `msb`, its two low bits packed four to a byte elsewhere. MIDI's 7
    bits only reach the top byte, so the low bits stay 0 (full travel is 1020
    of 1023, the centre 516)."""
    return FrameByte(name, f"m0x{msb:02x}", status)


class _BeatFxSelect(FrameByte):
    """BEAT FX SELECT, a 14-position switch: the mixer reports its position in
    the top four bits of 0x55 (read at 0x22C1A88), so a knob's travel is cut
    into the 14 positions."""

    def at(self, share):
        return f"{self.field}:{round(share * 13) << 4}:w8"

    def step(self, delta):
        return f"{self.field}:{16 * int(delta)}:add8"


def _deck_keys(n, names):
    """ErP deck byte n's named bits, bit 0 first."""
    return [FrameKey(name, f"e{n}", 1 << bit, status)
            for bit, (name, status) in enumerate(names) if name]


def _mixer_channel(n):
    """Mixer channel n's strip: TRIM and the three ISO EQs share the 5-byte
    group at 0x24 + 5(n-1), COLOR is in the group at 0x3d, the fader in the
    one at 0x0a."""
    group = 0x24 + 5 * (n - 1)
    return [_level(f"ch{n}_trim", group, DECODED),
            _level(f"ch{n}_eq_hi", group + 1, DECODED),
            _level(f"ch{n}_eq_mid", group + 2, DECODED),
            _level(f"ch{n}_eq_low", group + 3, DECODED),
            _level(f"ch{n}_color", 0x3d + n - 1, DECODED),
            _level(f"ch{n}_fader", 0x0a + n - 1, DECODED)]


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

    # Only LOAD 1 loads on the virtual machine: bits 2-0, held 0.15 s or 1 s
    # on the cursor track, load nothing, so a face loads decks 2-4 through
    # LOAD_BY_DIALOG instead.
    FrameKey("load_1", "m0x21", 0x08, CONFIRMED),
    FrameKey("load_2", "m0x21", 0x04, _D),
    FrameKey("load_3", "m0x21", 0x02, _D),
    FrameKey("load_4", "m0x21", 0x01, _D),
    FrameKey("shortcut", "m0x21", 0x10, _D),
    FrameKey("track_filter", "m0x21", 0x20, _D),
    FrameKey("tagtrack", "m0x21", 0x40, _D),
    FrameKey("back", "m0x21", 0x80, CONFIRMED),
    FrameKey("source", "m0x20", 0x80, _D),
    FrameKey("browse", "m0x20", 0x40, CONFIRMED),
    FrameKey("taglist", "m0x20", 0x20, _D),
    FrameKey("playlist", "m0x20", 0x10, _D),
    FrameKey("search", "m0x20", 0x08, _D),
    FrameKey("menu_utility", "m0x20", 0x04, _D),
    # The rotary selector is the counter at 0x22 and its push 0x1f bit 0, both
    # read by the handler that reads the browse keys at 0x20-0x21. The counter
    # at 0x1a is BEAT FX TIME.
    FrameEncoder("select_turn", "m0x22", _D),
    FrameKey("rotary_push", "m0x1f", 0x01, _D),
    FrameEncoder("beat_fx_time", "m0x1a", _D),
    _BeatFxSelect("beat_fx_select", "m0x55", _D),

    *_mixer_channel(1), *_mixer_channel(2), *_mixer_channel(3), *_mixer_channel(4),
    # Its low bits are 0x10 bits 1:0, not a 5-byte group.
    _level("crossfader", 0x0f, _D),
    _level("master_level", 0x38, _D),
    _level("master_eq_hi", 0x39, _D),
    _level("master_eq_mid", 0x3a, _D),
    _level("master_eq_low", 0x3b, _D),
    _level("beat_fx_level_depth", 0x45, _D),
    _level("booth_monitor", 0x4a, _D),
    _level("headphones_mixing", 0x4c, _D),
    _level("headphones_level", 0x4d, _D),
    _level("color_fx_parameter", 0x4e, _D),

    # The mixer keys, momentary bits the mixer MCU reports at 0x14-0x18. Its
    # lamps are its own: nothing in MAIN's frame lights them. SOUND COLOR FX:
    # 0x15 bits 5-0 are the player's soundColorFxButton[0-5] (parser
    # 0x22C1580), taken here in the panel's reading order, as BEAT FX CH
    # SELECT's are; FILTER, the last, is the one the stand-in mixer plays.
    FrameKey("color_fx_space", "m0x15", 0x20, _D),
    FrameKey("color_fx_dub_echo", "m0x15", 0x10, _D),
    FrameKey("color_fx_crush", "m0x15", 0x08, _D),
    FrameKey("color_fx_sweep", "m0x15", 0x04, _D),
    FrameKey("color_fx_noise", "m0x15", 0x02, _D),
    FrameKey("color_fx_filter", "m0x15", 0x01, _D),
    FrameKey("beat_fx_on", "m0x16", 0x01, _D),
    FrameKey("beat_fx_beat_down", "m0x14", 0x20, _D),
    FrameKey("beat_fx_beat_up", "m0x14", 0x10, _D),
    FrameKey("beat_fx_tap", "m0x14", 0x80, _D),
    FrameKey("beat_fx_auto_tap", "m0x18", 0x08, _D),
    FrameKey("fx_quantize", "m0x18", 0x04, _D),
    FrameKey("fx_freq_hi", "m0x16", 0x08, _D),
    FrameKey("fx_freq_mid", "m0x16", 0x04, _D),
    FrameKey("fx_freq_low", "m0x16", 0x02, _D),
    # BEAT FX CH SELECT: the eight bits are decoded, which channel each picks
    # is not; the face labels them 3, 1, 2, 4, MIC, CF.A, CF.B, MST in index
    # order, the order the keys sit on the panel.
    *[FrameKey(f"beat_fx_ch_{i}", "m0x17", mask, _D)
      for i, mask in enumerate((0x20, 0x80, 0x40, 0x10, 0x01, 0x08, 0x04, 0x02))],
    FrameKey("ch1_cue", "m0x14", 0x08, _D),
    FrameKey("ch2_cue", "m0x14", 0x04, _D),
    FrameKey("ch3_cue", "m0x14", 0x02, _D),
    FrameKey("ch4_cue", "m0x14", 0x01, _D),
    FrameKey("master_cue", "m0x15", 0x40, _D),
    FrameKey("link_cue", "m0x15", 0x80, _D),
    FrameKey("talk_over", "m0x18", 0x20, _D),
    FrameKey("mixer_settings", "m0x18", 0x10, _D),
    # MIC 1 and MIC 2, the player's MicPanel<0> and <1>: ON is 0x18 bits 7
    # and 6, HI/MID/LOW the levels at 0x42-0x44 and 0x47-0x49 (low bits 0x46
    # and 0x4b). Their LEVEL knobs are not reported: the mixer applies them.
    *[a for n, on, eq in ((1, 0x80, 0x42), (2, 0x40, 0x47)) for a in (
        FrameKey(f"mic{n}_on", "m0x18", on, _D),
        _level(f"mic{n}_eq_hi", eq, _D),
        _level(f"mic{n}_eq_mid", eq + 1, _D),
        _level(f"mic{n}_eq_low", eq + 2, _D))],

    FrameJog("jog", CONFIRMED, **JOG),
    # The jog converter's first flag, which the jog control keeps as its first
    # state and reports with its own change flag; that it is touch is inferred.
    FrameKey("jog_touch", "d0x09", 0x02, GUESS),
    _tempo("tempo"),
    _tempo("tempo_inverted", invert=True),
]}


# The lamps, as the player sends them to the ErP sub-CPU (TX builder 0x22B6018):
# each deck has a 0x38-byte block, frame 0x08 left and 0x40 right, which the
# panel port sends back as that deck's `pnl` state. Bytes 0x00-0x04 hold the
# status LEDs as 2-bit levels (0 off, 1 dim, 2 lit), so a role masks both bits.
# Confirmed on a running player by pressing each key and reading the block back:
# slip, master, master_tempo, sync, quantize, tempo_reset and jog_mode toggle
# the bits below. loop_in/loop_out/reloop/play/cue light from the deck's loop
# and transport state, not from a key alone, so they were not seen toggle here.
# Byte 0x03 bits 5:4 blink with no track loaded and while paused on one (and
# on the left deck while it plays), so they are no end-of-track signal. Played
# to its end at normal speed, a track changes nothing in either deck's block
# through its last 30 s or after it ends: the end-of-track warning is not a
# lamp here, and the jog ring has no role to flash from.
LAMPS = {
    "slip": (0x00, 0x03),
    "master_tempo": (0x00, 0x0C),
    "master": (0x00, 0x30),
    "reloop": (0x01, 0x03),
    "tempo_reset": (0x01, 0x30),
    "sync": (0x01, 0xC0),
    "quantize": (0x02, 0x0C),
    "loop_out": (0x02, 0x30),
    "loop_in": (0x02, 0xC0),
    "play": (0x03, 0x03),
    "cue": (0x03, 0x0C),
    "jog_mode": (0x04, 0x30),
}

# The performance-pad colours in the same block: a 3-byte (R, G, B) triple per
# lamp on a 4-byte stride. The four pad-mode keys are at 0x06 + 4(i-1), lit
# bright for the selected mode and dim for the rest (measured HOT CUE green,
# BEAT LOOP orange, SLIP LOOP blue, BEAT JUMP red). The eight pads are at
# 0x16 + 4(i-1) and recolour with the mode: each carries its hot cue's own
# colour once a track is loaded, and the mode's dim empty-pad default otherwise.
PAD_MODE_LAMPS = {
    "pad_mode_hot_cue": 0x06,
    "pad_mode_beat_loop": 0x0a,
    "pad_mode_slip_loop": 0x0e,
    "pad_mode_beat_jump": 0x12,
}
PAD_LAMPS = {"pad_%d" % i: 0x16 + 4 * (i - 1) for i in range(1, 9)}

# The block offset of every colour-lit key, by the role a face control names in
# its `rgb`: the four pad-mode keys and the eight pads. The app reads the three
# colour bytes there with pad_rgb.
RGB_LAMPS = {**PAD_MODE_LAMPS, **PAD_LAMPS}


# The LOAD keys a face drives through the player's own deck-select dialog: a
# rotary push on the cursor track raises 'Select Deck To Load', whose DECK 3,
# 1, 2 and 4 buttons run left to right across the bottom of the touch screen;
# a touch on the deck's button loads it. Each key's button, in screen pixels.
LOAD_BY_DIALOG = {"load_2": (798, 652), "load_3": (162, 652), "load_4": (1115, 652)}
# The dialog takes seconds to rise, longer on a busy host; it is up once its
# close box shows its blue at this pixel, which is grey in the lists beneath.
LOAD_DIALOG_MARK = ((1253, 588), (20, 115, 235))


def pad_rgb(frame, off):
    """The (r, g, b) a pad-colour lamp shows at block offset `off`, 0 off-block."""
    return tuple(frame[off:off + 3]) if off + 3 <= len(frame) else (0, 0, 0)


def resolve(name):
    if name in ACTIONS:
        return ACTIONS[name]
    raise KeyError(f"unknown XDJ-AZ action {name!r}; known: {', '.join(sorted(ACTIONS))}")
