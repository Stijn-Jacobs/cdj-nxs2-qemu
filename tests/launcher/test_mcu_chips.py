# SPDX-License-Identifier: GPL-2.0-or-later
"""MODEL_MCU rows (launcher/mcu_chips.py): each player's MCU commands come
from its profile alone, and a row that names no chip, or one the chip cannot
wire, is refused with the row named."""
import json
import os
import re
import sys
import types

import pytest

EMU = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from launcher import deck_panel, host, mcu_chips, mixer_dsp, model, vm  # noqa: E402

LAY = types.SimpleNamespace(emu=EMU, packaged=False)

GOLDEN = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mcu_argv.json")
MIXER = ("dsp=spi:lpspi4 ready=gpio2.5 panel=lpspi1 request=gpio2.3 push=gpio2.0 matrix=3.2.4.3.1 "
         "faders=serial8")


def _plain(value, folder):
    """`value` with the run's folder, the emulator's and the Python that runs
    this written as placeholders, for any host's paths."""
    if isinstance(value, str):
        value = value.replace("\\", "/").replace(folder.replace("\\", "/"), "{dir}")
        value = value.replace(host.module("")[0].replace("\\", "/"), "{emulator}")
        return "{python}" if value == sys.executable.replace("\\", "/") else value
    return [_plain(item, folder) for item in value]


def _built(monkeypatch, tmp_path, m, env):
    """What the launcher builds for the player's MCUs on a four-thread host
    whose QEMU has every machine and whose ports are all free."""
    monkeypatch.setattr(vm, "pick_tcp_port", lambda p: p)
    monkeypatch.setattr(mixer_dsp, "pick_tcp_port", lambda p: p)
    monkeypatch.setattr(vm, "has_mcu_machine", lambda qemu, env, chip: True)
    monkeypatch.setattr(vm.os, "cpu_count", lambda: 4)
    monkeypatch.setattr(vm.host, "exe_suffix", lambda: "")
    env = dict(env, QEMU_EB_BUILD=str(tmp_path / "qemu-build-eb"))
    monkeypatch.setattr(vm.model, "extract_dir", lambda lay, m: str(tmp_path))
    for row in m.mcus:
        (tmp_path / row.image.rsplit("/", 1)[-1]).write_bytes(b"")
    vm_args, mcus = vm.mcu_links(LAY, m, "qemu", env)
    controls, panels = vm.deck_controls(m, mcus, env)
    mcus += panels
    screens = vm.jog_screens(m, mcus)
    return {"vm_args": vm_args, "mcus": [[name, argv] for name, argv in mcus], "controls": controls, "screens": screens}


@pytest.mark.parametrize("player", ["opusquad", "xdjaz", "xdjrx3", "xdjxz"])
@pytest.mark.parametrize("mixer", [False, True])
def test_a_players_mcu_commands_are_what_its_profile_alone_builds(monkeypatch, tmp_path, player, mixer):
    runner = tmp_path / "c6747run.exe"
    runner.write_bytes(b"")
    env = {"CDJ_MIXER_DSP": "1", "CDJ_MIXER_DSP_RUNNER": str(runner)} if mixer else {}
    built = _built(monkeypatch, tmp_path, model.load(player), env)
    with open(GOLDEN, encoding="utf-8") as f:
        want = json.load(f)["%s/%s" % (player, "mixer" if mixer else "plain")]
    assert {key: _plain(value, str(tmp_path)) for key, value in built.items()} == want


def test_the_opusquads_deck_mcus_show_their_lcds_in_the_app(monkeypatch, tmp_path):
    built = _built(monkeypatch, tmp_path, model.load("opusquad"), {})
    ports = [int(opt.split("=")[1]) for opt in built["screens"][1::2]]
    assert built["screens"] == ["--jog-screen", "1=%d" % ports[0], "--jog-screen", "2=%d" % ports[1]]
    shown = {name: argv[argv.index("-display") + 1] for name, argv in built["mcus"] if name.startswith("cdj.deck")}
    assert shown == {"cdj.deck%d" % n: "vnc=127.0.0.1:%d" % (port - 5900) for n, port in zip((1, 2), ports)}


@pytest.mark.parametrize("windows,want", [(True, "/c/qemu-build-mingw-eb/qemu-system-sh4eb.exe"),
                                          (False, "/home/dj/qemu-build-eb/qemu-system-sh4eb")])
def test_a_chip_with_its_own_qemu_is_looked_for_where_build_sh_puts_it(monkeypatch, windows, want):
    chip = types.SimpleNamespace(qemu=("qemu-system-sh4eb", "QEMU_EB_BUILD", "qemu-build-eb", "display"))
    monkeypatch.setattr(vm.host, "is_windows", lambda: windows)
    monkeypatch.setattr(vm.host, "exe_suffix", lambda: ".exe" if windows else "")
    monkeypatch.setattr(vm.host, "home", lambda: "/home/dj")
    monkeypatch.setattr(vm.host, "native", lambda path: path)
    assert vm.mcu_qemu(None, chip, "qemu", {}).replace("\\", "/") == want


