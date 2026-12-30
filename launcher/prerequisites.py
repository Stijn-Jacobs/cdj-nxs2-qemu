# SPDX-License-Identifier: GPL-2.0-or-later
"""Setup's step 1: the compilers, libraries and guest-kernel tools this machine
lacks for building the emulator, and the packages of this OS's package manager
that provide them."""

import os
import shutil
import subprocess

from . import host


def missing_prerequisites(platform, guest=()):
    """The tools and pkg-config modules building the emulator needs that this
    machine lacks; with guest, a list of guest arches, also those of the Linux
    players' guest kernel and stand-in for them."""
    tools = ["gcc", "make", "ninja", "meson", "pkg-config", "flex", "bison", "git", "patch"]
    tools += ["python", "diff"] if platform == host.WINDOWS else ["python3"]
    # The window: GTK on Windows and Linux, macOS's own Cocoa there. The sound:
    # SDL2 (WASAPI) on Windows, PulseAudio on Linux, Core Audio on macOS.
    # slirp: the Linux players' network card (--net). MSYS2 builds no libslirp
    # for MINGW64, so on Windows the players build without it and --net is off.
    libs = {host.WINDOWS: ["glib-2.0", "pixman-1", "zlib", "gtk+-3.0", "sdl2"],
            host.MACOS: ["glib-2.0", "pixman-1", "zlib", "slirp"]}.get(
        platform, ["glib-2.0", "pixman-1", "zlib", "slirp", "gtk+-3.0", "libpulse"])
    missing = [t for t in tools if not _tool(platform, t)]
    # QEMU's configure takes distlib from the Python it runs on, and MSYS2's
    # Python no longer brings it along with pip.
    py = shutil.which("python3") or shutil.which("python")
    if platform == host.WINDOWS and py and subprocess.run([py, "-c", "import distlib"],
                                                          capture_output=True).returncode:
        missing.append("distlib")
    # build.sh needs bash 4; macOS's own is 3.2.
    if platform == host.MACOS and not host.find_bash():
        missing.append("bash")
    if guest:
        missing += missing_guest_tools(platform, guest)
    if not shutil.which("pkg-config"):
        return missing + libs
    return missing + [lib for lib in libs
                      if subprocess.run(["pkg-config", "--exists", lib], capture_output=True).returncode]


def _tool(platform, name):
    """Where the tool is, or None. On Windows, MSYS2's own copy in /usr/bin is
    none for what must be a MINGW64 one: its gcc, which the guest kernel's clang
    brings along, makes programs QEMU's configure takes for an unknown system."""
    path = shutil.which(name)
    if path and platform == host.WINDOWS and name in MINGW:
        own = os.path.normcase(os.path.abspath(host.native("/usr/bin")))
        if os.path.normcase(os.path.abspath(os.path.dirname(path))) == own:
            return None
    return path


def missing_guest_tools(platform, arches):
    """What linux/kernel/build_kernel.sh and linux/standin/build.sh need here
    for the guest arches `arches`: on Windows MSYS2's own (POSIX) clang, lld
    and llvm with its C headers, on macOS Homebrew's llvm and lld (not on PATH,
    as Homebrew installs them) and GNU make, which build every arch; on Linux
    each arch's cross gcc. zig, for the stand-in, is no package anywhere:
    setup fetches it (zig.ensure)."""
    if platform == host.WINDOWS:
        msys = {"clang": "/usr/bin/clang.exe", "ld.lld": "/usr/bin/ld.lld.exe", "llvm-objcopy": "/usr/bin/llvm-objcopy.exe",
                "bc": "/usr/bin/bc.exe", "elf.h": "/usr/include/elf.h"}
        missing = [t for t, path in msys.items() if not os.path.isfile(host.native(path))]
    elif platform == host.MACOS:
        brew = os.path.dirname(os.path.dirname(shutil.which("brew") or "/opt/homebrew/bin/brew"))
        kegs = {"clang": "llvm/bin/clang", "ld.lld": "lld/bin/ld.lld"}
        missing = [t for t, path in kegs.items() if not os.path.isfile(os.path.join(brew, "opt", path))]
        missing += [t for t in ("gmake",) if not shutil.which(t)]
    else:
        return [t for t in [CROSS_GCC[a] for a in arches] + ["bc"] if not shutil.which(t)]
    return missing


