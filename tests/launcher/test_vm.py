# SPDX-License-Identifier: GPL-2.0-or-later
"""The Linux players' QEMU command (launcher/vm.py) on each host: the
accelerator, the QEMU it finds, and paths QEMU's option parser would split."""
import os
import re
import struct
import sys
import types

import pytest

EMU = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if EMU not in sys.path:
    sys.path.insert(0, EMU)

from launcher import deck_panel, host, mcu_chips, model, vm  # noqa: E402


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
    vm.create_sparse(str(path), 1 << 30)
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
        assert panel[2] == "xdjaz"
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
    m = types.SimpleNamespace(mcus=MCU_ROWS, extract="extract/xdjaz")
    vm_args, mcus = vm.mcu_links(None, m, "qemu", env)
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
    vm.mcu_links(None, types.SimpleNamespace(mcus=MCU_ROWS, extract="extract/xdjaz"), "qemu", env)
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
    _vm_args, mcus = vm.mcu_links(None, m, "qemu", {})
    assert [argv[2] for _name, argv in mcus] == ["imxrt10xx,part=1050,high=gpio5.2", "imxrt10xx,part=1050"]
    before = [list(argv) for _name, argv in mcus]
    assert vm.deck_controls(m, mcus, {}) == ([], [])
    assert [argv for _name, argv in mcus] == before
    assert vm.jog_screens(m, mcus) == ["--jog-screen", "1=5941", "--jog-screen", "2=5942"]


def test_the_xdjxz_jog_cpus_run_on_counted_time_with_their_keys_and_wheel(monkeypatch, tmp_path):
    monkeypatch.setattr(vm, "pick_tcp_port", lambda p: p)
    monkeypatch.setattr(vm, "has_mcu_machine", lambda qemu, env, chip: True)
    monkeypatch.setattr(vm.model, "extract_dir", lambda lay, m: str(tmp_path))
    (tmp_path / "LCD_RT.bin").write_bytes(b"")
    m = vm.model.load("xdjxz")
    _vm_args, mcus = vm.mcu_links(None, m, "qemu", {})
    assert [argv[argv.index("-icount") + 1] for _name, argv in mcus] == ["shift=4", "shift=4"]
    vm_args, panels = vm.deck_controls(m, mcus, {})
    assert [a for a in vm_args if "virtserialport" in a] == [
        "virtserialport,chardev=deckpanel1,name=cdj.deckpanel1",
        "virtserialport,chardev=deckpanel2,name=cdj.deckpanel2"]
    for (_, argv), (_, panel) in zip(mcus, panels):
        pins = [a.split(",")[1] for a in argv if a.startswith("socket,") and "server=on" in a]
        assert pins == ["id=enc1", "id=gpio3.4", "id=gpio2.26", "id=gpio2.27"]
        assert panel[2] == "xdjxz"


def test_the_mcu_links_start_at_the_port_the_run_names(monkeypatch, tmp_path):
    monkeypatch.setattr(vm, "pick_tcp_port", lambda p: p)
    monkeypatch.setattr(vm, "has_mcu_machine", lambda qemu, env, chip: True)
    monkeypatch.setattr(vm.model, "extract_dir", lambda lay, m: str(tmp_path))
    (tmp_path / "LCD_RT.bin").write_bytes(b"")
    m = vm.model.load("xdjxz")

    def ports(env):
        vm_args, _mcus = vm.mcu_links(None, m, "qemu", env)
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
    lay, m = types.SimpleNamespace(logs=str(tmp_path)), types.SimpleNamespace(id="xdjaz")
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
    lay, m = types.SimpleNamespace(logs=str(tmp_path)), types.SimpleNamespace(id="xdjaz")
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