@pytest.mark.parametrize("windows,want", [(True, "/c/qemu-build-mingw-vm"), (False, "/home/dj/qemu-build-vm")])
def test_the_vms_qemu_is_looked_for_where_build_sh_puts_it(monkeypatch, windows, want):
    monkeypatch.setattr(vm.host, "is_windows", lambda: windows)
    monkeypatch.setattr(vm.host, "home", lambda: "/home/dj")
    monkeypatch.setattr(vm.host, "native", lambda path: path)
    assert vm.build_tree({}).replace("\\", "/") == want
    assert vm.build_tree({"QEMU_BUILD": "/b/tree"}) == "/b/tree-vm"
    assert vm.build_tree({"QEMU_VM_BUILD": "/b/vm"}) == "/b/vm"


def _ports(vm_args):
    return [a.split("name=")[1] for a in vm_args if a.startswith("virtserialport")]


def test_the_opusquads_mixer_mcu_runs_with_its_panel_and_no_dsp_program(monkeypatch, tmp_path):
    built = _built(monkeypatch, tmp_path, model.load("opusquad"), {})
    mcus = dict(built["mcus"])
    assert "mixer-dsp" not in mcus and _ports(built["vm_args"])[-2:] == ["cdj.mixer", "cdj.mixpanel"]
    mixer = mcus["cdj.mixer"]
    assert mixer[mixer.index("-M") + 1] == "imxrt10xx,part=1060,dsprom=lpspi4:gpio2.5,start=lpspi3:gpio1.19:gpio1.20"
    pins = {a.split("id=")[1].split(",")[0]: a.split("port=")[1].split(",")[0] for a in mixer if a.startswith("socket,")}
    # The DSP's link and ready line are left unconnected.
    assert {"lpspi1", "gpio2.3", "gpio2.0", "matrix3.2.4.3.1", "adc1.11", "enc1"} <= set(pins)
    assert not {"lpspi4", "gpio2.5"} & set(pins)
    panel = dict(a.split("=") for a in mcus["mixer-panel"][5:])
    assert (panel["panel"], panel["push"], panel["enc1"]) == (pins["lpspi1"], pins["gpio2.0"], pins["enc1"])


@pytest.mark.parametrize("env, ports", [
    ({"CDJ_MCU": "0"}, []),
    ({"CDJ_MIXER_DSP": "1", "CDJ_MIXER_DSP_RUNNER": "{runner}"},
     ["cdj.deck1", "cdj.deck2", "cdj.mixer", "cdj.audio", "cdj.mixpanel"]),
    # Without the DSP's program the MCU still lights its lamps.
    ({"CDJ_MIXER_DSP": "1", "CDJ_MIXER_DSP_RUNNER": "/none"}, ["cdj.deck1", "cdj.deck2", "cdj.mixer", "cdj.mixpanel"]),
])
def test_the_opusquads_mixer_mcu_follows_the_deck_mcus_and_takes_the_dsp_when_asked(monkeypatch, tmp_path, env, ports):
    runner = tmp_path / "c6747run.exe"
    runner.write_bytes(b"")
    env = {key: value.replace("{runner}", str(runner)) for key, value in env.items()}
    built = _built(monkeypatch, tmp_path, model.load("opusquad"), env)
    assert _ports(built["vm_args"]) == ports
    assert ("mixer-dsp" in dict(built["mcus"])) == ("cdj.audio" in ports)


# Where each mixer DSP program sends a deck's receive slot in its master lane, measured with a tone in that slot alone.
CROSSED = {"1.%d.%d" % (pair, side): "1.6.%d" % (1 - side) for pair in range(4) for side in range(2)}
MASTER_SLOT = {
    "xdjaz": CROSSED,
    "opusquad": CROSSED,
    "xdjxz": {"0.5.1": "0.11.0", "0.5.0": "0.11.1", "0.1.1": "0.11.0", "0.1.0": "0.11.1",
              "0.8.0": "0.11.0", "0.8.1": "0.11.1", "0.4.0": "0.11.0", "0.4.1": "0.11.1"},
}


@pytest.mark.parametrize("player", sorted(MASTER_SLOT))
def test_a_decks_left_comes_back_as_the_left_of_the_mixers_master(player):
    row = next(row for row in model.load(player).mcus if mixer_dsp.mark(row, "dsp"))
    # Without pcmin= the runner takes its own lanes.
    lanes = (mixer_dsp.mark(row, "pcmin") or "1.0.0,1.0.1,1.1.0,1.1.1,1.2.0,1.2.1,1.3.0,1.3.1").split(",")
    assert set(lanes) == set(MASTER_SLOT[player])
    left, right = mixer_dsp.mark(row, "pcmout").split(",")
    assert [MASTER_SLOT[player][lane] for lane in lanes] == [left, right] * 4


