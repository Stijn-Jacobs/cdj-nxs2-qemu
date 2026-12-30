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
the console has no name for a code, KeyInput::keyCodeAsText 0x2ed794 has one,
or the name is inferred from the keys left over on the panel.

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

from midi.cdj_actions import (CONFIRMED, DECODED, TWO_DECK_KEYS, UNBOUND, Action, FrameByte, FrameEncoder,
                              FrameField, FrameJog, FrameKey, FrameSlider, FrameStrip, frame_bits, resolver)

KEYS = TWO_DECK_KEYS


class TempoSlider(FrameSlider):
    """The tempo slider: a 14-bit word at deck byte 0x00 that the player reads
    against the centre word at 0x06 (the idle frame's 0x2000), 0x3ff0 at the
    minus end and 0x10 at the plus end."""

    def at(self, share):
        return f"{self.field}:{round(0x3FF0 - share * 0x3FE0)}:w16"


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
    *frame_bits("e0x04", [(f"pad_{i}", _D) for i in range(1, 9)]),
    *frame_bits("e0x05", [("pad_mode_hot_cue", _D), ("pad_mode_beat_loop", _D),
                          ("pad_mode_slip_loop", _D), ("pad_mode_beat_jump", _D)]),
    *frame_bits("e0x08", [("shift", _D)]),
    # Bit 4 (code 0x8002, USB STOP) is in each deck's block: USB 1's on the
    # left deck's, USB 2's on the right's, by the panel's order.
    *frame_bits("e0x09", [("scan_fwd", _D), ("scan_rev", _D), ("track_fwd", _D), ("track_rev", _D),
                          ("usb_stop", _D)]),
    # Bit 7 (code 0x4109) has no console name; KeyInput::keyCodeAsText (0x2ed794)
    # calls it TempoReset.
    *frame_bits("e0x0a", [("reloop_exit", _D), ("slip_mode", _D), ("direction_rev", _D),
                          ("jog_mode", _D), ("master", _D), ("sync", _D), ("master_tempo", _D),
                          ("tempo_reset", _D)]),
    # Bit 2 (code 0x4118) has no console name; 4/8 BEAT is left over.
    *frame_bits("e0x0b", [("loop_in", _D), ("loop_out", _D), ("four_beat_loop", CONFIRMED),
                          ("tempo_range", _D), ("call_fwd", _D), ("call_rev", _D),
                          ("memory", _D), ("delete", _D)]),
    TempoSlider("tempo", "e0x00", _D),
    # VINYL SPEED ADJUST, TouchReleaseKnob (code 0x4123): 10 bits, little-endian.
    FrameSlider("vinyl_speed_adjust", "e0x02", _D),
    # The common bytes after the deck blocks, a whole byte each
    # (EupRxDataCheck::checkOtherData 0x2ba898): 0x1a is TRACK MARK (code
    # 0x402); 0x1b is MASTER REC (code 0x401, USB REC in keyCodeAsText).
    FrameKey("track_mark", "e0x1a", 0x01, _D),
    FrameKey("master_rec", "e0x1b", 0x01, _D),

    # 0x13 bit 5 (code 0x205) has no console name: ui::BrowseUiIfDpl::onKey
    # 0x2a9a44 gives it the key kind of UiKey_Link, which opens the linked
    # players' media, or CONTROL MODE while there is none.
    *frame_bits("m0x13", [("browse", CONFIRMED), ("taglist", _D), ("info", _D), ("menu_utility", _D),
                          ("rekordbox", _D), ("link", _D), ("usb1", CONFIRMED), ("usb2", _D)]),
    # Bits 2 and 3 (codes 0x420d, 0x020e) have no console names either; the
    # same handler gives them the key kinds of UiKey_Filter and UiKey_Shortcut.
    *frame_bits("m0x12", [("back", _D), ("tagtrack", _D), ("track_filter", _D), ("shortcut", _D),
                          ("load_1", CONFIRMED), ("load_2", CONFIRMED), ("time_mode", _D), ("quantize", _D)]),
    FrameKey("rotary_push", "m0x10", 0x01, CONFIRMED),
    # The first change after the player starts only seeds its reference.
    FrameEncoder("select_turn", "m0x16", CONFIRMED),

    # A whole byte each: any bit set is the key held.
    FrameKey("play_pause", "j0x07", 0x01, CONFIRMED),
    FrameKey("cue", "j0x06", 0x01, _D),
    FrameKey("jog_touch", *JOG["touch"], _D),
    FrameJog("jog", CONFIRMED, **JOG),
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
    encoder a 16-bit counter, little-endian, or big-endian for "encoder_be". A
    strip of the X-PAD has its place, 0 to 255, at "off" and bit "mask" of the
    byte at "touch" set while a finger is on it."""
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
        elif kind == "strip":
            touch = f"{letter}0x{place['touch']:02x}", place["mask"]
            actions[name] = FrameStrip(name, field, touch, status, full=0xFF)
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
# on (EupMiconTx::formatDeck 0x26bd70, getDataFormatSize 0x26ca28). PLAY, CUE
# and the LOOP keys go to each deck's jog CPU, and the browse and source keys'
# are on GPIO pins. The stand-in relays them all as the deck's `pnl` state (the
# first subucom row's lamps=):
#   +0x00..0x2f   twelve full-colour LEDs, 4 bytes each (setFullColorLed
#                 0x26caf8, RGB_LAMPS below), a flag byte, whose bit 0 is set
#                 while the LED is dark, then three colour bytes (B, G, R), dim
#                 but not zero when dark
#   +0x30 bit 0   a USB LED (from ui::s_usb_led_sts, per deck)
#   +0x32         single-bit deck status LEDs
#   +0x34         frame byte 0x6b, MASTER REC
#   +0x35 +0x36   bytes 4 and 5 of the frame to the deck's jog CPU
#   +0x37         the GPIO pins, a byte each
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
    "reloop": (0x32, 0x01),
    "direction_rev": (0x32, 0x04),
    "master": (0x32, 0x10),
    "tempo_reset": (0x32, 0x80),
    "master_rec": (0x34, 0x01),
    "play": (0x36, 0x01),
    "cue": (0x36, 0x02),
    "loop_in": (0x36, 0x04),
    "loop_out": (0x36, 0x08),
    **{key: (0x37 + i, 0x01) for i, key in enumerate((
        "rekordbox", "link", "usb1", "usb2", "browse", "taglist", "info", "menu_utility", "quantize",
        "load_1", "load_2"))},
}

# The full-colour LEDs, 4 bytes each: the pad-mode keys, then the pads.
RGB_LAMPS = {key: 4 * i for i, key in enumerate((
    "pad_mode_hot_cue", "pad_mode_beat_loop", "pad_mode_slip_loop", "pad_mode_beat_jump",
    *(f"pad_{i}" for i in range(1, 9))))}

# The duties that make white, in the frame's order: blue, green, red. An LED
# of one colour alone goes over them.
WHITE = (0x21, 0x1e, 0x15)
DIM = 64                                # the brightest a dim one is shown


def pad_rgb(frame, off):
    """The (r, g, b) of the full-colour LED at block offset `off`: a flag, set
    while the LED is dim or dark, then its blue, green and red duties. The
    pad-mode keys' dim duties are a fifth of the lit ones; a dim pad's red and
    green keep theirs, so they are taken down here."""
    if off + 4 > len(frame):
        return 0, 0, 0
    flag, *duties = frame[off:off + 4]
    b, g, r = (min(255, duty * 255 // white) for duty, white in zip(duties, WHITE))
    if flag & 1 and max(r, g) > DIM:
        r, g = r // 5, g // 5
    return r, g, b


def pad_lit(frame, off):
    """Whether the LED at block offset `off` is lit, for a light with no dim level."""
    return off + 4 <= len(frame) and not frame[off] & 1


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

# The level meters open that block: a big-endian 16-bit word each, in the order
# of mixer_fields.json's meters, bits 0 to 10 the segments from the bottom up.
METER_LAMPS = {role: tuple((2 * i + 1 - bit // 8, 1 << bit % 8) for bit in range(11))
               for i, role in enumerate(MIXER["meters"])}


resolve = resolver("XDJ-XZ", ACTIONS)
