# SPDX-License-Identifier: GPL-2.0-or-later
"""The OMNIS-DUO side of the controller map: its panel as the player reads it.

The OMNIS-DUO's player (EP148, firmware v2.00) reads one sub-microcontroller
frame of 128 bytes over SPI for both decks, the mixer and the battery; its
browser is the touch screen. Its panel row (linux/families/rk3399-pdj/
standins.tbl) names the fields: e<off> is byte <off> of a deck's own 16-byte
block (deck 1's at 0x00, deck 2's at 0x10) and m<off> byte <off> of the whole
frame. cdj_actions.py defines the frame actions, the line format and the
statuses.

The decoder (0x1f5b738) reads the two decks in one loop: bits of bytes
0x10-0x12, a 16-bit counter at 0x08 with a push at 0x0a bit 7, two 14-bit
analogues at 0x04 and 0x06, and the jog at 0x0c-0x0f with two flags in 0x13,
every word high byte first. A key marked CONFIRMED was pressed on a running
player and its effect seen on the screen or the playhead.

The mixer's controls are 10-bit words, high byte first: six a channel from 0x24
and 0x30, then eight they share from 0x3c; its keys are bits of 0x4e-0x50. The
decoder hands each to the control id the player makes from its name (ChFader,
boothMonitorKnob, headphonesLevelKnob, beatFxOnButton, ...), which is what the
names here are from. The
player mixes in software (DjmDspProcessor) from these words. A level marked
CONFIRMED was moved on a running player with one deck playing, and the master's
sound followed it: a channel's own six act on that channel only, and the
crossfader cuts channel 2 at 0 and channel 1 at 0x3ff.
"""

from midi.cdj_actions import (CONFIRMED, DECODED, TWO_DECK_KEYS, FrameEncoder, FrameJog, FrameKey, FrameSlider,
                              frame_bits, resolver)

_C, _D = CONFIRMED, DECODED

KEYS = TWO_DECK_KEYS


class TempoSlider(FrameSlider):
    """The first of the slider's two 14-bit readings, high byte first, which
    falls as the tempo rises; the second stays at its centre."""

    def at(self, share):
        return f"{self.field}:{round((1 - share) * 0x3FFF)}:w16be"


class MixerLevel(FrameSlider):
    """A mixer knob or fader: 10 bits, high byte first."""

    def at(self, share):
        return f"{self.field}:{round(share * 0x3FF)}:w16be"


def _mixer_channel(n):
    block = 0x24 + 0x0C * (n - 1)
    names = ("trim", "eq_hi", "eq_mid", "eq_low", "color", "fader")
    return [MixerLevel(f"ch{n}_{name}", f"m0x{block + 2 * i:02x}", CONFIRMED) for i, name in enumerate(names)]


# With 0x0e at 600 the paused deck moved as long as it stood there, forward
# with bit 1 of 0x13 set and back with it clear, faster the smaller the word
# is; 0xffff is a jog at rest. The player makes a speed of the period as
# 2500 / period and turns of the position over 720 counts (0x1f5cd38).
JOG = {"position": "e0x0c", "period": "e0x0e", "direction": ("e0x13", 0x02), "touch": ("e0x13", 0x01),
       "counts_per_turn": 720, "nominal_period": 2500, "big_endian": True}


ACTIONS = {a.name: a for a in [
    FrameKey("play_pause", "e0x10", 0x40, _C),
    FrameKey("cue", "e0x10", 0x80, _C),
    # A jump is the 16 beats the deck shows beside its double arrow.
    FrameKey("beat_jump_rev", "e0x10", 0x20, _C),
    FrameKey("beat_jump_fwd", "e0x10", 0x10, _C),
    # The pads A..H are bits 7..0 of byte 0x12.
    *[FrameKey(f"hot_cue_{pad}", "e0x12", 0x80 >> i, _C) for i, pad in enumerate("abcdefgh")],
    # The BROWSE encoder: its turn moves the list's cursor, and on the waveform screen the zoom.
    FrameEncoder("select_turn", "m0x4c", _C, big_endian=True),
    FrameKey("rotary_push", "m0x4e", 0x80, _C),
    # The BEAT LOOP encoder's turn changes the loop's size.
    FrameEncoder("beat_loop_turn", "e0x08", _C, big_endian=True),
    FrameKey("beat_loop", "e0x0a", 0x80, _C),
    TempoSlider("tempo", "e0x04", _C),
    FrameJog("jog", _D, **JOG),
    FrameKey("jog_touch", *JOG["touch"], _D),
    FrameKey("shift", "e0x11", 0x01, _D),

    *_mixer_channel(1), *_mixer_channel(2),
    *[MixerLevel(name, f"m0x{0x3c + 2 * i:02x}", status) for i, (name, status) in enumerate(
        [("mic1_level", _D), ("mic2_level", _D), ("master_level", _C), ("booth_monitor", _D), ("headphones_mixing", _D),
         ("headphones_level", _D), ("beat_fx_level_depth", _D), ("crossfader", _C)])],
    # Bit 5 is channel 1's headphones CUE and bit 4 channel 2's; so are LOAD's bits in the next byte.
    *frame_bits("m0x4e", [("beat_fx_on", _C), ("beat_fx_beat_up", _C), ("beat_fx_beat_down", _C), (None, None),
                          ("ch2_cue", _D), ("ch1_cue", _D)]),
    *frame_bits("m0x4f", [(None, None)] * 4 + [("load_2", _C), ("load_1", _C), (None, None), ("mic_on", _D)]),
    # The Bluetooth keys, made in the order PLAY, FWD, bit 1's, CUE, PAIRING. The name of bit 1's id was not found:
    # REV is the key left.
    *frame_bits("m0x50", [("bt_search_fwd", _D), ("bt_search_rev", _D), ("bt_play_pause", _D), (None, None),
                          (None, None), ("bt_cue", _D), (None, None), ("bt_pairing", _D)]),
]}

# The lamps go back in the player's TX frame (TxDataBuilder 0x1f64d88), which
# asks each lamp for its level by an id made from its name (playPauseLed,
# cueLed, HotCueLed, micLed, hpCue1Led, BTParingLed, ...), so the names here
# are the player's own. A deck has four bytes, deck 1's at 0x00 and deck 2's at
# 0x04; the ten the decks share, from 0x08, come after them on both decks'
# pages. A level meter (0x1f64450) has seven segments, bit 0 the lowest: a
# segment is lit from its level up, and the held peak's stays lit alone. Bit 5
# of 0x10 is a lamp whose name was not found. Bluetooth PAIRING has two bits,
# the lamp's own state (0x1f686c8, table 0x2d700b0): 0x40 dim, 0x80 lit. The
# others have one, set for lit only: dim goes out as dark (0x1f683d8).
SHARED = 0x08 - 0x04
LAMPS = {
    "play": (0x00, 0x40),
    "cue": (0x00, 0x80),
    **{f"hot_cue_{pad}": (0x02, 0x80 >> i) for i, pad in enumerate("abcdefgh")},
    "mic_on": (0x0C - SHARED, 0x80),
    "ch1_cue": (0x0C - SHARED, 0x20),
    "ch2_cue": (0x0C - SHARED, 0x10),
    "beat_fx_on": (0x0C - SHARED, 0x01),
    "bt_pairing": (0x10 - SHARED, 0x80),
    **{f"ch{n}_level_{i + 1}": (0x07 + 2 * n - SHARED, 1 << i) for n in (1, 2) for i in range(7)},
}
DIM_LAMPS = {"bt_pairing": (0x10 - SHARED, 0x40)}


resolve = resolver("OMNIS-DUO", ACTIONS)
