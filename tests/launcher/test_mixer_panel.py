# SPDX-License-Identifier: GPL-2.0-or-later
"""launcher/mixer_panel.py builds a mixer MCU's input frames from a player's
layout data. The XDJ-AZ's layout must give the bytes its panel code gave
before the layout was data: mixer_panel_golden.json holds, for 56 fixed
controls frames, the panel frame and the held keys."""
import json
import os
import socket
import struct
import subprocess
import sys
import time

import pytest

from launcher import host, mcu_chips, mixer_panel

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
    panel = lay["frames"][0]
    got = [[mixer_panel.build(panel, c).hex(), mixer_panel.held_keys(lay["matrix"], c).hex()] for c in controls_set()]
    assert got == GOLDEN


def test_the_az_fader_board_reads_each_fader_over_its_full_travel():
    faders = mixer_panel.layout("xdjaz")["frames"][1]
    controls = bytearray(128)
    for levels in ([255, 0, 0, 0, 0], [0, 255, 0, 128, 255], [255, 255, 255, 255, 128], [0, 0, 255, 0, 0]):
        controls[10:14], controls[15] = levels[:4], levels[4]
        f = mixer_panel.build(faders, controls)
        # The MCU's own unpacking of the frame, at its ITCM address 0x614.
        read = [f[n] << 2 | f[4] >> 6 - 2 * n & 3 for n in range(4)] + [f[5] << 2 | f[6] >> 6]
        assert [r for r, v in zip(read, levels) if v in (0, 255)] == [v // 255 * 1023 for v in levels if v in (0, 255)]
        assert all(0x200 <= r <= 0x203 for r, v in zip(read, levels) if v == 128)
        assert f[7] == mixer_panel.sum8_carry_not(f[:7])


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
    assert mixer_panel.inputs(lay) == ["adc.0", "adc.1", "adc.2", "adc.3", "adc.4", "mtu2.2", "adc.7", "adc.6", "adc.5"]
    # The panel's own frame is not where they are: they sit past the 36 knobs.
    assert all(spec.get("from", 43) >= 36 for spec in lay["inputs"])
    # Each pin is one the SH7269 names: a converter channel or a timer's count.
    chip = mcu_chips.CHIPS["sh7269"]
    kinds = {"reading": "adc", "counter": "mtu2", "ladder": "adc"}
    assert all(mcu_chips.pin_ok(chip, kinds[spec["kind"]], spec["pin"]) for spec in lay["inputs"])
    assert not mcu_chips.pin_ok(chip, "adc", "adc.8") and not mcu_chips.pin_ok(chip, "adc", "mtu2.2")
    controls = bytearray(lay["controls"])
    controls[36:41] = bytes([0x80, 0, 0x40, 0xFF, 0x10])
    records = mixer_panel.readings(lay, controls)
    # A level byte is the top eight bits of the converter's 10-bit result.
    assert [int.from_bytes(records["adc.%d" % n], "little") for n in range(5)] == [0x200, 0, 0x100, 0x3FC, 0x40]
    # The BROWSE count goes to the timer as the encoder's position, negated
    # because the firmware reads the timer negated; the second word is unread.
    assert records["mtu2.2"] == bytes(8)
    controls[41:43] = (3).to_bytes(2, "little")
    assert struct.unpack("<iI", mixer_panel.readings(lay, controls)["mtu2.2"]) == (-3, 0)
    with pytest.raises(ValueError, match="'frob'"):
        mixer_panel.readings({"inputs": [{"pin": "p", "kind": "frob", "from": 0}]}, bytes(4))


def _ladder_position(reading):
    """The position MIXER.bin's table 0xFFF85988 gives a 10-bit reading."""
    index = reading >> 2
    return next((n for n, top in enumerate((16, 47, 78, 113, 152, 191), 1) if index <= top), 0)


def test_the_xz_browse_keys_read_on_their_ladders_as_the_firmware_tells_them_apart():
    lay = mixer_panel.layout("xdjxz")
    controls = bytearray(lay["controls"])
    idle = mixer_panel.readings(lay, controls)
    # Nothing held reads past every key: a dead channel would read 0, LOAD 1 and 2 held.
    assert {_ladder_position(int.from_bytes(idle["adc.%d" % n], "little")) for n in (5, 6, 7)} == {0}
    controls[45] = 0x10 | 0x20                  # LOAD 1 and LOAD 2, as the player reads them
    held = mixer_panel.readings(lay, controls)
    assert _ladder_position(int.from_bytes(held["adc.7"], "little")) == 1
    assert _ladder_position(int.from_bytes(held["adc.6"], "little")) == 1
    controls[45] = 0x01                         # BACK
    assert _ladder_position(int.from_bytes(mixer_panel.readings(lay, controls)["adc.6"], "little")) == 5
    for spec in (s for s in lay["inputs"] if s["kind"] == "ladder"):
        assert [_ladder_position(level) for _b, _m, level in spec["keys"]] == sorted(
            {_ladder_position(level) for _b, _m, level in spec["keys"]})


def test_a_layout_without_inputs_has_none():
    assert mixer_panel.inputs({"frames": []}) == [] and mixer_panel.readings({"frames": []}, b"") == {}


def test_the_az_fader_frames_do_not_pile_up_in_front_of_a_slow_mcu():
    lay = mixer_panel.layout("xdjaz")
    faders = lay["frames"][1]
    names = ["controls"] + sorted(mixer_panel.endpoints(lay))
    servers = {name: socket.create_server(("127.0.0.1", 0)) for name in names}
    ports = {name: s.getsockname()[1] for name, s in servers.items()}
    source = subprocess.Popen([sys.executable] + host.module("launcher.mixer_panel") + ["xdjaz", str(ports["controls"])]
                              + ["%s=%d" % (name, ports[name]) for name in names[1:]])
    conns = {}
    try:
        for name, server in servers.items():
            server.settimeout(20)
            conns[name] = server.accept()[0]
        idle = mixer_panel.build(faders, bytes(lay["controls"]))
        # Nothing moves for two seconds: a frame now and then, not one per period.
        time.sleep(2)
        waiting = conns["faders"].recv(65536)
        assert waiting and waiting == idle * (len(waiting) // len(idle)) and len(waiting) <= 8 * len(idle)
        # A fader moved is the next frame, or the one after a refresh.
        controls = bytearray(lay["controls"])
        controls[0x0A] = 0xFF
        conns["controls"].sendall(controls)
        moved = mixer_panel.build(faders, controls)
        conns["faders"].settimeout(5)
        got = b""
        while not got.endswith(moved):
            got += conns["faders"].recv(len(idle))
        assert len(got) <= 3 * len(idle)
    finally:
        source.kill()
        source.wait()
        for s in [*conns.values(), *servers.values()]:
            s.close()


def test_the_djm_fader_board_repeats_its_frame_with_nothing_moved():
    lay = mixer_panel.layout("djm900nxs2")
    faders = lay["frames"][1]
    names = ["controls"] + sorted(mixer_panel.endpoints(lay))
    servers = {name: socket.create_server(("127.0.0.1", 0)) for name in names}
    ports = {name: s.getsockname()[1] for name, s in servers.items()}
    source = subprocess.Popen([sys.executable] + host.module("launcher.mixer_panel") + ["djm900nxs2", str(ports["controls"])]
                              + ["%s=%d" % (name, ports[name]) for name in names[1:]])
    conns = {}
    try:
        for name, server in servers.items():
            server.settimeout(20)
            conns[name] = server.accept()[0]
        controls = bytearray(lay["controls"])
        for op in lay["initial"]:
            controls[op["at"]:op["at"] + len(op["hex"]) // 2] = bytes.fromhex(op["hex"])
        idle = mixer_panel.build(faders, bytes(controls))
        conns["faders"].settimeout(5)
        got, start = b"", time.monotonic()
        while time.monotonic() - start < 2:
            got += conns["faders"].recv(65536)
        # The board sends 400 a second; a busy host may be late with half of them.
        assert got.startswith(idle * 400)
    finally:
        source.kill()
        source.wait()
        for s in list(conns.values()) + list(servers.values()):
            s.close()


def test_an_unchanged_lamp_frame_is_passed_on_once_a_second():
    due = mixer_panel.lamp_due
    assert due(b"a", None, 0.0, 10.0) and due(b"b", b"a", 10.0, 10.0)
    assert not due(b"a", b"a", 10.0, 10.9) and due(b"a", b"a", 10.0, 11.0)


def test_the_v5_fader_board_packs_three_readings_that_the_main_spreads_over_its_range():
    lay = mixer_panel.layout("djmv5")
    panel, faders = lay["frames"]
    controls = bytearray(mixer_panel.build({"size": lay["controls"], "fill": lay["initial"]}, b""))
    controls[128:134] = struct.pack("<3H", 1023, 512, 0)
    f = mixer_panel.build(faders, bytes(controls))
    # The main's own unpacking and scaling, at its address 0x800e15f8.
    read = [f[0] | (f[1] & 15) << 8, f[1] >> 4 | f[2] << 4, f[3] | f[4] << 8]
    assert [round((r - 105) * 1023 / 816) for r in read] == [1023, 512, 0]
    total = sum(f)
    assert len(f) == 16 and (total & 0xFF) + (total >> 8) == 0xFF
    # At 0x1a stands the kind of frame the controls are taken from.
    assert mixer_panel.build(panel, bytes(controls))[0x1A] == 2