def test_the_opusquads_dsp_is_unmuted_by_the_pin_its_row_holds_high(monkeypatch, tmp_path):
    runner = tmp_path / "c6747run.exe"
    runner.write_bytes(b"")
    built = _built(monkeypatch, tmp_path, model.load("opusquad"),
                   {"CDJ_MIXER_DSP": "1", "CDJ_MIXER_DSP_RUNNER": str(runner)})
    argv = dict(built["mcus"])["mixer-dsp"]
    assert argv[argv.index("-gpiohigh") + 1] == "0.9"
    assert argv[argv.index("-pcmout") + 1] == "1.6.1,1.6.0"
    row = mcu_chips.parse_row("cdj.mixer M.bin imxrt1060 lpspi3 dsp=spi:lpspi4 ready=gpio2.5 panel=lpspi1 "
                              "request=gpio2.3 push=gpio2.0 matrix=3.2.4.3.1 dsphigh=gpio0.9")
    with pytest.raises(mcu_chips.ChipError, match="dsphigh=gpio0.9 is not a list of bank.bit pins"):
        mixer_dsp.wiring(row, "opusquad")


@pytest.mark.parametrize("env, module, on", [
    ({}, "m.so", "1"),
    ({}, "", "0"),                              # interpreted, it would not keep up
    ({"CDJ_MIXER_DSP_RUNNER": "/none"}, "m.so", "0"),
    ({"CDJ_MCU": "0"}, "m.so", "0"),
    ({"CDJ_MIXER_DSP": "0"}, "m.so", "0"),
    ({"CDJ_MIXER_DSP": "1"}, "", "1"),
])
def test_a_start_runs_the_mixer_dsp_once_setup_has_built_it(monkeypatch, tmp_path, env, module, on):
    runner = tmp_path / "c6747run"
    runner.write_bytes(b"")
    monkeypatch.setattr(mixer_dsp.dsp_module, "mixer_module", lambda lay, m: module)
    monkeypatch.setattr(mixer_dsp.dsp_module, "mixer_lacks", lambda lay, m: "its module is not built")
    for player in ("xdjaz", "xdjxz", "opusquad"):
        got = {"CDJ_MIXER_DSP_RUNNER": str(runner), **env}
        mixer_dsp.settle(types.SimpleNamespace(packaged=False), model.load(player), got)
        assert got["CDJ_MIXER_DSP"] == on
    got = {}
    mixer_dsp.settle(None, model.load("xdjrx3"), got)
    assert got == {}


# The same for the lanes of the headphones, with that channel's CUE on, and the booth.
OTHER_SLOTS = {
    **{player: {role: {lane: "1.%d.%s" % (axr, out[-1]) for lane, out in CROSSED.items()}
                for role, axr in (("headphones", 9), ("booth", 8))} for player in ("xdjaz", "opusquad")},
    "xdjxz": {role: {lane: "0.%d.%s" % (axr, out[-1]) for lane, out in MASTER_SLOT["xdjxz"].items()}
              for role, axr in (("headphones", 3), ("booth", 6))},
}


@pytest.mark.parametrize("player", sorted(OTHER_SLOTS))
@pytest.mark.parametrize("role", mixer_dsp.OUTPUTS)
def test_a_decks_left_comes_back_as_the_left_of_the_headphones_and_the_booth(player, role):
    row = next(row for row in model.load(player).mcus if mixer_dsp.mark(row, "dsp"))
    lanes = (mixer_dsp.mark(row, "pcmin") or "1.0.0,1.0.1,1.1.0,1.1.1,1.2.0,1.2.1,1.3.0,1.3.1").split(",")
    left, right = mixer_dsp.mark(row, role).split(",")
    assert [OTHER_SLOTS[player][role][lane] for lane in lanes] == [left, right] * 4


MADE_UP = ("cdj.mixer M.bin imxrt1060 lpspi3 dsp=spi:lpspi4 ready=gpio2.5 panel=lpspi1 request=gpio2.3 push=gpio2.0 "
           "matrix=3.2.4.3.1 faders=serial8 ")


