# SPDX-License-Identifier: GPL-2.0-or-later
"""The DJM-750MK2 and DJM-450 as the launcher starts them: two SH7269s on one
flash image, each a machine of its own, the wires between them and the DSP
SH0 boots over its host port; and the flash image their updater would leave."""

import hashlib
import os
import struct
from types import SimpleNamespace

import pytest

from firmware.formats import lzss
from launcher import chain, deck, host, mcu_chips, mixer_dsp, mixer_panel, model
from scripts.firmware import place_sections, xor_sections

EMU = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

BASE = 41000
MIXERS = ["djm750mk2", "djm450"]


@pytest.fixture(params=MIXERS)
def tree(request, tmp_path, monkeypatch):
    for module in (deck, mixer_dsp):
        monkeypatch.setattr(module, "pick_tcp_port", lambda p: p)    # whatever else runs on this host
    folder = tmp_path / "extract" / request.param
    folder.mkdir(parents=True)
    (folder / "flash.bin").write_bytes(b"\0")
    runner = tmp_path / "c6747run"
    runner.write_bytes(b"")
    lay = SimpleNamespace(emu=EMU, root=str(tmp_path), extract=str(tmp_path / "extract"), logs=str(tmp_path / "logs"),
                          tmp=str(tmp_path), usb_image=str(tmp_path / "none.img"), jit_cache=str(tmp_path / "gen"),
                          packaged=False, run=str(tmp_path))
    env = {"MAIN_QEMU": "/q/qemu-system-sh4eb", "CDJ_MIXER_DSP_RUNNER": str(runner), "CDJ_MCU_PORT": str(BASE)}
    return lay, env, model.load(request.param), str(folder / "flash.bin").replace("\\", "/"), str(runner)


def links(argv):
    """{chardev id: (port, whether it listens)} of a command's sockets."""
    out = {}
    for arg in argv:
        if arg.startswith("socket,id="):
            fields = dict(f.partition("=")[::2] for f in arg.split(","))
            out[fields["id"]] = int(fields["port"]), "server" in fields
    return out


def test_the_two_chips_run_one_flash_and_are_wired_to_each_other(tree):
    lay, env, m, flash, _runner = tree
    args, runs = deck.board_mcus(lay, m, env)
    main, main_env = deck.command(lay, m, env, extra=args)
    [(_name, other)] = runs
    assert main[:3] == [host.native("/q/qemu-system-sh4eb"), "-M", "sh7269mixer,main=%s,high=pg0,iic0=0x20+0x22,hint=pc7,fs=48000" % flash]
    assert main[main.index("-icount") + 1] == "shift=3,sleep=off"
    # SH1 mostly waits: unpaced it ran six times real time, and timed out on SH0
    assert other[other.index("-icount") + 1] == "shift=3,sleep=off"
    idle = {"CDJ_MAIN_IDLE_PC": "0x3C000000", "CDJ_MAIN_IDLE_HEAD": "0xD303"}
    assert mcu_chips.own_env(m.mcus, runs[0][0], {"A": "1"}) == dict(idle, A="1", CDJ_RR_PACE_US="1000")
    assert dict(idle, CDJ_RR_PACE_US="1000").items() <= main_env.items()
    assert mcu_chips.own_env(m.mcus, "dsp", {"A": "1"}) == {"A": "1"}
    assert "-kernel" not in main and other[other.index("-kernel") + 1] == flash
    # without high=pg0 the loader takes SH1's program
    assert other[:3] == [host.native("/q/qemu-system-sh4eb"), "-M", "sh7269mixer,iic0=none,fs=48000"]
    ours, theirs = links(main), links(other)
    for near, far in (("scif7", "scif7"), ("pc5", "pj27"), ("pj27", "pc5")):
        assert ours[near] == (theirs[far][0], True) and not theirs[far][1]
    assert len({port for port, _ in ours.values()}) == len(ours) == 3


def test_the_dsp_is_booted_over_its_host_port_alone(tree):
    lay, env, m, _flash, runner = tree
    args, [(name, argv), _panel] = mixer_dsp.board_dsps(m, "/x", lay.logs, env)
    port, listens = links(args)["hpi"]
    assert name == "dsp" and not listens and "aisboot" not in links(args)
    assert argv == [runner, "-c", "1000000000000000", "-pollskip", "-hpilink", str(port), "-hpiboot",
                    "-hpiid", "0x4421210A", "-fs", "48000", "-horizon", "on"]


def test_the_panel_is_on_sh0s_serial_port_and_interrupt_pin(tree):
    lay, env, m, _flash, _runner = tree
    args, [_dsp, (name, argv)] = mixer_dsp.board_dsps(m, "/x", lay.logs, env)
    ports = links(args)
    assert name == "panel" and argv[3:5] == [m.id, "0"]
    # the crossfader and the channel faders are on SH0's own converter, and five of the DJM-450's knobs
    faders = ["adc.%d" % n for n in range(5 if m.id == "djm750mk2" else 8)]
    assert argv[5:] == ["panel=%d" % ports["scif4"][0], "request=%d" % ports["pf17"][0]] + [
        "%s=%d" % (pin, ports[pin][0]) for pin in faders]
    assert all(ports[pin][1] for pin in ["scif4", "pf17"] + faders)


