# SPDX-License-Identifier: GPL-2.0-or-later
"""The Linux players' QEMU command (launcher/vm.py) on each host: the
accelerator, the QEMU it finds, and paths QEMU's option parser would split."""
import os
import re
import struct
import sys
import time
import types

import pytest

EMU = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from launcher import deck_panel, host, mcu_chips, model, vm  # noqa: E402

LAY = types.SimpleNamespace(emu=EMU, packaged=False)


@pytest.mark.parametrize("kind, machine, kvm, want", [
    (host.MACOS, "arm64", False, ["-accel", "hvf", "-cpu", "host"]),
    (host.MACOS, "arm64", None, ["-accel", "tcg,thread=multi", "-cpu", "max,pauth-impdef=on"]),
    (host.MACOS, "x86_64", False, ["-accel", "tcg,thread=multi", "-cpu", "max,pauth-impdef=on"]),
    (host.LINUX, "aarch64", True, ["-accel", "kvm", "-cpu", "host"]),
    (host.LINUX, "aarch64", False, ["-accel", "tcg,thread=multi", "-cpu", "max,pauth-impdef=on"]),
    (host.LINUX, "x86_64", True, ["-accel", "tcg,thread=multi", "-cpu", "max,pauth-impdef=on"]),
    (host.WINDOWS, "AMD64", False, ["-accel", "tcg,thread=multi", "-cpu", "max,pauth-impdef=on"]),
])
def test_accel_per_host(monkeypatch, kind, machine, kvm, want):
    monkeypatch.setattr(host, "kind", lambda: kind)
    monkeypatch.setattr(vm.platform, "machine", lambda: machine)
    monkeypatch.setattr(vm.os, "access", lambda path, mode: kvm and path == "/dev/kvm")
    hv = b"" if kvm is None else b"1\n"
    monkeypatch.setattr(vm.subprocess, "run", lambda argv, **kw: types.SimpleNamespace(stdout=hv))
    assert vm.accel("arm64") == want


class Lay:
    def __init__(self, tmp, packaged):
        self.packaged = packaged
        self.runtime = os.path.join(tmp, "runtime")
        self.extract = os.path.join(tmp, "extract")


def test_packaged_program_brings_qemu_and_guest(tmp_path):
    lay = Lay(str(tmp_path), True)
    assert vm.qemu_binary(lay, "arm64", {}) == os.path.join(lay.runtime, "qemu", "qemu-system-aarch64"
                                                            + host.exe_suffix())
    assert vm.kernel(lay, "arm64") == os.path.join(lay.runtime, "linux", "arm64", "Image")


def test_checkout_qemu_beside_the_sh_build_tree(tmp_path):
    lay = Lay(str(tmp_path), False)
    tree = tmp_path / "qemu-build-vm"
    tree.mkdir()
    exe = tree / ("qemu-system-aarch64" + host.exe_suffix())
    exe.write_bytes(b"")
    assert os.path.samefile(vm.qemu_binary(lay, "arm64", {"QEMU_BUILD": str(tmp_path / "qemu-build")}), exe)
    assert vm.qemu_binary(lay, "arm64", {"VM_QEMU": "/x/q"}) == "/x/q"
    assert vm.standin(lay, "arm64") == os.path.join(lay.extract, "linux", "arm64", "standin.so")


def test_option_paths_keep_spaces_and_escape_commas():
    assert vm._opt("/My Music/a,b.img").endswith("/My Music/a,,b.img")


def test_emmc_is_sparse(tmp_path):
    path = tmp_path / "emmc.img"
    host.create_sparse(str(path), 1 << 30)
    assert path.stat().st_size == 1 << 30
    if hasattr(path.stat(), "st_blocks"):
        assert path.stat().st_blocks * 512 < 1 << 20


def test_qmp_port_never_lands_on_the_panel_port(monkeypatch, tmp_path):
    from launcher import model
    busy = {vm.PANEL_PORT}
    monkeypatch.setattr(vm, "pick_tcp_port", lambda p: p + 1 if p in busy else p)
    monkeypatch.setattr(model, "extract_dir", lambda lay, m: str(tmp_path))
    m = type("M", (), {"screen": "1280x800", "guest_arch": "arm64", "guest_smp": "8", "guest_mem": "2G",
                       "title": "XDJ-AZ", "id": "xdjaz"})()
    lay = type("L", (), {"packaged": False, "extract": str(tmp_path), "usb_image": str(tmp_path / "usb.img"), "logs": str(tmp_path),
                         "emu": EMU})()
    _argv, env = vm.command(lay, m, {"VM_QEMU": "qemu-system-aarch64", "NOSOUND": "1", "GUI_DISPLAY": "none"})
    assert env["CDJ_VM_PANEL_PORT"] == str(vm.QMP_PORT)
    assert env["CDJ_VM_QMP_PORT"] == str(vm.QMP_PORT + 1)


def test_each_deck_mcu_gets_its_own_inputs_and_screen(monkeypatch):
    monkeypatch.setattr(vm, "pick_tcp_port", lambda p: p)
    mcus = [("cdj.deck1", ["q", "-display", "none"]), ("cdj.mixer", ["q", "-display", "none"]),
            ("cdj.deck2", ["q", "-display", "none"])]
    vm_args, panels = vm.deck_controls(types.SimpleNamespace(mcus=MCU_ROWS, id="xdjaz", deck_panel=AZ_BOARD), mcus, {})
    assert [a for a in vm_args if "virtserialport" in a] == [
        "virtserialport,chardev=deckpanel1,name=cdj.deckpanel1",
        "virtserialport,chardev=deckpanel2,name=cdj.deckpanel2"]
    assert [name for name, _ in panels] == ["deck1-panel", "deck2-panel"]
    assert mcus[1] == ("cdj.mixer", ["q", "-display", "none"])
    for (_, argv), (_, panel) in zip((mcus[0], mcus[2]), panels):
        pins = [a.split(",") for a in argv if a.startswith("socket,")]
        assert [pin[1] for pin in pins] == ["id=enc1", "id=adc1.0", "id=adc1.3", "id=adc1.13"]
        assert panel[1:4] == host.module("launcher.deck_panel") + ["xdjaz"]
        assert ["port=" + p for p in panel[-4:]] == [pin[3] for pin in pins]
    assert vm.jog_screens(types.SimpleNamespace(mcus=MCU_ROWS), mcus) == [
        "--jog-screen", "1=5941", "--jog-screen", "2=5942"]
    assert mcus[2][1][2] == "vnc=127.0.0.1:42"


MIXER_PINS = "dsp=spi:lpspi4 ready=gpio2.5 panel=lpspi1 request=gpio2.3 push=gpio2.0 matrix=3.2.4.3.1 faders=serial8"
MCU_ROWS = mcu_chips.parse_rows("""
cdj.deck1 images/DECK.mot.gz imxrt1050 lpspi1 deck=1 screen
cdj.deck2 images/DECK.mot.gz imxrt1050 lpspi1 deck=2 screen
cdj.mixer images/MIXER.mot.gz imxrt1060 lpspi3 """ + MIXER_PINS)
AZ_BOARD = model.load("xdjaz").deck_panel