@pytest.mark.parametrize("outputs, lanes", [
    (None, "1.2.0,1.2.1"), ("", "1.2.0,1.2.1"), ("headphones", "1.2.0,1.2.1,1.3.0,1.3.1"),
    ("booth,headphones", "1.2.0,1.2.1,1.4.0,1.4.1,1.3.0,1.3.1"), ("record", "1.2.0,1.2.1"),
])
def test_the_dsp_is_asked_for_the_outputs_this_start_plays_after_the_master(monkeypatch, tmp_path, outputs, lanes):
    row = mcu_chips.parse_row(MADE_UP + "pcmout=1.2.0,1.2.1 headphones=1.3.0,1.3.1 booth=1.4.0,1.4.1")
    runner = tmp_path / "c6747run"
    runner.write_bytes(b"")
    monkeypatch.setattr(mixer_dsp, "pick_tcp_port", lambda p: p)
    env = {"CDJ_MIXER_DSP": "1", "CDJ_MIXER_DSP_RUNNER": str(runner)}
    if outputs is not None:
        env["CDJ_OUTPUTS"] = outputs
    argv = dict(mixer_dsp.chain(row, "M.bin", env, "xdjaz")[2])["mixer-dsp"]
    assert argv[argv.index("-pcmout") + 1] == lanes


@pytest.mark.parametrize("outputs, lanes", [
    ("", "1.2.0,1.2.1,1.5.0,1.5.1"), ("booth", "1.2.0,1.2.1,1.4.0,1.4.1,1.5.0,1.5.1"),
])
def test_what_the_player_captures_is_asked_for_last_in_every_start(monkeypatch, tmp_path, outputs, lanes):
    row = mcu_chips.parse_row(MADE_UP + "pcmout=1.2.0,1.2.1 booth=1.4.0,1.4.1 capture=1.5.0,1.5.1")
    runner = tmp_path / "c6747run"
    runner.write_bytes(b"")
    monkeypatch.setattr(mixer_dsp, "pick_tcp_port", lambda p: p)
    env = {"CDJ_MIXER_DSP": "1", "CDJ_MIXER_DSP_RUNNER": str(runner), "CDJ_OUTPUTS": outputs}
    argv = dict(mixer_dsp.chain(row, "M.bin", env, "xdjaz")[2])["mixer-dsp"]
    assert argv[argv.index("-pcmout") + 1] == lanes


@pytest.mark.parametrize("marks, says", [
    ("pcmout=1.2.0,1.2.1 capture=1.3.0", "capture= wants two lanes"),
    ("pcmout=1.2.0,1.2.1 headphones=1.3", "headphones=1.3 is not a list of"),
    ("pcmout=1.2.0,1.2.1 headphones=1.3.0", "headphones= wants two lanes"),
    ("booth=1.3.0,1.3.1", "booth= wants two lanes, left and right, beside pcmout="),
])
def test_an_output_needs_a_pair_beside_the_masters(marks, says):
    with pytest.raises(mcu_chips.ChipError, match=says):
        mixer_dsp.wiring(mcu_chips.parse_row(MADE_UP + marks), "xdjaz")


@pytest.mark.parametrize("env, says", [
    ({"CDJ_OUTPUTS": "headphones"}, True), ({}, False),
    ({"CDJ_OUTPUTS": "headphones", "CDJ_MIXER_DSP": "1", "CDJ_MIXER_DSP_RUNNER": "{runner}"}, False),
])
def test_headphones_without_the_mixers_own_program_are_said_to_stay_silent(monkeypatch, tmp_path, capsys, env, says):
    runner = tmp_path / "c6747run"
    runner.write_bytes(b"")
    _built(monkeypatch, tmp_path, model.load("xdjaz"), {k: v.replace("{runner}", str(runner)) for k, v in env.items()})
    assert ("headphones stay silent" in "".join(capsys.readouterr())) == says


def test_the_xdjaz_mixer_chain_is_wired_by_its_row_marks(monkeypatch, tmp_path):
    mixer = model.load("xdjaz").mcus[2]
    assert (mixer.chip.name, mixer.link) == ("imxrt1060", "lpspi3")
    links, pins = mixer_dsp.wiring(mixer, "xdjaz")
    assert links == [("spi", "lpspi4")]
    assert pins == {"ready": "gpio2.5", "panel": "lpspi1", "request": "gpio2.3",
                    "push": "gpio2.0", "matrix": "3.2.4.3.1", "faders": "serial8"}
    # The runner's default, AXR1[5], carries the mix before MASTER LEVEL and the master EQ;
    # the master lane has the two sides in the other order.
    assert mixer_dsp.mark(mixer, "pcmout") == "1.6.1,1.6.0"


@pytest.mark.parametrize("player", ["xdjaz", "xdjxz"])
@pytest.mark.parametrize("env, horizon", [({}, ["-horizon", "on"]), ({"CDJ_MIXER_DSP_HORIZON": "off"}, ["-horizon", "off"])])
def test_a_mixer_runner_keeps_time_by_the_models_horizon_unless_the_knob_says_otherwise(
        monkeypatch, tmp_path, env, horizon, player):
    runner = tmp_path / "c6747run.exe"
    runner.write_bytes(b"")
    built = _built(monkeypatch, tmp_path, model.load(player),
                   {"CDJ_MIXER_DSP": "1", "CDJ_MIXER_DSP_RUNNER": str(runner), **env})
    argv = dict(built["mcus"])["mixer-dsp"]
    assert argv[argv.index("-horizon"):][:2] == horizon


