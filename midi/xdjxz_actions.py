#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""The XDJ-XZ side of the controller map: its front panel as the player reads it.

The XDJ-XZ's player (rbp, firmware v1.26) reads five sub-microcontroller
frames: the front-panel (EUP) frame carries each deck's buttons and tempo
slider, the mixer CPU's frame the browse section and the LOAD keys, and each
deck's jog CPU its jog, CUE and PLAY/PAUSE. Its panel row
(linux/families/imx6-pdj/standins.tbl) names the fields: e<off> is the deck's
block of the EUP frame (frame byte off, 0x0c on for the right deck), m<off>
the mixer frame, shared by both decks, and j<off> the deck's own jog frame.
cdj_actions.py defines the frame actions, the line format and the statuses.

Every bit is one the player's own parsers turn into a key code (v1.26
addresses): EupRxDataCheck::checkDeckData 0x2baaf8, MixerCpuCom::disassemble
0x25d7f4 and JogCpuCom::disassemble 0x258cf8. A key's name is the one the
player's debug console gives its code (allinone_debug::button 0x1b848); where
the console has no name for a code, the name is inferred from the keys left
over on the panel and the action is a GUESS.

The mixer itself (faders, EQs, COLOR, the effects, headphones and mics) runs
on the mixer CPU, which does not report those controls to the player.
"""

from cdj_actions import (CONFIRMED, DECODED, GUESS, TWO_DECK_KEYS, FrameEncoder, FrameJog, FrameKey,
                         FrameSlider)

KEYS = TWO_DECK_KEYS


class TempoSlider(FrameSlider):
    """The tempo slider: a 14-bit word at deck byte 0x00 that the player reads
    against the centre word at 0x06 (the idle frame's 0x2000), 0x3ff0 at the
    minus end and 0x10 at the plus end."""

    def at(self, share):
        return f"{self.field}:{round(0x3FF0 - share * 0x3FE0)}:w16"


def _deck_keys(off, names):
    """EUP deck byte `off`'s named bits, bit 0 first."""
    return [FrameKey(name, f"e0x{off:02x}", 1 << bit, status)
            for bit, (name, status) in enumerate(names) if name]


def _mixer_keys(off, names):
    return [FrameKey(name, f"m0x{off:02x}", 1 << bit, status)
            for bit, (name, status) in enumerate(names) if name]


# The jog CPU's frame: a position counter (u16 at 0x0a), a pulse period (u16
# at 0x08, 0 and 0xffff stopped) and a byte at 0x05 the player passes to its
# jog speed guesser as the direction. Neither the counts per turn nor the
# period at 33 1/3 rpm has been measured.
JOG = {"position": "j0x0a", "period": "j0x08", "direction": ("j0x05", 0x01),
       "counts_per_turn": 3240, "nominal_period": 555.5556}

_D = DECODED
ACTIONS = {a.name: a for a in [
    *_deck_keys(0x04, [(f"pad_{i}", _D) for i in range(1, 9)]),
    *_deck_keys(0x05, [("pad_mode_hot_cue", _D), ("pad_mode_beat_loop", _D),
                       ("pad_mode_slip_loop", _D), ("pad_mode_beat_jump", _D)]),
    *_deck_keys(0x08, [("shift", _D)]),
    # Bit 4 (code 0x8002, USB STOP) is in each deck's block: USB 1's on the
    # left deck's, USB 2's on the right's, by the panel's order.
    *_deck_keys(0x09, [("scan_fwd", _D), ("scan_rev", _D), ("track_fwd", _D), ("track_rev", _D),
                       ("usb_stop", _D)]),
    # Bit 7 (code 0x4109) has no console name; TEMPO RESET is left over.
    *_deck_keys(0x0a, [("reloop_exit", _D), ("slip_mode", _D), ("direction_rev", _D),
                       ("jog_mode", _D), ("master", _D), ("sync", _D), ("master_tempo", _D),
                       ("tempo_reset", GUESS)]),
    # Bit 2 (code 0x4118) has no console name; 4/8 BEAT is left over.
    *_deck_keys(0x0b, [("loop_in", _D), ("loop_out", _D), ("four_beat_loop", GUESS),
                       ("tempo_range", _D), ("call_fwd", _D), ("call_rev", _D),
                       ("memory", _D), ("delete", _D)]),
    TempoSlider("tempo", "e0x00", _D),
    # The common bytes after the deck blocks, a whole byte each
    # (EupRxDataCheck::checkOtherData 0x2ba898): 0x1a is TRACK MARK (code
    # 0x402); 0x1b's code 0x401 has no console name, MASTER REC is left over.
    FrameKey("track_mark", "e0x1a", 0x01, _D),
    FrameKey("master_rec", "e0x1b", 0x01, GUESS),

    # 0x13 bit 5 (code 0x205) has no console name; LINK is the source key left over.
    *_mixer_keys(0x13, [("browse", CONFIRMED), ("taglist", _D), ("info", _D), ("menu_utility", _D),
                        ("rekordbox", _D), ("link", GUESS), ("usb1", CONFIRMED), ("usb2", _D)]),
    # Bits 2 and 3 (codes 0x420d, 0x020e) have no console names: TRACK FILTER
    # and SHORTCUT are the keys left over.
    *_mixer_keys(0x12, [("back", _D), ("tagtrack", _D), ("track_filter", GUESS), ("shortcut", GUESS),
                        ("load_1", CONFIRMED), ("load_2", CONFIRMED), ("time_mode", _D), ("quantize", _D)]),
    FrameKey("rotary_push", "m0x10", 0x01, CONFIRMED),
    # The first change after the player starts only seeds its reference.
    FrameEncoder("select_turn", "m0x16", CONFIRMED),

    # A whole byte each: any bit set is the key held.
    FrameKey("play_pause", "j0x07", 0x01, CONFIRMED),
    FrameKey("cue", "j0x06", 0x01, _D),
    FrameKey("jog_touch", "j0x04", 0x01, _D),
    FrameJog("jog", GUESS, **JOG),
]}

# The deck front-panel lamps go to the EUP MCU in 0x34-byte blocks, one per
# deck, inside the 0x74-byte EUP TX frame (deck byte 0x04 on, deck 2's block
# 0x34 bytes further; EupMiconTx::formatDeck 0x26bd70, getDataFormatSize
# 0x26ca28). The stand-in relays each block back as the deck's `pnl` state with
# the panel row's lamps= arg, so LAMPS and PAD_COLOURS offsets are from the
# block start.
#
# The block (formatDeck, deck 2's object block 0x34 bytes on from deck 1's):
#   +0x00..0x2f   twelve full-colour LEDs, 4 bytes each (setFullColorLed
#                 0x26caf8): a flag byte then three colour bytes (B, G, R),
#                 each scaled to a small level; the flag's bit 0 is set when the
#                 LED is dark. Any colour byte non-zero means lit. In order:
#                 the four pad-mode LEDs (LedDef IDs 0x0e-0x11) then pads 1-8
#                 (IDs 0x12-0x19).
#   +0x30 bit 0   a USB LED (from ui::s_usb_led_sts, per deck).
#   +0x32 bits 0-7  eight single-bit deck status LEDs (SLIP, SYNC, MASTER,
#                 MASTER TEMPO, JOG MODE and the loop group), each a 2-D lookup
#                 into the LedStat map. Which bit is which role is not resolved:
#                 the player does not send this EUP frame under the emulator
#                 (its panel-link TX thread is signalled only on an LED change
#                 and never posts one here, idle or playing), so no block could
#                 be captured to tie the bits to names. PLAY/CUE are on the jog
#                 assembly, driven on the jog-CPU frame, not here.
#
# PAD_COLOURS: role -> the 4-byte colour LED's offset in the block. The pads
# render lit/colour from (block[off+1], block[off+2], block[off+3]) = (B, G, R).
PAD_COLOURS = {
    "pad_mode_hot_cue": 0x00,
    "pad_mode_beat_loop": 0x04,
    "pad_mode_slip_loop": 0x08,
    "pad_mode_beat_jump": 0x0c,
    **{f"pad_{i}": 0x10 + 4 * (i - 1) for i in range(1, 9)},
}

# role -> (byte, mask) in the block, as midi/leds.py lamp_lit reads it. The
# eight status bits in byte 0x32 are left unbound: their roles are not yet
# known (see above) and the project wires only lamps the firmware is measured
# to send.
LAMPS = {
    "usb": (0x30, 0x01),
}


def resolve(name):
    if name in ACTIONS:
        return ACTIONS[name]
    raise KeyError(f"unknown XDJ-XZ action {name!r}; known: {', '.join(sorted(ACTIONS))}")