@pytest.mark.parametrize("env, firmware, machine, runs, says", [
    ({}, True, True, ["cdj.deck1", "cdj.deck2"], ""),
    ({"CDJ_MCU": "0"}, True, True, [], ""),
    ({}, False, True, [], "no DECK.mot.gz in extract/xdjaz"),
    ({}, True, False, [], "has no imxrt10xx machine"),
    ({"CDJ_MCU": "0"}, False, False, [], ""),
])
def test_the_deck_mcus_run_unless_turned_off_or_a_part_is_missing(monkeypatch, tmp_path, capsys, env, firmware,
                                                                machine, runs, says):
    monkeypatch.setattr(vm, "pick_tcp_port", lambda p: p)
    monkeypatch.setattr(vm, "has_mcu_machine", lambda qemu, env, chip: machine)
    monkeypatch.setattr(vm.os, "cpu_count", lambda: 8)
    monkeypatch.setattr(vm.model, "extract_dir", lambda lay, m: str(tmp_path))
    if firmware:
        (tmp_path / "DECK.mot.gz").write_bytes(b"")
        (tmp_path / "MIXER.mot.gz").write_bytes(b"")
    m = types.SimpleNamespace(id="xdjaz", mcus=MCU_ROWS, extract="extract/xdjaz")
    vm_args, mcus = vm.mcu_links(LAY, m, "qemu", env)
    assert [name for name, _argv in mcus] == runs
    assert [a.split("name=")[1] for a in vm_args if a.startswith("virtserialport")] == runs
    out = capsys.readouterr()
    assert says in out.out + out.err and bool(says) == bool(out.out + out.err)


@pytest.mark.parametrize("threads, env, told", [
    (4, {}, True), (5, {}, False), (None, {}, False), (4, {"CDJ_MCU": "0"}, False)])
def test_a_computer_with_few_threads_is_told_how_to_leave_the_deck_mcus_out(monkeypatch, tmp_path, capsys,
                                                                           threads, env, told):
    monkeypatch.setattr(vm, "pick_tcp_port", lambda p: p)
    monkeypatch.setattr(vm, "has_mcu_machine", lambda qemu, env, chip: True)
    monkeypatch.setattr(vm.model, "extract_dir", lambda lay, m: str(tmp_path))
    monkeypatch.setattr(vm.os, "cpu_count", lambda: threads)
    (tmp_path / "DECK.mot.gz").write_bytes(b"")
    vm.mcu_links(LAY, types.SimpleNamespace(id="xdjaz", mcus=MCU_ROWS, extract="extract/xdjaz"), "qemu", env)
    out = capsys.readouterr()
    assert ("CDJ_MCU=0" in out.out + out.err) == told


def test_an_mcu_that_only_draws_gets_its_strap_and_screen_but_no_controls(monkeypatch, tmp_path):
    monkeypatch.setattr(vm, "pick_tcp_port", lambda p: p)
    monkeypatch.setattr(vm, "has_mcu_machine", lambda qemu, env, chip: True)
    monkeypatch.setattr(vm.model, "extract_dir", lambda lay, m: str(tmp_path))
    (tmp_path / "LCD.bin").write_bytes(b"")
    m = types.SimpleNamespace(mcus=mcu_chips.parse_rows("""
cdj.deck1 images/LCD.bin imxrt1050 lpspi3 deck=1 screen display high=gpio5.2
cdj.deck2 images/LCD.bin imxrt1050 lpspi3 deck=2 screen display"""),
                              extract="extract/xdjrx3", id="xdjrx3", deck_panel=None)
    _vm_args, mcus = vm.mcu_links(LAY, m, "qemu", {})
    assert [argv[2] for _name, argv in mcus] == ["imxrt10xx,part=1050,high=gpio5.2", "imxrt10xx,part=1050"]
    before = [list(argv) for _name, argv in mcus]
    assert vm.deck_controls(m, mcus, {}) == ([], [])
    assert [argv for _name, argv in mcus] == before
    assert vm.jog_screens(m, mcus) == ["--jog-screen", "1=5941", "--jog-screen", "2=5942"]


def test_a_paced_mcu_gets_its_step_and_leaves_the_waiting_to_qemu(monkeypatch, tmp_path):
    monkeypatch.setattr(vm, "pick_tcp_port", lambda p: p)
    monkeypatch.setattr(vm, "has_mcu_machine", lambda qemu, env, chip: True)
    monkeypatch.setattr(vm.model, "extract_dir", lambda lay, m: str(tmp_path))
    (tmp_path / "D.bin").write_bytes(b"")
    m = types.SimpleNamespace(mcus=vm.mcu_chips.parse_rows("""
cdj.deck1 images/D.bin imxrt1050 lpspi1 deck=1 icount=2 pace=500
cdj.deck2 images/D.bin imxrt1050 lpspi1 deck=2 icount=2"""), extract="extract/fake", id="fake")
    _vm_args, mcus = vm.mcu_links(LAY, m, "qemu", {})
    assert [argv[argv.index("-icount") + 1] for _name, argv in mcus] == ["shift=2,sleep=off", "shift=2"]
    started = []
    monkeypatch.setattr(vm.subprocess, "Popen", lambda argv, **kw: started.append(kw["env"].get("CDJ_RR_PACE_US")))
    vm._start_mcus(types.SimpleNamespace(logs=str(tmp_path)), m, mcus, {})
    assert started == ["500", None]


def test_the_xdjxz_jog_cpus_run_on_counted_time_with_their_keys_and_wheel(monkeypatch, tmp_path):
    monkeypatch.setattr(vm, "pick_tcp_port", lambda p: p)
    monkeypatch.setattr(vm, "has_mcu_machine", lambda qemu, env, chip: True)
    monkeypatch.setattr(vm.model, "extract_dir", lambda lay, m: str(tmp_path))
    (tmp_path / "LCD_RT.bin").write_bytes(b"")
    m = vm.model.load("xdjxz")
    _vm_args, mcus = vm.mcu_links(LAY, m, "qemu", {})
    assert [argv[argv.index("-icount") + 1] for _name, argv in mcus] == ["shift=4,sleep=off", "shift=4,sleep=off"]
    vm_args, panels = vm.deck_controls(m, mcus, {})
    assert [a for a in vm_args if "virtserialport" in a] == [
        "virtserialport,chardev=deckpanel1,name=cdj.deckpanel1",
        "virtserialport,chardev=deckpanel2,name=cdj.deckpanel2"]
    for (_, argv), (_, panel) in zip(mcus, panels):
        pins = [a.split(",")[1] for a in argv if a.startswith("socket,") and "server=on" in a]
        assert pins == ["id=enc1", "id=gpio3.4", "id=gpio2.26", "id=gpio2.27"]
        assert panel[1:4] == host.module("launcher.deck_panel") + ["xdjxz"]


def test_the_mcu_links_start_at_the_port_the_run_names(monkeypatch, tmp_path):
    monkeypatch.setattr(vm, "pick_tcp_port", lambda p: p)
    monkeypatch.setattr(vm, "has_mcu_machine", lambda qemu, env, chip: True)
    monkeypatch.setattr(vm.model, "extract_dir", lambda lay, m: str(tmp_path))
    (tmp_path / "LCD_RT.bin").write_bytes(b"")
    m = vm.model.load("xdjxz")

    def ports(env):
        vm_args, _mcus = vm.mcu_links(LAY, m, "qemu", env)
        return [int(re.search(r"port=(\d+)", a).group(1)) for a in vm_args if a.startswith("socket,")]

    assert ports({})[0] == vm.MCU_PORT
    assert ports({"CDJ_MCU_PORT": "39000"})[0] == 39000
    assert ports({"CDJ_MCU_PORT": "39000"}) == [p - vm.MCU_PORT + 39000 for p in ports({})]


