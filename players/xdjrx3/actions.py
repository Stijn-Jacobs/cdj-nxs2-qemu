# SPDX-License-Identifier: GPL-2.0-or-later
"""The XDJ-RX3 side of the controller map: its front panel as the player reads it.

The XDJ-RX3's player (rbp, firmware v1.20) reads two panel MCUs: the EUP
frame carries each deck's buttons, tempo slider and platter, the browse
section and the mixer's knobs; the SUB frame each deck's PLAY, CUE and
performance pads, and the faders. Its two jog CPUs only drive the jog
displays. Its panel row (linux/families/imx6-pdj/standins.tbl) names the
fields: e<off> is the deck's block of the EUP frame (frame byte off, 0x10 on
for the right deck), m<off> the EUP frame's shared bytes, s<off> the deck's
block of the SUB frame (4 bytes on for the right deck) and f<off> the SUB
frame's faders. cdj_actions.py defines the frame actions, the line format and
the statuses.

Every bit is one the player's own parsers turn into a key code (v1.20
addresses): EupRxDataCheck::checkDeckData 0x37eecc, ::checkOtherData
0x37fb04 and SubRxDataCheck::checkDeckData 0x37e570. checkOtherData tests
some bits out of line, after a branch on the byte, so a bit's byte is the one
tested before the branch, not the one loaded last. A key's name is the one
the player's debug console gives its code (allinone_debug::button 0x1df3c);
where the console has no name for a code, KeyInput::keyCodeAsText 0x37cde4
has one.

The player mixes in software from the mixer fields, 10-bit little-endian
readings (EupRxDataCheck::checkMixerData 0x37ebf8, SubRxDataCheck::checkMixerData
0x37eb10), so the faders and knobs here change the sound.
"""

from midi.cdj_actions import (CONFIRMED, DECODED, TWO_DECK_KEYS, FrameEncoder, FrameField, FrameJog,
                              FrameKey, FrameSlider, frame_bits, resolver)
from players.xdjxz.actions import TempoSlider

KEYS = TWO_DECK_KEYS


# The platter is in the deck's EUP block: a position counter (u16 at 0x0e), a
# pulse period (u16 at 0x0c, 0 and 0xffff stopped) and at 0x10 the touch (bit
# 0) and a direction bit (bit 1) that the player's speed guesser
# (JogSpeedGuesser::notifyJogMove 0x36624c) negates the speed by. That bit is
# set for a backward turn: with it set a forward-counting platter slows the
# playing deck, with it clear speeds it up. Neither the counts per turn nor
# the period at 33 1/3 rpm has been measured.
JOG = {"position": "e0x0e", "period": "e0x0c", "direction": ("e0x10", 0x02), "set_is_reverse": True,
       "touch": ("e0x10", 0x01), "counts_per_turn": 1620, "nominal_period": 416.67}


def _mixer_channel(n):
    """Channel n's EUP block (0x24, 0x34) and its SUB fader (0x0e, 0x12)."""
    block = 0x24 + 0x10 * (n - 1)
    return [FrameSlider(f"ch{n}_eq_hi", f"m0x{block:02x}", DECODED),
            FrameSlider(f"ch{n}_trim", f"m0x{block + 2:02x}", DECODED),
            FrameSlider(f"ch{n}_eq_low", f"m0x{block + 4:02x}", DECODED),
            FrameSlider(f"ch{n}_eq_mid", f"m0x{block + 6:02x}", DECODED),
            FrameSlider(f"ch{n}_color", f"m0x{block + 0x0a:02x}", DECODED),
            FrameSlider(f"ch{n}_fader", f"f0x{0x0e + 4 * (n - 1):02x}", DECODED),
            # Bits 7-6 of +0xf: 2 plays the deck, which the panel prints
            # first; the player's switch test page (SwitchTestMode::updateView
            # 0x312314) has 0 as LINE and 1 as PHONO.
            FrameField(f"ch{n}_input", f"m0x{block + 0x0f:02x}", CONFIRMED, 7, 6, 3, values=(2, 0, 1))]


