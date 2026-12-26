# SPDX-License-Identifier: GPL-2.0-or-later
"""The DJM-900NXS2 as the launcher starts it: the board's QEMU and one
c6747run for each of its two DSPs, the boot wires on consecutive ports."""

import os
import sys
from types import SimpleNamespace

import pytest

EMU = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if EMU not in sys.path:
    sys.path.insert(0, EMU)

from launcher import chain, deck, mcu_chips, mixer_dsp, model  # noqa: E402

BASE = 41000


@pytest.fixture
def tree(tmp_path, monkeypatch):
    monkeypatch.setattr(mixer_dsp, "pick_tcp_port", lambda p: p)    # whatever else runs on this host
    folder = tmp_path / "extract" / "djm900nxs2"
    folder.mkdir(parents=True)
    for name in ("sec1_DJMTOPNmain.bin", "sec4_DJMTOPNdsp.bin", "sec5_DJMTOPNsdsp.bin"):
        (folder / name).write_bytes(b"\0")
    runner = tmp_path / "c6747run"
    runner.write_bytes(b"")
    lay = SimpleNamespace(emu=EMU, root=str(tmp_path), extract=str(tmp_path / "extract"), logs=str(tmp_path / "logs"),
                          tmp=str(tmp_path), usb_image=str(tmp_path / "none.img"), jit_cache=str(tmp_path / "gen"),
                          packaged=False, run=str(tmp_path))
    env = {"MAIN_QEMU": "/q/qemu-system-aarch64", "CDJ_MIXER_DSP_RUNNER": str(runner), "CDJ_MCU_PORT": str(BASE - 20)}
    return lay, env, folder, str(runner)


def plan(tree):
    lay, env, folder, _runner = tree
    m = model.load("djm900nxs2")
    dsp_args, runners = mixer_dsp.board_dsps(m, str(folder), lay.logs, env)
    argv, _env = deck.command(lay, m, env, extra=dsp_args)
    return m, argv, runners


def test_the_board_gets_its_images_as_machine_properties_and_no_window(tree):
    _lay, _env, folder, _runner = tree
    _m, argv, _runners = plan(tree)
    path = lambda name: str(folder / name).replace("\\", "/")
    machine = argv[argv.index("-M") + 1]
    assert machine == ("cdj-djm900nxs2,main=%s,dsp=%s,sdsp=%s,stats=on"
                       % (path("sec1_DJMTOPNmain.bin"), path("sec4_DJMTOPNdsp.bin"), path("sec5_DJMTOPNsdsp.bin")))
    assert "-kernel" not in argv and "-audio" not in argv and "usb-storage,drive=usbstk,port=1,id=stick" not in argv
    assert argv[argv.index("-display") + 1] == "none" and argv[argv.index("-monitor") + 1] == "none"
    assert [a for a in argv if a == "-serial"] == ["-serial"] * 2 and argv[argv.index("null") - 1] == "-serial"


def test_each_dsp_has_a_boot_wire_and_a_runner_on_the_same_port(tree):
    lay, _env, folder, runner = tree
    _m, argv, runners = plan(tree)
    wires = [a for a in argv if a.startswith("socket,id=")]
    assert wires == ["socket,id=dspais,host=127.0.0.1,port=%d,reconnect-ms=200,nodelay=on" % BASE,
                     "socket,id=sdspais,host=127.0.0.1,port=%d,reconnect-ms=200,nodelay=on" % (BASE + 1)]
    log = lambda name: os.path.join(lay.logs, "djm900nxs2-%s.ais.log" % name).replace("\\", "/")
    image = lambda name: str(folder / name).replace("\\", "/")
    assert runners == [
        ("dsp", [runner, "-c", "1000000000000000", "-pollskip", "-aisboot", str(BASE), "-aislog", log("dsp"),
                 "-aisimage", image("sec4_DJMTOPNdsp.bin"), "-spiwords", "131"]),
        ("sdsp", [runner, "-c", "1000000000000000", "-pollskip", "-aisboot", str(BASE + 1), "-aislog", log("sdsp"),
                  "-aisimage", image("sec5_DJMTOPNsdsp.bin")])]


def test_a_dry_run_lists_the_runners_before_the_board(tree, monkeypatch):
    lay, env, _folder, runner = tree
    said = []
    monkeypatch.setattr(deck, "say", said.append)
    monkeypatch.setattr(chain, "say", said.append)
    monkeypatch.setattr(deck, "Layout", lambda: lay)
    assert deck.start(model.load("djm900nxs2"), env, dry=True) == 0
    ran = [line for line in said if line.startswith("would run:")]
    assert len(ran) == 3
    assert runner in ran[0] and "-spiwords 131" in ran[0] and runner in ran[1] and "-spiwords" not in ran[1]
    assert "qemu-system-aarch64 -M cdj-djm900nxs2," in ran[2]


def test_without_a_runner_the_board_runs_alone(tree):
    lay, env, folder, _runner = tree
    m = model.load("djm900nxs2")
    env = dict(env, CDJ_MIXER_DSP_RUNNER="")
    assert mixer_dsp.board_dsps(m, str(folder), lay.logs, env) == ([], [])


@pytest.mark.parametrize("row,says", [
    ("dsp a.bin c6748 ais=x", "no DSP chip 'c6748'"),
    ("dsp a.bin c6747", "needs ais="),
    ("dsp a.bin c6747 ais=x spiwords=many", "spiwords= wants a number"),
    ("dsp a.bin c6747 ais=x fs=96k", "fs= wants a number"),
    ("dsp a.bin c6747 ais=x speed=2", "bad mark 'speed=2'")])
def test_a_dsp_row_that_cannot_run_is_refused(row, says):
    with pytest.raises(mcu_chips.ChipError, match=says):
        mcu_chips.parse_dsp_rows(row)