@pytest.mark.parametrize("player", ["xdjaz", "xdjxz"])
def test_a_mixer_runner_is_told_its_programs_idle_loop_by_the_models_data(monkeypatch, tmp_path, player):
    m = model.load(player)
    assert m.mixer_dsp_poll_sigs
    runner = tmp_path / "c6747run.exe"
    runner.write_bytes(b"")
    built = _built(monkeypatch, tmp_path, m, {"CDJ_MIXER_DSP": "1", "CDJ_MIXER_DSP_RUNNER": str(runner)})
    argv = dict(built["mcus"])["mixer-dsp"]
    at = argv.index("-pollskip") + 1
    assert argv[at:at + 2 * len(m.mixer_dsp_poll_sigs)] == [x for sig in m.mixer_dsp_poll_sigs for x in ("-pollsig", sig)]


def test_every_profile_reads_and_only_the_decks_with_mcus_have_rows():
    rows = {mid: model.load(mid).mcus for mid in model.list_models()}
    assert {mid for mid, mcus in rows.items() if mcus} == {"opusquad", "xdjaz", "xdjrx3", "xdjxz", "djm750mk2", "djm450"}
    assert all(row.chip.name in mcu_chips.CHIPS for mcus in rows.values() for row in mcus)


@pytest.mark.parametrize("line, says", [
    ("cdj.deck1 DECK.bin z80 lpspi1", "no chip 'z80'; known chips: imxrt1050, imxrt1060, sh7269"),
    ("cdj.deck1 DECK.bin imxrt1050", "needs <port> <image> <chip> <link>"),
    ("cdj.deck1 DECK.bin imxrt1050 spi1", "link 'spi1' is not a spi pin of the imxrt1050"),
    ("cdj.deck1 DECK.bin imxrt1050 lpspi1 high=lpspi2", "strap 'lpspi2' is not a gpio pin"),
    ("cdj.deck1 DECK.bin imxrt1050 lpspi1 shiny", "unknown mark 'shiny'"),
    ("cdj.deck1 DECK.bin imxrt1050 lpspi1 deck=one", "deck= wants a number"),
    ("cdj.deck1 DECK.bin imxrt1050 lpspi1 icount=2 pace=1ms", "pace= wants a number"),
    ("cdj.deck1 DECK.bin imxrt1050 lpspi1 pace=1000", "pace= needs icount="),
    ("cdj.deck1 DECK.bin imxrt1050 lpspi1 screen", "a screen needs deck=<n>"),
    ("cdj.deck1 DECK.bin imxrt1050 lpspi1 deck=1 deck=2", "mark 'deck' twice"),
    ("cdj.deck1 MIXER.bin sh7269 scif3 dsprom=scif4", "dsprom 'scif4' is not a dsprom pin of the sh7269"),
    ("cdj.deck1 MIXER.mot imxrt1060 lpspi3 start=gpio1.19", "start 'gpio1.19' is not a start pin of the imxrt1060"),
])
def test_a_row_that_cannot_run_is_refused_with_the_row_named(line, says):
    with pytest.raises(mcu_chips.ChipError) as e:
        mcu_chips.parse_row(line)
    assert says in str(e.value) and ("row cdj.deck1" in str(e.value) or "needs" in says)


def test_a_profile_with_a_made_up_chip_is_refused_by_the_model():
    values = {"MODEL_TITLE": "Fake", "MODEL_EXTRACT": "extract/fake", "MODEL_FW_VERSION": "1",
              "MODEL_UPD": "F.UPD", "MODEL_UPD_SHA256": "00", "MODEL_FW_RECIPE": "linux_rootfs", "MODEL_FW_PARTS": "mcu",
              "MODEL_MCU": "\ncdj.deck1 images/D.bin avr8 spi0 deck=1\n"}
    with pytest.raises(model.ModelError, match="players/fake/model.conf: MODEL_MCU row cdj.deck1: no chip 'avr8'"):
        model.Model("fake", values)


