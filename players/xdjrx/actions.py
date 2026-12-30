# SPDX-License-Identifier: GPL-2.0-or-later
"""The XDJ-RX side of the controller map: its front panel as the player reads it.

The XDJ-RX's player (rbp, firmware v2.21) reads one panel-microcontroller
frame for both decks and the mixer, the frame the XDJ-RR's EUP later kept:
each deck's block (frame byte 0x04 on for the left deck, 0x14 for the right)
carries the same bits at the same places, its tempo slider and its jog, and
the bytes after the blocks the mixer and the browse section. Its panel row
(linux/families/imx6-pdj/standins.tbl, the XDJ-RR's) names the fields: e<off>
is the deck's block and m<off> a byte of the whole frame. cdj_actions.py
defines the frame actions, the line format and the statuses.

The deck bits are the ones the player's deck parser (v2.21 0x2841e4) turns
into the key codes the XDJ-RR's parser gives the same bits; the mixer and the
browse bytes are its channel (0x282800, from frame byte 0x24 and 0x34) and
mixer (0x282a98, from 0x44) parsers'. A key's name is the one the player's
debug console gives its code (allinone_debug::button 0x1ec40, whose table
pairs each name with the code listed one entry after it: 'play' 0x4101,
'cue' 0x4102, 'rev' 0x4111, 'quant' 0x4488, 'mark' 0x409, 'tagtrack'
0x420b, 'tap' 0x4486, 'effect' 0x4487, 'noise' 0x5098, 'gate' 0x5097,
'crush' 0x5096, 'filter' 0x5095); where it has none, the name is the one
its key-name lookup gives (0x401 'USB REC'). The deck block's
names were checked on a running deck instead: read this way the table puts
RELOOP on the bit that jumps to the track start.
"""

from midi.cdj_actions import CONFIRMED, DECODED, TWO_DECK_KEYS, FrameEncoder, FrameField, FrameKey, frame_bits, resolver
from players.xdjrr.actions import KNOBS, deck_keys, level, mixer_channel
# The jog is the RX2's, not the RR's: its handler (v2.21 0x283dc4) takes 416.67
# over the pulse period as the turn's speed, 1.0 at 33 1/3 rpm.
from players.xdjrx2.actions import JOG

KEYS = TWO_DECK_KEYS

_D = DECODED
ACTIONS = {a.name: a for a in [
    *deck_keys(JOG),
    FrameKey("direction_rev", "e0x0e", 0x02, _D),
    # VINYL SPEED ADJUST TOUCH/RELEASE, a 10-bit reading like the mixer's
    # (code 0x411d).
    level("vinyl_speed_adjust", "e0x02"),
    *frame_bits("e0x0c", [None, None, None, None, ("pad_4", _D), ("pad_3", _D), ("pad_2", _D), ("pad_1", _D)]),
    *frame_bits("e0x0d", [("slip_mode", _D), ("pad_mode_slip_loop", _D), ("pad_mode_beat_loop", _D),
                          ("pad_mode_hot_cue", _D)]),
    *frame_bits("e0x0f", [None] * 6 + [("play_pause", CONFIRMED), ("cue", _D)]),

    *frame_bits("m0x5d", [None, None, None, None, ("rotary_push", CONFIRMED), ("load_2", CONFIRMED),
                          ("load_1", CONFIRMED), ("tagtrack", _D)]),
    # Bits 4 and 3 send USB STOP (0x8002) for port 1 and 2. Bit 2 sends
    # 0x401, which the player's key-name lookup (v2.21 0x2a6218) calls 'USB
    # REC', and bit 1 0x409, 'TrackMark': pressed on a running player with a
    # stick in USB 2, MASTER REC records the master to PIONEER REC/REC001.WAV
    # there, TRACK MARK closes that file and goes on in REC002.WAV, and MASTER
    # REC again stops, as the manual has it.
    *frame_bits("m0x5e", [("back", _D), ("track_mark", CONFIRMED), ("master_rec", CONFIRMED),
                          ("usb2_stop", CONFIRMED), ("usb1_stop", CONFIRMED), ("quantize", _D)]),
    *frame_bits("m0x5f", [("menu_utility", _D), ("info", _D), ("taglist", _D), ("browse", CONFIRMED)]),
    # The first change after the player starts only seeds its reference.
    FrameEncoder("select_turn", "m0x54", _D),
    # The keys left of the screen are not in the frame: each pulls a GPIO pin
    # of the SoC low, which the player reads through /dev/gpiodrv (v2.21
    # 0x274418 turns pin 0x9f into code 0x202, 0xa1 0x201, 0xa0 and 0x9e 0x203
    # for port 1 and 2, 0x95 0x420c and 0x92 0x430c). Each key was pressed on
    # a running player: 0x9f opens the rekordbox browser, 0xa1 the USB MIDI
    # screen, 0x95 selects DECK 1 or 2, 0x92 switches the time between REMAIN
    # and elapsed and, held, turns AUTO CUE on or off.
    FrameKey("rekordbox", "g0x9f", 1, CONFIRMED),
    FrameKey("midi", "g0xa1", 1, CONFIRMED),
    FrameKey("usb1", "g0xa0", 1, CONFIRMED),
    FrameKey("usb2", "g0x9e", 1, CONFIRMED),
    FrameKey("deck_select", "g0x95", 1, CONFIRMED),
    FrameKey("time_mode", "g0x92", 1, CONFIRMED),

    *mixer_channel(1, 0x24, {**KNOBS, "fader": 0x8}),
    *mixer_channel(2, 0x34, {**KNOBS, "fader": 0x8}),
    # The input lever, DECK or PHONO/LINE: bit 7 of the channel block's +0xf
    # (code 0x5112), set on the deck.
    FrameField("ch1_input", "m0x33", _D, 7, 7, 2, values=(1, 0)),
    FrameField("ch2_input", "m0x43", _D, 7, 7, 2, values=(1, 0)),
    # Codes 0x805 and 0x804; which is HI is not decoded. The MIC LEVEL knobs
    # are not reported.
    level("mic_eq_low", "m0x44"),
    level("mic_eq_hi", "m0x46"),
    level("booth_monitor", "m0x48"),
    level("master_level", "m0x4a"),
    level("beat_fx_level_depth", "m0x4c"),
    level("crossfader", "m0x4e"),
    level("headphones_level", "m0x50"),
    level("headphones_mixing", "m0x52"),
    # BEAT EFFECTS TIME, read as the selector's counter is (code 0x448a).
    FrameEncoder("beat_fx_time", "m0x56", _D),
    # SOUND COLOR FX, each sent for both channels.
    *frame_bits("m0x59", [None, None, None, None, ("color_fx_filter", _D), ("color_fx_crush", _D),
                          ("color_fx_gate_comp", _D), ("color_fx_noise", _D)]),
    # BEAT > and < (codes 0x4494, 0x4493), each stepping the beat effect's
    # beat count on the screen whether the effect is on or not. Below them the
    # effect (0x448d, eight stops) and channel (0x448e, six) selectors,
    # counted from their clockwise end: ROLL and MASTER read 0, DELAY 7 and
    # channel 1 5.
    *frame_bits("m0x5a", [("beat_fx_beat_up", CONFIRMED), ("beat_fx_beat_down", CONFIRMED)]),
    FrameField("beat_fx_channel", "m0x5a", _D, 4, 2, 6, values=(5, 4, 3, 2, 1, 0),
               stops=("1", "2", "mic", "cf_1", "cf_2", "master")),
    FrameField("beat_fx_select", "m0x5a", _D, 7, 5, 8, values=(7, 6, 5, 4, 3, 2, 1, 0)),
    # The channel CUE keys (code 0x5014 for channel 1 and 2), BEAT EFFECTS
    # ON/OFF and TAP; the MIC OFF/ON/TALK OVER lever (0x803) and the
    # crossfader curve (0x6010), three stops each, in the bits left over. The
    # player's switch test page (0x240a2c) names their values LEFT, CENTER,
    # RIGHT and OFF, ON, TALKOVER; its parser makes 1, 0, 2 of both fields'
    # bits 0, 1, 2.
    *frame_bits("m0x5b", [("ch2_cue", _D), ("ch1_cue", _D), ("beat_fx_on", _D), ("beat_fx_tap", _D)]),
    FrameField("crossfader_curve", "m0x5b", _D, 5, 4, 3, values=(1, 0, 2)),
    FrameField("mic_switch", "m0x5b", _D, 7, 6, 3, values=(1, 0, 2)),
]}

