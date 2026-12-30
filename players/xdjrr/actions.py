# SPDX-License-Identifier: GPL-2.0-or-later
"""The XDJ-RR side of the controller map: its front panel as the player reads it.

The XDJ-RR's player (rbp, firmware v1.08) reads one sub-microcontroller
frame, the EUP's, for both decks and the mixer: each deck's block carries its
buttons, tempo slider and jog, the bytes after the blocks the browse section,
the LOAD keys and the mixer. Its panel row
(linux/families/imx6-pdj/standins.tbl) names the fields: e<off> is the deck's
block (frame byte 0x04 on for the left deck, 0x14 for the right) and m<off> a
byte of the whole frame, shared by both decks. cdj_actions.py defines the
frame actions, the line format and the statuses.

Every bit is one the player's own parsers turn into a key code (v1.08
addresses): EupRxDataCheck::checkDeckData 0x2cb970, checkBrowseData 0x2cc7e0,
checkMixerChData 0x2cb018 and checkMixerData 0x2cd30c. A key's name is the
one the player's debug console gives its code (allinone_debug::button
0x1fcb4); where the console has no name for a code, KeyInput::keyCodeAsText
0x2f1a30 has one. The mixer is the player's own: it mixes in software from
the faders and knobs here.
"""

from midi.cdj_actions import (CONFIRMED, DECODED, TWO_DECK_KEYS, FrameEncoder, FrameField, FrameJog, FrameKey,
                              FrameSlider, frame_bits, resolver)
from players.xdjxz.actions import TempoSlider

KEYS = TWO_DECK_KEYS

# The deck block's jog, read as the XDJ-XZ's jog CPU frame is: a position
# counter (u16 at 0x0a), a pulse period (u16 at 0x08) and the direction in
# bit 1 of 0x0c, which go to the jog speed guesser together; bit 0 of 0x0c
# is the platter's touch sensor (code 0x4306). The guesser negates the speed
# when the direction bit is set (JogSpeedGuesser::notifyJogMove 0x2f2d30 on
# the RR, 0x32093c on the RX2), so set is a backward turn. The RR's guesser
# is built for 180 counts a turn and a period counted in 2.667 us ticks
# (0x2c86a0), and reads 1.0 for a turn in 1.8 s (33 1/3 rpm): a period of
# 1.8 s / 180 / 2.667 us = 3750.
JOG = {"position": "e0x0a", "period": "e0x08", "direction": ("e0x0c", 0x02), "set_is_reverse": True,
       "touch": ("e0x0c", 0x01), "counts_per_turn": 180, "nominal_period": 3750}

_D = DECODED


def level(name, field):
    """A fader or knob: a 10-bit little-endian reading, 0-1023."""
    return FrameSlider(name, field, _D)


def mixer_channel(n, block, knobs):
    """Mixer channel n's strip at frame byte `block`: the knobs at the
    offsets `knobs` gives them."""
    return [level(f"ch{n}_{knob}", f"m0x{block + off:02x}") for knob, off in knobs.items()]


# Both players' channel strips: EQ high, trim, EQ low and EQ mid, then COLOR.
KNOBS = {"eq_hi": 0x0, "trim": 0x2, "eq_low": 0x4, "eq_mid": 0x6, "color": 0xa}


def deck_keys(jog):
    """The deck block bits the XDJ-RR and XDJ-RX2 share, with the player's
    jog layout."""
    return [
        *frame_bits("e0x0d", [None, None, None, None, ("scan_fwd", _D), ("scan_rev", _D),
                              ("track_fwd", _D), ("track_rev", _D)]),
        # Bit 6 is the VINYL key (code 0x4104), which the other players call JOG MODE.
        *frame_bits("e0x0e", [("shift", _D), None, ("master_tempo", _D), ("tempo_range", _D),
                              ("master", _D), ("sync", _D), ("jog_mode", _D), ("reloop_exit", _D)]),
        # Bit 1 (code 0x410d) has no console name; keyCodeAsText calls it LoopIn.
        *frame_bits("e0x0f", [("loop_out", _D), ("loop_in", CONFIRMED), ("memory", _D), ("delete", _D),
                              ("call_fwd", _D), ("call_rev", _D)]),
        TempoSlider("tempo", "e0x00", _D),
        FrameKey("jog_touch", *jog["touch"], _D),
        FrameJog("jog", CONFIRMED, **jog),
    ]


