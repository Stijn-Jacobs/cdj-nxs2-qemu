# SPDX-License-Identifier: GPL-2.0-or-later
"""players/opusquad/actions.py: the OPUS-QUAD's mixer fields, the deck sections' own keys
and the lamps its MCU frames carry."""
import os

from midi import leds
from launcher import deck_panel, mcu_chips, mixer_dsp, mixer_panel, model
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
    deck = [role for role in opus.LAMPS if role not in opus.MIXER_LAMP_ROLES]
    for role in deck:
        byte, mask = opus.LAMPS[role]
        lit = bytearray(16)
        lit[byte] = mask
        assert [r for r in deck if leds.lamp_lit(bytes(lit), r, opus.LAMPS)] == [role]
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
            "beat_fx": (0x0c, 0x02), "shortcut": (0x0c, 0x04), "source": (0x0c, 0x08),
            "smooth_echo_on": (0x0c, 0x01), "ch1_cue": (0x0e, 0x08), "ch2_cue": (0x0e, 0x04),
            "ch3_cue": (0x0e, 0x02), "ch4_cue": (0x0e, 0x01), "beat_fx_on": (0x0e, 0x40),
            "beat_fx_tap": (0x0e, 0x80), "color_fx_noise": (0x0f, 0x20), "color_fx_dub_echo": (0x0f, 0x10),
            "color_fx_sweep": (0x0f, 0x08), "color_fx_filter": (0x0f, 0x04), "color_fx_space": (0x0f, 0x02),
            "color_fx_crush": (0x0f, 0x01)}
    for name, (byte, mask) in keys.items():
        assert opus.resolve(name).hold_datagram() == f"m0x{byte:02x}:0x{mask:02x}:hold"


LAYOUT = mixer_panel.layout("opusquad")
MIXER = next(row for row in model.load("opusquad").mcus if row.name == "cdj.mixer")


def pressed(*names):
    """The controls frame with these keys held, each other control at rest."""
    frame = bytearray(128)
    for name in names:
        field, mask, _op = opus.resolve(name).hold_datagram().split(":")
        frame[int(field[1:], 0)] |= int(mask, 0)
    return bytes(frame)


def test_the_mixer_mcus_row_names_a_pin_for_everything_its_panel_drives():
    links, pins = mixer_dsp.wiring(MIXER, "opusquad")
    assert links == [("spi", "lpspi4")]
    assert pins == {"ready": "gpio2.5", "panel": "lpspi1", "request": "gpio2.3", "push": "gpio2.0",
                    "matrix": "3.2.4.3.1"}
    assert mcu_chips.machine_option(MIXER) == "imxrt10xx,part=1060,dsprom=lpspi4:gpio2.5,start=lpspi3:gpio1.19:gpio1.20"
    named = mixer_panel.inputs(LAYOUT)
    assert len(named) == len(set(named)) == 12


def test_the_mixers_screen_keys_are_one_each_of_its_matrix():
    held = set()
    for name in ("load_1", "load_2", "tagtrack", "back", "waveform", "playlist", "taglist", "browse", "beat_fx",
                 "shortcut", "source", "smooth_echo_on"):
        rows = mixer_panel.held_keys(LAYOUT["matrix"], pressed(name))
        assert sum(bin(row).count("1") for row in rows) == 1, name
        held.add(rows)
    assert len(held) == 12
    assert mixer_panel.held_keys(LAYOUT["matrix"], pressed("ch1_cue", "color_fx_space")) == bytes(2)
    assert mixer_panel.held_keys(LAYOUT["matrix"], pressed("source")) == bytes([0x01, 0])
    assert mixer_panel.held_keys(LAYOUT["matrix"], pressed("smooth_echo_on")) == bytes([0, 0x80])


def test_the_mixers_panel_frame_carries_the_keys_and_knobs_sealed():
    controls = bytearray(pressed("ch1_cue", "color_fx_dub_echo"))
    controls[0x18:0x48] = bytes(range(0x30))
    wire = mixer_panel.build(LAYOUT["frames"][0], controls)
    frame = bytes(wire[i ^ 3] for i in range(128))
    assert frame[4:6] == b"\xfe\xca" and frame[6:8] == bytes([0x08, 0x10])
    assert frame[0x10:0x40] == bytes(range(0x30))
    assert frame[0x40:0x42] == mixer_panel.crc_x25(frame[:0x40]).to_bytes(2, "little")


def test_the_mixers_own_inputs_read_its_controls():
    controls = bytearray(128)
    controls[0x49], controls[0x0a] = 0xFF, 0x01
    controls[0x16:0x18] = (3).to_bytes(2, "little")
    read = mixer_panel.readings(LAYOUT, controls)
    assert (read["adc1.11"], read["adc1.10"], read["enc1"][:4]) == (b"\xf0\x0f", b"\0\0", (6).to_bytes(4, "little"))
    # The MIC 2 switch: OFF, ON, TALKOVER.
    switch = []
    for at in range(3):
        controls[0x0a] = at
        read = mixer_panel.readings(LAYOUT, controls)
        switch.append((read["gpio2.30"], read["gpio2.31"]))
    assert switch == [(b"0", b"1"), (b"1", b"1"), (b"1", b"0")]