# The lamps the player lights are in its frame to the panel MCU and on GPIO
# pins, and the stand-in sends them back per deck (the subucom_eup_xdjrx row's
# lamps=). The bits are where the player's own formatters (v2.21 0x21abe8 for a
# deck, 0x21c880 for the rest) put each LED of its table:
#   0x00  the deck's 4-byte block, laid out as the XDJ-RX2's
#   0x04  the channel's level meter, 0x06 the master's
#   0x08  frame bytes 0x0a and 0x0b, the mixer's CUE keys and the browse keys
#   0x0a  frame byte 0x13, the effect keys
#   0x0b  the GPIO pins, a byte each
LAMPS = {
    "sync": (0x01, 0x40),
    "master": (0x01, 0x20),
    "slip_mode": (0x01, 0x80),
    "jog_mode": (0x02, 0x08),
    "pad_mode_hot_cue": (0x02, 0x04),
    "pad_mode_beat_loop": (0x02, 0x02),
    "pad_mode_slip_loop": (0x02, 0x01),
    "pad_1": (0x02, 0x80),
    "pad_2": (0x02, 0x40),
    "pad_3": (0x02, 0x20),
    "pad_4": (0x02, 0x10),
    "master_tempo": (0x03, 0x08),
    "direction_rev": (0x03, 0x01),
    "play": (0x03, 0x02),
    "cue": (0x03, 0x04),
    "loop_in": (0x03, 0x40),
    "loop_out": (0x03, 0x20),
    "reloop": (0x03, 0x10),
    "usb_indicator": (0x03, 0x80),
    "ch1_cue": (0x08, 0x20),
    "ch2_cue": (0x08, 0x10),
    "master_rec": (0x08, 0x80),
    "browse": (0x09, 0x80),
    "taglist": (0x09, 0x40),
    "info": (0x09, 0x20),
    "menu_utility": (0x09, 0x10),
    "color_fx_filter": (0x0a, 0x01),
    "color_fx_crush": (0x0a, 0x02),
    "color_fx_gate_comp": (0x0a, 0x04),
    "color_fx_noise": (0x0a, 0x08),
    "beat_fx_on": (0x0a, 0x40),
    "beat_fx_tap": (0x0a, 0x80),
    **{key: (0x0b + i, 0x01) for i, key in enumerate(("rekordbox", "midi", "usb1", "usb2"))},
}

# The level meters, twelve steps.
METERS = {"channel": (0x04, 12), "master": (0x06, 12)}

# The jog display's light, byte 0 of the deck's block: 36 positions, 0x00 to
# 0x23, stepped round while the track plays.
JOG_POINTER = (0x00, 36)


resolve = resolver("XDJ-RX", ACTIONS)