def test_a_point_saved_without_the_mcus_is_not_the_one_with_them(tmp_path):
    files = [tmp_path / n for n in ("qemu", "Image", "initrd", "stick.img", "emmc.img")]
    for f in files:
        f.write_bytes(b"")
    qemu, kernel, initrd, stick, emmc = map(str, files)
    argv = [qemu, "-M", "virt", "-kernel", kernel, "-initrd", initrd]
    link = ["-chardev", "socket,id=mcu0,port=%d", "-device", "virtserialport,chardev=mcu0,name=cdj.deck1"]

    def where(port=None):
        return vm.vm_snapshot.point_dir(str(tmp_path), argv + [a.replace("%d", str(port)) for a in link if port],
                                        emmc, stick, "idle")

    assert where() != where(40150)
    assert where(40150) == where(40151)


@pytest.mark.parametrize("player, last, position, period, want", [
    ("xdjaz", 10, 20, 555, (1040, 555000)),
    ("xdjaz", 3, 0xFFFF, 1000, (984, 1000000)),      # back through zero
    ("xdjaz", 0xFFFF, 1, 0xFFFF, (1008, 700)),       # stopped with distance left: at the last speed
    ("xdjxz", 10, 20, 289, (1020, 554880)),          # 33 1/3 rpm in the player's 1.92 us ticks
])
def test_the_jog_wheel_turns_by_the_controls_position(player, last, position, period, want):
    board = model.load(player).deck_panel
    controls = bytearray(board["frame"])
    struct.pack_into("<H", controls, board["wheel"][0], position)
    struct.pack_into("<H", controls, board["wheel"][1], period)
    assert deck_panel.wheel(board, last, controls, 1000, 700) == want


def test_the_xdjxz_jog_cpu_keys_pull_their_pins_low():
    board = model.load("xdjxz").deck_panel
    controls = bytearray(board["frame"])
    controls[0x07] = 0x01
    assert deck_panel.readings(board, controls) == {"gpio3.4": b"1", "gpio2.26": b"1", "gpio2.27": b"0"}


def test_an_mcu_that_quits_is_reported_with_its_last_line(tmp_path, capsys):
    quits = [sys.executable, "-c", "raise SystemExit('image loaded\\ncould not find keymap file')"]
    stays = [sys.executable, "-c", "import time; time.sleep(60)"]
    lay, m = types.SimpleNamespace(logs=str(tmp_path)), types.SimpleNamespace(id="xdjaz", mcus=[])
    mcus = vm._start_mcus(lay, m, [("cdj.deck1", quits), ("cdj.deck2", stays)], dict(os.environ))
    try:
        mcus[0][1].wait()
        assert [name for name, _proc, _log in vm._running_mcus(mcus)] == ["cdj.deck2"]
        out = capsys.readouterr()
        assert "cdj.deck1 stopped with exit code 1: could not find keymap file" in out.out + out.err
    finally:
        mcus[1][1].kill()
        mcus[1][1].wait()


def test_a_deck_without_its_controls_program_goes_to_the_stand_in_whole(tmp_path, capsys):
    quits = [sys.executable, "-c", "raise SystemExit(1)"]
    stays = [sys.executable, "-c", "import time; time.sleep(60)"]
    lay, m = types.SimpleNamespace(logs=str(tmp_path)), types.SimpleNamespace(id="xdjaz", mcus=[])
    mcus = vm._start_mcus(lay, m, [("cdj.deck1", stays), ("cdj.deck2", stays), ("deck1-panel", quits)],
                          dict(os.environ))
    try:
        mcus[2][1].wait()
        assert [name for name, _proc, _log in vm._running_mcus(mcus)] == ["cdj.deck2"]
        assert mcus[0][1].poll() is not None
        out = capsys.readouterr()
        assert "the stand-in answers for deck1's MCU from here" in out.out + out.err
    finally:
        mcus[1][1].kill()
        mcus[1][1].wait()


@pytest.mark.parametrize("player_ends", [True, False])
def test_an_mcu_that_stops_with_its_player_is_not_reported(tmp_path, capsys, player_ends):
    (tmp_path / "panel.log").write_text("ConnectionResetError\n")
    mcus = [("deck1-panel", types.SimpleNamespace(poll=lambda: 1, returncode=1), str(tmp_path / "panel.log"))]

    def wait(timeout):
        if not player_ends:
            raise vm.subprocess.TimeoutExpired("qemu", timeout)

    vm._supervise_mcus(types.SimpleNamespace(wait=wait), mcus)
    assert ("deck1-panel stopped" in capsys.readouterr().out) != player_ends


@pytest.mark.parametrize("name, point", [("cdj.deck1", None), ("cdj.mixer", "idle")])
def test_a_start_with_the_deck_mcus_uses_no_saved_point(monkeypatch, capsys, name, point):
    m = types.SimpleNamespace(id="xdjaz", extract="extract/xdjaz", mcus=MCU_ROWS, dsps=(), deck_panel=None)
    env = {"SNAPSHOT": "idle"}
    monkeypatch.setattr(vm, "Layout", lambda: types.SimpleNamespace(packaged=False))
    monkeypatch.setattr(vm.mixer_dsp, "who_mixes", lambda *a: "")
    monkeypatch.setattr(vm, "command", lambda *a: (["qemu"], env))
    monkeypatch.setattr(vm, "mcu_links", lambda *a: ([], [(name, ["qemu"])]))
    assert vm.start(m, env, True) == 0
    assert env.get("SNAPSHOT") == point
    out = capsys.readouterr()
    assert ("CDJ_MCU=0" in out.out + out.err) == (point is None)


def test_a_start_with_jog_cpus_that_only_draw_keeps_its_saved_point(monkeypatch, capsys):
    rows = mcu_chips.parse_rows("cdj.deck1 images/LCD_RT.bin imxrt1050 lpspi3 deck=1 screen display")
    m = types.SimpleNamespace(id="xdjrx3", extract="extract/xdjrx3", mcus=rows, dsps=(), deck_panel=None)
    env = {"SNAPSHOT": "idle"}
    monkeypatch.setattr(vm, "Layout", lambda: types.SimpleNamespace(packaged=False))
    monkeypatch.setattr(vm, "command", lambda *a: (["qemu"], env))
    monkeypatch.setattr(vm, "mcu_links", lambda *a: ([], [("cdj.deck1", ["qemu"])]))
    assert vm.start(m, env, True) == 0
    assert env.get("SNAPSHOT") == "idle"
    out = capsys.readouterr()
    assert "CDJ_MCU=0" not in out.out + out.err