GUEST_TOOLS = {host.WINDOWS: ["clang", "ld.lld", "llvm-objcopy", "bc", "elf.h", "flex", "bison"],
               host.MACOS: ["clang", "ld.lld", "gmake", "flex", "bison"]}

# build_kernel.sh's cross compiler for each guest arch on a Linux host.
CROSS_GCC = {"arm64": "aarch64-linux-gnu-gcc", "arm": "arm-linux-gnueabihf-gcc"}


def guest_tools_hint(platform, arch):
    """The guest kernel's build tools, as this host's command that installs them."""
    tools = GUEST_TOOLS.get(platform, [CROSS_GCC[arch], "flex", "bison", "bc"])
    install = {host.WINDOWS: "pacman -S --needed", host.MACOS: "brew install"}.get(platform, "sudo apt-get install -y")
    return "its build tools (%s %s)" % (install, " ".join(packages_for(platform, tools)))


def kernel_phase_hint(platform, arch):
    """The linux phase's hint, by how far its log got: a download or an
    unpack that failed is not a missing tool."""
    def hint(log):
        with open(log, errors="replace") as f:
            steps = [line.strip() for line in f if line.startswith("== ")]
        last = steps[-1] if steps else ""
        if last.startswith("== fetching"):
            return "the guest kernel's source did not download or unpack (see above): run ./setup.sh again"
        if last.endswith("/Image"):
            return "the stand-in needs zig, which step 1 fetches from ziglang.org"
        return "the guest kernel needs %s" % guest_tools_hint(platform, arch)
    return hint


# On Windows most of it is MINGW64 packages, which come as files and not from
# pacman's lists: this script installs them, by the names in msys2_packages.txt.
MSYS2_PACKAGES = "bash scripts/build/msys2_packages.sh"
MINGW = {"gcc": "gcc", "ninja": "ninja", "meson": "meson", "pkg-config": "pkgconf", "python": "python",
         "glib-2.0": "glib2", "pixman-1": "pixman", "zlib": "zlib", "gtk+-3.0": "gtk3", "sdl2": "sdl2-compat",
         "distlib": "python-distlib"}


def mingw_for(platform, missing):
    """What msys2_packages.sh is to install for them on Windows."""
    return sorted({MINGW[x] for x in missing if x in MINGW}) if platform == host.WINDOWS else []


def msys2_commands(missing):
    """What installs them in an MSYS2 shell, one command a line."""
    names, mingw = packages_for(host.WINDOWS, missing), mingw_for(host.WINDOWS, missing)
    return (["pacman -S --needed " + " ".join(names)] if names else []) + (
        ["%s %s" % (MSYS2_PACKAGES, " ".join(mingw))] if mingw else [])


def packages_for(platform, missing):
    """The packages that provide them, in this OS's package manager's names
    (Debian's on Linux), but for those of mingw_for."""
    return sorted({p for x in missing for p in _pkg_for(platform, x).split()})


def _pkg_for(platform, x):
    """The package that provides a tool or pkg-config module here."""
    if platform == host.WINDOWS:
        return "" if x in MINGW else {"diff": "diffutils", "ld.lld": "lld", "llvm-objcopy": "llvm",
                                      "elf.h": "msys2-runtime-devel"}.get(x, x)
    if platform == host.MACOS:
        return {"pkg-config": "pkgconf", "python3": "python", "glib-2.0": "glib", "patch": "gpatch",
                "pixman-1": "pixman", "slirp": "libslirp", "clang": "llvm", "ld.lld": "lld", "gmake": "make"}.get(x, x)
    return {"gcc": "build-essential", "make": "build-essential", "ninja": "ninja-build",
            "python3": "python3 python3-venv python3-pip", "glib-2.0": "libglib2.0-dev",
            "pixman-1": "libpixman-1-dev", "zlib": "zlib1g-dev", "slirp": "libslirp-dev", "gtk+-3.0": "libgtk-3-dev libepoxy-dev",
            "libpulse": "libpulse-dev", "aarch64-linux-gnu-gcc": "gcc-aarch64-linux-gnu",
            "arm-linux-gnueabihf-gcc": "gcc-arm-linux-gnueabihf"}.get(x, x)