@pytest.mark.parametrize("name, point", [("cdj.deck1", None), ("cdj.mixer", "idle")])
def test_a_start_with_the_deck_mcus_uses_no_saved_point(monkeypatch, capsys, name, point):
    m = types.SimpleNamespace(id="xdjaz", extract="extract/xdjaz", mcus=MCU_ROWS, deck_panel=None)
    env = {"SNAPSHOT": "idle"}
    monkeypatch.setattr(vm, "Layout", lambda: None)
    monkeypatch.setattr(vm, "command", lambda *a: (["qemu"], env))
    monkeypatch.setattr(vm, "mcu_links", lambda *a: ([], [(name, ["qemu"])]))
    assert vm.start(m, env, True) == 0
    assert env.get("SNAPSHOT") == point
    out = capsys.readouterr()
    assert ("CDJ_MCU=0" in out.out + out.err) == (point is None)


def test_a_start_with_jog_cpus_that_only_draw_keeps_its_saved_point(monkeypatch, capsys):
    rows = mcu_chips.parse_rows("cdj.deck1 images/LCD_RT.bin imxrt1050 lpspi3 deck=1 screen display")
    m = types.SimpleNamespace(id="xdjrx3", extract="extract/xdjrx3", mcus=rows, deck_panel=None)
    env = {"SNAPSHOT": "idle"}
    monkeypatch.setattr(vm, "Layout", lambda: None)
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
    m = types.SimpleNamespace(id="xdjaz", title="XDJ-AZ", mcus=(), deck_panel=None)
    env = dict(os.environ, CDJ_VM_PANEL_PORT="1", CDJ_VM_QMP_PORT="2")
    env.pop("SNAPSHOT", None)
    monkeypatch.setattr(vm, "Layout", lambda: lay)
    monkeypatch.setattr(vm, "command", lambda *a: ([sys.executable, "-c", ends], env))
    monkeypatch.setattr(vm, "prepare", lambda *a: None)
    monkeypatch.setattr(vm, "raise_priority", lambda *a: None)
    assert vm.start(m, {}, False) == 0
    out = capsys.readouterr()
    assert ("stopped by itself" in out.out + out.err) == bool(says) and says in out.out + out.err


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


def _stamp(sources):
    script = '. "%s"; cdj_source_stamp "%s" %s' % (host.posix(os.path.join(EMU, "scripts", "build", "source_stamp.sh")),
                                                  host.posix(EMU), sources)
    import subprocess
    return subprocess.run([host.find_bash(), "-c", script], capture_output=True, text=True, check=True).stdout.strip()


@pytest.mark.skipif(not host.find_bash(), reason="needs bash")
def test_a_stand_in_change_marks_only_the_stand_in_stale(tmp_path):
    lay = type("L", (), {"packaged": False, "extract": str(tmp_path), "emu": EMU,
                         "scripts": os.path.join(EMU, "scripts")})()
    guest = tmp_path / "linux" / "arm"
    guest.mkdir(parents=True)
    for f in ("Image", "standin.so"):
        (guest / f).write_bytes(b"")
    (guest / "Image.src.stamp").write_text(
        _stamp("linux/kernel/VERSION linux/kernel/build_kernel.sh linux/kernel/arm.config") + "\n")
    (guest / "standin.so.src.stamp").write_text("0\n")
    assert [os.path.basename(p) for p in vm.stale_guest(lay, "arm")] == ["standin.so"]
    (guest / "standin.so.src.stamp").write_text(_stamp("linux/standin") + "\n")
    assert vm.stale_guest(lay, "arm") == []


@pytest.mark.skipif(not host.find_bash(), reason="needs bash")
def test_each_guest_file_is_stamped_from_its_own_sources():
    assert len({_stamp("linux/standin"), _stamp("linux/kernel/VERSION"), _stamp("")}) == 3


def test_stop_ends_the_linux_players_qemu_it_started(tmp_path, monkeypatch):
    import subprocess

    from launcher import start
    sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    lay = type("L", (), {"tmp": str(tmp_path)})()
    (tmp_path / "cdj-vm-xdjxz.pid").write_text(str(sleeper.pid))
    # Not the SH QEMUs other runs on this machine may have.
    monkeypatch.setattr(start.subprocess, "run", lambda *a, **k: None)
    assert start.stop(lay) == 0
    assert sleeper.wait(timeout=10) is not None
    assert not (tmp_path / "cdj-vm-xdjxz.pid").exists()


