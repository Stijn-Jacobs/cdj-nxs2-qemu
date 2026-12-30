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

from midi.cdj_actions import (CONFIRMED, DECODED, TWO_DECK_KEYS, FrameByte, FrameEncoder, FrameJog,
                              FrameKey, FrameSlider, FrameStrip, dim_levels, frame_bits, pad_rgb, resolver)  # noqa: F401

KEYS = TWO_DECK_KEYS

# The jog converter takes a position counter (u16 at 0x0a, 3240 counts per
# turn), a pulse period (u16 at 0x0c; speed = 555.556 / period, so 555.6 is the
# platter at 33 1/3 rpm and 0xffff is stopped) and the direction (0x09 bit 2,
# set = forward).
JOG = {"position": "d0x0a", "period": "d0x0c", "direction": ("d0x09", 0x04), "touch": ("d0x09", 0x02),
       "counts_per_turn": 3240, "nominal_period": 555.5556}
# The jogs' LCDs are mounted upside down in the platters.
JOG_LCD_TURNED = True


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

    positions = 14

    def at(self, share):
        return f"{self.field}:{round(share * 13) << 4}:w8"

    def step(self, delta):
        return f"{self.field}:{16 * int(delta)}:add8"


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
    *frame_bits("e0", [("deck_select", _D), ("sync", _D), ("slip_mode", _D),
                       ("master_tempo", _D), ("master", _D), ("loop_out", _D),
                       ("loop_in", _D), ("slip_reverse", _D)]),
    *frame_bits("e1", [("deck_select_3_4", _D), ("key_sync", _D), ("tempo_reset", _D),
                       ("reloop_exit", _D), ("tempo_range", _D), ("beat_jump_fwd", _D),
                       ("beat_jump_rev", _D), ("shift", _D)]),
    # Bit 0 is QUANTIZE, read from the left deck's byte only and applied to both.
    *frame_bits("e2", [("quantize", _D), ("play_pause", CONFIRMED), ("cue", CONFIRMED)]),
    *frame_bits("e3", [("scan_fwd", _D), ("scan_rev", _D), ("track_fwd", _D), ("track_rev", _D)]),
    *frame_bits("e4", [("vinyl_speed_adjust", _D), ("jog_mode", _D), ("four_beat_loop", _D),
                       ("eight_beat_loop", _D), ("call_fwd", _D), ("call_rev", _D),
                       ("delete", _D), ("memory", _D)]),
    *frame_bits("e5", [("pad_mode_hot_cue", _D), ("pad_mode_beat_loop", _D),
                       ("pad_mode_slip_loop", _D), ("pad_mode_beat_jump", _D)]),
    *frame_bits("e6", [(f"pad_{i}", _D) for i in range(1, 9)]),

    # USB STOP, once for both decks: ErP frame byte 0x18, which is the left
    # deck's e0x10, bits 1 and 2 (usb1StopButton and usb2StopButton, handler
    # 0x22AFDC0).
    *frame_bits("e0x10", [None, ("usb1_stop", _D), ("usb2_stop", _D)]),

    # The parser names bits 3-0 loadDeck1Button..loadDeck4Button (EasyID
    # hashes of those names in its registration).
    FrameKey("load_1", "m0x21", 0x08, CONFIRMED),
    FrameKey("load_2", "m0x21", 0x04, CONFIRMED),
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

    # The mixer keys, momentary bits the mixer MCU reports at 0x14-0x18; it
    # lights their lamps itself (MIXER_LAMPS below). Which SOUND COLOR FX a bit
    # is comes from that MCU, which reads the same byte from its panel (0x2782),
    # picks the effect's number from it (0x9DDC) and sends that to the mixer
    # DSP: 1 SPACE, 2 DUB ECHO, 3 SWEEP, 4 NOISE, 5 CRUSH, 6 FILTER.
    FrameKey("color_fx_noise", "m0x15", 0x20, _D),
    FrameKey("color_fx_dub_echo", "m0x15", 0x10, _D),
    FrameKey("color_fx_sweep", "m0x15", 0x08, _D),
    FrameKey("color_fx_filter", "m0x15", 0x04, _D),
    FrameKey("color_fx_space", "m0x15", 0x02, _D),
    FrameKey("color_fx_crush", "m0x15", 0x01, _D),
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
    # The X-PAD: 1 at 0x1c while a finger is on it, and at 0x1d where, 0 to
    # 127 (the panel MCU's builder, 0x1F5C of its firmware). The mixer MCU
    # turns the effect on for as long, longer beats at the higher end (0xD192).
    FrameStrip("x_pad", "m0x1d", ("m0x1c", 0x01), _D),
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
    # The top plate: held in VINYL mode it stops a playing track.
    FrameKey("jog_touch", *JOG["touch"], CONFIRMED),
    _tempo("tempo"),
    _tempo("tempo_inverted", invert=True),
]}