@pytest.mark.parametrize("ends, says", [
    ("raise SystemExit(3)", "QEMU stopped by itself (exit code 3)"),
    ("pass", ""),                                           # its window was closed
    ("import os, signal; os.kill(os.getpid(), signal.SIGTERM)", ""),     # start.sh stop
])
def test_only_a_qemu_that_fails_is_said_to_have_stopped_by_itself(monkeypatch, tmp_path, capsys, ends, says):
    lay = types.SimpleNamespace(logs=str(tmp_path), tmp=str(tmp_path))
    m = types.SimpleNamespace(id="xdjaz", title="XDJ-AZ", mcus=(), dsps=(), deck_panel=None)
    env = dict(os.environ, CDJ_VM_PANEL_PORT="1", CDJ_VM_QMP_PORT="2")
    env.pop("SNAPSHOT", None)
    monkeypatch.setattr(vm, "Layout", lambda: lay)
    monkeypatch.setattr(vm, "command", lambda *a: ([sys.executable, "-c", ends, "-serial", "file:"], env))
    monkeypatch.setattr(vm, "prepare", lambda *a: None)
    monkeypatch.setattr(vm, "raise_priority", lambda *a: None)
    assert vm.start(m, {}, False) == int(bool(says))
    out = capsys.readouterr()
    assert ("stopped by itself" in out.out + out.err) == bool(says) and says in out.out + out.err


def test_a_first_start_makes_the_folder_of_the_console_log(monkeypatch, tmp_path):
    """The release check starts a player without vm.start, and QEMU does not make it."""
    monkeypatch.setattr(vm.image, "guest_initrd", lambda *a, **k: None)
    monkeypatch.setattr(vm.model, "extract_dir", lambda lay, m: str(tmp_path))
    monkeypatch.setattr(vm, "standin", lambda *a: "")
    (tmp_path / "emmc.img").touch()
    lay = types.SimpleNamespace(emu=EMU, logs=str(tmp_path / "logs"))
    vm.prepare(lay, types.SimpleNamespace(id="xdjrx3", guest_arch="arm"), {})
    assert (tmp_path / "logs").is_dir()


def test_a_started_player_gives_its_console_to_the_launcher(monkeypatch, tmp_path):
    """Not to a file of QEMU's own, whose writes hold the player up on a busy disk."""
    said = ("import socket, sys; kind, host, port = sys.argv[-1].split(':'); assert kind == 'tcp'; "
            "socket.create_connection((host, int(port))).sendall(b'booted')")
    env = dict(os.environ, CDJ_VM_PANEL_PORT="1", CDJ_VM_QMP_PORT="2")
    env.pop("SNAPSHOT", None)
    monkeypatch.setattr(vm, "Layout", lambda: types.SimpleNamespace(logs=str(tmp_path), tmp=str(tmp_path)))
    monkeypatch.setattr(vm, "command", lambda *a: ([sys.executable, "-c", said, "-serial", "file:"], env))
    monkeypatch.setattr(vm, "prepare", lambda *a: None)
    monkeypatch.setattr(vm, "raise_priority", lambda *a: None)
    vm.start(types.SimpleNamespace(id="xdjaz", title="XDJ-AZ", mcus=(), dsps=(), deck_panel=None), {}, False)
    assert (tmp_path / "xdjaz.log").read_bytes() == b"booted"


def test_the_mods_knobs_go_on_the_kernel_command_line(monkeypatch, tmp_path):
    from launcher import model
    monkeypatch.setattr(model, "extract_dir", lambda lay, m: str(tmp_path))
    m = type("M", (), {"screen": "1280x800", "guest_arch": "arm64", "guest_smp": "8", "guest_mem": "2G",
                       "title": "XDJ-AZ", "id": "xdjaz"})()
    lay = type("L", (), {"packaged": False, "extract": str(tmp_path), "usb_image": str(tmp_path / "usb.img"), "logs": str(tmp_path),
                         "emu": EMU})()
    env = {"VM_QEMU": "qemu-system-aarch64", "NOSOUND": "1", "GUI_DISPLAY": "none"}
    argv, _env = vm.command(lay, m, dict(env, CDJ_GUI_FRAME_MS="6"))
    assert argv[argv.index("-append") + 1] == "console=ttyAMA0 rdinit=/init logo.nologo vt.global_cursor_default=0 CDJ_GUI_FRAME_MS=6"
    argv, _env = vm.command(lay, m, env)
    assert argv[argv.index("-append") + 1] == "console=ttyAMA0 rdinit=/init logo.nologo vt.global_cursor_default=0"


def test_net_adds_a_nat_interface(monkeypatch, tmp_path):
    from launcher import model
    monkeypatch.setattr(model, "extract_dir", lambda lay, m: str(tmp_path))
    m = type("M", (), {"screen": "1280x800", "guest_arch": "arm64", "guest_smp": "8", "guest_mem": "2G",
                       "title": "XDJ-AZ", "id": "xdjaz"})()
    lay = type("L", (), {"packaged": False, "extract": str(tmp_path), "usb_image": str(tmp_path / "usb.img"), "logs": str(tmp_path),
                         "emu": EMU})()
    env = {"VM_QEMU": "qemu-system-aarch64", "NOSOUND": "1", "GUI_DISPLAY": "none"}
    argv, _env = vm.command(lay, m, env)
    assert "-netdev" not in argv
    assert "net.ifnames=0" not in argv[argv.index("-append") + 1]
    argv, _env = vm.command(lay, m, env, net=True)
    assert argv[argv.index("-netdev") + 1] == "user,id=net0"
    assert "virtio-net-pci,netdev=net0" in argv
    assert "net.ifnames=0" in argv[argv.index("-append") + 1]


def test_djlink_puts_the_player_on_the_link_segment(monkeypatch, tmp_path):
    from launcher import model
    monkeypatch.setattr(model, "extract_dir", lambda lay, m: str(tmp_path))
    m = type("M", (), {"screen": "1280x800", "guest_arch": "arm64", "guest_smp": "8", "guest_mem": "2G",
                       "title": "CDJ-3000X", "id": "cdj3000x"})()
    lay = type("L", (), {"packaged": False, "extract": str(tmp_path), "usb_image": str(tmp_path / "usb.img"), "logs": str(tmp_path),
                         "emu": EMU})()
    env = {"VM_QEMU": "qemu-system-aarch64", "NOSOUND": "1", "GUI_DISPLAY": "none"}
    argv, env = vm.command(lay, m, env, link="239.77.77.1:45000")
    assert argv[argv.index("-netdev") + 1] == "socket,id=djlink,mcast=239.77.77.1:45000"
    # The player's own link monitor runs only when the kernel command line says so.
    assert "net.ifnames=0 cdj.djlink" in argv[argv.index("-append") + 1]
    port = int(env["CDJ_VM_PANEL_PORT"])
    assert "virtio-net-pci,netdev=djlink,mac=02:00:00:%02x:%02x:00" % (port >> 8, port & 0xFF) in argv


def _stamps(call, emu=EMU):
    import subprocess
    script = '. "%s"; CDJ_EMU_DIR="%s"; %s' % (host.posix(os.path.join(EMU, "scripts", "build", "source_stamp.sh")),
                                              host.posix(str(emu)), call)
    return subprocess.run([host.find_bash(), "-c", script], capture_output=True, text=True, check=True).stdout.strip()


def _stamp(sources):
    return _stamps('cdj_source_stamp "$CDJ_EMU_DIR" ' + sources)


@pytest.mark.skipif(not host.find_bash(), reason="needs bash")
def test_a_stand_in_change_marks_only_the_stand_in_stale(tmp_path):
    lay = type("L", (), {"packaged": False, "extract": str(tmp_path), "emu": EMU,
                         "scripts": os.path.join(EMU, "scripts")})()
    guest = tmp_path / "linux" / "arm"
    guest.mkdir(parents=True)
    for f in ("Image", "standin.so"):
        (guest / f).write_bytes(b"")
    (guest / "Image.src.stamp").write_text(
        _stamps("cdj_kernel_stamp arm") + "\n")
    (guest / "standin.so.src.stamp").write_text("0\n")
    assert [os.path.basename(p) for p in vm.stale_guest(lay, "arm")] == ["standin.so"]
    (guest / "standin.so.src.stamp").write_text(_stamps("cdj_guest_stamp standin.so arm") + "\n")
    assert vm.stale_guest(lay, "arm") == []