ACTIONS = {a.name: a for a in [
    *deck_keys(JOG),
    # The RR has four pads a deck, and its pad-mode keys in the same block.
    *frame_bits("e0x0c", [None, None, None, None, ("pad_4", _D), ("pad_3", _D), ("pad_2", _D), ("pad_1", _D)]),
    *frame_bits("e0x0d", [("pad_mode_beat_jump", _D), ("pad_mode_slip_loop", _D),
                          ("pad_mode_beat_loop", _D), ("pad_mode_hot_cue", _D)]),
    *frame_bits("e0x0f", [None] * 6 + [("play_pause", _D), ("cue", _D)]),

    *frame_bits("m0x59", [None, None, None, None, ("rotary_push", CONFIRMED), ("load_2", CONFIRMED),
                          ("load_1", CONFIRMED), ("tagtrack", _D)]),
    # TIME MODE: held, AUTO CUE on or off.
    # Bits 1, 2 and 6 (codes 0x409, 0x401, 0x420e) are TrackMark, USB REC and
    # DeckSelect to keyCodeAsText, bits 3 and 4 UsbStop (0x8002) for USB 2 and 1.
    *frame_bits("m0x5a", [("back", _D), ("track_mark", _D), ("master_rec", _D), ("usb2_stop", _D),
                          ("usb1_stop", _D), ("quantize", _D), ("deck_select", _D), ("time_mode", CONFIRMED)]),
    *frame_bits("m0x5b", [("menu_utility", _D), ("info", _D), ("taglist", _D), ("browse", CONFIRMED),
                          ("usb2", CONFIRMED), ("usb1", CONFIRMED), ("midi", CONFIRMED), ("rekordbox", CONFIRMED)]),
    # The first change after the player starts only seeds its reference.
    FrameEncoder("select_turn", "m0x5e", _D),

    *mixer_channel(1, 0x24, {**KNOBS, "fader": 0x8}),
    *mixer_channel(2, 0x30, {**KNOBS, "fader": 0x8}),
    # The player also reads a BOOTH MONITOR level at m0x40, a knob the RR
    # does not have: the idle frame keeps it down.
    # The SOUND COLOR FX parameter at m0x46 has no knob either.
    level("mic_eq_low", "m0x3c"),
    level("mic_eq_hi", "m0x3e"),
    level("master_level", "m0x42"),
    level("beat_fx_level_depth", "m0x44"),
    level("headphones_level", "m0x48"),
    level("headphones_mixing", "m0x4a"),
    level("aux_trim", "m0x4e"),
    level("crossfader", "m0x52"),
    *frame_bits("m0x55", [None, None, None, None, ("color_fx_filter", _D), ("color_fx_pitch", _D),
                          ("color_fx_dub_echo", _D), ("color_fx_noise", _D)]),
    # The slide switches: the player's tables turn their bits into the values
    # its switch test page (SwitchTestMode::updateView 0x285ec0) names, AUX OFF,
    # LINE, PORTABLE and MIC OFF, ON, TALKOVER as 0, 1, 2. AUX bits 0, 1, 2 read
    # LINE, OFF, PORTABLE; MIC bits TALKOVER, ON, OFF. BEAT FX reads 0, 1, 2 as
    # REVERB, ECHO, FLANGER and its channel as 2, 1, MASTER.
    FrameField("aux_switch", "m0x55", _D, 1, 0, 3, values=(1, 0, 2)),
    FrameField("mic_switch", "m0x57", _D, 7, 6, 3, values=(2, 1, 0)),
    FrameField("beat_fx_select", "m0x56", _D, 7, 5, 3, values=(1, 0, 2)),
    FrameField("beat_fx_channel", "m0x56", _D, 4, 2, 3, values=(1, 0, 2), stops=("1", "2", "master")),
    # BeatNext and BeatPrev (codes 0x4492, 0x4491).
    *frame_bits("m0x56", [("beat_fx_beat_up", _D), ("beat_fx_beat_down", _D)]),
    # HeadphoneCue (code 0x5020) is bit 1 for channel 1 and bit 0 for channel 2.
    # The player reads a Tap key in bit 3, which the RR's panel does not have.
    *frame_bits("m0x57", [("ch2_cue", _D), ("ch1_cue", _D), ("beat_fx_on", _D), ("beat_fx_tap", _D)]),
]}

# The lamps the player lights are in its frame to the EUP MCU and on GPIO pins,
# and the stand-in sends them back per deck (the subucom_eup_rr row's lamps=).
# The bits are where the player's own formatters put each LED of its table
# (EupMiconTx::formatDeck 0x259af8 and formatCommon):
#   0x00  the deck's 4-byte block; byte 0 two bits a pad, lit and dim
#   0x04  the channel's level meter, 0x06 the master's
#   0x08  frame bytes 0x09-0x0b, the effect keys, CUE 1/2 and TIME MODE
#   0x0b  frame byte 0x17, the USB lamps and MASTER REC
#   0x0c  the GPIO pins, a byte each
LAMPS = {
    "sync": (0x01, 0x80),
    "master": (0x01, 0x40),
    "pad_mode_hot_cue": (0x01, 0x08),
    "pad_mode_beat_loop": (0x01, 0x04),
    "pad_mode_slip_loop": (0x01, 0x02),
    "pad_mode_beat_jump": (0x01, 0x01),
    "cue": (0x02, 0x80),
    "play": (0x02, 0x40),
    "loop_in": (0x02, 0x08),
    "loop_out": (0x02, 0x04),
    "reloop": (0x02, 0x02),
    "master_tempo": (0x03, 0x20),
    "jog_mode": (0x03, 0x01),
    "pad_1": (0x00, 0x40),
    "pad_2": (0x00, 0x10),
    "pad_3": (0x00, 0x04),
    "pad_4": (0x00, 0x01),
    "color_fx_filter": (0x08, 0x01),
    "color_fx_noise": (0x08, 0x02),
    "color_fx_pitch": (0x08, 0x04),
    "color_fx_dub_echo": (0x08, 0x08),
    "beat_fx_on": (0x08, 0x40),
    "beat_fx_tap": (0x08, 0x80),
    "ch1_cue": (0x09, 0x80),
    "ch2_cue": (0x09, 0x40),
    "time_mode": (0x0a, 0x80),
    "usb1_indicator": (0x0b, 0x40),
    "usb2_indicator": (0x0b, 0x20),
    "master_rec": (0x0b, 0x80),
    **{key: (0x0c + i, 0x01) for i, key in enumerate((
        "rekordbox", "midi", "usb1", "usb2", "browse", "taglist", "info", "menu_utility", "quantize",
        "load_1", "load_2"))},
}

# A pad's dim bit is the one above its lit one.
DIM_LAMPS = {f"pad_{n}": (0x00, 0x80 >> 2 * (n - 1)) for n in range(1, 5)}

# The level meters, twelve steps.
METERS = {"channel": (0x04, 12), "master": (0x06, 12)}


resolve = resolver("XDJ-RR", ACTIONS)
