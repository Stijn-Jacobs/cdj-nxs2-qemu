# SPDX-License-Identifier: GPL-2.0-or-later
"""launcher/mixer_panel.py builds a mixer MCU's input frames from a player's
layout data. The XDJ-AZ's layout must give the bytes its panel code gave
before the layout was data: mixer_panel_golden.json holds, for 56 fixed
controls frames, the panel frame, the fader frame and the held keys."""
import json
import os
import sys

import pytest

EMU = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, EMU)
from launcher import mcu_chips, mixer_panel  # noqa: E402

with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "mixer_panel_golden.json"), encoding="utf-8") as f:
    GOLDEN = json.load(f)


def controls_set():
    out, x = [], 12345
    for n in range(24):
        c = bytearray(128)
        if n:
            for i in range(128):
                x = (x * 1103515245 + 12345) & 0x7FFFFFFF
                c[i] = x >> 16 & 0xFF
        out.append(bytes(c))
    for effect in range(16):
        c = bytearray(128)
        c[0x55] = effect << 4
        out.append(bytes(c))
    for row in range(2):
        for bit in range(8):
            c = bytearray(128)
            c[0x20 + row] = 1 << bit
            out.append(bytes(c))
    return out


def test_the_az_layout_builds_the_bytes_the_hardcoded_panel_did():
    lay = mixer_panel.layout("xdjaz")
    panel, faders = lay["frames"]
    got = [[mixer_panel.build(panel, c).hex(), mixer_panel.build(faders, c).hex(),
            mixer_panel.held_keys(lay["matrix"], c).hex()] for c in controls_set()]
    assert got == GOLDEN


def test_a_frame_is_built_by_its_ops_and_a_layout_names_its_checksum():
    frame = {"size": 6, "fill": [{"op": "literal", "at": 0, "hex": "AA"}, {"op": "copy", "at": 1, "from": 2, "len": 2},
                                 {"op": "bits", "at": 3, "from": 0, "mask": 3, "shift": 2},
                                 {"op": "checksum", "algo": "sum8_carry_not", "over": [0, 4], "at": 5, "size": 1}]}
    f = mixer_panel.build(frame, bytes([7, 0, 1, 2]))
    assert f == bytes([0xAA, 1, 2, 12, 0, mixer_panel.sum8_carry_not(f[:4])])
    with pytest.raises(ValueError, match="'frob'"):
        mixer_panel.build({"size": 1, "fill": [{"op": "frob", "at": 0}]}, b"")


def test_lamp_frames_are_found_by_their_header_across_chunks():
    lamps = {"size": 4, "header": "A5"}
    frames, rest = mixer_panel.lamp_frames(lamps, b"\x00\xA5\x01\x02\x03\xA5\x09")
    assert frames == [b"\xA5\x01\x02\x03"] and rest == b"\xA5\x09"
    assert mixer_panel.lamp_frames(lamps, rest + b"\x08\x07")[0] == [b"\xA5\x09\x08\x07"]


def test_the_xz_layout_sends_panelm_a_checked_frame_of_widened_knobs():
    lay = mixer_panel.layout("xdjxz")
    frame = lay["frames"][0]
    controls = bytearray(lay["controls"])
    controls[4] = 0x80
    controls[0x53] = 0x01
    sent = mixer_panel.build(frame, controls)
    assert len(sent) == 0x60 and sent[8:10] == b"\x02\x00" and sent[0:2] == b"\x00\x00"
    assert sent[0x53] == 1
    assert int.from_bytes(sent[0x5C:0x5E], "big") == mixer_panel.crc_x25(sent[:0x5C])


def test_the_xz_lamp_frames_are_relayed_only_when_their_crc_holds():
    lamps = mixer_panel.layout("xdjxz")["lamps"]
    body = bytearray(0x60)
    body[0x11] = 0x03
    body[0x18:0x1A] = mixer_panel.crc_x25(body[:0x18]).to_bytes(2, "big")
    bad = bytearray(body)
    bad[0x11] = 0
    frames, rest = mixer_panel.lamp_frames(lamps, bytes(bad) + bytes(body))
    assert frames == [bytes(body)] and rest == b""


def test_the_xz_faders_and_browse_encoder_reach_the_mixers_own_pins():
    lay = mixer_panel.layout("xdjxz")
    assert mixer_panel.inputs(lay) == ["adc.0", "adc.1", "adc.2", "adc.3", "adc.4", "mtu2.2"]
    # The panel's own frame is not where they are: they sit past the 36 knobs.
    assert all(spec["from"] >= 36 for spec in lay["inputs"])
    # Each pin is one the SH7269 names: a converter channel or a timer's count.
    chip = mcu_chips.CHIPS["sh7269"]
    kinds = {"reading": "adc", "counter": "mtu2"}
    assert all(mcu_chips.pin_ok(chip, kinds[spec["kind"]], spec["pin"]) for spec in lay["inputs"])
    assert not mcu_chips.pin_ok(chip, "adc", "adc.8") and not mcu_chips.pin_ok(chip, "adc", "mtu2.2")
    controls = bytearray(lay["controls"])
    controls[36:41] = bytes([0x80, 0, 0x40, 0xFF, 0x10])
    words = {pin: int.from_bytes(w, "little") for pin, w in mixer_panel.readings(lay, controls).items()}
    # A level byte is the top eight bits of the converter's 10-bit result,
    # which its data register holds left-aligned in 16.
    assert [words["adc.%d" % n] for n in range(5)] == [0x8000, 0, 0x4000, 0xFF00, 0x1000]
    # The BROWSE count starts at the timer's 0x8000 and the firmware reads it negated.
    assert words["mtu2.2"] == 0x8000
    controls[41:43] = (3).to_bytes(2, "little")
    assert int.from_bytes(mixer_panel.readings(lay, controls)["mtu2.2"], "little") == 0x8000 - 3
    controls[41:43] = (0xFFFF).to_bytes(2, "little")
    assert int.from_bytes(mixer_panel.readings(lay, controls)["mtu2.2"], "little") == 0x8001
    with pytest.raises(ValueError, match="'frob'"):
        mixer_panel.readings({"inputs": [{"pin": "p", "kind": "frob", "from": 0}]}, bytes(4))


def test_a_layout_without_inputs_has_none():
    assert mixer_panel.inputs({"frames": []}) == [] and mixer_panel.readings({"frames": []}, b"") == {}