def test_a_dsp_row_without_its_wiring_or_with_a_link_kind_the_runner_lacks_is_refused():
    bare = mcu_chips.parse_row("cdj.mixer M.bin imxrt1060 lpspi3 dsp=spi:lpspi4")
    with pytest.raises(mcu_chips.ChipError, match="a dsp row needs ready="):
        mixer_dsp.wiring(bare, "xdjaz")
    i2c = mcu_chips.parse_row("cdj.mixer M.bin imxrt1060 lpspi3 " + MIXER.replace("dsp=spi:", "dsp=i2c:"))
    with pytest.raises(mcu_chips.ChipError, match="dsp=i2c:lpspi4 names a link kind"):
        mixer_dsp.wiring(i2c, "xdjaz")
    hpi = mcu_chips.parse_row("cdj.mixer M.bin imxrt1060 lpspi3 " + MIXER.replace("dsp=spi:lpspi4", "dsp=hpi:hpi"))
    with pytest.raises(mcu_chips.ChipError, match="dsp=hpi:hpi is not a hpi pin of the imxrt1060"):
        mixer_dsp.wiring(hpi, "xdjaz")
    wrong = mcu_chips.parse_row("cdj.mixer M.bin imxrt1060 lpspi3 " + MIXER.replace("ready=gpio2.5", "ready=lpspi2"))
    with pytest.raises(mcu_chips.ChipError, match="ready=lpspi2 is not a gpio pin of the imxrt1060"):
        mixer_dsp.wiring(wrong, "xdjaz")


def test_a_dsp_row_is_asked_only_for_the_endpoints_its_players_layout_names():
    row = mcu_chips.parse_row("cdj.mixer M.bin imxrt1060 lpspi3 dsp=spi:lpspi4 ready=gpio2.5")
    with pytest.raises(mcu_chips.ChipError, match="a dsp row needs panel="):
        mixer_dsp.wiring(row, "xdjaz")
    with pytest.raises(mcu_chips.ChipError, match="a dsp row needs panelm="):
        mixer_dsp.wiring(row, "xdjxz")


XZ_MIXER_ROW = ("cdj.mixer MIXER.bin sh7269 scif3 dsp=ais:aisboot+hpi:hpi panelm=scif4 "
                "pcmin=0.0.0,0.0.1,0.1.0,0.1.1 pcmout=0.3.0,0.3.1")


def test_a_chip_whose_machine_does_not_exist_yet_is_read_and_left_to_the_stand_in(monkeypatch, tmp_path, capsys):
    monkeypatch.setitem(mcu_chips.CHIPS, "sh7269", mcu_chips.CHIPS["sh7269"]._replace(
        unavailable="its machine, sh7269mixer, is not built into any QEMU yet"))
    rows = mcu_chips.parse_rows(XZ_MIXER_ROW)
    monkeypatch.setattr(vm.model, "extract_dir", lambda lay, m: str(tmp_path))
    (tmp_path / "MIXER.bin").write_bytes(b"")
    vm_args, mcus = vm.mcu_links(LAY, types.SimpleNamespace(id="xdjxz", mcus=rows, extract="x"), "qemu", {"CDJ_MIXER_DSP": "1"})
    assert (vm_args, mcus) == ([], [])
    out = capsys.readouterr()
    assert "the sh7269 cannot run yet, its machine, sh7269mixer, is not built into any QEMU yet" in out.out + out.err


def test_a_deck_board_is_read_from_its_profile_lines():
    board = deck_panel.parse("frame 0x94\nwheel 0x0A 0x08 1920 2\nkey 0x04 0x01 gpio3.4\n")
    assert board == {"frame": 0x94, "wheel": (0x0A, 0x08, 1920, 2), "electrode": None, "sliders": (),
                     "keys": ((0x04, 0x01, "gpio3.4"),)}
    assert deck_panel.parse("") is None
    with pytest.raises(ValueError, match="MODEL_DECK_PANEL line 'knob 1'"):
        deck_panel.parse("frame 1\nknob 1")
    with pytest.raises(ValueError, match="needs a frame and a wheel"):
        deck_panel.parse("key 1 1 gpio1.1")


def test_the_emmc_size_is_the_profiles():
    sizes = {mid: model.load(mid).emmc_size for mid in model.list_models() if model.load(mid).is_linux}
    assert set(sizes.values()) == {16 << 30}
    with pytest.raises(model.ModelError, match="not a size like 16G"):
        model._size("big", "players/fake/model.conf")


def _xz(monkeypatch, tmp_path, env, has_machine=lambda qemu, env, chip: True):
    """What mcu_links builds for the XDJ-XZ."""
    monkeypatch.setattr(vm, "pick_tcp_port", lambda p: p)
    monkeypatch.setattr(mixer_dsp, "pick_tcp_port", lambda p: p)
    monkeypatch.setattr(vm, "has_mcu_machine", has_machine)
    monkeypatch.setattr(vm.model, "extract_dir", lambda lay, m: str(tmp_path))
    for row in model.load("xdjxz").mcus:
        (tmp_path / row.image.rsplit("/", 1)[-1]).write_bytes(b"")
    runner = tmp_path / "c6747run.exe"
    runner.write_bytes(b"")
    env = {"CDJ_MIXER_DSP": "1", "CDJ_MIXER_DSP_RUNNER": str(runner), "QEMU_EB_BUILD": "/eb", **env}
    return vm.mcu_links(LAY, model.load("xdjxz"), "qemu", env)