def test_start_rebuilds_the_stale_guest_for_the_players_arch(tmp_path, monkeypatch):
    from launcher import start
    lay = type("L", (), {"emu": EMU})()
    monkeypatch.setattr(vm, "stale_guest", lambda lay, arch: ["/x/extract/linux/%s/standin.so" % arch])
    said, ran = [], []
    monkeypatch.setattr(start, "say", lambda *a: said.append(" ".join(str(x) for x in a)))
    monkeypatch.setattr("builtins.input", lambda prompt: pytest.fail("rebuild must not prompt"))
    monkeypatch.setenv("LINUX_BUILD", "/x/linux-build")
    monkeypatch.setattr(host, "find_bash", lambda: "bash")
    monkeypatch.setattr(host, "posix", lambda path: path)
    monkeypatch.setattr(start.subprocess, "run",
                        lambda argv, env: ran.append((argv, env)) or type("R", (), {"returncode": 0})())
    assert start._rebuild_if_stale(lay, {}, False, "arm")
    assert any("a few minutes" in m for m in said)
    argv, env = ran[0]
    assert argv[-1] == "linux" and (env["GUEST_ARCH"], env["LINUX_BUILD"]) == ("arm", "/x/linux-build")


def test_the_coldfire_emulator_is_stale_by_its_own_stamp(tmp_path):
    from launcher import start
    from launcher.layout import Layout
    if not host.find_bash():
        pytest.skip("no bash")
    for tree, exe in (("b", "qemu-system-sh4"), ("b-m68k", "qemu-system-m68k")):
        (tmp_path / tree).mkdir()
        (tmp_path / tree / (exe + host.exe_suffix())).write_text("")
        (tmp_path / tree / "cdj-source.stamp").write_text("0\n")
    env = dict(os.environ, QEMU_BUILD=host.posix(str(tmp_path / "b")), QEMU_EB_BUILD=host.posix(str(tmp_path / "eb")))
    env.pop("QEMU_M68K_BUILD", None)
    assert [p.rsplit("/", 1)[1] for p in start._stale_builds(Layout(), env)] == ["b"]
    assert [p.rsplit("/", 1)[1] for p in start._stale_builds(Layout(), env, True)] == ["b-m68k"]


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
    import importlib.util
    spec = importlib.util.spec_from_file_location("package", os.path.join(EMU, "packaging", "package.py"))
    package = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(package)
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
    m = type("M", (), {"screen": "1280x800", "guest_arch": "arm64", "guest_smp": "8", "guest_mem": "2G",
                       "title": "XDJ-AZ", "id": "xdjaz"})()
    lay = type("L", (), {"packaged": False, "extract": str(tmp_path), "usb_image": str(tmp_path / "usb.img"), "logs": str(tmp_path),
                         "emu": EMU})()
    env = {"VM_QEMU": "qemu-system-aarch64", "GUI_DISPLAY": "none"}
    argv, _env = vm.command(lay, m, env)
    assert argv[argv.index("-audio") + 1] == want
    argv, _env = vm.command(lay, m, dict(env, AUDIODEV="wav,path=x.wav"))
    assert argv[argv.index("-audio") + 1] == "wav,path=x.wav,model=virtio"

def test_the_cabinet_must_be_an_unpacked_cabinet_image(tmp_path):
    assert vm.cabinet({}) is None
    with pytest.raises(SystemExit, match="no encryption folder"):
        vm.cabinet({"CDJ_CABINET": str(tmp_path)})
    (tmp_path / "encryption").mkdir()
    assert vm.cabinet({"CDJ_CABINET": str(tmp_path)}) == str(tmp_path)