_D = DECODED
ACTIONS = {a.name: a for a in [
    # Bit 2 (code 0x4121) has no console name; VINYL SPEED ADJ. ON/OFF is the
    # deck key left over.
    *frame_bits("e0x11", [("slip_mode", _D), (None, None), ("vinyl_speed_adjust", CONFIRMED), ("quantize", _D),
                          ("scan_fwd", _D), ("scan_rev", _D), ("track_fwd", _D), ("track_rev", _D)]),
    *frame_bits("e0x12", [("shift", _D), ("direction_rev", _D), ("master_tempo", _D), ("tempo_range", _D),
                          ("master", _D), ("sync", _D), ("jog_mode", _D), ("reloop_exit", _D)]),
    # Bit 1 (code 0x410c) has no console name; it sits beside LOOP OUT's 0x410d.
    *frame_bits("e0x13", [("loop_out", _D), ("loop_in", CONFIRMED), ("memory", _D), ("delete", _D),
                          ("call_fwd", _D), ("call_rev", _D)]),
    TempoSlider("tempo", "e0x04", _D),
    FrameKey("jog_touch", *JOG["touch"], _D),
    FrameJog("jog", CONFIRMED, **JOG),

    *frame_bits("s0x06", [(f"pad_{i}", _D) for i in range(1, 9)]),
    *frame_bits("s0x07", [("pad_mode_beat_jump", _D), ("pad_mode_slip_loop", _D), ("pad_mode_beat_loop", _D),
                          ("pad_mode_hot_cue", _D), (None, None), (None, None), ("play_pause", CONFIRMED),
                          ("cue", _D)]),

    # The keys above the screen, in their order on the panel. KeyInput::
    # keyCodeAsText (0x37cde4) names the codes the console does not: 0x204
    # PlayList, 0x205 Search.
    *frame_bits("m0x5c", [(None, None), (None, None), ("menu_utility", _D), ("search", CONFIRMED), ("playlist", CONFIRMED),
                          ("taglist", _D), ("browse", _D), ("source", CONFIRMED)]),
    # keyCodeAsText names 0x210 Shortcut and 0x420f TrackFilter.
    *frame_bits("m0x5d", [(None, None), (None, None), ("shortcut", CONFIRMED), ("track_filter", _D),
                          ("rotary_push", CONFIRMED), ("load_2", CONFIRMED), ("load_1", CONFIRMED)]),
    # Bits 4 and 3 both send USB STOP (0x8002), one per USB port, which port
    # each is not decoded; keyCodeAsText names 0x401 USB REC, which is MASTER REC.
    *frame_bits("m0x5e", [("back", _D), ("track_mark", _D), ("master_rec", _D), ("usb2_stop", _D),
                          ("usb1_stop", _D)]),
    FrameKey("tagtrack", "m0x5d", 0x80, _D),
    # The two 16-bit counters (checkOtherData 0x37fe90, 0x37ff3c): the one at
    # 0x54 sends 0x420c, the code the browser scrolls by
    # (KeyInput::isCursorScroll), the one at 0x56 sends 0x448e, a mixer code
    # beside the BEAT FX selectors' 0x448b and 0x448c: BEAT FX TIME, which
    # moves the effect's time readout by one a detent. The first change after
    # the player starts only seeds a counter's reference.
    FrameEncoder("select_turn", "m0x54", DECODED),
    FrameEncoder("beat_fx_time", "m0x56", DECODED),

    *_mixer_channel(1), *_mixer_channel(2),
    FrameSlider("crossfader", "f0x16", _D),
    FrameSlider("booth_monitor", "m0x48", _D),
    FrameSlider("master_level", "m0x4a", _D),
    FrameSlider("headphones_level", "m0x50", _D),
    FrameSlider("headphones_mixing", "m0x52", _D),
    FrameSlider("mic_eq_hi", "m0x46", _D),
    FrameSlider("mic_eq_low", "m0x44", _D),
    FrameSlider("beat_fx_level_depth", "m0x4c", _D),
    # Code 0x50a7 (sent for both channels) and 0x440a are PARAMETER and AUX TRIM
    # on the player's own volume test page (VolumeTestMode 0x315aac). PARAMETER
    # sets how loud NOISE is, on top of COLOR: 0.15 of full scale at its centre,
    # which a loud track hides, and twelve times that at its end. The MIC LEVEL
    # knobs are not reported.
    FrameSlider("color_fx_parameter", "m0x4e", _D),
    FrameSlider("aux_trim", "m0x40", _D),
    # The BEAT FX selector (code 0x448b) is a 4-bit Gray code: the player's
    # table at 0x4e0a08 turns codes 0, 1, 3, 2, ... into effects 0, 1, 2, 3,
    # ..., and leaves only the last two codes, 9 and 8, unused, so the 14
    # stops from DELAY clockwise are the first 14 codes. The channel selector
    # (code 0x448c) reads 0-6, which the table at 0x4e0a48 turns into the
    # player's channel numbers; BeatFxChColor 0x124be4 names those by the
    # channels it checks for each (1, 2, MIC, A as 1, B as 2, MASTER, AUX).
    # Its stops run CROSS FADER A, B, MIC, AUX, 1, 2, MASTER.
    FrameField("beat_fx_select", "m0x58", DECODED, 3, 0, 14,
               values=(0, 1, 3, 2, 6, 7, 5, 4, 12, 13, 15, 14, 10, 11)),
    FrameField("beat_fx_channel", "m0x5a", DECODED, 4, 2, 7, values=(5, 6, 4, 3, 2, 1, 0),
               stops=("cf_a", "cf_b", "mic", "aux", "1", "2", "master")),

    # The slide switches: MIC OFF/ON/TALK OVER, CROSSFADER CURVE and AUX
    # OFF/LINE/PORTABLE, in the bits of the keys' bytes that the keys leave
    # over. The curve is printed THRU, smooth, sharp: on the VM 1 leaves
    # channel 1 at full level across the crossfader, 0 and 2 cut it at the far
    # end, and at the centre 0 has it 3 dB down and 2 at full level. The tables
    # behind MicSW (0x4e09e8) and AuxGainSw (0x4e09e0) turn the other two
    # switches' bits into their printed order.
    FrameField("mic_switch", "m0x5b", _D, 7, 6, 3, values=(2, 1, 0)),
    FrameField("crossfader_curve", "m0x5b", CONFIRMED, 5, 4, 3, values=(1, 0, 2)),
    FrameField("aux_switch", "m0x59", _D, 1, 0, 3, values=(1, 0, 2)),

    # The mixer keys. SOUND COLOR FX: codes 0x50a1-0x50a6 run in the DJM's
    # order, of which the console names DUB ECHO, SWEEP, NOISE and FILTER;
    # 0x50a1 and 0x50a5 are SPACE and CRUSH by their place in it, by the lamps
    # they light and by what they do to the sound.
    *frame_bits("m0x59", [(None, None), (None, None), ("color_fx_crush", CONFIRMED), ("color_fx_space", CONFIRMED),
                          ("color_fx_filter", _D), ("color_fx_sweep", _D), ("color_fx_dub_echo", _D),
                          ("color_fx_noise", _D)]),
    # Code 0x5020 has no console name; it is sent for channel 1 (bit 1) and 2
    # (bit 0), beside each channel's fader code 0x501e: the channel CUE keys,
    # the only other keys a channel has.
    *frame_bits("m0x5b", [("ch2_cue", _D), ("ch1_cue", _D), ("beat_fx_on", _D), ("beat_fx_tap", _D)]),
    # Codes 0x4490 and 0x4491 have no console names. They are BEAT > and <: one
    # takes the effect from 1 beat to 3/4 and 1/2, the other back. 0x4408,
    # beside MASTER CUE's 0x4407, is the headphones section's other CUE.
    *frame_bits("m0x5a", [("beat_fx_beat_up", CONFIRMED), ("beat_fx_beat_down", CONFIRMED)]),
    *frame_bits("m0x58", [(None, None)] * 6 + [("link_cue", _D), ("master_cue", _D)]),
]}

