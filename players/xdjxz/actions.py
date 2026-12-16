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
on the mixer CPU, which does not report those controls to the player. The
face's mixer controls therefore name their own fields, in a controls frame of
their own (field letter `x`): mixer_fields.json lists each control by name and
kind, and its `layout` says where in the frame each one sits. The faders and
the BROWSE counter in it are the mixer MCU's own inputs, not the panel chip's
(mixer_panel.json's `inputs` says which pin each moves). A control the
layout does not place yet is an unbound action that carries its name and
sends nothing.
"""

import json
import os

from cdj_actions import (CONFIRMED, DECODED, GUESS, TWO_DECK_KEYS, UNBOUND, Action, FrameByte, FrameEncoder,
                         FrameField, FrameJog, FrameKey, FrameSlider, resolver)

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
# jog speed guesser as the direction. The guesser negates the speed when that
# byte is non-zero (JogSpeedGuesser::notifyJogMove 0x25bfdc), so set is a
# backward turn. It is built for 3240 counts a turn and a period counted in
# 1.92 us ticks (0x25c4a4), and reads 1.0 for a turn in 1.8 s (33 1/3 rpm):
# a period of 1.8 s / 3240 / 1.92 us = 289.35. The byte at 0x04 is the top
# plate's touch (code 0x4306).
JOG = {"position": "j0x0a", "period": "j0x08", "direction": ("j0x05", 0x01), "set_is_reverse": True,
       "touch": ("j0x04", 0x01), "counts_per_turn": 3240, "nominal_period": 289.35}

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

    # 0x13 bit 5 (code 0x205) has no console name: ui::BrowseUiIfDpl::onKey
    # 0x2a9a44 gives it the key kind of UiKey_Link, which opens the linked
    # players' media, or CONTROL MODE while there is none.
    *_mixer_keys(0x13, [("browse", CONFIRMED), ("taglist", _D), ("info", _D), ("menu_utility", _D),
                        ("rekordbox", _D), ("link", _D), ("usb1", CONFIRMED), ("usb2", _D)]),
    # Bits 2 and 3 (codes 0x420d, 0x020e) have no console names either; the
    # same handler gives them the key kinds of UiKey_Filter and UiKey_Shortcut.
    *_mixer_keys(0x12, [("back", _D), ("tagtrack", _D), ("track_filter", _D), ("shortcut", _D),
                        ("load_1", CONFIRMED), ("load_2", CONFIRMED), ("time_mode", _D), ("quantize", _D)]),
    FrameKey("rotary_push", "m0x10", 0x01, CONFIRMED),
    # The first change after the player starts only seeds its reference.
    FrameEncoder("select_turn", "m0x16", CONFIRMED),

    # A whole byte each: any bit set is the key held.
    FrameKey("play_pause", "j0x07", 0x01, CONFIRMED),
    FrameKey("cue", "j0x06", 0x01, _D),
    FrameKey("jog_touch", *JOG["touch"], _D),
    FrameJog("jog", GUESS, **JOG),
]}

class Unplaced(Action):
    """A mixer control whose place in the controls frame is not known yet: it
    has a name (`slot`) and sends nothing, so the stand-in is never given a
    field it cannot parse."""

    def __init__(self, name):
        super().__init__(name, UNBOUND)
        self.slot = f"x.{name}"

    def datagram(self, value=0, dur_ms=0):
        return ""

    at = step = hold_datagram = release_datagram = datagram


def _read_fields():
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "mixer_fields.json"), encoding="utf-8") as f:
        return json.load(f)


def mixer_actions(spec):
    """The mixer controls of `spec` (mixer_fields.json's content) as actions. A
    layout entry is {"off": byte, "status": "decoded"|...} plus, by kind, "mask"
    for a key or "bits": [hi, lo] for a switch, with "values", the readings
    of its stops in printed order when they are not 0, 1, 2 (a selector the
    MCU is sent as a code has one value per position, the code of each); a
    level takes the whole byte as a drawn control's share of its travel, an
    encoder a 16-bit counter, little-endian, or big-endian for "encoder_be"."""
    letter, layout = spec["frame"], spec["layout"]
    actions = {}
    for name, kind in spec["controls"].items():
        place = layout.get(name)
        if place is None:
            actions[name] = Unplaced(name)
            continue
        field, status = f"{letter}0x{place['off']:02x}", place.get("status", DECODED)
        if kind == "key":
            actions[name] = FrameKey(name, field, place["mask"], status)
        elif kind.startswith("encoder"):
            actions[name] = FrameEncoder(name, field, status, big_endian=kind == "encoder_be")
        elif kind.startswith("switch"):
            hi, lo = place["bits"]
            actions[name] = FrameField(name, field, status, hi, lo, int(kind[6:]), place.get("values"))
        else:
            actions[name] = FrameByte(name, field, status)
    return actions


MIXER = _read_fields()
ACTIONS.update(mixer_actions(MIXER))

# The deck front-panel lamps go to the EUP MCU in 0x34-byte blocks, one per
# deck, at the start of the 0x74-byte EUP TX frame, deck 2's block 0x34 bytes
# on (EupMiconTx::formatDeck 0x26bd70, getDataFormatSize 0x26ca28). The
# stand-in relays each block back as the deck's `pnl` state with the panel
# row's lamps= arg, so LAMPS offsets are from the block start.
#
# The block:
#   +0x00..0x2f   twelve full-colour LEDs, 4 bytes each (setFullColorLed
#                 0x26caf8): a flag byte, whose bit 0 is set while the LED is
#                 dark, then three colour bytes (B, G, R), dim but not zero when
#                 dark. In order: the four pad-mode LEDs (HOT CUE, BEAT LOOP,
#                 SLIP LOOP, BEAT JUMP, as each key lit its own on the VM) then
#                 pads 1-8.
#   +0x30 bit 0   a USB LED (from ui::s_usb_led_sts, per deck).
#   +0x32         single-bit deck status LEDs. Bound below are those a key
#                 press on the VM lit within a second of it; bit 4 came on 4 s
#                 after SYNC with no track loaded (MASTER, by the timing) and
#                 the MASTER key alone lit nothing, so it is left unbound. PLAY
#                 and CUE are on the jog assembly, driven on the jog-CPU frame.
#
# role -> (byte, mask) in the block, as midi/leds.py lamp_lit reads it; the
# pad-mode LEDs by their dark flag, a negative mask.
LAMPS = {
    "pad_mode_hot_cue": (0x00, -0x01),
    "pad_mode_beat_loop": (0x04, -0x01),
    "pad_mode_slip_loop": (0x08, -0x01),
    "pad_mode_beat_jump": (0x0c, -0x01),
    "usb": (0x30, 0x01),
    "slip_mode": (0x32, 0x02),
    "jog_mode": (0x32, 0x08),
    "sync": (0x32, 0x20),
    "master_tempo": (0x32, 0x40),
}

# The mixer's lamps, by the role a face control names in its `lamp`: (byte,
# mask) in the lamp block the mixer MCU sends, as the layout places them. A
# role listed in mixer_fields.json that the layout does not place stays out of
# LAMPS, so its lamp reads dark: a lamp is only lit from a byte the firmware
# sends.
# They arrive as the state page the stand-in's mixpanel row publishes
# (mixer_fields.json's lamp_page), not in a deck's frame.
MIXER_LAMP_ROLES = tuple(MIXER["lamps"])
MIXER_LAMP_PAGE = MIXER["lamp_page"]
LAMPS.update({role: tuple(at) for role, at in MIXER["lamp_layout"].items()})


resolve = resolver("XDJ-XZ", ACTIONS)
