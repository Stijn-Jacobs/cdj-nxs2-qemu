# SPDX-License-Identifier: GPL-2.0-or-later
"""The packages: their Python has every module the program imports, their
QEMUs need no file that is only in the build tree, and the macOS one's keep the
entitlements QEMU's build signed them with."""

import os
import plistlib
import re
import struct
import subprocess
import sys
from types import SimpleNamespace

import pytest

from launcher import host

EMU = os.path.join(os.path.dirname(os.path.abspath(host.__file__)), os.pardir)
KEY = b"<key>com.apple.security.hypervisor</key><true/>"


@pytest.fixture
def package():
    from scripts.packaging import package as module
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
        elif argv[0] == "vtool":
            out = package.builds[os.path.basename(argv[-1])]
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


@pytest.fixture
def mac_build(package, tmp_path, monkeypatch):
    """Builds a program on a library in a Homebrew of its own, as the QEMUs'
    build does, and packages it: mac_build(<the library's C>) is the runtime."""
    brew = tmp_path / "brew"
    monkeypatch.setattr(package, "HOMEBREW", (str(brew) + "/",))

    def build(code):
        brew.mkdir()
        (tmp_path / "lib.c").write_text(code + "\nint answer(void) { return 42; }\n")
        (tmp_path / "main.c").write_text("int answer(void);\nint main(void) { return answer(); }\n")
        lib, exe = str(brew / "libanswer.dylib"), str(tmp_path / "qemu-system-arm")
        subprocess.run(["cc", "-dynamiclib", "-install_name", lib, "-o", lib, str(tmp_path / "lib.c")], check=True)
        subprocess.run(["cc", "-Wl,-rpath," + str(brew), "-Wl,-headerpad_max_install_names", "-o", exe,
                        str(tmp_path / "main.c"), lib], check=True)
        q = tmp_path / "runtime" / "qemu"
        q.mkdir(parents=True)
        package.shutil.copy2(exe, str(q))
        package._bundle_dylibs(str(q), [exe])
        package.shutil.rmtree(str(brew))
        return tmp_path / "runtime"

    return build


@pytest.mark.skipif(sys.platform != "darwin", reason="builds a macOS program")
def test_a_packaged_mac_program_runs_without_homebrew_and_searches_nothing(package, mac_build):
    runtime = mac_build("")
    exe = str(runtime / "qemu" / "qemu-system-arm")
    assert subprocess.run([exe]).returncode == 42
    package.check_dylibs(str(runtime))
    subprocess.run(["install_name_tool", "-add_rpath", "/opt/homebrew/lib", exe], check=True, capture_output=True)
    with pytest.raises(SystemExit, match="qemu-system-arm searches /opt/homebrew/lib"):
        package.check_dylibs(str(runtime))
    os.remove(str(runtime / "qemu" / "lib" / "libanswer.dylib"))
    with pytest.raises(SystemExit, match="qemu-system-arm loads @loader_path/lib/libanswer.dylib"):
        package.check_dylibs(str(runtime))


@pytest.mark.skipif(sys.platform != "darwin", reason="builds a macOS program")
def test_a_mac_library_that_opens_one_that_is_not_packaged_is_refused(package, mac_build):
    runtime = mac_build('const char *const names[] = {"@loader_path/libSDL3.dylib", "libSDL3.dylib", "/usr/lib/libz.dylib"};')
    with pytest.raises(SystemExit, match="libanswer.dylib loads libSDL3.dylib, which is not in the package") as said:
        package.check_dylibs(str(runtime))
    assert "libz" not in str(said.value)
    (runtime / "qemu" / "lib" / "libSDL3.dylib").write_bytes(b"")
    package.check_dylibs(str(runtime))


def test_a_mac_package_without_the_hypervisor_entitlement_fails(mac, tmp_path):
    with pytest.raises(SystemExit, match="qemu-system-aarch64 lacks the hypervisor entitlement"):
        mac.check_vm_qemu(str(tmp_path))


def test_the_mac_app_asks_for_the_macos_its_binaries_need(mac, tmp_path):
    for folder in ("app", "runtime/lib"):
        (tmp_path / folder).mkdir(parents=True)
    mac.builds = {"old.so": "Load command 9\n      cmd LC_VERSION_MIN_MACOSX\n  cmdsize 16\n  version 10.13\n      sdk 14.5\n",
                  "python3": "      cmd LC_BUILD_VERSION\n  cmdsize 32\n platform MACOS\n    minos 9.0\n      sdk 26.0\n"}
    for name in mac.builds:
        (tmp_path / "runtime" / "lib" / name).write_bytes(b"\xcf\xfa\xed\xfe")
    (tmp_path / "runtime" / "lib" / "README").write_text("no program")
    assert mac.minimum_macos(str(tmp_path)) == "10.13"
    mac.builds["python3"] = mac.builds["python3"].replace("9.0", "15.2")
    mac.add_entry(str(tmp_path), host.MACOS)
    with open(tmp_path / "CDJ-Emulator.app" / "Contents" / "Info.plist", "rb") as f:
        assert plistlib.load(f)["LSMinimumSystemVersion"] == "15.2"


def test_a_mac_package_with_no_binaries_fails(mac, tmp_path):
    with pytest.raises(SystemExit, match="says which macOS it needs"):
        mac.minimum_macos(str(tmp_path))


