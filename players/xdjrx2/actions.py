# SPDX-License-Identifier: GPL-2.0-or-later
"""The XDJ-RX2 side of the controller map: its front panel as the player reads it.

The XDJ-RX2's player (rbp, firmware v1.43) reads two sub-microcontroller
frames: the EUP's carries each deck's buttons, tempo slider and jog in the
XDJ-RR's deck block, and after the blocks the browse section, the LOAD keys
and the mixer knobs; the SUB's carries each deck's PLAY, CUE and performance
pads and the channel faders and crossfader. Its panel row
(linux/families/imx6-pdj/standins.tbl) names the fields: e<off> is the
deck's EUP block (frame byte 0x04 on for the left deck, 0x14 for the right),
m<off> a byte of the whole EUP frame, s<off> the deck's SUB block (0x04 left,
0x08 right) and f<off> a byte of the whole SUB frame. cdj_actions.py defines
the frame actions, the line format and the statuses.

Every bit is one the player's own parsers turn into a key code (v1.43
addresses): EupRxDataCheck::checkDeckData 0x2f7958, checkOtherData 0x2f8538
and checkMixerData 0x2f7684, SubRxDataCheck::checkDeckData 0x2f6ffc,
checkMixerData 0x2f759c and checkOtherData 0x2f6f4c. A key's name is the one
the player's debug console gives its code (allinone_debug::button 0x21090) or,
for a code the console does not name, KeyInput::keyCodeAsText's.
"""

from midi.cdj_actions import CONFIRMED, DECODED, TWO_DECK_KEYS, FrameEncoder, FrameField, frame_bits, resolver
from players.xdjrr.actions import JOG as RR_JOG, KNOBS, deck_keys, level, mixer_channel
from players.xdjxz.actions import RGB_LAMPS as XZ_RGB_LAMPS, pad_lit, pad_rgb  # noqa: F401

KEYS = TWO_DECK_KEYS

# The XDJ-RR's jog fields; the RX2's guesser is built for 1620 counts a turn
# in 2.667 us ticks (0x2f3cec): a period of 1.8 s / 1620 / 2.667 us = 416.67
# at 33 1/3 rpm.
JOG = {**RR_JOG, "counts_per_turn": 1620, "nominal_period": 416.67}

_D = DECODED
ACTIONS = {a.name: a for a in [
    *deck_keys(JOG),
    # VINYL SPEED ADJUST, TouchReleaseKnob (code 0x4121).
    level("vinyl_speed_adjust", "e0x02"),
    *frame_bits("e0x0d", [("slip_mode", _D)]),
    *frame_bits("e0x0e", [None, ("direction_rev", _D)]),
    *frame_bits("s0x02", [(f"pad_{i}", _D) for i in range(1, 9)]),
    *frame_bits("s0x03", [("pad_mode_beat_jump", _D), ("pad_mode_slip_loop", _D), ("pad_mode_beat_loop", _D),
                          ("pad_mode_hot_cue", _D), None, None, ("play_pause", CONFIRMED), ("cue", _D)]),

    # Bit 2 (code 0x20c) is Shortcut, bit 3 (0x420d) TrackFilter.
    *frame_bits("m0x5d", [None, None, ("shortcut", _D), ("track_filter", _D),
                          ("rotary_push", CONFIRMED), ("load_2", CONFIRMED), ("load_1", CONFIRMED),
                          ("tagtrack", _D)]),
    # TIME MODE: held, AUTO CUE on or off.
    # Bits 1 and 2 are TrackMark and USB REC, bits 3 and 4 UsbStop (0x8002) for
    # USB 2 and 1.
    *frame_bits("m0x5e", [("back", _D), ("track_mark", _D), ("master_rec", _D), ("usb2_stop", _D),
                          ("usb1_stop", _D), ("quantize", _D), None, ("time_mode", _D)]),
    *frame_bits("m0x5f", [("menu_utility", _D), ("info", _D), ("taglist", _D), ("browse", _D),
                          ("usb2", _D), ("usb1", CONFIRMED), ("midi", _D), ("rekordbox", _D)]),
    # The first change after the player starts only seeds its reference.
    FrameEncoder("select_turn", "m0x54", _D),
    # BEAT FX TIME, the counter after it, read the same way.
    FrameEncoder("beat_fx_time", "m0x56", _D),

    *mixer_channel(1, 0x24, KNOBS),
    *mixer_channel(2, 0x34, KNOBS),
    # DECK, LINE, PHONO: 0, 1, 2 to the player's switch test page
    # (SwitchTestMode::updateView 0x2a9bac), which its parser makes of bits
    # 7-6 of the channel block's +0xf reading 2, 0 and 1.
    *[FrameField(f"ch{n}_input", field, _D, 7, 6, 3, values=(2, 0, 1)) for n, field in ((1, "m0x33"), (2, "m0x43"))],
    level("aux_trim", "m0x40"),
    level("mic_eq_low", "m0x44"),
    level("mic_eq_hi", "m0x46"),
    level("booth_monitor", "m0x48"),
    level("master_level", "m0x4a"),
    level("beat_fx_level_depth", "m0x4c"),
    level("color_fx_parameter", "m0x4e"),
    level("headphones_level", "m0x50"),
    level("headphones_mixing", "m0x52"),
    level("ch1_fader", "f0x0e"),
    level("ch2_fader", "f0x12"),
    level("crossfader", "f0x16"),
    *frame_bits("m0x59", [None, None, None, None, ("color_fx_filter", _D), ("color_fx_sweep", _D),
                          ("color_fx_dub_echo", _D), ("color_fx_noise", _D)]),
    # BeatNext and BeatPrev (codes 0x4492, 0x4491), then the channel and effect
    # selectors, both counted down from their clockwise end.
    *frame_bits("m0x5a", [("beat_fx_beat_up", _D), ("beat_fx_beat_down", _D)]),
    FrameField("beat_fx_channel", "m0x5a", _D, 4, 2, 7, values=(6, 5, 4, 3, 2, 1, 0),
               stops=("cf_b", "cf_a", "mic", "aux", "1", "2", "master")),
    FrameField("beat_fx_select", "m0x5a", _D, 7, 5, 8, values=(7, 6, 5, 4, 3, 2, 1, 0)),
    # HeadphoneCue (code 0x5020) is bit 1 for channel 1 and bit 0 for channel
    # 2; MasterCue (0x5021) has a byte of its own.
    *frame_bits("m0x5b", [("ch2_cue", _D), ("ch1_cue", _D), ("beat_fx_on", _D), ("beat_fx_tap", _D)]),
    *frame_bits("m0x58", [None] * 7 + [("master_cue", _D)]),
    # The slide switches, by the values the test page names: AUX bits 0, 1, 2
    # read 0 dB, OFF, +12 dB; the crossfader curve CENTER, LEFT, RIGHT; MIC
    # TALKOVER, ON, OFF.
    FrameField("aux_switch", "m0x59", _D, 1, 0, 3, values=(1, 0, 2)),
    FrameField("crossfader_curve", "m0x5b", _D, 5, 4, 3, values=(1, 0, 2)),
    FrameField("mic_switch", "m0x5b", _D, 7, 6, 3, values=(2, 1, 0)),
]}

