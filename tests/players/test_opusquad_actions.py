# SPDX-License-Identifier: GPL-2.0-or-later
"""players/opusquad/actions.py: the OPUS-QUAD's mixer fields, the deck sections' own keys
and the lamps its MCU frames carry."""
import os

import leds
from launcher import deck_panel, model
from linux import image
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


def test_a_blinking_loop_in_and_the_other_erp_lamps_have_their_own_bits():
    dark = bytes(16)
    for role, (byte, mask) in opus.LAMPS.items():
        lit = bytearray(16)
        lit[byte] = mask
        assert [r for r in opus.LAMPS if leds.lamp_lit(bytes(lit), r, opus.LAMPS)] == [role]
        assert not leds.lamp_lit(dark, role, opus.LAMPS)


def test_the_panel_row_sends_every_byte_the_lamps_are_read_from():
    row = next(r for r in image.standin_table(image.family_dir("rk3399-pdj"), ["subucom_opus"]).splitlines()
               if "lamps=" in r)
    spans = [int(part.split(":")[-1], 0) for part in row.split("lamps=")[1].split()[0].split(",")]
    assert (spans[0], sum(spans[:2]), sum(spans)) == (opus.DECK_MCU, opus.LOAD, opus.LOAD + 4)
    assert max(opus.RGB_LAMPS.values()) + 3 <= sum(spans)


def test_the_jogs_lights_are_the_deck_mcus():
    def lights(**at):
        block = bytearray(opus.LOAD + 4)
        block[opus.DECK_MCU + 2] = 2             # the ring at full brightness
        for byte, value in at.items():
            block[opus.DECK_MCU + int(byte[1:], 16)] = value
        return opus.jog_lights(bytes(block))
    rows, ring = lights()
    assert [segments for segments, _ in rows] == [(), (), (), ()] and ring == (0, 0, 0)
    rows, _ = lights(x06=1, x05=36, x04=1, x0f=90)
    assert [segments for segments, _ in rows] == [(0,), (35,), tuple(range(8)), (0,)]
    assert rows[3][1] == (0, 90, 0)
    assert lights(x05=0xff)[0][1] == (tuple(range(36)), opus.ORANGE)
    assert lights(x05=3, x00=0x10)[0][1] == ((2,), (25, 15, 2))
    # The ring's brightness setting: off, half, full.
    assert [lights(x02=level, x29=200)[1][0] for level in (0, 1, 2)] == [0, 100, 200]
    # No deck MCU frame yet, or none at all.
    assert opus.jog_lights(b"") == ((((), opus.WHITE),) * 4, (0, 0, 0))


def test_the_mixer_sections_keys_are_bits_of_the_mixer_frame():
    keys = {"load_2": (0x0b, 0x01), "load_1": (0x0b, 0x02), "tagtrack": (0x0b, 0x04), "back": (0x0b, 0x08),
            "waveform": (0x0b, 0x10), "playlist": (0x0b, 0x20), "taglist": (0x0b, 0x40), "browse": (0x0b, 0x80),
            "beat_fx": (0x0c, 0x02), "shortcut": (0x0c, 0x04), "source": (0x0c, 0x08)}
    for name, (byte, mask) in keys.items():
        assert opus.resolve(name).hold_datagram() == f"m0x{byte:02x}:0x{mask:02x}:hold"



def deck_idle():
    """The deck MCU's idle frame, as the stand-in and the controls start from."""
    path = os.path.join(os.path.dirname(model.__file__), os.pardir, "linux", "families", "rk3399-pdj",
                        "frames", "deckopus.hex")
    with open(path, encoding="utf-8") as f:
        head = bytes.fromhex("".join(line.split("#")[0] for line in f))
    return head.ljust(0xc0, b"\0")


def test_no_key_of_a_deck_section_is_held_at_rest():
    # TRACK SEARCH held turns the jog into a search through the tracks, and a
    # DECK key held is never pressed again.
    idle = deck_idle()
    assert idle[0x08] == 0 and idle[0x09] == 0
    board = model.load("opusquad").deck_panel
    assert set(deck_panel.readings(board, idle).values()) == {b"1"}


def test_each_deck_section_key_pulls_its_own_pin_low():
    board = model.load("opusquad").deck_panel
    pins = {"pad_1": "gpio1.31", "pad_2": "gpio1.27", "pad_3": "gpio1.24", "pad_4": "gpio1.28",
            "pad_5": "gpio1.29", "pad_6": "gpio1.1", "pad_7": "gpio1.30", "pad_8": "gpio1.3",
            "track_fwd": "gpio1.26", "track_rev": "gpio1.25",
            "deck_select": "gpio1.19", "deck_select_3_4": "gpio1.2", "jog_touch": "gpio2.29"}
    for name, pin in pins.items():
        field, mask, op = opus.resolve(name).hold_datagram().split(":")
        assert op == "hold" and field[0] == "d"
        frame = bytearray(deck_idle())
        frame[int(field[1:], 0)] |= int(mask, 0)
        low = [p for p, level in deck_panel.readings(board, frame).items() if level == b"0"]
        assert low == [pin], name