def test_the_packaged_readme_links_nothing_that_is_missing(package, tmp_path, monkeypatch):
    app = tmp_path / "app"
    (tmp_path / "COPYING").write_text("GNU GENERAL PUBLIC LICENSE")
    monkeypatch.setattr(package, "_licence", lambda: str(tmp_path / "COPYING"))
    package.add_app(str(app))
    assert not (app / "scripts" / "packaging").exists()
    readme = (app / "README.md").read_text(encoding="utf-8")
    links = {a or b for a, b in re.findall(r'\]\(([^)#\s]+)|(?:src|href)="([^"#]+)', readme)}
    # The screenshots stay online.
    here = [l for l in links if "://" not in l and not l.startswith("docs/img/")]
    assert "LICENSE" in here
    assert [l for l in here if not (app / l).exists()] == []


def test_the_licence_is_the_releases_own_or_qemus(package, tmp_path, monkeypatch):
    monkeypatch.setattr(package, "EMU", str(tmp_path))
    monkeypatch.setattr(package, "Layout", lambda: SimpleNamespace(root=str(tmp_path)))
    assert package._licence() == str(tmp_path / "qemu-src" / "COPYING")
    (tmp_path / "LICENSE").write_text("")
    assert package._licence() == str(tmp_path / "LICENSE")


@pytest.mark.skipif(os.name == "nt", reason="Windows has no right to run a file")
@pytest.mark.parametrize("may_run", [True, False])
def test_the_linux_program_says_when_the_drive_lets_no_program_start(package, tmp_path, may_run):
    python = tmp_path / "runtime" / "python" / "bin" / "python3"
    python.parent.mkdir(parents=True)
    python.write_text("#!/bin/sh\necho started \"$@\"\n")
    python.chmod(0o755 if may_run else 0o644)
    package.add_entry(str(tmp_path), host.LINUX)
    done = subprocess.run(["sh", str(tmp_path / "CDJ-Emulator"), "--help"], capture_output=True, text=True)
    if may_run:
        assert (done.returncode, done.stdout) == (0, "started -m launcher --help\n")
    else:
        assert done.returncode == 126 and "FAT32" in done.stderr and not done.stdout


def test_every_module_the_program_imports_is_in_requirements(package):
    with open(os.path.join(EMU, "requirements.txt"), encoding="utf-8") as f:
        listed = {re.match(r"[\w-]+", line).group().lower() for line in f if line.strip() and line[0] != "#"}
    distribution = {"hid": "hidapi", "PIL": "pillow", "pygame": "pygame-ce", "rtmidi": "python-rtmidi"}
    modules = package.outside_modules(EMU)
    assert "cryptography" in modules
    assert [m for m in modules if distribution.get(m, m) not in listed] == []


def test_the_midi_library_is_built_from_the_locked_source(package):
    with open(os.path.join(EMU, "requirements.lock"), encoding="utf-8") as f:
        lock = f.read()
    version = re.search(r"python_rtmidi-([\d.]+)\.tar\.gz$", package.RTMIDI_URL).group(1)
    assert re.search(r"^python-rtmidi==%s \\(\n +--hash=\S+ ?\\?)*\n +--hash=sha256:%s" % (re.escape(version), package.RTMIDI_SHA256),
                     lock, re.M)


def test_a_file_that_needs_microsofts_runtime_is_named(package, tmp_path):
    def library(name, *imports):
        """A PE32+ with one section, at address 0x1000 and byte 0x200, that holds its import table."""
        names, table = b"", b""
        for dll in imports:
            table += struct.pack("<5I", 0, 0, 0, 0x1100 + len(names), 0)
            names += dll + b"\0"
        held = (table + bytes(20)).ljust(0x100, b"\0") + names
        head = b"PE\0\0" + struct.pack("<2H12x2H", 0x8664, 1, 240, 0) + (b"\x0b\x02".ljust(120, b"\0") + struct.pack("<2I", 0x1000, len(held))).ljust(240, b"\0")
        head += b".idata\0\0" + struct.pack("<4I16x", len(held), 0x1000, len(held), 0x200)
        (tmp_path / name).write_bytes((b"MZ".ljust(60, b"\0") + struct.pack("<I", 64) + head).ljust(0x200, b"\0") + held + b"MSVCP140.dll\0")

    library("a.pyd", b"KERNEL32.dll", b"MSVCP140.dll")
    library("b.pyd", b"KERNEL32.dll", b"msvcp140-1234.dll")
    (tmp_path / "no.dll").write_bytes(b"MSVCP140.dll")
    assert package._need_microsoft_runtime(str(tmp_path)) == ["a.pyd"]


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


@pytest.mark.skipif(os.name == "nt", reason="needs symbolic links")
def test_the_linux_python_holds_no_links_which_a_usb_drive_cannot(package, tmp_path):
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "python3.12").write_text("the program")
    (tmp_path / "bin" / "python3").symlink_to("python3.12")
    (tmp_path / "bin" / "python").symlink_to("python3")
    (tmp_path / "lib").mkdir()
    (tmp_path / "lib64").symlink_to("lib")
    package.drop_links(str(tmp_path))
    assert sorted(p.name for p in tmp_path.rglob("*")) == ["bin", "lib", "python3"]
    assert (tmp_path / "bin" / "python3").read_text() == "the program" and not (tmp_path / "bin" / "python3").is_symlink()
