# SPDX-License-Identifier: GPL-2.0-or-later
"""The OPUS-QUAD side of the controller map: the deck keys and jogs its player
reads.

The OPUS-QUAD's player (EP136) reads the same sub-microcontroller frames as
the XDJ-AZ's: the ErP frame carries each deck's buttons, each deck's own frame
its jog. Its panel row (linux/families/rk3399-pdj/standins.tbl) names the
fields: e<n> is that deck's ErP button byte n (frame byte 0x08+n left,
0x18+n right), d<off> the deck's own frame, which also has the HOT CUE, TRACK
SEARCH and DECK keys. cdj_actions.py defines the frame
actions, the line format and the statuses.

The mixer MCU's frame is m<off> in the panel row (link unit 3). The player
does not mix: with deck 1 playing, setting channel 1's fader, trim, ISO EQ
band or COLOR to 0 changed the recorded sound by under 1 dB, and the
crossfader and master level at 0 did not silence it. The mixer MCU hands its
knobs and faders to the mixer DSP, so the face has them as controls only when
that program runs (CDJ_MIXER_DSP=1).

The firmware names every ErP bit itself (each is registered under a hash of
its name: beatSyncButton, jogModeButton and so on), so the keys below are the
names it gives them. A key is CONFIRMED where the deck's own frame, sent back
to the panel, changed at that key's hold on both decks in two runs; the others
are decoded from the parser only.
"""

from midi.cdj_actions import (CONFIRMED, DECODED, TWO_DECK_KEYS, FrameByte, FrameEncoder, FrameField, FrameJog, FrameKey,
                              dim_levels, frame_bits, pad_rgb, resolver)

KEYS = TWO_DECK_KEYS

# The deck parser (EP136 v1.32, 0x1CEE4F8) reads the jog two bytes on from the
# XDJ-AZ's: its flags at 0x0b (bit 1 touch, 2 forward, 3 back), the position
# counter at 0x0c and the pulse period at 0x0e (0xffff stopped). The deck MCU
# answers 616 us at half a turn a second. The converter (0x1CEF200) turns the
# period into a speed as 555.5556 / period and the position change into turns
# over 3240.0 counts, the XDJ-AZ's scale.
JOG = {"position": "d0x0c", "period": "d0x0e", "direction": ("d0x0b", 0x04), "touch": ("d0x0b", 0x02),
       "counts_per_turn": 3240, "nominal_period": 555.5556}