# The lamps go back to the EUP MCU in the player's TX frame, a 4-byte block a
# deck (EupMiconTx::formatDeck 0x2dd9d0; the left deck's at frame byte 0, the
# right deck's at 4), as (byte, mask) in the block, each lit and put out by
# its key on a running player. REV lit nothing there; block byte 3 bit 0, the
# XDJ-RX2's REV, flashes at 5 Hz whenever a track is cued. The stand-in adds
# the frame's byte 0x13 to both blocks, at 0x04: EupMiconTx::formatCommon
# 0x2dea50 puts LED 48 in its bit 6, the LED Mixer::checkLedStat 0x2d0874
# flashes while the mixer reports BEAT FX on, set while it is dark. The
# byte's other bits are dark while set too: the SOUND COLOR FX key last
# pressed flashes in its own bit (LEDs 41-46) and TAP clears bit 7 (LED 47)
# for each tap. QUANTIZE is lit at power-on and goes dark and lit again with
# its key; VINYL SPEED ADJ. lights and goes dark with its.
LAMPS = {
    "sync": (0x01, 0x40),
    "master": (0x01, 0x20),
    "slip": (0x01, 0x80),
    "quantize": (0x01, 0x04),
    "vinyl_speed_adjust": (0x01, 0x02),
    "jog_mode": (0x02, 0x08),
    "master_tempo": (0x03, 0x08),
    "color_fx_filter": (0x04, -0x01),
    "color_fx_sweep": (0x04, -0x02),
    "color_fx_dub_echo": (0x04, -0x04),
    "color_fx_noise": (0x04, -0x08),
    "color_fx_crush": (0x04, -0x10),
    "color_fx_space": (0x04, -0x20),
    "beat_fx_on": (0x04, -0x40),
    "beat_fx_tap": (0x04, -0x80),
    "reloop": (0x03, 0x10),
    "usb_indicator": (0x03, 0x80),
    "ch1_cue": (0x39, 0x20),
    "ch2_cue": (0x39, 0x10),
    "master_cue": (0x39, 0x08),
    "link_cue": (0x39, 0x04),
    "master_rec": (0x39, 0x80),
    "track_mark": (0x39, 0x40),
    "loop_in": (0x3a, 0x80),
    "loop_out": (0x3a, 0x40),
    "cue": (0x3a, 0x20),
    "play": (0x3a, 0x10),
    **{key: (0x3b + i, 0x01) for i, key in enumerate((
        "source", "browse", "taglist", "playlist", "search", "menu_utility", "load_1", "load_2"))},
}