def test_the_xdjxz_models_mixer_dsp_takes_the_stand_ins_eight_sample_frames():
    """The player's stand-in sound card sends four stereo pairs a frame: a runner
    with fewer lanes reads every other sixteen bytes as a frame. Deck 1 goes to
    the lane channel 1 reads (AXR5) and deck 2 to channel 2's (AXR1), slot 1
    first, and the master out comes back from AXR11."""
    row = next(r for r in model.load("xdjxz").mcus if r.name == "cdj.mixer")
    lanes = mixer_dsp.mark(row, "pcmin").split(",")
    assert len(lanes) == 8 and lanes[:4] == ["0.5.1", "0.5.0", "0.1.1", "0.1.0"]
    assert len(set(lanes)) == 8
    assert mixer_dsp.mark(row, "pcmout") == "0.11.0,0.11.1"
    assert mixer_dsp.mark(row, "capture") == "0.10.1,0.10.0"


def test_the_xdjxz_mixer_row_boots_its_dsp_over_the_ais_link_and_gives_it_the_host_port(monkeypatch, tmp_path):
    vm_args, mcus = _xz(monkeypatch, tmp_path, {"CDJ_MCU": "0"})
    argv = {name: _plain(a, str(tmp_path)) for name, a in mcus}
    assert [name for name, _a in mcus] == ["cdj.mixer", "mixer-dsp", "mixer-panel"]
    mcu = argv["cdj.mixer"]
    assert mcu[0].replace("\\", "/").endswith("/eb/qemu-system-sh4eb" + vm.host.exe_suffix())
    assert mcu[1:6] == ["-M", "sh7269mixer", "-accel", "tcg,tb-size=128", "-kernel"]
    assert mcu[6:8] == ["{dir}/MIXER.bin", "-display"]
    chardevs = [a.split(",")[:2] + [a.split(",")[3]] for a in mcu if a.startswith("socket,")]
    pins = ["adc.0", "adc.1", "adc.2", "adc.3", "adc.4", "mtu2.2", "adc.7", "adc.6", "adc.5"]
    assert chardevs == [["socket", "id=scif3", "port=40150"], ["socket", "id=aisboot", "port=40170"],
                        ["socket", "id=hpi", "port=40171"], ["socket", "id=scif4", "port=40174"]] + [
                        ["socket", "id=" + pin, "port=%d" % (40175 + n)] for n, pin in enumerate(pins)]
    assert "-serial" not in mcu
    assert argv["mixer-dsp"][1:] == ["-c", "1000000000000000", "-pollskip", "-pollsig",
                                     "0x64:4=0x02280fd8,8=0x002c89f8", "-horizon", "on", "-aisboot", "40170",
                                     "-aisimage", "{dir}/MIXER.bin", "-hpilink", "40171", "-pcmlink", "40172", "-pcmwait", "200",
                                     "-pcmin", "0.5.1,0.5.0,0.1.1,0.1.0,0.8.0,0.8.1,0.4.0,0.4.1", "-pcmout", "0.11.0,0.11.1,0.10.1,0.10.0"]
    assert argv["mixer-panel"][-12:] == ["xdjxz", "40173", "panelm=40174"] + [
        "%s=%d" % (pin, 40175 + n) for n, pin in enumerate(pins)]
    assert "cdj.mixer" in [a.split("name=")[1] for a in vm_args if a.startswith("virtserialport")]


def test_an_unlisted_machine_leaves_the_mixer_to_the_stand_in_and_the_decks_run(monkeypatch, tmp_path, capsys):
    mcus = _xz(monkeypatch, tmp_path, {}, has_machine=lambda qemu, env, chip: chip.name != "sh7269")[1]
    assert [name for name, _a in mcus] == ["cdj.deck1", "cdj.deck2"]
    assert "has no sh7269mixer machine" in "".join(capsys.readouterr())


def test_the_xdjxz_mixer_link_clocks_the_mcus_whole_transfer_to_the_port_its_row_names():
    standin = open(os.path.join(EMU, "linux", "families", "imx6-pdj", "standins.tbl"), encoding="utf-8").read()
    rdy4 = [l for l in standin.splitlines() if l.startswith("subucom ") and "subucom_spi_rdy4.0" in l][0]
    mixer = model.load("xdjxz").mcus[2]
    assert "mcu=/dev/virtio-ports/%s" % mixer.name in rdy4.split()
    # The player reads 0x38 bytes of the 0x60 the MCU's SCIF3 DMAs move each way.
    assert {"size=0x38", "wire=0x60"} <= set(rdy4.split()) and "idle=" not in rdy4


