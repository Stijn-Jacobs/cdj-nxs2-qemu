# SPDX-License-Identifier: GPL-2.0-or-later
"""The Linux players' QEMU command (launcher/vm.py) on each host: the
accelerator, the QEMU it finds, and paths QEMU's option parser would split."""
import os
import sys

import pytest

EMU = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if EMU not in sys.path:
    sys.path.insert(0, EMU)

from launcher import host, vm  # noqa: E402


@pytest.mark.parametrize("kind, machine, kvm, want", [
    (host.MACOS, "arm64", False, ["-accel", "hvf", "-cpu", "host"]),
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