# The lamps the player lights are in its frames to the two MCUs and on GPIO
# pins, and the stand-in sends them back per deck (the subucom_eup_rx row's
# lamps=). The bits are where the player's own formatters put each LED of its
# table (EupMiconTx::formatDeck 0x279c98 and formatCommon):
#   0x00  the deck's 4-byte block
#   0x04  the channel's level meter, 0x06 the master's
#   0x08  frame byte 0x0a, the mixer's CUE keys and MASTER REC
#   0x09  frame byte 0x13, the effect keys
#   0x0a  the deck's twelve full-colour LEDs, from the SUB frame
#   0x3a  its LOOP keys, from the SUB frame
#   0x3b  the GPIO pins, a byte each
LAMPS = {
    "sync": (0x01, 0x40),
    "master": (0x01, 0x20),
    "slip_mode": (0x01, 0x80),
    "jog_mode": (0x02, 0x08),
    "master_tempo": (0x03, 0x08),
    "direction_rev": (0x03, 0x01),
    "play": (0x03, 0x02),
    "cue": (0x03, 0x04),
    "reloop": (0x03, 0x10),
    "usb_indicator": (0x03, 0x80),
    "ch1_cue": (0x08, 0x20),
    "ch2_cue": (0x08, 0x10),
    "master_cue": (0x08, 0x08),
    "master_rec": (0x08, 0x80),
    "color_fx_filter": (0x09, 0x01),
    "color_fx_sweep": (0x09, 0x02),
    "color_fx_dub_echo": (0x09, 0x04),
    "color_fx_noise": (0x09, 0x08),
    "beat_fx_on": (0x09, 0x40),
    "beat_fx_tap": (0x09, 0x80),
    "loop_in": (0x3a, 0x80),
    "loop_out": (0x3a, 0x40),
    **{key: (0x3b + i, 0x01) for i, key in enumerate((
        "rekordbox", "midi", "usb1", "usb2", "browse", "taglist", "info", "menu_utility", "quantize",
        "load_1", "load_2"))},
}

# The full-colour LEDs, laid out as the XDJ-XZ's.
RGB_LAMPS = {key: 0x0a + at for key, at in XZ_RGB_LAMPS.items()}

# The level meters, twelve steps.
METERS = {"channel": (0x04, 12), "master": (0x06, 12)}

# The jog display's light, byte 0 of the deck's block: 36 positions, 0x00 to
# 0x23, stepped round once in 1.8 s while the track plays.
JOG_POINTER = (0x00, 36)


resolve = resolver("XDJ-RX2", ACTIONS)