_D = DECODED
ACTIONS = {a.name: a for a in [
    *frame_bits("e0", [(None, _D), ("sync", CONFIRMED), ("jog_mode", CONFIRMED), ("master_tempo", CONFIRMED),
                       ("master", _D), ("loop_out", _D), ("loop_in", _D), ("slip_reverse", _D)]),
    *frame_bits("e1", [(None, _D), ("key_sync", _D), ("tempo_reset", CONFIRMED), (None, _D), ("tempo_range", _D),
                       ("beat_jump_fwd", CONFIRMED), ("beat_jump_rev", _D), ("shift", _D)]),
    *frame_bits("e2", [("quantize", CONFIRMED), ("play_pause", CONFIRMED), ("cue", CONFIRMED)]),
    # The deck section's own keys, which the deck MCU reports (read at 0x1CEEB38).
    # The DECK keys choose which of its two decks the section plays: 1 or 3 on
    # the left, 2 or 4 on the right.
    *[FrameKey(f"pad_{i}", "d0x08", 1 << (i - 1), _D) for i in range(1, 9)],
    FrameKey("track_fwd", "d0x09", 0x01, _D),
    FrameKey("track_rev", "d0x09", 0x02, _D),
    FrameKey("deck_select", "d0x09", 0x04, _D),
    FrameKey("deck_select_3_4", "d0x09", 0x08, _D),
    # The mixer section's screen keys, bits of bytes 0x0b and 0x0c of the mixer
    # MCU's frame (m<off>), by the names the parser at 0x1D089E8 registers them
    # under. Held 0.4 s on its own in two runs, each CONFIRMED one took the
    # player's screen to its page. Bit 3 did go to the library too, BACK's way
    # up, and BEAT FX opened its screen in one run and not in the other.
    FrameKey("load_1", "m0x0b", 0x02, _D),
    FrameKey("load_2", "m0x0b", 0x01, _D),
    FrameKey("tagtrack", "m0x0b", 0x04, _D),
    FrameKey("back", "m0x0b", 0x08, _D),
    FrameKey("waveform", "m0x0b", 0x10, _D),
    FrameKey("playlist", "m0x0b", 0x20, CONFIRMED),
    FrameKey("taglist", "m0x0b", 0x40, CONFIRMED),
    FrameKey("browse", "m0x0b", 0x80, CONFIRMED),
    FrameKey("beat_fx", "m0x0c", 0x02, _D),
    FrameKey("shortcut", "m0x0c", 0x04, CONFIRMED),
    FrameKey("source", "m0x0c", 0x08, CONFIRMED),
    # The mixer's own keys, which the mixer MCU takes from its panel MCU at
    # 0x0e and 0x0f and answers the player with; it lights their lamps itself.
    # The CUE keys are the ones whose lamps they switch. The others are read
    # as the XDJ-AZ's, whose mixer has the same bits in the same order: TAP and
    # the two arrows. Which SOUND COLOR FX a bit is comes from the effect number
    # the mixer MCU makes of it for its DSP (0x29F0, 0x94DC), as on the XDJ-AZ.
    # SMOOTH ECHO ON is a key of the matrix with the screen keys.
    *[FrameKey(f"ch{n}_cue", "m0x0e", 0x10 >> n, _D) for n in range(1, 5)],
    FrameKey("beat_fx_on", "m0x0e", 0x40, _D),
    FrameKey("beat_fx_tap", "m0x0e", 0x80, _D),
    FrameKey("beat_fx_beat_down", "m0x0e", 0x20, _D),
    FrameKey("beat_fx_beat_up", "m0x0e", 0x10, _D),
    *[FrameKey(f"color_fx_{name}", "m0x0f", 0x20 >> i, _D)
      for i, name in enumerate(("noise", "dub_echo", "sweep", "filter", "space", "crush"))],
    FrameField("mic1_switch", "m0x0f", _D, 7, 6, 3),
    FrameKey("smooth_echo_on", "m0x0c", 0x01, _D),
    # The knobs and faders, the top eight bits of each 10-bit reading: a
    # channel's five from 0x18 + 8(n-1), then the faders.
    *[FrameByte(f"ch{n}_{name}", f"m0x{0x10 + 8 * n + i:02x}", _D)
      for n in range(1, 5) for i, name in enumerate(("trim", "eq_hi", "eq_mid", "eq_low", "color"))],
    *[FrameByte(f"ch{n}_fader", f"m0x{at:02x}", _D) for n, at in enumerate((0x49, 0x4a, 0x4b, 0x4d), 1)],
    FrameByte("crossfader", "m0x4e", _D),
    FrameByte("master_level", "m0x3b", _D),
    FrameByte("color_fx_parameter", "m0x3e", _D),
    FrameByte("beat_fx_level_depth", "m0x3f", _D),
    FrameByte("headphones_mixing", "m0x40", _D),
    FrameByte("headphones_level", "m0x43", _D),
    # The two BEAT FX encoders are counters the player links by name
    # (beatFxTime and beatFxSelect, 0xC5D55C).
    FrameEncoder("beat_fx_time", "m0x12", _D),
    FrameEncoder("beat_fx_select", "m0x14", _D),
    FrameJog("jog", DECODED, **JOG),
    FrameKey("jog_touch", *JOG["touch"], DECODED),
]}

# The jog's white and orange segments.
WHITE, ORANGE = (255, 255, 255), (255, 158, 24)

# The lamps, as the player sends them to its MCUs and the panel row gives them
# back, a block for each deck section: 16 bytes of the ErP frame (builder
# 0x1CFE800, the left deck's from frame byte 0x08, the right deck's from 0x18),
# the first 0x2e of its deck MCU's frame (0x1CF3E38), then four of the mixer's
# (0x1D0F188). The firmware registers each lamp under a hash of its name:
# playPauseLed, slipRevLed, HotCueLed, jogRingLed and so on.
#
# Most of the ErP's are 2-bit levels, 0 off, 1 dim and 2 lit, so a role here
# masks the upper bit; PLAY/PAUSE is a byte, 0 or 0xff. MASTER, SYNC, MASTER
# TEMPO, TEMPO RESET and QUANTIZE were each seen to go on and off with their
# key on both decks, and LOOP IN to blink; the others are decoded only. The
# player makes the blinks itself, and the byte after a colour is how long the
# MCU takes to fade to it.
#
# TRACK SEARCH and BEAT JUMP have lamps by name that are in no frame. The mixer
# section's are not the player's: the mixer MCU lights them itself (below).
LAMPS = {
    "jog_mode": (0x00, 0x02),
    "master_tempo": (0x00, 0x08),
    "master": (0x00, 0x20),
    "slip_reverse": (0x00, 0x80),
    "key_sync": (0x01, 0x08),
    "tempo_reset": (0x01, 0x20),
    "sync": (0x01, 0x80),
    "quantize": (0x02, 0x08),
    "loop_out": (0x02, 0x20),
    "loop_in": (0x02, 0x80),
    "play": (0x04, 0xff),
}