@pytest.mark.parametrize("marks, says", [
    ("dsp=ais:scif7", "dsp=ais:scif7 is not a ais pin of the sh7269"),
    ("dsp=ais:aisboot+ais:aisboot", "names a link kind"),
    ("dsp=ais:aisboot+hpi:hpi panelm=scif4 pcmin=1.2", "pcmin=1.2 is not a list of"),
    ("dsp=ais:aisboot+hpi:hpi", "a dsp row needs panelm="),
    ("dsp=ais:aisboot+hpi:hpi panelm=serial4", "panelm=serial4 is not a serial port of the sh7269"),
])
def test_a_wrong_xdjxz_mixer_row_is_refused_naming_what_is_wrong(marks, says):
    row = mcu_chips.parse_row("cdj.mixer M.bin sh7269 scif3 " + marks)
    with pytest.raises(mcu_chips.ChipError, match=says):
        mixer_dsp.wiring(row, "xdjxz")


def test_every_port_of_the_mixer_chain_moves_with_the_one_base(monkeypatch, tmp_path):
    runner = tmp_path / "c6747run.exe"
    runner.write_bytes(b"")
    env = {"CDJ_MIXER_DSP": "1", "CDJ_MIXER_DSP_RUNNER": str(runner)}

    def ports(extra):
        built = _built(monkeypatch, tmp_path, model.load("xdjxz"), dict(env, **extra))
        text = json.dumps(built)
        panel = [int(p) for _name, argv in built["mcus"] if argv[2] == "launcher.deck_panel" for p in argv[4:]]
        return [int(p) for p in re.findall(r"port=(\d+)", text)] + panel

    default, moved = ports({}), ports({"CDJ_MCU_PORT": "30150"})
    assert len(default) > 20
    assert moved == [p - 10000 for p in default]


def test_an_mcu_on_counted_time_whose_idle_loop_halts_is_paced():
    """Unpaced, a late host timer ends the halt and the clock jumps past the next timer matches."""
    rows = [(mid, row) for mid in model.list_models() for row in model.load(mid).mcus
            if row.icount and mcu_chips.mark(row, "idle")]
    assert "xdjxz" in [mid for mid, _row in rows]
    assert [(mid, row.name) for mid, row in rows if not mcu_chips.mark(row, "pace")] == []


@pytest.mark.parametrize("player", ["xdjaz", "xdjxz", "opusquad"])
def test_a_mixer_runner_waits_for_the_decks_longer_than_its_own_default(monkeypatch, tmp_path, player):
    runner = tmp_path / "c6747run.exe"
    runner.write_bytes(b"")
    built = _built(monkeypatch, tmp_path, model.load(player), {"CDJ_MIXER_DSP": "1", "CDJ_MIXER_DSP_RUNNER": str(runner)})
    argv = dict(built["mcus"])["mixer-dsp"]
    wait = mixer_dsp.HPI_PCM_WAIT_MS if "-hpilink" in argv else mixer_dsp.PCM_WAIT_MS
    assert argv[argv.index("-pcmwait") + 1] == str(wait)


def test_the_mixers_routine_of_a_mod_that_is_on_goes_into_a_copy_of_its_image(monkeypatch, tmp_path, capsys):
    folder = tmp_path / "mods" / "made_up"
    (folder / "xdjxz").mkdir(parents=True)
    (folder / "xdjxz" / "mixer_routine.s").write_text("")
    conf = "MOD_ENV=CDJ_MADE_UP+CDJ_MAIN_OTHER\nMOD_ON=1\nMOD_OFF=0\nMOD_DEFAULT=off\nMOD_DESCRIPTION=x\nMOD_MODELS="
    (folder / "mod.conf").write_text(conf + "xdjxz\n")
    asked = []

    def patch(argv, **_kw):
        asked.append(argv[-3:])
        return types.SimpleNamespace(stdout="patch_image: done\n", stderr="", returncode=0)

    m, stock = model.load("xdjxz"), str(tmp_path / "MIXER.bin")
    row = next(r for r in m.mcus if r.name == "cdj.mixer")
    lay = types.SimpleNamespace(tmp=str(tmp_path), emu=str(tmp_path))
    monkeypatch.setattr(vm.subprocess, "run", patch)
    assert vm.patched_mcu_image(lay, m, row, stock, {"CDJ_MADE_UP": "0"}) == stock and not asked
    out = vm.patched_mcu_image(lay, m, row, stock, {"CDJ_MADE_UP": "1"})
    assert out != stock and asked == [[stock, out, "routine"]]
    assert "patch_image: done" in "".join(capsys.readouterr())
    (folder / "mod.conf").write_text(conf + "xdjaz\n")            # a player the mod is not offered for
    assert vm.patched_mcu_image(lay, m, row, stock, {"CDJ_MADE_UP": "1"}) == stock


def test_an_mcus_routine_has_no_knob_of_its_own():
    assert vm.mods.firmware_knobs(LAY, "xdjxz") == []
    assert {image for _knob, image, _name in vm.mods.firmware_knobs(LAY, "cdj2000nxs2")} == {"main", "gui"}