@pytest.mark.skipif(not host.find_bash(), reason="needs bash")
def test_each_guest_file_is_stamped_from_its_own_sources():
    assert len({_stamps("cdj_guest_stamp standin.so arm"), _stamps("cdj_guest_stamp Image arm"),
                _stamps("cdj_guest_stamp Image arm64"), _stamp("")}) == 4


def _kernel_tree(tmp_path):
    """A copy of linux/kernel/ to change, and a function that says whether an
    arm kernel stamped `stamp` is stale against it."""
    import shutil
    shutil.copytree(os.path.join(EMU, "linux", "kernel"), str(tmp_path / "linux" / "kernel"))
    image = tmp_path / "Image"
    image.write_bytes(b"")

    def stale(stamp, arch="arm"):
        (tmp_path / "Image.src.stamp").write_text(stamp + "\n")
        return _stamps('cdj_guest_stale "%s" %s && echo stale || true' % (host.posix(str(image)), arch), tmp_path) == "stale"
    return tmp_path / "linux" / "kernel", stale


def _edit(path, old, new):
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new), encoding="utf-8", newline="\n")


@pytest.mark.skipif(not host.find_bash(), reason="needs bash")
@pytest.mark.parametrize("name, old, new, rebuilt", [
    ("VERSION", "https://git.musl-libc.org", "https://example.org", False),
    ("build_kernel.sh", "https://cdn.kernel.org", "https://example.org", False),
    ("build_kernel.sh", "# Build the guest kernel", "# Builds the guest kernel", False),
    ("arm64.config", "\n", "\n# CONFIG_X is not set\n", False),
    ("VERSION", "LINUX_VERSION=6", "LINUX_VERSION=7", True),
    ("arm.config", "\n", "\n# CONFIG_X is not set\n", True),
    ("build_kernel.sh", "kmake -s defconfig", "kmake -s tinyconfig", True),
    ("build_kernel.sh", "toolchain=(LLVM=1)", "toolchain=(LLVM=1 KCFLAGS=-O3)", True),
])
def test_a_kernel_is_stale_only_when_another_one_would_be_built(tmp_path, name, old, new, rebuilt):
    kernel, stale = _kernel_tree(tmp_path)
    stamp = _stamps("cdj_kernel_stamp arm")
    assert not stale(stamp)
    _edit(kernel / name, old, new)
    assert stale(stamp) == rebuilt


@pytest.mark.skipif(not host.find_bash(), reason="needs bash")
@pytest.mark.parametrize("arch, stamps", [("arm", ("3377307761", "4235138812")), ("arm64", ("2165065930", "1836160568"))])
def test_the_same_kernel_under_an_earlier_stamp_is_not_rebuilt(tmp_path, arch, stamps):
    kernel, stale = _kernel_tree(tmp_path)
    assert not any(stale(s, arch) for s in stamps)
    assert stale("523500708", arch)                 # an arm kernel from before its configuration changed
    _edit(kernel / (arch + ".config"), "\n", "\n# CONFIG_X is not set\n")
    assert all(stale(s, arch) for s in stamps)


def _build_copy(tmp_path):
    """build.sh and what its linux phase uses, with no build tools on PATH but
    a zig that writes the stand-in."""
    import shutil
    emu = tmp_path / "emulator"
    emu.mkdir()
    shutil.copy(os.path.join(EMU, "build.sh"), str(emu))
    for d in ("scripts", "linux"):
        shutil.copytree(os.path.join(EMU, d), str(emu / d))
    (emu / "launcher").mkdir()
    shutil.copy(os.path.join(EMU, "launcher", "zig.py"), str(emu / "launcher"))     # the version of zig
    tools = tmp_path / "bin"
    tools.mkdir()
    zig = tools / "zig"
    zig.write_text('#!/bin/sh\n[ "$1" != version ] || exit 0\nwhile [ "$1" != -o ]; do shift; done\necho new > "$2"\n', newline="\n")
    zig.chmod(0o755)
    # What the scripts use besides the kernel's own tools.
    for tool in ("bash", "sh", "env", "cat", "cksum", "cut", "dirname", "basename", "uname", "find", "sort", "xargs",
                 "grep", "tr", "head", "mkdir", "sed"):
        os.symlink(shutil.which(tool), str(tools / tool))
    return emu, dict(os.environ, PATH=str(tools), CDJ_ROOT=str(emu), GUEST_ARCH="arm", LINUX_BUILD=str(tmp_path / "build"))


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="hides the build tools with a PATH of its own")
def test_a_kernel_that_cannot_be_rebuilt_stays_in_use_and_the_stand_in_is_still_built(tmp_path):
    import subprocess
    emu, env = _build_copy(tmp_path)
    guest = emu / "extract" / "linux" / "arm"
    guest.mkdir(parents=True)
    (guest / "Image").write_text("old")
    (guest / "Image.src.stamp").write_text("1\n")
    run = subprocess.run(["bash", str(emu / "build.sh"), "linux"], env=env, capture_output=True, text=True)
    assert run.returncode == 0, run.stdout + run.stderr
    assert "sudo apt-get install -y gcc-arm-linux-gnueabihf" in run.stderr
    assert (guest / "Image").read_text() == "old" and (guest / "Image.src.stamp").read_text() == "1\n"
    assert (guest / "standin.so").read_text() == "new\n"
    # With no kernel to go on with, it says so and stops.
    (guest / "Image").unlink()
    assert subprocess.run(["bash", str(emu / "build.sh"), "linux"], env=env, capture_output=True).returncode == 3


RUN = """
import sys, time
from launcher.chain import RunFile
run = RunFile(sys.argv[1], sys.argv[2])
print("up", flush=True)
time.sleep(60)
"""


@pytest.fixture
def stoppable(tmp_path, monkeypatch):
    """start.stop with a tmp of its own, that sees none of the SH QEMUs other
    runs on this machine may have, and a way to start processes for it."""
    import subprocess

    from launcher import start
    monkeypatch.setattr(start, "_deck_qemus", set)
    started = []

    def process(*args):
        p = subprocess.Popen([sys.executable, "-c"] + [str(a) for a in args], cwd=EMU, stdout=subprocess.PIPE)
        started.append(p)
        return p
    lay = type("L", (), {"tmp": str(tmp_path)})()
    yield lambda: start.stop(lay), process
    for p in started:
        p.kill()
        p.wait()
        p.stdout.close()


@pytest.mark.parametrize("windows, listing, want, decks", [
    (True, '"System","4","Services","0","1.044 K"\n"qemu-system-sh4eb.exe","812","Console","1","90.112 K"\n'
           '"qemu-system-aarch64.exe","9000","Console","1","1.204.000 K"\n"notqemu-system-sh4.exe","5","Console","1","8 K"\n',
     {812: "qemu-system-sh4eb.exe", 9000: "qemu-system-aarch64.exe"}, {812}),
    # Linux: 15 characters of the name, and one that has ended but is not yet collected.
    (False, "    1 systemd\n  812 qemu-system-sh4\n 9000 qemu-system-aar\n 9001 qemu-system-sh4 <defunct>\n",
     {812: "qemu-system-sh4", 9000: "qemu-system-aar"}, {812}),
    # macOS: the whole path, which can hold spaces.
    (False, "    1 /sbin/launchd\n  812 /Users/a b/emulator/qemu-system-sh4eb\n 9000 /opt/bin/qemu-system-aarch64\n"
            "  900 /opt/qemu-system-x/bin/swtpm\n",
     {812: "qemu-system-sh4eb", 9000: "qemu-system-aarch64"}, {812})], ids=["windows", "linux", "macos"])
