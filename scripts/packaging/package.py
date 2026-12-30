#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Build the portable program for this machine's OS: a folder that runs where
it is unzipped, with nothing to install, and its archive.

  usage: python -m scripts.packaging.package [--out dist] [--cache DIR] [--cc zig|mingw] [--guest DIR] [--keep-folder]
         python -m scripts.packaging.package --check <archive>...

  CDJ-Emulator/
      CDJ-Emulator.exe       Windows (scripts/packaging/cdj_launch.c); CDJ-Emulator.app
                             on macOS, a CDJ-Emulator script on Linux
      app/                   launcher/, app/, midi/, mods/, modtools/,
                             players/, mixers/, scripts/ and the DSP code generator with the core headers
                             it compiles against
      runtime/python/        python-build-standalone, with what requirements.lock
                             lists
      runtime/qemu/          the five QEMUs from this machine's build trees
                             (the SH emulators, the Linux players'
                             qemu-system-aarch64 and qemu-system-arm, and the
                             CDJ-400's qemu-system-m68k), their libraries,
                             c6747run, pcm_rate and libc66x.so
      runtime/linux/<arch>/  the Linux players' guest kernel (Image, with the
                             kernel.config it was built with) and stand-in,
                             for arm64 and for arm (the i.MX6 players)
      runtime/share/qemu/    QEMU's keymaps (in runtime/qemu/share/ on Windows),
                             without which its VNC server (the virtual deck
                             app's screen) will not start
      runtime/zig/ or cc/    the C compiler the DSP's run-time JIT uses
      runtime/portable.txt   what went in (launcher.layout looks for it)

Nothing from Pioneer DJ / AlphaTheta goes in, and no DSP module either: those
are translations of the firmware's DSP program, so the user's machine builds
them on first run with the bundled compiler. The QEMUs come from the build
trees (./build.sh all vm m68k); the Python and zig downloads are pinned and checked
against their SHA-256. The guest kernel and stand-in come from --guest, a
folder holding what ./build.sh linux makes for each guest arch
(extract/linux by default): the release workflow builds them once, on Linux,
for every package. The kernel is
kernel.org's, unmodified; the package names its source tarball and carries
its configuration (portable.txt, app/linux/kernel/, kernel.config).

--cc: zig on every OS (the default off Windows), or on Windows MSYS2's own
mingw gcc, which builds modules against msvcrt like the MINGW64 QEMU; a
zig-built module links the UCRT instead, so zig there wants a QEMU built in
MSYS2's UCRT64 environment. The compiler is tried once with the generator's
own flags before anything is archived.
"""

import argparse
import ast
import glob
import json
import os
import platform
import re
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
import zipfile
from types import SimpleNamespace

from launcher import conf, host, mcu_chips, model, qemudata, vm, zig
from launcher.layout import Layout

HERE = os.path.dirname(os.path.abspath(__file__))
EMU = os.path.dirname(os.path.dirname(HERE))

PBS_TAG, PYTHON_VERSION = "20260924", "3.12.14"
PBS_URL = "https://github.com/astral-sh/python-build-standalone/releases/download/%s/%s"
# The source of the python-rtmidi in requirements.lock.
RTMIDI_URL = ("https://files.pythonhosted.org/packages/dd/ee/0f91965dcc471714c69df21e5ca3d94dc81411b7dee2d31ff1184bea07c9/"
              "python_rtmidi-1.5.8.tar.gz")
RTMIDI_SHA256 = "7f9ade68b068ae09000ecb562ae9521da3a234361ad5449e83fc734544d004fa"
# The parts of emulator/ the program runs. hw/dj/c6x contributes only the
# code generator and the headers generated modules include.
APP_TREES = ["launcher", "firmware", "app", "midi", "mods", "modtools", "players", "mixers", "scripts", "linux"]
C6X = os.path.join("hw", "dj", "c6x")
HYPERVISOR = b"com.apple.security.hypervisor"
HOMEBREW = ("/opt/homebrew/", "/usr/local/")
# dsp_jitgen.py's flags, as it passes them to the compiler.
JIT_FLAGS = ["-O2", "-std=gnu11", "-fPIC", "-fvisibility=hidden", "-ffp-contract=off", "-frounding-math",
             "-march=native", "-w"]


def target():
    # An MSYS2 login shell drops PROCESSOR_ARCHITECTURE, which is where
    # Windows' platform.machine() looks; there is no arm64 Windows build.
    machine = platform.machine().lower() or "amd64"
    arch = {"amd64": "x86_64", "x86_64": "x86_64", "arm64": "aarch64", "aarch64": "aarch64"}[machine]
    k = host.kind()
    pbs = {host.WINDOWS: "%s-pc-windows-msvc", host.MACOS: "%s-apple-darwin",
           host.LINUX: "%s-unknown-linux-gnu"}[k] % arch
    return k, arch, pbs, zig.target()


def fetch(url, cache, sha256):
    path = os.path.join(cache, url.rsplit("/", 1)[-1])
    if not os.path.isfile(path) or host.sha256_file(path) != sha256:
        print("download %s" % url, flush=True)
        with urllib.request.urlopen(url) as r, open(path + ".part", "wb") as f:
            shutil.copyfileobj(r, f)
        if host.sha256_file(path + ".part") != sha256:
            os.remove(path + ".part")
            sys.exit("%s: SHA-256 mismatch" % url)
        os.replace(path + ".part", path)
    return path


def _read_url(url):
    with urllib.request.urlopen(url) as r:
        return r.read().decode()


def _imports(path):
    """The DLLs a Windows program or library names in its import table, in
    lower case. Its bytes alone do not tell: numpy's still hold the old name of
    the copy it brings."""
    with open(path, "rb") as f:
        b = f.read()
    pe = int.from_bytes(b[60:64], "little")
    if b[:2] != b"MZ" or b[pe:pe + 4] != b"PE\0\0":
        return []
    sections, optional = struct.unpack_from("<H", b, pe + 6)[0], struct.unpack_from("<H", b, pe + 20)[0]
    tables = pe + 24 + (112 if b[pe + 24:pe + 26] == b"\x0b\x02" else 96)
    table = [struct.unpack_from("<4I", b, pe + 24 + optional + 40 * n + 8) for n in range(sections)]

    def at(address):
        return next(address - start + raw for size, start, held, raw in table if start <= address < start + max(size, held))

    found, entry = [], struct.unpack_from("<I", b, tables + 8)[0]
    entry = at(entry) if entry else None
    while entry is not None and struct.unpack_from("<I", b, entry + 12)[0]:
        name = at(struct.unpack_from("<I", b, entry + 12)[0])
        found.append(b[name:b.index(b"\0", name)].decode("latin-1").lower())
        entry += 20
    return found


def _need_microsoft_runtime(folder):
    """The files below `folder` that ask for MSVCP140.dll. Windows does not
    bring it, so on a computer without Microsoft's runtime they do not load."""
    found = []
    for top, _dirs, names in os.walk(folder):
        for name in names:
            path = os.path.join(top, name)
            if name.lower().endswith((".pyd", ".dll", ".exe")) and "msvcp140.dll" in _imports(path):
                found.append(os.path.relpath(path, folder))
    return found


def build_rtmidi(python, site, cache):
    """python-rtmidi as pip installs it on Windows is linked with Microsoft's
    MSVCP140.dll. Its own source, built here with MSYS2's g++ and with that
    compiler's libraries inside it, asks for nothing Windows lacks."""
    [module] = glob.glob(os.path.join(site, "rtmidi", "_rtmidi.*.pyd"))
    work = tempfile.mkdtemp(prefix="cdj-rtmidi-")
    try:
        unpack(fetch(RTMIDI_URL, cache, RTMIDI_SHA256), work)
        src = os.path.join(work, RTMIDI_URL.rsplit("/", 1)[-1][:-len(".tar.gz")], "src")
        home = os.path.dirname(python)
        subprocess.run(["g++", "-shared", "-O2", "-s", "-std=c++11", "-w", "-DMS_WIN64", "-D__WINDOWS_MM__",
                        "-I", os.path.join(home, "include"), "-I", src, "-I", os.path.join(src, "rtmidi"),
                        "-o", module, os.path.join(src, "_rtmidi.cpp"), os.path.join(src, "rtmidi", "RtMidi.cpp"),
                        os.path.join(home, "python%s.dll" % "".join(PYTHON_VERSION.split(".")[:2])), "-lwinmm", "-static"],
                       check=True)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def unpack(archive, dest):
    if archive.endswith(".zip"):
        with zipfile.ZipFile(archive) as z:
            z.extractall(dest)
    else:
        with tarfile.open(archive) as t:
            t.extractall(dest)


def drop_links(python):
    """A Python for Linux without symbolic links, which a USB drive (exFAT,
    FAT32) does not hold: bin/python3 becomes the program it pointed to, and
    the other links are second names of files the program does not use."""
    exe = os.path.join(python, "bin", "python3")
    os.replace(os.path.realpath(exe), exe)
    for top, dirs, names in os.walk(python):
        for path in (os.path.join(top, name) for name in dirs + names):
            if os.path.islink(path):
                os.unlink(path)


def add_python(runtime, pbs, cache):
    name = "cpython-%s+%s-%s-install_only_stripped.tar.gz" % (PYTHON_VERSION, PBS_TAG, pbs)
    sums = dict(line.split()[::-1] for line in _read_url(PBS_URL % (PBS_TAG, "SHA256SUMS")).splitlines() if line)
    sha = sums[name]
    unpack(fetch(PBS_URL % (PBS_TAG, name), cache, sha), runtime)
    exe = os.path.join(runtime, "python", "python.exe" if host.is_windows() else os.path.join("bin", "python3"))
    subprocess.run([exe, "-m", "pip", "install", "--disable-pip-version-check", "--no-warn-script-location",
                    "--no-compile", "--require-hashes", "--only-binary", ":all:",
                    "-r", os.path.join(EMU, "requirements.lock")], check=True)
    lib = os.path.dirname(subprocess.run([exe, "-c", "import os; print(os.__file__)"], capture_output=True,
                                         text=True, check=True).stdout.strip())
    if host.is_windows():
        build_rtmidi(exe, os.path.join(lib, "site-packages"), cache)
        needy = _need_microsoft_runtime(os.path.join(runtime, "python"))
        if needy:
            sys.exit("these need Microsoft's MSVCP140.dll, which many computers lack: %s" % ", ".join(needy))
    # Only for installing, which the program never does.
    for d in ("ensurepip", "idlelib", "lib2to3", "pydoc_data", os.path.join("site-packages", "pip")):
        shutil.rmtree(os.path.join(lib, d), ignore_errors=True)
    if host.kind() == host.LINUX:
        drop_links(os.path.join(runtime, "python"))
    return exe


def outside_modules(app):
    """The top-level modules the program's Python files import, anywhere in
    them, that are neither Python's own nor the program's. scripts/dev/ is for
    work on the emulator itself and needs tools of its own."""
    files, own = [], set()
    for top, dirs, names in os.walk(app):
        dirs[:] = [d for d in dirs if d not in ("tests", "packaging", "__pycache__", ".venv")
                   and os.path.relpath(os.path.join(top, d), app) != os.path.join("scripts", "dev")]
        own.update(dirs)
        for name in names:
            if name.endswith(".py"):
                own.add(name[:-3])
                files.append(os.path.join(top, name))
    found = set()
    for path in files:
        with open(path, encoding="utf-8") as f:
            tree = ast.parse(f.read(), path)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                found.update(a.name.split(".")[0] for a in node.names)
            elif isinstance(node, ast.ImportFrom) and not node.level:
                found.add(node.module.split(".")[0])
    return sorted(found - own - set(sys.stdlib_module_names))


def check_modules(exe, app):
    """Import every module the program uses with the packaged Python. Most are
    imported only when a step needs them, so a missing one otherwise first
    shows in the middle of a user's setup."""
    names = outside_modules(app)
    # mido loads rtmidi by name, when a port is first asked for.
    for name in names + ["rtmidi"] * ("mido" in names):
        if subprocess.run([exe, "-c", "import " + name], env=dict(os.environ, PYTHONNOUSERSITE="1")).returncode:
            sys.exit("the packaged Python cannot import %s, which the program uses (requirements.txt)" % name)


def add_zig(runtime, zig_target, cache):
    entry = json.loads(_read_url(zig.INDEX))[zig.VERSION][zig_target]
    archive = fetch(entry["tarball"], cache, entry["shasum"])
    unpack(archive, runtime)
    top = os.path.join(runtime, os.path.basename(entry["tarball"]).split(".tar")[0].replace(".zip", ""))
    os.replace(top, os.path.join(runtime, "zig"))
    prune_zig(os.path.join(runtime, "zig"), zig_target.split("-", 1)[1])
    return ["zig/zig" + host.exe_suffix(), "cc"]


def prune_zig(zig, os_name):
    """Drop the libc sources and headers of every other OS, and C++'s: they
    are most of zig's 383 MB on Windows."""
    def keep(name):
        if os_name == "windows":
            return name in ("mingw", "any-windows-any")
        if os_name == "macos":
            return name in ("darwin", "any-darwin-any")
        return name in ("glibc", "generic-glibc") or ("-linux-" in name and "musl" not in name)

    libc = os.path.join(zig, "lib", "libc")
    for d in (libc, os.path.join(libc, "include")):
        for name in os.listdir(d):
            if name != "include" and os.path.isdir(os.path.join(d, name)) and not keep(name):
                shutil.rmtree(os.path.join(d, name))
    for d in ("doc", "lib/libcxx", "lib/libcxxabi", "lib/libtsan", "lib/docs", "lib/build-web"):
        shutil.rmtree(os.path.join(zig, d), ignore_errors=True)


def add_mingw_gcc(runtime):
    """MSYS2's own gcc, cut down to compiling a module into a DLL: the drivers
    with their DLLs beside each (Windows looks for a program's DLLs in its own
    folder), the gcc lib directory, the C runtime's import libraries, and of
    its headers the ones the generated code includes."""
    cc = os.path.join(runtime, "cc")
    # The mingw64 of the gcc on PATH, the one that built the QEMUs: not
    # host.native("/mingw64"), which prefers C:\msys64, and on a CI runner that
    # is a preinstalled MSYS2 with no gcc (the build's is under D:\a\_temp).
    gcc = shutil.which("gcc") or sys.exit("no gcc on PATH to package")
    mingw = os.path.dirname(os.path.dirname(os.path.realpath(gcc)))

    def ask_gcc(flag):
        """A file gcc itself uses, relative to mingw64. Asked rather than
        worked out from `gcc -dumpversion`, which need not name gcc's own
        directory (a major-version-only build prints "15" for 15.2.0). A
        mingw gcc prints native paths."""
        out = subprocess.run([gcc, flag], capture_output=True, text=True, check=True).stdout.strip()
        path = os.path.normpath(out) if out else ""
        if not os.path.isfile(path):
            return None
        return os.path.relpath(path, mingw)

    gcclib = os.path.dirname(ask_gcc("-print-libgcc-file-name") or sys.exit("gcc names no libgcc.a"))
    tools = [("bin/gcc.exe", "bin")]
    for prog in ("cc1", "collect2"):
        rel = ask_gcc("-print-prog-name=" + prog) or sys.exit("gcc finds no %s under %s" % (prog, mingw))
        tools.append((rel, os.path.dirname(rel)))
    # gcc looks for as and ld beside cc1 before it looks on PATH.
    progdir = tools[1][1]
    tools += [("bin/as.exe", progdir), ("bin/ld.exe", progdir)]
    # The LTO plugin is only loaded for -flto, which the JIT never passes.
    lto = ask_gcc("-print-prog-name=liblto_plugin.dll")
    if lto:
        tools.append((lto, os.path.dirname(lto)))
    for tool, dest in tools:
        _copy(os.path.join(mingw, tool), os.path.join(cc, dest, os.path.basename(tool)))
        for dll in _dll_closure(os.path.join(mingw, tool)):
            _copy(dll, os.path.join(cc, dest, os.path.basename(dll)))
    for name in os.listdir(os.path.join(mingw, gcclib)):
        src = os.path.join(mingw, gcclib, name)
        if name == "include":
            shutil.copytree(src, os.path.join(cc, gcclib, "include"), dirs_exist_ok=True)
        elif name.endswith((".a", ".o")):
            _copy(src, os.path.join(cc, gcclib, name))
    for lib in ("crt2.o", "dllcrt2.o", "libmsvcrt.a", "libkernel32.a", "libmingw32.a", "libmingwex.a",
                "libmoldname.a", "libadvapi32.a", "libshell32.a", "libuser32.a", "libpthread.a",
                "libwinpthread.a", "libgcc_s.a"):
        _copy(os.path.join(mingw, "lib", lib), os.path.join(cc, "lib", lib))
    work = tempfile.mkdtemp(prefix="cdj-cc-")
    try:
        src = os.path.join(work, "m.c")
        with open(src, "w") as f:
            f.write(_prelude())
        deps = subprocess.run(["gcc", "-M", "-I", os.path.join(EMU, C6X), src], capture_output=True, text=True,
                              check=True).stdout.replace("\\\n", " ").split()[1:]
    finally:
        shutil.rmtree(work, ignore_errors=True)
    include = os.path.normcase(os.path.join(mingw, "include")) + os.sep
    for dep in deps:
        path = os.path.normpath(dep)
        if os.path.normcase(path).startswith(include):
            _copy(path, os.path.join(cc, os.path.relpath(path, mingw)))
    # Configured with the sysroot /mingw64, which a relocated gcc does not
    # find: point it at its own tree ({runtime} is filled in where it runs).
    return ["cc/bin/gcc.exe", "--sysroot={runtime}/cc"]


def _prelude():
    """The C every generated module starts with, its #includes above all."""
    return subprocess.run([sys.executable, "-c", "import dsp_jitgen; print(end=dsp_jitgen.PRELUDE)"],
                          cwd=os.path.join(EMU, C6X, "tools"), capture_output=True, text=True, check=True).stdout


def _copy(src, dst):
    if not os.path.isfile(src):
        sys.exit("cannot package %s: it is not there" % src)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.copy2(src, dst)


def _dll_closure(exe):
    """The MSYS2 DLLs a Windows program loads (ldd names /mingw64/bin ones).
    The names are converted by the cygpath beside that ldd: a CI runner's
    preinstalled C:\\msys64, which host.native prefers, is not the MSYS2 the
    build ran in and has none of these DLLs."""
    ldd = shutil.which("ldd")
    cygpath = os.path.join(os.path.dirname(ldd), "cygpath.exe")
    out = subprocess.run([ldd, exe], capture_output=True, text=True).stdout
    names = [line.split("=>")[1].split("(")[0].strip() for line in out.splitlines()
             if "=>" in line and "/mingw64/" in line]
    if not names:
        return []
    return subprocess.run([cygpath, "-m"] + names, capture_output=True, text=True, check=True).stdout.split()


# DLLs that a bundled DLL loads by name at run time, which ldd cannot see.
# MSYS2's SDL2.dll is now sdl2-compat, a shim that loads SDL3.dll and puts up
# a "failed loading SDL3 library" box for every QEMU when it is not beside it.
LOADED_AT_RUN_TIME = {"SDL2.dll": ["SDL3.dll"]}


def _add_loaded_dlls(q):
    """Copy what LOADED_AT_RUN_TIME names, with its own DLLs, from the
    MSYS2 the bundled DLL came from."""
    mingw = os.path.dirname(shutil.which("ldd") or "")
    for dll, loads in LOADED_AT_RUN_TIME.items():
        have = os.path.join(q, dll)
        if not os.path.exists(have):
            continue
        with open(have, "rb") as fh:
            body = fh.read()
        for name in loads:
            if name.encode() not in body or os.path.exists(os.path.join(q, name)):
                continue
            src = os.path.join(host.native(mingw).replace("usr/bin", "mingw64/bin"), name)
            if not os.path.isfile(src):
                sys.exit("%s loads %s at run time, and %s has none" % (dll, name, os.path.dirname(src)))
            shutil.copy2(src, q)
            for dep in _dll_closure(src):
                if not os.path.exists(os.path.join(q, os.path.basename(dep))):
                    shutil.copy2(dep, q)


def add_qemu(runtime, lay):
    values = conf.load(lay.conf)
    main_dir = os.environ.get("QEMU_BUILD") or values.get("QEMU_BUILD") or (
        "/c/qemu-build-mingw" if host.is_windows() else os.path.join(host.home(), "qemu-build"))
    eb_dir = os.environ.get("QEMU_EB_BUILD") or values.get("QEMU_EB_BUILD") or main_dir + "-eb"
    vm_dir = os.environ.get("QEMU_VM_BUILD") or main_dir + "-vm"
    m68k_dir = os.environ.get("QEMU_M68K_BUILD") or main_dir + "-m68k"
    sfx = host.exe_suffix()
    bins = [os.path.join(host.native(main_dir), "qemu-system-sh4" + sfx),
            os.path.join(host.native(eb_dir), "qemu-system-sh4eb" + sfx),
            os.path.join(host.native(vm_dir), "qemu-system-aarch64" + sfx),
            os.path.join(host.native(vm_dir), "qemu-system-arm" + sfx),
            os.path.join(host.native(m68k_dir), "qemu-system-m68k" + sfx)]
    c6x = os.environ.get("C66X_JIT_LIBDIR") or os.path.join(host.home(), "build", "c6x")
    bins += [os.path.join(host.native(c6x), name + sfx) for name in ("c6747run", "pcm_rate")]
    lib = os.path.join(c6x, "libc66x.so")
    for f in bins + [lib]:
        if not os.path.isfile(f):
            sys.exit("%s is missing: build it first (./build.sh main display dsp runner vm m68k)" % f)
    q = os.path.join(runtime, "qemu")
    os.makedirs(q)
    for f in bins + [lib]:
        shutil.copy2(f, q)
    k = host.kind()
    # The build trees keep debug information: 55 MB per QEMU on Windows.
    strip = ["strip", "-x"] if k == host.MACOS else ["strip"]
    subprocess.run(strip + [os.path.join(q, os.path.basename(f)) for f in bins + [lib]], check=True)
    if k == host.WINDOWS:
        for f in bins + [lib]:
            for dll in _dll_closure(f):
                if not os.path.exists(os.path.join(q, os.path.basename(dll))):
                    shutil.copy2(dll, q)
        _add_loaded_dlls(q)
    elif k == host.MACOS:
        _bundle_dylibs(q, bins + [lib])
    else:
        _bundle_sos(q, [os.path.join(q, os.path.basename(f)) for f in bins + [lib]])
    add_keymaps(os.path.join(q, os.path.basename(bins[1])), host.native(eb_dir))
    return _source_stamp(lay)


def add_keymaps(exe, eb_dir):
    """QEMU's VNC server will not start without its keymap files, and the
    virtual deck app's screen is that VNC server. Both a QEMU run from its build
    tree and a packaged one must end up with real files in their data directory:
    see launcher/qemudata.py, which setup.sh uses for the same reason."""
    try:
        qemudata.ensure_keymaps(exe, eb_dir, source_tree=os.path.join(EMU, "qemu-src"))
    except RuntimeError as exc:
        sys.exit(str(exc))


def check_vnc(runtime):
    """Start each packaged QEMU with a VNC server, as the virtual deck app has
    the player's screen and a deck MCU's, and fail the build if it does not
    stay up: a missing data file (the keymaps) or library otherwise only shows
    on a user's machine, as a deck that waits for its screen forever."""
    for name in ["qemu-system-sh4", "qemu-system-sh4eb", "qemu-system-m68k"] + [qemu for qemu, _native, _cpu in vm.ARCH.values()]:
        p = subprocess.Popen([os.path.join(runtime, "qemu", name + host.exe_suffix()), "-M", "none", "-display",
                              "vnc=127.0.0.1:40,to=99", "-monitor", "none", "-serial", "none"],
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        try:
            out, _ = p.communicate(timeout=3)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()
            continue
        sys.exit("the packaged %s did not start its VNC server (exit %s):\n%s"
                 % (name, p.returncode, out.decode("utf-8", "replace")))


def check_vm_qemu(runtime):
    """Each of the Linux players' packaged QEMUs has the devices, the MCUs'
    machine and the sound their launcher asks for: without one of them a
    player would only fail on a user's machine, at its first start."""
    sound = {host.WINDOWS: "sdl", host.MACOS: "coreaudio", host.LINUX: "pa"}[host.kind()]
    for name, native, _cpu in vm.ARCH.values():
        exe = os.path.join(runtime, "qemu", name + host.exe_suffix())
        devices = subprocess.run([exe, "-M", "virt", "-device", "help"], capture_output=True, text=True).stdout
        audio = subprocess.run([exe, "-audiodev", "help"], capture_output=True, text=True).stdout.split()
        lacking = [d for d in ("virtio-gpu-pci", "virtio-tablet-pci", "virtio-sound-pci", "virtio-serial-pci",
                               "virtserialport", "virtio-blk-pci") if '"%s"' % d not in devices]
        if sound not in audio:
            lacking.append("the %s audio backend" % sound)
        lacking += ["the %s machine" % chip.machine for chip in vm.player_chips()
                    if not vm.has_mcu_machine(exe, None, chip)]
        if host.kind() == host.MACOS and platform.machine() in native and HYPERVISOR not in _entitlements(exe):
            lacking.append("the hypervisor entitlement, without which HVF refuses it")
        if lacking:
            sys.exit("the packaged %s lacks %s" % (name, ", ".join(lacking)))
    for chip in mcu_chips.CHIPS.values():
        if chip.qemu and not mcu_chips.has_machine(chip, os.path.join(runtime, "qemu", chip.qemu[0] + host.exe_suffix())):
            sys.exit("the packaged %s lacks the %s machine" % (chip.qemu[0], chip.machine))


def check_runner(runtime):
    """The mixers' DSP runner starts on its own libraries: asked to wait for a
    host, it says so."""
    p = subprocess.Popen([os.path.join(runtime, "qemu", "c6747run" + host.exe_suffix()), "-hpilink", "0", "-hpiboot"],
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")
    said = p.stdout.readline()
    p.kill()
    p.wait()
    if "waiting for the HPI host" not in said:
        sys.exit("the packaged c6747run does not start: %s" % (said.strip() or "exit code %s" % p.returncode))
    # Without options pcm_rate says how it is called.
    p = subprocess.run([os.path.join(runtime, "qemu", "pcm_rate" + host.exe_suffix())],
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")
    if "usage: pcm_rate" not in p.stdout:
        sys.exit("the packaged pcm_rate does not start: %s" % (p.stdout.strip() or "exit code %s" % p.returncode))


GUEST_FILES = ("Image", "kernel.config", "standin.so")


def add_guest(runtime, guest):
    """The guest kernel, its configuration and the stand-in of every guest
    arch, from `guest`; returns where the kernel's source is, for
    portable.txt. Both arches' kernels are built from the one pinned source."""
    for arch in vm.ARCH:
        for f in GUEST_FILES:
            _copy(os.path.join(guest, arch, f), os.path.join(runtime, "linux", arch, f))
        for lib in glob.glob(os.path.join(guest, arch, "mods", "*.so")):
            _copy(lib, os.path.join(runtime, "linux", arch, "mods", os.path.basename(lib)))
    pin = conf.load(os.path.join(EMU, "linux", "kernel", "VERSION"))
    version = pin["LINUX_VERSION"]
    return "%s https://cdn.kernel.org/pub/linux/kernel/v%s.x/linux-%s.tar.xz sha256 %s" % (
        version, version.split(".")[0], version, pin["LINUX_SHA256"])


# A player of each guest arch, for check_guest_boots.
BOOT_MODELS = ("cdj3000x", "xdjrx3")


def check_guest_boots(runtime):
    """Start the packaged QEMU with the launcher's own command line for a
    player, with and without its network card, on blank disks: the guest
    kernel has to get as far as looking for a system to start. A file QEMU
    misses is otherwise found in the build tree here and nowhere on a user's
    machine."""
    # --net's NAT is not in the Windows QEMU; the Pro DJ Link's card is.
    card = {"link": "230.0.0.1:41414"} if host.is_windows() else {"net": True}
    for model_id in BOOT_MODELS:
        m = model.load(model_id)
        for network in ({}, card):
            with tempfile.TemporaryDirectory(prefix="cdj-boot-", ignore_cleanup_errors=True) as work:
                lay = SimpleNamespace(packaged=True, runtime=runtime, root=work, extract=work, logs=work, emu=EMU,
                                      usb_image=os.path.join(work, "stick.img"))
                folder = model.extract_dir(lay, m)
                os.makedirs(folder, exist_ok=True)
                for f in (lay.usb_image, os.path.join(folder, "emmc.img"), os.path.join(folder, "guest-initrd.cpio")):
                    with open(f, "wb") as blank:
                        blank.write(bytes(1 << 20))
                argv, env = vm.command(lay, m, dict(os.environ, GUI_DISPLAY="none", NOSOUND="1"), **network)
                _wait_for_kernel(argv, env, os.path.join(work, m.id + ".log"), m.title)


def _wait_for_kernel(argv, env, console, title):
    said = console + ".qemu"
    with open(said, "wb") as out:
        p = subprocess.Popen(argv, env=env, stdout=out, stderr=subprocess.STDOUT)
    try:
        give_up = time.monotonic() + 300
        while p.poll() is None and time.monotonic() < give_up:
            if os.path.isfile(console) and b"Kernel panic" in _read(console):
                return
            time.sleep(0.5)
    finally:
        p.kill()
        p.wait()
    sys.exit("the packaged %s does not start its kernel (exit %s):\n%s\n%s" % (
        title, p.returncode, _read(said).decode("utf-8", "replace"),
        _read(console)[-2000:].decode("utf-8", "replace") if os.path.isfile(console) else "no console output"))


def _read(path):
    with open(path, "rb") as f:
        return f.read()


def _entitlements(f):
    """The entitlements `f` is signed with, as a property list; empty without any."""
    return subprocess.run(["codesign", "-d", "--entitlements", "-", "--xml", f], capture_output=True).stdout


def _sign(f, entitlements=b""):
    argv = ["codesign", "--force", "-s", "-"]
    with tempfile.TemporaryDirectory() as work:
        if entitlements:
            plist = os.path.join(work, "entitlements.plist")
            with open(plist, "wb") as p:
                p.write(entitlements)
            argv += ["--entitlements", plist]
        subprocess.run(argv + [f], check=True)


def _load_commands(f):
    """(load command, the path it names) of every library and search path in
    the Mach-O file `f`."""
    out = subprocess.run(["otool", "-l", f], capture_output=True, text=True, check=True).stdout
    return re.findall(r"^ *cmd (LC_\w*DYLIB|LC_RPATH)\n.*\n *(?:name|path) (.+) \(offset \d+\)$", out, re.MULTILINE)


def _rpaths(f):
    return [path for cmd, path in _load_commands(f) if cmd == "LC_RPATH"]


def _bundle_dylibs(q, built):
    """Copy the Homebrew libraries into qemu/lib and point every load command
    at them, drop the search paths into Homebrew that the build left (with them
    a library missing here is still found on the machine that packages, and on
    no other), then sign ad hoc: arm64 macOS runs no binary whose signature the
    rewrite broke. Signing anew drops the entitlements QEMU's build gave the
    binaries (the one for the hypervisor), so they come from `built`, the
    files in the build trees."""
    files = [os.path.join(q, os.path.basename(f)) for f in built]
    libdir = os.path.join(q, "lib")
    os.makedirs(libdir, exist_ok=True)
    todo, seen = list(files), set()
    while todo:
        f = todo.pop()
        out = subprocess.run(["otool", "-L", f], capture_output=True, text=True, check=True).stdout
        for line in out.splitlines()[1:]:
            dep = line.strip().split(" (")[0]
            if not dep.startswith(HOMEBREW):
                continue
            name = os.path.basename(dep)
            dst = os.path.join(libdir, name)
            if name not in seen:
                seen.add(name)
                shutil.copy2(os.path.realpath(dep), dst)
                os.chmod(dst, 0o755)
                subprocess.run(["install_name_tool", "-id", "@loader_path/" + name, dst], check=True)
                todo.append(dst)
            ref = "@loader_path/" + name if os.path.dirname(f) == libdir else "@loader_path/lib/" + name
            subprocess.run(["install_name_tool", "-change", dep, ref, f], check=True)
    for f in files + [os.path.join(libdir, name) for name in seen]:
        while rpaths := _rpaths(f):
            subprocess.run(["install_name_tool", "-delete_rpath", rpaths[0], f], check=True)
    for f, original in zip(files, built):
        _sign(f, _entitlements(original))
    for name in seen:
        _sign(os.path.join(libdir, name))


def check_dylibs(runtime):
    """Every library the packaged macOS programs load is beside them or macOS's
    own. That includes the ones a library opens by name once it runs, which no
    load command lists: Homebrew's SDL2 is a shim that opens libSDL3.dylib."""
    q = os.path.join(runtime, "qemu")
    libdir = os.path.join(q, "lib")
    wrong = []
    for d in (q, libdir):
        for f in sorted(os.path.join(d, name) for name in os.listdir(d)):
            if not os.path.isfile(f) or _read(f)[:4] not in MACH_O:
                continue
            lacking = set()
            for cmd, path in _load_commands(f):
                if cmd == "LC_RPATH":
                    wrong.append("%s searches %s" % (os.path.basename(f), path))
                elif cmd != "LC_ID_DYLIB" and not path.startswith(("/usr/lib/", "/System/")) and not (
                        path.startswith("@loader_path/") and os.path.isfile(path.replace("@loader_path", d, 1))):
                    lacking.add(path)
            for path in re.findall(rb"(?<=\0)[\w@/.+-]*\w\.dylib(?=\0)", _read(f)):
                path = path.decode()
                if not path.startswith(("/usr/lib/", "/System/")) and not os.path.isfile(
                        os.path.join(libdir, os.path.basename(path))):
                    lacking.add(os.path.basename(path))
            wrong += ["%s loads %s, which is not in the package" % (os.path.basename(f), path) for path in sorted(lacking)]
    if wrong:
        sys.exit("the packaged programs would not start on every Mac:\n  " + "\n  ".join(wrong))


def _bundle_sos(q, files):
    """Copy the non-system shared libraries into qemu/lib and point the
    binaries' RUNPATH there (needs patchelf)."""
    if not shutil.which("patchelf"):
        sys.exit("patchelf is needed to package on Linux (apt install patchelf)")
    libdir = os.path.join(q, "lib")
    os.makedirs(libdir, exist_ok=True)
    system = ("libc.so", "libm.so", "libpthread.so", "libdl.so", "librt.so", "ld-linux", "libgcc_s.so",
              "libstdc++.so", "linux-vdso", "libasound.so", "libpulse", "libX", "libxcb", "libGL", "libEGL",
              "libwayland", "libdrm")
    for f in files:
        out = subprocess.run(["ldd", f], capture_output=True, text=True).stdout
        for line in out.splitlines():
            if "=>" not in line:
                continue
            name, path = line.split("=>")[0].strip(), line.split("=>")[1].split("(")[0].strip()
            if path and not name.startswith(system) and not os.path.exists(os.path.join(libdir, name)):
                shutil.copy2(path, os.path.join(libdir, name))
        subprocess.run(["patchelf", "--set-rpath", "$ORIGIN/lib", f], check=True)
    # A library finds its own dependencies beside itself. The binaries' RUNPATH
    # does not reach them: a newer loader searches it for the binary's direct
    # needs only, so an unpatched library's own needs went unresolved.
    for name in os.listdir(libdir):
        subprocess.run(["patchelf", "--set-rpath", "$ORIGIN", os.path.join(libdir, name)], check=True)
    _check_sos(q, files, libdir)


def _check_sos(q, files, libdir):
    """Fail when any bundled program or library has a dependency the loader
    cannot find without LD_LIBRARY_PATH."""
    env = {k: v for k, v in os.environ.items() if k != "LD_LIBRARY_PATH"}
    missing = []
    for f in files + [os.path.join(libdir, n) for n in sorted(os.listdir(libdir))]:
        out = subprocess.run(["ldd", f], capture_output=True, text=True, env=env).stdout
        missing += ["%s: %s" % (os.path.relpath(f, q), l.split("=>")[0].strip())
                    for l in out.splitlines() if "not found" in l]
    if missing:
        sys.exit("REFUSING TO PACKAGE: unresolved shared libraries:\n  " + "\n  ".join(missing))


def _source_stamp(lay):
    bash = host.find_bash()
    if not bash:
        return "unknown"
    script = '. "%s"; cdj_source_stamp "%s"' % (host.posix(os.path.join(lay.scripts, "build", "source_stamp.sh")),
                                              host.posix(lay.emu))
    return subprocess.run([bash, "-c", script], capture_output=True, text=True).stdout.strip() or "unknown"


def _licence():
    """The GPL's text, which the README links and every copy has to come with:
    the released source's LICENSE, else QEMU's copy of the same text."""
    own = os.path.join(EMU, "LICENSE")
    return own if os.path.isfile(own) else os.path.join(Layout().root, "qemu-src", "COPYING")


def add_app(app):
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc", "cdj.conf", "logs", ".venv")
    for d in APP_TREES:
        shutil.copytree(os.path.join(EMU, d), os.path.join(app, d), ignore=ignore)
    # What builds the package is not part of it.
    shutil.rmtree(os.path.join(app, "scripts", "packaging"))
    c6x = os.path.join(app, C6X)
    os.makedirs(os.path.join(c6x, "tools"))
    for f in ("dsp_jitgen.py", "copy_fusion.py"):
        shutil.copy2(os.path.join(EMU, C6X, "tools", f), os.path.join(c6x, "tools"))
    for root, _, files in os.walk(os.path.join(EMU, C6X)):
        for f in files:
            if f.endswith(".h"):
                src = os.path.join(root, f)
                _copy(src, os.path.join(c6x, os.path.relpath(src, os.path.join(EMU, C6X))))
    for f in ("__main__.py", "README.md", "requirements.txt"):
        shutil.copy2(os.path.join(EMU, f), app)
    _copy(_licence(), os.path.join(app, "LICENSE"))
    # The README links into docs/; the screenshots stay online.
    shutil.copytree(os.path.join(EMU, "docs"), os.path.join(app, "docs"),
                    ignore=shutil.ignore_patterns("img"))


def check_compiler(runtime, cc, app):
    """Build one module the way the generator does, with the bundled compiler."""
    work = tempfile.mkdtemp(prefix="cdj-cc-")
    try:
        src = os.path.join(work, "m.c")
        with open(src, "w") as f:
            f.write(_prelude() + "\nint jit_probe(c66x_core *c) { return (int)jit_fop(c, 6, 1, 1, 2, '+'); }\n")
        argv = [os.path.join(runtime, cc[0])] + [a.format(runtime=runtime) for a in cc[1:]]
        env = dict(os.environ, ZIG_GLOBAL_CACHE_DIR=os.path.join(work, "zc"), ZIG_LOCAL_CACHE_DIR=os.path.join(work, "zc"))
        subprocess.run(argv + JIT_FLAGS + ["-I", os.path.join(app, C6X), "-c", src, "-o", src[:-2] + ".o"],
                       check=True, env=env)
        subprocess.run(argv + ["-shared", "-o", os.path.join(work, "m.so"), src[:-2] + ".o"], check=True, env=env)
    finally:
        shutil.rmtree(work, ignore_errors=True)


# Names only the user's own firmware, music or DSP code can have: the update
# file, the images prepare_firmware makes, a USB image, and what the DSP's JIT
# writes (modules, their generated C, the profiles holding the DSP's code).
FORBIDDEN_NAMES = ("*.upd", "*.img", "main_unpacked.bin", "gui_unpacked.bin", "flash*.bin", "settings.bin",
                   "resblob.bin", "artblob.bin", "section*.bin", "export.pdb", "m.so", "m.main.c", "m.part*.c",
                   "profile.txt")


def check_guest(folder):
    """Every guest arch's kernel and stand-in is in the unpacked package: a
    Linux player of a missing arch would only fail on a user's machine."""
    runtime = next((root for root, _, files in os.walk(folder) if "portable.txt" in files), None)
    if runtime is None:
        sys.exit("no runtime/portable.txt in %s" % folder)
    lacking = [os.path.join("linux", arch, f) for arch in vm.ARCH for f in GUEST_FILES
               if not os.path.isfile(os.path.join(runtime, "linux", arch, f))]
    if lacking:
        sys.exit("the package lacks the guest %s" % ", ".join(lacking))


def check_clean(folder):
    """Fail if anything derived from Pioneer's firmware or DSP program is in
    the package, by name or by the known SHA-256 of any player's update or
    firmware images."""
    import fnmatch

    from launcher import firmware

    known, names = set(), set()
    for mid in model.list_models():
        m = model.load(mid)
        known |= {want for _, want in m.expected} | set(m.upd_sha256)
        names |= {name.lower() for _, name in firmware.install_list(m)}
    bad = []
    for root, _, files in os.walk(folder):
        for f in files:
            path = os.path.join(root, f)
            # The guest kernel's own .config is written beside its Image by our build; a
            # player's install list names a firmware file of the same name (kernel.config)
            # and only its content, never the name, marks that one.
            ours = f == "kernel.config" and os.path.isfile(os.path.join(root, "Image"))
            if (f.lower() in names and not ours) or any(fnmatch.fnmatch(f.lower(), pat) for pat in FORBIDDEN_NAMES) or (
                    os.path.getsize(path) > 65536 and host.sha256_file(path) in known):
                bad.append(os.path.relpath(path, folder))
    if bad:
        sys.exit("REFUSING TO PACKAGE: firmware- or DSP-derived files in %s:\n  %s" % (folder, "\n  ".join(bad)))


# Linux desktops mount a FAT32 drive so that no file on it is a program (showexec),
# and a copy made from there is none either.
LINUX_ENTRY = r"""#!/bin/sh
# The portable CDJ-2000NXS2 emulator: the bundled Python runs the launcher.
here="$(cd "$(dirname "$0")" && pwd)"
if [ ! -x "$here/runtime/python/bin/python3" ]; then
    echo "CDJ-Emulator cannot start here: Linux runs no program from a FAT32 drive." >&2
    echo "Unpack CDJ-Emulator-linux-x86_64.tar.gz again on this computer's own disk or on an exFAT drive." >&2
    exit 126
fi
PYTHONPATH="$here/app" PYTHONNOUSERSITE=1 exec "$here/runtime/python/bin/python3" -m launcher "$@"
"""

# A double-clicked app has no terminal for setup's questions, so it opens one
# on itself.
MACOS_ENTRY = r"""#!/bin/sh
# The portable CDJ-2000NXS2 emulator: the bundled Python runs the launcher.
if [ ! -t 0 ] && [ "$#" = 0 ]; then
    exec open -a Terminal "$0"
fi
here="$(cd "$(dirname "$0")/../Resources" && pwd)"
PYTHONPATH="$here/app" PYTHONNOUSERSITE=1 exec "$here/runtime/python/bin/python3" -m launcher "$@"
"""

INFO_PLIST = """<?xml version="1.0" encoding="UTF-8"?>
<plist version="1.0"><dict>
<key>CFBundleExecutable</key><string>CDJ-Emulator</string>
<key>CFBundleIdentifier</key><string>io.github.cdj-nxs2-qemu</string>
<key>CFBundleName</key><string>CDJ-Emulator</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>LSMinimumSystemVersion</key><string>%s</string>
</dict></plist>
"""


# How a Mach-O file starts: for one CPU, and for several.
MACH_O = (b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe")


def minimum_macos(folder):
    """The oldest macOS that loads every program and library in `folder`: the
    newest that one of them was built for. Homebrew's libraries, and the QEMUs
    with them, want the macOS of the machine that packages."""
    wanted = []
    for top, _, names in os.walk(folder):
        for path in (os.path.join(top, name) for name in names):
            if os.path.islink(path):
                continue
            with open(path, "rb") as f:
                if f.read(4) not in MACH_O:
                    continue
            said = subprocess.run(["vtool", "-show-build", path], capture_output=True, text=True, check=True).stdout
            # "minos", or before macOS 10.14 a load command of another name with a "version".
            wanted += re.findall(r"^ *minos (\S+)|LC_VERSION_MIN_MACOSX\n.*\n *version (\S+)", said, re.MULTILINE)
    if not wanted:
        sys.exit("no program in %s says which macOS it needs" % folder)
    return max((new or old for new, old in wanted), key=lambda v: [int(n) for n in v.split(".")])


def _write(path, text, mode=0o644):
    with open(path, "w", newline="\n") as f:
        f.write(text)
    os.chmod(path, mode)


def add_entry(folder, k):
    if k == host.WINDOWS:
        subprocess.run(["gcc", "-O2", "-municode", "-o", os.path.join(folder, "CDJ-Emulator.exe"),
                        os.path.join(HERE, "cdj_launch.c")], check=True)
    elif k == host.LINUX:
        _write(os.path.join(folder, "CDJ-Emulator"), LINUX_ENTRY, 0o755)
    else:
        # The folder's contents move into CDJ-Emulator.app/Contents/Resources.
        contents = os.path.join(folder, "CDJ-Emulator.app", "Contents")
        os.makedirs(os.path.join(contents, "MacOS"))
        os.makedirs(os.path.join(contents, "Resources"))
        for d in ("app", "runtime"):
            os.replace(os.path.join(folder, d), os.path.join(contents, "Resources", d))
        _write(os.path.join(contents, "MacOS", "CDJ-Emulator"), MACOS_ENTRY, 0o755)
        _write(os.path.join(contents, "Info.plist"), INFO_PLIST % minimum_macos(contents))


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", default=os.path.join(EMU, "dist"))
    ap.add_argument("--cache", default=os.path.join(os.path.expanduser("~"), ".cache", "cdj-packaging"))
    ap.add_argument("--cc", choices=("zig", "mingw"))
    ap.add_argument("--guest", default=os.path.join(Layout().extract, "linux"),
                    help="the guest kernel and stand-in, one folder per guest arch (./build.sh linux)")
    ap.add_argument("--keep-folder", action="store_true", help="keep the unpacked folder next to the archive")
    ap.add_argument("--check", metavar="ARCHIVE", nargs="+", help="only check finished archives, as the build does")
    a = ap.parse_args()
    if a.check:
        for archive in a.check:
            work = tempfile.mkdtemp(prefix="cdj-check-")
            try:
                unpack(archive, work)
                check_clean(work)
                check_guest(work)
            finally:
                shutil.rmtree(work, ignore_errors=True)
            print("%s: clean, with every guest arch" % archive)
        return
    k, arch, pbs, zig_target = target()
    cc_kind = a.cc or ("mingw" if k == host.WINDOWS else "zig")
    if cc_kind == "mingw" and k != host.WINDOWS:
        sys.exit("--cc mingw is for Windows")
    lay = Layout()
    name = "CDJ-Emulator-%s-%s" % ({host.WINDOWS: "windows", host.MACOS: "macos", host.LINUX: "linux"}[k], arch)
    folder = os.path.join(a.out, name)
    shutil.rmtree(folder, ignore_errors=True)
    os.makedirs(a.cache, exist_ok=True)
    runtime, app = os.path.join(folder, "runtime"), os.path.join(folder, "app")
    os.makedirs(runtime)
    add_app(app)
    check_modules(add_python(runtime, pbs, a.cache), app)
    stamp = add_qemu(runtime, lay)
    if k == host.MACOS:
        check_dylibs(runtime)
    check_vnc(runtime)
    check_vm_qemu(runtime)
    check_runner(runtime)
    kernel_source = add_guest(runtime, a.guest)
    check_guest_boots(runtime)
    cc = add_zig(runtime, zig_target, a.cache) if cc_kind == "zig" else add_mingw_gcc(runtime)
    check_compiler(runtime, cc, app)
    with open(os.path.join(runtime, "portable.txt"), "w", newline="\n") as f:
        f.write("python %s (python-build-standalone %s)\n" % (PYTHON_VERSION, PBS_TAG))
        f.write("qemu %s\n" % stamp)
        f.write("linux %s\n" % kernel_source)
        f.write("cc %s\n" % " ".join(cc))
        if cc_kind == "zig":
            f.write("zig %s\n" % zig.VERSION)
    add_entry(folder, k)
    check_clean(folder)
    archive = shutil.make_archive(folder, "zip" if k == host.WINDOWS else "gztar", a.out, name)
    if not a.keep_folder:
        shutil.rmtree(folder)
    print("%s (%d MB)" % (archive, os.path.getsize(archive) >> 20))


if __name__ == "__main__":
    main()