# The level meters, eleven steps.
METERS = {"channel": (0x35, 11), "master": (0x37, 11)}

# The pads' LEDs go to the SUB MCU: SubMiconTx::formatDeck 0x2dfc50 fills
# twelve full-colour LEDs a deck, the left deck's at SUB TX frame byte 0x00,
# the right deck's at 0x30. The stand-in adds each deck's twelve to its block
# from block byte 0x05: four bytes an LED, a flag whose bit 0 is set while the
# LED is dark and then the colour as B, G, R. In order: the deck's HOT CUE,
# BEAT LOOP, SLIP LOOP and BEAT JUMP keys and its pads 1-8, each lit by its key
# on the VM.
_LED = 0x05
RGB_LAMPS = {
    "pad_mode_hot_cue": _LED,
    "pad_mode_beat_loop": _LED + 0x04,
    "pad_mode_slip_loop": _LED + 0x08,
    "pad_mode_beat_jump": _LED + 0x0c,
    **{f"pad_{i}": _LED + 0x10 + 4 * (i - 1) for i in range(1, 9)},
}


def pad_rgb(frame, off):
    """The (r, g, b) of the LED at block offset `off`; black while it is dark or off-block."""
    if off + 4 > len(frame) or frame[off] & 0x01:
        return (0, 0, 0)
    return frame[off + 3], frame[off + 2], frame[off + 1]


resolve = resolver("XDJ-RX3", ACTIONS)