def test_the_qemus_that_run_are_found(monkeypatch, windows, listing, want, decks):
    from launcher import chain, start
    asked = []
    monkeypatch.setattr(host, "is_windows", lambda: windows)
    monkeypatch.setattr(chain.subprocess, "run",
                        lambda cmd, **kw: asked.append(cmd[0]) or types.SimpleNamespace(stdout=listing))
    assert chain.running_qemus() == want
    assert start._deck_qemus() == decks
    assert set(asked) == {"tasklist" if windows else "ps"}


def test_no_process_list_is_no_qemu(monkeypatch):
    from launcher import chain

    def run(cmd, **kw):
        raise FileNotFoundError(cmd[0])
    monkeypatch.setattr(chain.subprocess, "run", run)
    assert chain.running_qemus() == {}


def test_stop_ends_the_linux_players_qemu_it_started(tmp_path, stoppable):
    stop, process = stoppable
    qemu = process("import time; time.sleep(60)")
    launcher = process(RUN, tmp_path / "cdj-vm-xdjxz-1.pid", qemu.pid)
    launcher.stdout.readline()
    assert stop() == 0
    assert qemu.wait(timeout=10) is not None


def test_stop_asks_a_running_rig_and_waits_for_it(tmp_path, stoppable):
    stop, process = stoppable
    request = tmp_path / "cdj-stop-1"
    rig = process(RUN.replace("time.sleep(60)", """
import os
while not os.path.exists(sys.argv[2]):
    time.sleep(0.05)
time.sleep(1)
print("in order", flush=True)
"""), tmp_path / "cdj-run-1", request)
    rig.stdout.readline()
    assert stop() == 0
    assert rig.stdout.readline().strip() == b"in order"


def test_stop_leaves_what_a_killed_run_left_behind(tmp_path, stoppable):
    import time
    stop, process = stoppable
    # The process id a killed launcher noted is another program's by now.
    other = process("import time; time.sleep(60)")
    for name, text in (("cdj-vm-xdjxz-1.pid", other.pid), ("cdj-run-1", tmp_path / "cdj-stop-1")):
        killed = process(RUN, tmp_path / name, text)
        killed.stdout.readline()
        killed.kill()
        killed.wait()
    (tmp_path / "cdj-stop-2").touch()
    t = time.time()
    assert stop() == 0
    assert time.time() - t < 5
    assert other.poll() is None
    assert [f.name for f in tmp_path.iterdir()] == ["cdj-stop-2"]


def test_stop_spares_the_deck_started_while_it_waits(tmp_path, stoppable, monkeypatch):
    from launcher import start
    stop, process = stoppable
    old, new = (process("import time; time.sleep(60)") for _ in range(2))
    seen = iter([{old.pid}, {old.pid, new.pid}])
    monkeypatch.setattr(start, "_deck_qemus", lambda: next(seen))
    assert stop() == 0
    assert old.wait(timeout=10) is not None
    assert new.poll() is None


def test_the_console_log_never_holds_up_the_player(tmp_path):
    import socket
    import threading
    log = vm.ConsoleLog(str(tmp_path / "player.log"))
    disk, write = threading.Event(), log.file.write
    log.file = type("Busy", (), {"write": lambda _s, data: disk.wait(30) and write(data), "close": log.file.close})()
    lines = b"".join(b"line %d\n" % n for n in range(200000))
    with socket.create_connection(("127.0.0.1", int(log.option.rsplit(":", 1)[1])), 10) as player:
        # The whole of it is taken while the disk takes nothing.
        player.sendall(lines)
    assert (tmp_path / "player.log").read_bytes() == b""
    disk.set()
    log.close()
    assert (tmp_path / "player.log").read_bytes() == lines


def test_the_console_log_keeps_what_a_player_said_before_it_was_accepted(tmp_path, monkeypatch):
    import socket
    import threading
    ended, read = threading.Event(), vm.ConsoleLog._read
    monkeypatch.setattr(vm.ConsoleLog, "_read", lambda self: ended.wait(30) and read(self))
    log = vm.ConsoleLog(str(tmp_path / "short.log"))
    with socket.create_connection(("127.0.0.1", int(log.option.rsplit(":", 1)[1])), 10) as player:
        player.sendall(b"last words")
    threading.Timer(0.5, ended.set).start()
    log.close()
    assert (tmp_path / "short.log").read_bytes() == b"last words"


def test_the_console_log_outlives_a_full_disk_and_a_player_that_never_came(tmp_path):
    import socket
    log = vm.ConsoleLog(str(tmp_path / "full.log"))
    write, full = log.file.write, [True]

    def disk(_self, data):
        if full.pop() if full else False:
            raise OSError(28, "No space left on device")
        return write(data)
    log.file = type("Full", (), {"write": disk, "close": log.file.close})()
    with socket.create_connection(("127.0.0.1", int(log.option.rsplit(":", 1)[1])), 10) as player:
        player.sendall(b"lost\n")
        while full:
            time.sleep(0.01)
        player.sendall(b"kept\n")
    log.writer.join(10)
    log.close()
    assert (tmp_path / "full.log").read_bytes() == b"kept\n"
    never = vm.ConsoleLog(str(tmp_path / "never.log"))
    t = time.time()
    never.close()
    assert time.time() - t < 3 and not never.writer.is_alive()


def test_a_wav_device_records_through_a_pipe(tmp_path):
    master, phones = str(tmp_path / "master.wav"), str(tmp_path / "phones.wav")
    argv = ["-audio", "driver=wav,path=%s,model=virtio" % master, "-audiodev", "wav,id=headphones,path=" + phones,
            "-drive", "file=a.wav,format=raw"]
    wavs = vm.wav_files(argv)
    try:
        assert [w.path for w in wavs] == [master, phones]
        assert argv[1] == "driver=wav,path=%s,model=virtio" % wavs[0].option
        assert argv[3] == "wav,id=headphones,path=" + wavs[1].option
        assert argv[5] == "file=a.wav,format=raw"
    finally:
        for w in wavs:
            w.close()


def test_a_wav_file_never_holds_up_the_player(tmp_path, monkeypatch):
    import threading
    disk, write = threading.Event(), vm.WavFile._write
    monkeypatch.setattr(vm.WavFile, "_write", lambda self: disk.wait(30) and write(self))
    wav = vm.WavFile(str(tmp_path / "master.wav"))
    sound = bytes(range(256)) * 16384
    with open(wav.option, "wb", buffering=0) as player:
        # The whole of it is taken while the disk takes nothing.
        for at in range(0, len(sound), 4096):
            player.write(sound[at:at + 4096])
    assert (tmp_path / "master.wav").read_bytes() == b""
    disk.set()
    wav.close()
    assert (tmp_path / "master.wav").read_bytes() == sound