# The lamps, as the player sends them to the ErP sub-CPU (TX builder 0x22B6018):
# each deck has a 0x38-byte block, frame 0x08 left and 0x40 right, which the
# panel port sends back as that deck's `pnl` state. Bytes 0x00-0x04 hold the
# status LEDs as 2-bit levels (0 off, 1 dim, 2 lit), so a role masks the upper bit:
# MASTER is dim on every deck that is not the master.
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
    "slip": (0x00, 0x02),
    "master_tempo": (0x00, 0x08),
    "master": (0x00, 0x20),
    "reloop": (0x01, 0x02),
    "tempo_reset": (0x01, 0x20),
    "sync": (0x01, 0x80),
    "quantize": (0x02, 0x08),
    "loop_out": (0x02, 0x20),
    "loop_in": (0x02, 0x80),
    "play": (0x03, 0x02),
    "cue": (0x03, 0x08),
    "jog_mode": (0x04, 0x20),
    # KEY SYNC goes on with its key on a track with a known key. While its deck
    # is the master the player turns it off, MASTER on another deck brings it back.
    "key_sync": (0x01, 0x08),
    # The DECK key not chosen is dim.
    "deck_select": (0x04, 0x02),
    "deck_select_3_4": (0x04, 0x08),
    # Where the player's formatter puts these.
    "slip_reverse": (0x00, 0x80),
    "vinyl_speed_adjust": (0x04, 0x80),
}

# The mixer section's lamps, in the frame the mixer MCU sends its panel MCU
# (builder 0x22C2 of its firmware), on a page of their own: a byte each, 0
# off, 1 dim and 2 lit; the MCU makes the blinks itself. Which key's a lamp is
# comes from the code that sets it: the CUE keys toggle theirs (0x18ACC), TALK
# OVER and the MIC keys too (0x1889C), and so do the FX FREQUENCY keys, FX
# QUANTIZE, BEAT FX ON/OFF, whose lamp blinks while the effect is on, and TAP,
# whose lamp goes out while it is held (0x9D38). Of the eight CH SELECT keys and
# the six SOUND COLOR FX (0x9E8C) the chosen one's is lit or blinks.
MIXER_LAMP_PAGE = "mix"
MIXER_LAMPS = {role: (at, 0x02) for role, at in {
    **{f"ch{n}_cue": 0x07 + n for n in range(1, 5)},
    "master_cue": 0x0c,
    "link_cue": 0x0d,
    "beat_fx_on": 0x0e,
    "talk_over": 0x10,
    "mic1_on": 0x11,
    "mic1_signal": 0x12,
    "mic1_clip": 0x13,
    "mic2_on": 0x14,
    "mic2_signal": 0x15,
    "mic2_clip": 0x16,
    "color_fx_space": 0x18,
    "color_fx_dub_echo": 0x19,
    "color_fx_noise": 0x1a,
    "color_fx_crush": 0x1b,
    "color_fx_sweep": 0x1c,
    "color_fx_filter": 0x1d,
    "beat_fx_tap": 0x1e,
    "fx_quantize": 0x1f,
    "fx_freq_low": 0x20,
    "fx_freq_mid": 0x21,
    "fx_freq_hi": 0x22,
    # In the keys' order: channels 3, 1, 2 and 4, MIC, CF.A, CF.B and MST.
    **{f"beat_fx_ch_{i}": at for i, at in enumerate((0x25, 0x23, 0x24, 0x26, 0x27, 0x29, 0x2a, 0x28))},
}.items()}
MIXER_LAMP_ROLES = tuple(MIXER_LAMPS)
LAMPS.update(MIXER_LAMPS)
# The face draws a DECK key dim whenever it is not lit, so those two are not here.
DIM_LAMPS = dim_levels(LAMPS, "deck_select", "deck_select_3_4")

# The level meters, on the same page: a 16-bit word each, a bit for each of its
# 11 segments, these from the bottom up, the peak's among them (tables 0x2AE8
# and 0x2B00). The MCU makes them of the mixer DSP's levels (0x18660).
_METER_BITS = (1, 2, 3, 4, 5, 6, 7, 9, 10, 11, 12)
METER_LAMPS = {role: tuple((0x2c + 2 * i + bit // 8, 1 << bit % 8) for bit in _METER_BITS)
               for i, role in enumerate(("ch1", "ch2", "ch3", "ch4", "master_l", "master_r"))}
# Without that program the stand-in's own mix publishes these levels instead:
# the deck and side each is sent as (the vu= of the sound row).
METER_LEVELS = {"ch1": (1, "l"), "ch2": (2, "l"), "master_l": (3, "l"), "master_r": (3, "r")}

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


resolve = resolver("XDJ-AZ", ACTIONS)