# The mixer section's lamps, in the frame the mixer MCU sends its panel MCU
# (builder 0x274E of its firmware), on a page of their own: a byte each, 0
# off, 1 dim and 2 lit; the MCU makes the blinks itself. Which key's a lamp is
# comes from the code that sets it: the four CUE keys toggle theirs (0x162CE),
# BEAT FX ON/OFF's blinks while the effect is on (0x16546), the chosen SOUND
# COLOR FX's of six does (0x957A), and one follows the MIC 1 switch, lit at ON
# and blinking at TALKOVER (0x161BC). CLIP blinks on two bits of the mixer DSP's
# answer (0x16094) and stays dark without it. SMOOTH ECHO ON's lamp is a pin of
# the MCU, in no frame.
MIXER_LAMP_PAGE = "mix"
MIXER_LAMPS = {
    **{f"ch{n}_cue": (0x07 + n, 0x02) for n in range(1, 5)},
    "beat_fx_on": (0x0c, 0x02),
    "clip": (0x0d, 0x02),
    "mic1_switch": (0x0e, 0x02),
    "color_fx_space": (0x0f, 0x02),
    "color_fx_dub_echo": (0x10, 0x02),
    "color_fx_crush": (0x11, 0x02),
    "color_fx_sweep": (0x12, 0x02),
    "color_fx_noise": (0x13, 0x02),
    "color_fx_filter": (0x14, 0x02),
}
MIXER_LAMP_ROLES = tuple(MIXER_LAMPS)
LAMPS.update(MIXER_LAMPS)
DIM_LAMPS = dim_levels(LAMPS, "play")

# The level meters, on the same page: a 16-bit word each, a bit for each of its
# 11 segments, these from the bottom up, the peak's among them. The MCU makes
# them of the mixer DSP's levels (0x166CE).
_METER_BITS = (13, 1, 2, 3, 4, 5, 6, 7, 9, 10, 11)
METER_LAMPS = {role: tuple((0x1c + 2 * i + bit // 8, 1 << bit % 8) for bit in _METER_BITS)
               for i, role in enumerate(("ch1", "ch2", "ch3", "ch4", "master_l", "master_r"))}

DECK_MCU = 0x10
LOAD = DECK_MCU + 0x2e

# Where in the block the three colour bytes of a colour-lit key are. A deck
# section's two DECK keys light for the deck each one picks.
RGB_LAMPS = {
    "cue": 0x09,
    "deck_select": DECK_MCU + 0x08,
    "deck_select_3_4": DECK_MCU + 0x0b,
    **{f"pad_{i}": DECK_MCU + 0x11 + 3 * (i - 1) for i in range(1, 9)},
    "load": LOAD,
}


def _segments(position):
    """The segments of a 36-segment row a meter byte lights: none at 0, one at
    1 (the top) to 36, all of them at 0xff."""
    return tuple(range(36)) if position == 0xff else (position - 1,) if 1 <= position <= 36 else ()


def jog_lights(block):
    """The jog's lights: for each of the glass' rows, from the outside in, the
    segments lit and their colour, and the outer ring's colour. The deck MCU's
    firmware (0x1AB9E, 0x1B86E) turns the frame into these: the playback
    position, the current cue, loop or hot cue point, a tenth as bright while
    byte 0 bit 4 is set, the touch light, that point's colour, and the ring,
    off or at half by its brightness setting."""
    deck = block[DECK_MCU:LOAD]
    if len(deck) < LOAD - DECK_MCU:
        return (((), WHITE),) * 4, (0, 0, 0)
    point = pad_rgb(deck, 0x0e)
    ring = pad_rgb(deck, 0x29)
    brightness = deck[0x02] & 0x0f
    if brightness < 2:
        ring = tuple(v // 2 * brightness for v in ring)
    orange = tuple(v // 10 for v in ORANGE) if deck[0x00] & 0x10 else ORANGE
    return ((_segments(deck[0x06]), WHITE),
            (_segments(deck[0x05]), orange),
            (tuple(range(8)) if deck[0x04] & 0x01 else (), WHITE),
            ((0,) if any(point) else (), point)), ring


resolve = resolver("OPUS-QUAD", ACTIONS)