def test_a_wav_file_starts_again_at_each_opening(tmp_path):
    wav = vm.WavFile(str(tmp_path / "master.wav"))
    with open(wav.option, "wb", buffering=0) as player:
        player.write(b"the recording before")
    end = time.time() + 10
    while not (tmp_path / "master.wav").stat().st_size and time.time() < end:
        time.sleep(0.01)
    time.sleep(0.2)
    with open(wav.option, "wb", buffering=0) as player:
        player.write(b"the next")
    wav.close()
    assert (tmp_path / "master.wav").read_bytes() == b"the next"


def test_a_wav_file_no_player_opened_closes_at_once(tmp_path):
    wav = vm.WavFile(str(tmp_path / "never.wav"))
    t = time.time()
    wav.close()
    assert time.time() - t < 3 and not wav.writer.is_alive() and not any(r.is_alive() for r in wav.readers)


def test_start_rebuilds_what_is_stale_for_the_players_arch(tmp_path, monkeypatch):
    from launcher import start
    lay = type("L", (), {"emu": EMU})()
    player = next(m for m in map(model.load, model.list_models()) if m.is_linux and m.guest_arch == "arm")
    monkeypatch.setattr(vm, "stale_guest", lambda lay, arch: ["/x/extract/linux/%s/standin.so" % arch])
    monkeypatch.setattr(start, "_stale_builds", lambda lay, env, phases: {"display": "/x/eb"})
    said, ran = [], []
    monkeypatch.setattr(start, "say", lambda *a: said.append(" ".join(str(x) for x in a)))
    monkeypatch.setattr("builtins.input", lambda prompt: pytest.fail("rebuild must not prompt"))
    monkeypatch.setenv("LINUX_BUILD", "/x/linux-build")
    monkeypatch.setattr(host, "find_bash", lambda: "bash")
    monkeypatch.setattr(host, "_cygpath", lambda flag, path: path)
    monkeypatch.setattr(host, "posix", lambda path: path)
    monkeypatch.setattr(start.subprocess, "run",
                        lambda argv, env: ran.append((argv, env)) or type("R", (), {"returncode": 0})())
    assert start._rebuild_if_stale(lay, player, {"QEMU_VM_BUILD": "/x/vm"}, False)
    assert any("a few minutes" in m for m in said)
    assert [argv[-1] for argv, _env in ran] == ["display", "linux"]
    env = ran[1][1]
    assert (env["GUEST_ARCH"], env["LINUX_BUILD"], env["QEMU_VM_BUILD"]) == ("arm", "/x/linux-build", "/x/vm")


@pytest.mark.parametrize("code, starts", [(3, True), (1, False)])
def test_a_build_without_its_tools_does_not_stop_the_start_but_a_failed_one_does(monkeypatch, code, starts):
    from launcher import start
    lay = type("L", (), {"emu": EMU})()
    player = next(m for m in map(model.load, model.list_models()) if m.is_linux)
    monkeypatch.setattr(vm, "stale_guest", lambda lay, arch: ["/x/standin.so"])
    monkeypatch.setattr(start, "_stale_builds", lambda lay, env, phases: {"vm": "/x/vm"})
    monkeypatch.setattr(host, "find_bash", lambda: "bash")
    monkeypatch.setattr(host, "_cygpath", lambda flag, path: path)
    said, errs, ran = [], [], []
    monkeypatch.setattr(start, "say", said.append)
    monkeypatch.setattr(start.chain, "err", errs.append)
    monkeypatch.setattr(start.subprocess, "run", lambda argv, env: ran.append(argv[-1]) or type(
        "R", (), {"returncode": code if argv[-1] == "vm" else 0})())
    assert start._rebuild_if_stale(lay, player, {}, False) == starts
    assert ran == (["vm", "linux"] if starts else ["vm"])
    assert any("old build" in m for m in (said if starts else errs))


def _built(tree, name, stamp):
    """A build from before every source file, stamped as build.sh does (None: not)."""
    tree.mkdir()
    (tree / name).write_text("")
    os.utime(tree / name, (0, 0))
    if stamp is not None:
        (tree / "cdj-source.stamp").write_text(stamp + "\n")


def _trees(tmp_path):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("CDJ_MIXER_DSP", "CDJ_MCU", "VM_QEMU"))}
    for knob, tree in (("QEMU_BUILD", "main"), ("QEMU_EB_BUILD", "eb"), ("QEMU_M68K_BUILD", "m68k"),
                       ("QEMU_VM_BUILD", "vm"), ("C66X_JIT_LIBDIR", "c6x")):
        env[knob] = host.posix(str(tmp_path / tree))
    return env


@pytest.mark.skipif(not host.find_bash(), reason="needs bash")
def test_only_the_builds_older_than_their_sources_are_stale(tmp_path):
    from launcher import start
    from launcher.layout import Layout
    exe, env = host.exe_suffix(), _trees(tmp_path)
    boards = _stamp("")
    _built(tmp_path / "main", "qemu-system-sh4" + exe, boards)
    _built(tmp_path / "eb", "qemu-system-sh4eb" + exe, "0")
    _built(tmp_path / "vm", "qemu-system-aarch64" + exe, None)
    _built(tmp_path / "c6x", "c6747run" + exe, boards)
    phases = ["main", "display", "m68k", "vm", "runner"]
    stale = start._stale_builds(Layout(), env, phases)
    assert {phase: os.path.basename(tree) for phase, tree in stale.items()} == {
        "display": "eb", "vm": "vm", "runner": "c6x"}


def test_a_linux_players_start_checks_the_programs_it_runs(tmp_path):
    env = {"C66X_JIT_LIBDIR": str(tmp_path)}
    xz = model.load("xdjxz")
    assert vm.build_phases(xz, env) == ["vm"]
    # Without a runner the stand-in mixes, whatever CDJ_MIXER_DSP says.
    env["CDJ_MIXER_DSP"] = "1"
    assert vm.build_phases(xz, env) == ["vm"]
    (tmp_path / ("c6747run" + host.exe_suffix())).write_text("")
    assert vm.build_phases(xz, env) == ["display", "runner", "vm"]
    assert vm.build_phases(model.load("xdjaz"), env) == ["runner", "vm"]
    # The OPUS-QUAD's mixer MCU runs without the DSP's program too.
    assert vm.build_phases(model.load("opusquad"), env) == ["runner", "vm"]
    assert vm.build_phases(model.load("opusquad"), dict(env, CDJ_MIXER_DSP="0")) == ["vm"]
    named = dict(env, CDJ_MIXER_DSP_RUNNER=str(tmp_path / ("c6747run" + host.exe_suffix())), VM_QEMU="/x/qemu")
    assert vm.build_phases(xz, named) == ["display"]


def test_net_backend_rebuilds_a_slirpless_vm_qemu(monkeypatch):
    from launcher import start
    lay = type("L", (), {"emu": EMU, "packaged": False})()
    player = type("P", (), {"guest_arch": "arm64"})()
    monkeypatch.setattr(vm, "qemu_binary", lambda lay, arch, env: "/x/qemu-system-aarch64")
    present = iter([False, True])  # slirpless before the rebuild, present after
    monkeypatch.setattr(start, "_net_backend_ok", lambda q: next(present))
    monkeypatch.setattr(host, "find_bash", lambda: "bash")
    monkeypatch.setattr(host, "posix", lambda p: p)
    ran = []
    monkeypatch.setattr(start.subprocess, "run",
                        lambda argv, env: ran.append(argv) or type("R", (), {"returncode": 0})())
    assert start._ensure_net_backend(lay, player, {}, False)
    assert ran and ran[0][-1] == "vm"