def test_the_panel_frame_says_the_panel_runs(tree):
    panel = mixer_panel.layout(tree[2].id)
    frame = mixer_panel.build(panel["frames"][0], bytes(panel["controls"]))
    assert len(frame) == 96 and frame[1] == 0x55
    assert frame[94] | frame[95] << 8 == ~sum(frame[:94]) & 0xFFFF


def test_the_mixer_starts_with_its_faders_up_and_its_knobs_half_way(tree):
    panel = mixer_panel.layout(tree[2].id)
    controls = mixer_panel.build({"size": panel["controls"], "fill": panel["initial"]}, b"")
    assert {pin: v[0] | v[1] << 8 for pin, v in mixer_panel.readings(panel, controls).items()} == {
        "adc.%d" % n: v for n, v in enumerate([512] + [1020] * 4 if tree[2].id == "djm750mk2"
                                              else [512, 1020, 1020, 512, 0, 512, 512, 512])}
    knobs = {f["name"]: controls[f["at"]] | controls[f["at"] + 1] << 8 for f in panel["fields"] if f.get("bits") == 10}
    assert knobs.pop("master_level") == 768 and set(knobs.values()) == {512}


def test_a_dry_run_lists_the_other_chip_the_dsp_and_the_board(tree, monkeypatch):
    lay, env, m, _flash, runner = tree
    said = []
    for module in (deck, chain):
        monkeypatch.setattr(module, "say", said.append)
    monkeypatch.setattr(deck, "Layout", lambda: lay)
    assert deck.start(m, env, dry=True) == 0
    ran = [line for line in said if line.startswith("would run:")]
    assert len(ran) == 4 and "iic0=none" in ran[0] and runner in ran[1]
    assert " launcher.mixer_panel " in ran[2] and "high=pg0" in ran[3]
    said.clear()
    assert deck.start(m, dict(env, CDJ_MCU="0"), dry=True) == 0
    assert len([line for line in said if line.startswith("would run:")]) == 3


@pytest.mark.parametrize("mark,says", [
    ("opt=iic0", "opt= wants <name>=<value>"), ("wire=:pj27", "wire= wants"), ("wire=pc5:pi3", "not a gpio pin")])
def test_a_row_that_cannot_run_is_refused(mark, says):
    with pytest.raises(mcu_chips.ChipError, match=says):
        mcu_chips.parse_row("scif7 flash.bin sh7269 scif7 " + mark)


def section(name, data):
    return name.ljust(16).encode() + b"Ver.1000".ljust(16) + struct.pack("<I", len(data)) + data


def test_an_update_that_is_not_scrambled_is_carved_as_it_is(tmp_path):
    blobs = [bytes(range(256)) * 3, b"\xff" * 40 + b"\x12\x34"]
    update = tmp_path / "a.upd"
    update.write_bytes(section("MIXER", b"")[:32] + b"".join(section("PART %d" % n, b) for n, b in enumerate(blobs)))
    xor_sections.main([str(update), str(tmp_path)])
    assert [(tmp_path / ("sec%d_PART%d.bin" % (n + 1, n))).read_bytes() for n in range(2)] == blobs


def test_a_key_out_of_step_with_the_words_is_undone(tmp_path):
    """29 bytes, over everything but the file's own label."""
    blob = bytes(range(256)) * 3 + b"\xff" * 4000
    plain = section("PART", blob) + section("OTHER", b"\x12\x34")
    key = bytes(range(0x41, 0x41 + 29))
    masked = bytes(b ^ key[(i + 32) % 29] for i, b in enumerate(plain))
    update = tmp_path / "a.upd"
    for pack in (bytes, lzss.pack):             # as it is, and packed on top of it
        update.write_bytes(pack(section("UNIT", b"")[:32] + masked))
        xor_sections.main([str(update), str(tmp_path)])
        assert (tmp_path / "sec1_PART.bin").read_bytes() == blob
        assert (tmp_path / "sec2_OTHER.bin").read_bytes() == b"\x12\x34"
        (tmp_path / "sec1_PART.bin").unlink()


def test_an_update_without_labels_is_refused(tmp_path):
    update = tmp_path / "a.upd"
    update.write_bytes(b"".join(hashlib.sha256(bytes([n])).digest() for n in range(200)))
    with pytest.raises(SystemExit, match="no labelled sections"):
        xor_sections.main([str(update), str(tmp_path)])


def test_the_flash_holds_the_sections_and_their_lengths(tmp_path):
    (tmp_path / "a.bin").write_bytes(b"abc")
    (tmp_path / "b.bin").write_bytes(b"defgh")
    place_sections.main(["--size", "0x40", str(tmp_path / "flash.bin"), "0:a.bin", "0x10:b.bin:0x20", "0x30:=03ff"])
    want = bytearray(b"\xff" * 0x40)
    want[:3], want[0x10:0x15], want[0x20:0x24], want[0x30:0x32] = b"abc", b"defgh", b"\0\0\0\x05", b"\x03\xff"
    assert (tmp_path / "flash.bin").read_bytes() == want


@pytest.mark.parametrize("sections,says", [
    ([(0, b"abc", None), (2, b"d", None)], "meet another"), ([(6, b"abc", None)], "run past"),
    ([(0, b"abcd", 2)], "meet another")])
def test_sections_that_do_not_fit_are_refused(sections, says):
    with pytest.raises(SystemExit, match=says):
        place_sections.place(8, sections)
