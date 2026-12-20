# SPDX-License-Identifier: GPL-2.0-or-later
"""players/opusquad/actions.py: the OPUS-QUAD's mixer fields and the lamps its ErP frame carries."""
import leds
from players.opusquad import actions as opus


def test_the_lamps_follow_the_bits_the_player_wrote_as_each_key_was_pressed():
    # A deck's 16-byte lamp block as the player sent it before and after the
    # key (the left deck's from ErP frame byte 0x08, the right deck's from 0x18).
    def block(*head):
        return bytes(head) + bytes(13)

    rest = block(0x62, 0x40, 0xa8)
    assert not leds.lamp_lit(rest, "master_tempo", opus.LAMPS)
    assert leds.lamp_lit(block(0x6a, 0x40, 0xa8), "master_tempo", opus.LAMPS)
    assert not leds.lamp_lit(rest, "sync", opus.LAMPS)
    assert leds.lamp_lit(block(0x62, 0x80, 0xa8), "sync", opus.LAMPS)
    assert not leds.lamp_lit(rest, "tempo_reset", opus.LAMPS)
    assert leds.lamp_lit(block(0x62, 0x60, 0xa8), "tempo_reset", opus.LAMPS)
    # MASTER is a 10 (on) or 01 (off) field: the deck that is master has 0x62,
    # the other 0x52.
    assert leds.lamp_lit(rest, "master", opus.LAMPS)
    assert not leds.lamp_lit(block(0x52, 0x40, 0xa8), "master", opus.LAMPS)
    # QUANTIZE starts lit.
    assert leds.lamp_lit(rest, "quantize", opus.LAMPS)
    assert not leds.lamp_lit(block(0x62, 0x40, 0xa0), "quantize", opus.LAMPS)


def test_the_mixer_sections_screen_keys_are_bits_of_the_mixer_frame():
    assert opus.resolve("browse").hold_datagram() == "m0x0b:0x08:hold"
    assert opus.resolve("playlist").hold_datagram() == "m0x0b:0x20:hold"
    assert opus.resolve("taglist").hold_datagram() == "m0x0b:0x40:hold"
    assert opus.resolve("shortcut").hold_datagram() == "m0x0c:0x04:hold"
    assert opus.resolve("source").hold_datagram() == "m0x0c:0x08:hold"