def test_net_backend_fails_clearly_without_libslirp(monkeypatch):
    from launcher import start
    lay = type("L", (), {"emu": EMU, "packaged": False})()
    player = type("P", (), {"guest_arch": "arm64"})()
    monkeypatch.setattr(vm, "qemu_binary", lambda lay, arch, env: "/x/qemu-system-aarch64")
    monkeypatch.setattr(start, "_net_backend_ok", lambda q: False)  # never gains slirp
    monkeypatch.setattr(host, "find_bash", lambda: "bash")
    monkeypatch.setattr(host, "posix", lambda p: p)
    monkeypatch.setattr(start.subprocess, "run",
                        lambda argv, env: type("R", (), {"returncode": 0})())
    errs = []
    monkeypatch.setattr(start.chain, "err", lambda *a: errs.append(" ".join(str(x) for x in a)))
    assert not start._ensure_net_backend(lay, player, {}, False)
    assert any("libslirp" in e for e in errs)


def test_net_in_a_package_without_libslirp_is_refused_and_builds_nothing(monkeypatch):
    from launcher import start
    lay = type("L", (), {"emu": EMU, "packaged": True})()
    player = type("P", (), {"guest_arch": "arm64"})()
    monkeypatch.setattr(vm, "qemu_binary", lambda lay, arch, env: "/x/qemu-system-aarch64")
    monkeypatch.setattr(start, "_net_backend_ok", lambda q: False)
    monkeypatch.setattr(start.subprocess, "run", lambda *a, **kw: pytest.fail("ran %s" % (a,)))
    errs = []
    monkeypatch.setattr(start.chain, "err", errs.append)
    assert not start._ensure_net_backend(lay, player, {}, False)
    assert "start without --net" in errs[0]


def test_a_package_without_every_guest_arch_fails_its_check(tmp_path):
    from scripts.packaging import package
    runtime = tmp_path / "CDJ-Emulator-linux-x86_64" / "runtime"
    runtime.mkdir(parents=True)
    (runtime / "portable.txt").write_text("")
    for f in package.GUEST_FILES:
        (runtime / "linux" / "arm64").mkdir(parents=True, exist_ok=True)
        (runtime / "linux" / "arm64" / f).write_bytes(b"")
    with pytest.raises(SystemExit, match="linux.arm.Image"):
        package.check_guest(str(tmp_path))
    for f in package.GUEST_FILES:
        (runtime / "linux" / "arm").mkdir(exist_ok=True)
        (runtime / "linux" / "arm" / f).write_bytes(b"")
    package.check_guest(str(tmp_path))


@pytest.mark.parametrize("kind, want", [
    (host.MACOS, "coreaudio,model=virtio"),
    (host.WINDOWS, "sdl,model=virtio"),
])
def test_the_vm_sound_has_no_deck_buffer_tuning(monkeypatch, tmp_path, kind, want):
    from launcher import model
    monkeypatch.setattr(host, "kind", lambda: kind)
    monkeypatch.setattr(model, "extract_dir", lambda lay, m: str(tmp_path))
    (tmp_path / "emmc.img").touch()
    m = type("M", (), {"screen": "1280x800", "guest_arch": "arm64", "guest_smp": "8", "guest_mem": "2G",
                       "title": "XDJ-AZ", "id": "xdjaz"})()
    lay = type("L", (), {"packaged": False, "extract": str(tmp_path), "usb_image": str(tmp_path / "usb.img"), "logs": str(tmp_path),
                         "emu": EMU})()
    env = {"VM_QEMU": "qemu-system-aarch64", "GUI_DISPLAY": "none"}
    argv, _env = vm.command(lay, m, env)
    assert argv[argv.index("-audio") + 1] == want
    argv, _env = vm.command(lay, m, dict(env, AUDIODEV="wav,path=x.wav"))
    assert argv[argv.index("-audio") + 1] == "wav,path=x.wav,model=virtio"


def test_a_headphones_card_is_the_last_device_and_saved_points_ignore_its_host_end(monkeypatch, tmp_path):
    from launcher import model, vm_snapshot
    monkeypatch.setattr(model, "extract_dir", lambda lay, m: str(tmp_path))
    m = type("M", (), {"screen": "1280x800", "guest_arch": "arm", "guest_smp": "4", "guest_mem": "2G",
                       "title": "XDJ-RX3", "id": "xdjrx3"})()
    lay = type("L", (), {"packaged": False, "extract": str(tmp_path), "usb_image": str(tmp_path / "usb.img"),
                         "logs": str(tmp_path), "emu": EMU})()
    env = {"VM_QEMU": "qemu-system-arm", "GUI_DISPLAY": "none", "AUDIODEV": "wav,path=m.wav"}
    # What a mixer's DSP is asked for is what this start plays, not what the shell has left over.
    off, off_env = vm.command(lay, m, dict(env, CDJ_OUTPUTS="booth"))
    one, one_env = vm.command(lay, m, dict(env, HEADPHONES_AUDIODEV="wav,path=1.wav"))
    two, _env = vm.command(lay, m, dict(env, HEADPHONES_AUDIODEV="wav,path=2.wav"))
    assert "CDJ_OUTPUTS" not in off_env and one_env["CDJ_OUTPUTS"] == "headphones"
    assert one[-1] == "virtio-sound-pci,audiodev=headphones,streams=1"
    assert one[one.index("-append") + 1] == off[off.index("-append") + 1] + " CDJ_OUTPUTS=headphones"
    assert one[:one.index("-append")] == off[:off.index("-append")]
    points = [vm_snapshot.machine_options(argv) for argv in (off, one, two)]
    assert points[1] == points[2] != points[0]


def test_the_cabinet_must_be_an_unpacked_cabinet_image(tmp_path):
    assert vm.cabinet({}) is None
    with pytest.raises(SystemExit, match="no encryption folder"):
        vm.cabinet({"CDJ_CABINET": str(tmp_path)})
    (tmp_path / "encryption").mkdir()
    assert vm.cabinet({"CDJ_CABINET": str(tmp_path)}) == str(tmp_path)


def test_a_port_is_picked_once(monkeypatch):
    first = host.pick_tcp_port(42150)
    assert host.pick_tcp_port(42150) != first


def test_the_network_backends_are_asked_of_a_qemu_without_a_default_machine(monkeypatch):
    """The Arm QEMUs answer -netdev help with an error unless a machine is named."""
    from launcher import start

    def qemu(argv, **_kw):
        listed = "Available netdev backend types:\nsocket\nuser\n" if "-M" in argv else ""
        return start.subprocess.CompletedProcess(argv, not listed, listed, "" if listed else "No machine specified")
    monkeypatch.setattr(start.subprocess, "run", qemu)
    assert start._net_backend_ok("qemu-system-aarch64")


def test_the_app_of_a_linux_player_opens_or_goes_to_the_booths_window(tmp_path):
    attach = tmp_path / "app1"
    helper, window = vm._helpers(None, {"CDJ_APP_ATTACH": str(attach)}, None, ["py", "x", "app.virtual_deck", "--model", "xdj700"])
    assert helper is None and window.poll() is None and "xdj700" in attach.read_text()
    window.terminate()
    assert vm._helpers(None, {}, None, ()) == (None, None)