def lamp_frame(**at):
    frame = bytearray(128)
    frame[4:6] = b"\xef\xbe"
    for byte, value in at.items():
        frame[int(byte[1:], 16)] = value
    frame[40:42] = mixer_panel.crc_x25(frame[:40]).to_bytes(2, "little")
    return bytes(frame)


def test_the_mixers_lamp_frames_are_read_off_the_wire_from_any_byte_of_it():
    sent = lamp_frame(x08=2, x13=1)
    wire = bytes(sent[i ^ 3] for i in range(128))
    frames, rest = mixer_panel.lamp_frames(LAYOUT["lamps"], wire[77:] + wire + wire[:50])
    assert frames == [sent] and rest == wire[:50]
    assert mixer_panel.lamp_frames(LAYOUT["lamps"], rest + wire[50:]) == ([sent], b"")
    bad = bytearray(wire)
    bad[8] ^= 1
    assert mixer_panel.lamp_frames(LAYOUT["lamps"], bytes(bad) + wire) == ([sent], b"")


def test_a_mixer_lamp_is_lit_at_its_own_byte_and_dark_when_dim():
    for role in opus.MIXER_LAMP_ROLES:
        byte, _mask = opus.LAMPS[role]
        lit = lamp_frame(**{"x%02x" % byte: 2})
        assert [r for r in opus.MIXER_LAMP_ROLES if leds.lamp_lit(lit, r, opus.LAMPS)] == [role]
        assert not leds.lamp_lit(lamp_frame(**{"x%02x" % byte: 1}), role, opus.LAMPS)
    assert {byte for byte, _mask in opus.MIXER_LAMPS.values()} == set(range(0x08, 0x15))
    color_fx = sorted((byte, role) for role, (byte, _mask) in opus.MIXER_LAMPS.items() if role.startswith("color_fx_"))
    assert [role[9:] for _byte, role in color_fx] == ["space", "dub_echo", "crush", "sweep", "noise", "filter"]


def test_each_meters_segments_are_bits_of_its_own_word():
    seen = [bit for bars in opus.METER_LAMPS.values() for bit in bars]
    assert len(seen) == len(set(seen)) == 66
    assert {at for at, _mask in seen} == set(range(0x1c, 0x28))
    assert opus.METER_LAMPS["ch1"][:2] == ((0x1d, 0x20), (0x1c, 0x02))


def test_the_stand_in_publishes_the_page_the_mixers_lamps_are_read_from():
    row = next(r for r in image.standin_table(image.family_dir("rk3399-pdj"), ["subucom_opus"]).splitlines()
               if "mculamps=" in r)
    tag, size, shown = row.split("mculamps=")[1].split()[0].split(":")
    assert (tag, int(size, 0), int(shown, 0)) == ("op" + opus.MIXER_LAMP_PAGE, LAYOUT["lamps"]["size"], 0x28)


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


def standin(name, word):
    table = image.standin_table(image.family_dir("rk3399-pdj"), [name]).splitlines()
    return dict(arg.split("=", 1) for r in table if word in r for arg in r.split()[3:] if "=" in arg)


def test_the_four_decks_go_to_the_mixers_program_in_their_order():
    row = standin("alsa_opus", "alsa")
    assert row["mix"] == "0,2,4,6" and row["dsp"] == standin("alsa_outs", "alsa")["dsp"]
    assert mcu_chips.mark(MIXER, "dsp") == "spi:lpspi4"
    m = model.load("opusquad")
    assert m.mixer_module_dir == "curated-opusquad-mixer" and m.mixer_dsp_poll_sigs and m.mixer_dsp_horizon == "on"


def test_a_decks_tempo_and_beats_are_events_up_to_the_frames_crc():
    crc, flags, *fields = standin("subucom_opus", "mculamps=")["events"].replace(",", ":").split(":")
    spans = [tuple(int(v, 0) for v in f.split("+")) for f in fields]
    assert (int(crc, 0), int(flags, 0), len(spans)) == (0x68, 0x27, 8)
    assert sorted(at for at, _size in spans) == list(range(0x28, 0x68, 8)) and {size for _at, size in spans} == {8}


def test_the_mixers_knobs_reach_its_panel_frame_or_its_converter():
    panel, own = LAYOUT["frames"][0], {spec["from"] for spec in LAYOUT["inputs"]}
    for name in (*(f"ch{n}_{knob}" for n in range(1, 5)
                   for knob in ("trim", "eq_hi", "eq_mid", "eq_low", "color", "fader")),
                 "crossfader", "master_level", "color_fx_parameter", "beat_fx_level_depth",
                 "headphones_mixing", "headphones_level"):
        field, value, op = opus.resolve(name).at(1.0).split(":")
        assert (value, op) == ("255", "w8")
        at = int(field[1:], 0)
        controls = bytearray(128)
        controls[at] = 255
        assert (at in own) != (mixer_panel.build(panel, controls) != mixer_panel.build(panel, bytes(128))), name
    for name, at in (("beat_fx_time", 0x12), ("beat_fx_select", 0x14)):
        assert opus.resolve(name).datagram(1) == f"m0x{at:02x}:1:add16"
