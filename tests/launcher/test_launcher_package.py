# SPDX-License-Identifier: GPL-2.0-or-later
"""The packages: their Python has every module the program imports, their
QEMUs need no file that is only in the build tree, and the macOS one's keep the
entitlements QEMU's build signed them with."""

import importlib.util
import os
import re
import subprocess
import sys
from types import SimpleNamespace

import pytest

from launcher import host

EMU = os.path.join(os.path.dirname(os.path.abspath(host.__file__)), os.pardir)
KEY = b"<key>com.apple.security.hypervisor</key><true/>"


@pytest.fixture
def package():
    spec = importlib.util.spec_from_file_location("package", os.path.join(EMU, "packaging", "package.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def mac(package, monkeypatch):
    """package.py on an arm64 Mac whose codesign keeps each file's entitlements in `signed`."""
    package.signed = {}

    def run(argv, **_kw):
        out = ""
        if argv[0] == "codesign" and "-d" in argv:
            out = package.signed.get(argv[-1], b"")
        elif argv[0] == "codesign":
            plist = argv[argv.index("--entitlements") + 1] if "--entitlements" in argv else None
            package.signed[argv[-1]] = open(plist, "rb").read() if plist else b""
        elif argv[0] == "otool":
            out = argv[-1] + ":\n"
            if "qemu-system" in argv[-1]:
                out += "\t%s (compatibility version 1.0.0)\n" % package.homebrew
        elif "-device" in argv:
            out = " ".join('"%s"' % d for d in ("virtio-gpu-pci", "virtio-tablet-pci", "virtio-sound-pci",
                                                "virtio-serial-pci", "virtserialport", "virtio-blk-pci"))
        elif argv[1:] == ["-M", "help"]:
            out = "imxrt10xx sh7269mixer"
        elif "-audiodev" in argv:
            out = "coreaudio"
        return SimpleNamespace(stdout=out, returncode=0)

    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(host, "kind", lambda: host.MACOS)
    monkeypatch.setattr(package.platform, "machine", lambda: "arm64")
    return package


def test_the_packaged_qemus_keep_their_entitlements(mac, tmp_path, monkeypatch):
    mac.homebrew = "/opt/homebrew/lib/libglib.dylib"
    monkeypatch.setattr(mac.shutil, "copy2", lambda src, dst: open(dst, "w").close())
    built = [str(tmp_path / "build" / f) for f in ("qemu-system-aarch64", "qemu-system-arm", "libc66x.so")]
    mac.signed[built[0]] = KEY
    q = str(tmp_path / "runtime" / "qemu")
    mac._bundle_dylibs(q, built)
    packaged = {os.path.relpath(f, q).replace(os.sep, "/"): e for f, e in mac.signed.items() if f.startswith(q)}
    assert packaged == {"qemu-system-aarch64": KEY, "qemu-system-arm": b"", "libc66x.so": b"", "lib/libglib.dylib": b""}
    mac.check_vm_qemu(str(tmp_path / "runtime"))


def test_a_mac_package_without_the_hypervisor_entitlement_fails(mac, tmp_path):
    with pytest.raises(SystemExit, match="qemu-system-aarch64 lacks the hypervisor entitlement"):
        mac.check_vm_qemu(str(tmp_path))


def test_every_module_the_program_imports_is_in_requirements(package):
    with open(os.path.join(EMU, "requirements.txt"), encoding="utf-8") as f:
        listed = {re.match(r"[\w-]+", line).group().lower() for line in f if line.strip() and line[0] != "#"}
    distribution = {"hid": "hidapi", "PIL": "pillow", "pygame": "pygame-ce", "rtmidi": "python-rtmidi"}
    modules = package.outside_modules(EMU)
    assert "cryptography" in modules
    assert [m for m in modules if distribution.get(m, m) not in listed] == []


def test_a_package_whose_python_lacks_a_module_fails(package, tmp_path):
    (tmp_path / "late.py").write_text("def step():\n    import json, no_such_module\n")
    with pytest.raises(SystemExit, match="cannot import no_such_module"):
        package.check_modules(sys.executable, str(tmp_path))


def test_a_player_whose_qemu_does_not_start_fails_the_package(package, tmp_path):
    argv = [sys.executable, "-c", "import sys; sys.exit('failed to find romfile')"]
    with pytest.raises(SystemExit, match="(?s)XDJ-AZ does not start its kernel.*failed to find romfile"):
        package._wait_for_kernel(argv, dict(os.environ), str(tmp_path / "xdjaz.log"), "XDJ-AZ")


def test_every_packaged_qemu_has_to_start_a_vnc_server(package, tmp_path, monkeypatch):
    started = []

    class Qemu:
        returncode = 1

        def __init__(self, argv, **_kw):
            started.append(os.path.basename(argv[0]).split(".")[0])

        def communicate(self, timeout):
            if started[-1] == "qemu-system-arm":
                return b"could not read keymap file: 'en-us'", None
            raise subprocess.TimeoutExpired("qemu", timeout)

        def kill(self):
            pass

        wait = kill

    monkeypatch.setattr(package.subprocess, "Popen", Qemu)
    with pytest.raises(SystemExit, match="qemu-system-arm did not start its VNC server"):
        package.check_vnc(str(tmp_path))
    assert started == ["qemu-system-sh4", "qemu-system-sh4eb", "qemu-system-m68k", "qemu-system-aarch64",
                       "qemu-system-arm"]


def test_a_package_holding_any_players_firmware_is_refused(package, tmp_path):
    from launcher import model

    # A file named as an image of a player that is not the default, and a
    # large one whose content is another player's pinned image.
    (tmp_path / "MIXER_CONT_UCOM.mot.gz").write_bytes(b"x")
    with pytest.raises(SystemExit, match="MIXER_CONT_UCOM"):
        package.check_clean(str(tmp_path))
    (tmp_path / "MIXER_CONT_UCOM.mot.gz").unlink()
    (tmp_path / "ok.txt").write_bytes(b"a harmless file")
    package.check_clean(str(tmp_path))
    assert any(model.load(mid).expected for mid in model.list_models() if mid != model.DEFAULT)


def test_the_guest_kernels_own_config_is_not_a_players_firmware_file(package, tmp_path):
    (tmp_path / "kernel.config").write_bytes(b"CONFIG_ARM=y")
    with pytest.raises(SystemExit, match="kernel.config"):
        package.check_clean(str(tmp_path))
    (tmp_path / "Image").write_bytes(b"kernel")
    package.check_clean(str(tmp_path))
