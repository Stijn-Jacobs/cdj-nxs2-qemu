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
    assert argv[argv.index("-append") + 1] == "console=ttyAMA0 rdinit=/init CDJ_GUI_FRAME_MS=6"
    argv, _env = vm.command(lay, m, env)
    assert argv[argv.index("-append") + 1] == "console=ttyAMA0 rdinit=/init"
