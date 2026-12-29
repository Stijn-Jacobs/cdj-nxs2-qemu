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
    missing = [t for t in tools if not shutil.which(t)]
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


# MSYS2 is winding MINGW64 down (its news of 24 October 2026) and takes one
# package after another out of its lists: GTK 3 and all it needs, then GLib. The
# files stay on its server, signed, so pacman -U still installs these, the last
# ones made. pacman looks for what they need in its lists only, so whatever has
# left those must be named here as well.
MSYS2_FILES = "https://repo.msys2.org/mingw/mingw64/mingw-w64-x86_64-%s-any.pkg.tar.zst"
GTK_FILES = (
    "adwaita-icon-theme-51.0-1", "adwaita-icon-theme-legacy-46.2-1", "atk-2.62.2-1",
    "cairo-1.18.6-2", "lzo2-2.10-3",
    "fontconfig-2.18.4-1", "freetype-2.15.0-1", "fribidi-1.0.18-1", "gdk-pixbuf2-2.44.8-2", "giflib-6.1.3-2",
    "graphite2-1.3.15-1", "harfbuzz-15.2.0-3", "jbigkit-2.2-1", "lerc-4.3.1-1", "libdeflate-1.27-1",
    "libjpeg-turbo-3.2.2-1", "libtiff-4.7.2-3", "libwebp-1.6.0-1",
    "egl-headers-1.5.r284.3ae2b7c-1", "gles-headers-3.2.r1065.7fc154c-1", "gtk-update-icon-cache-3.24.52-1",
    "gtk3-3.24.52-1", "hicolor-icon-theme-0.18-1", "json-glib-1.10.8-2", "libdatrie-0.2.14-1",
    "libepoxy-1.5.10-7", "librsvg-2.63.5-1", "libthai-0.1.30-1", "pango-1.59.0-1", "shared-mime-info-2.5.1-2",
)
DROPPED = {"glib-2.0": ("glib2-2.90.3-2",), "gtk+-3.0": GTK_FILES, "pixman-1": ("pixman-0.46.4-3",),
           "distlib": ("python-distlib-0.4.5-1",)}


def files_for(platform, missing):
    """The addresses of the packages that pacman's lists no longer have."""
    return [MSYS2_FILES % f for f in _dropped(missing)] if platform == host.WINDOWS else []


def _dropped(missing):
    return [f for x in missing for f in DROPPED.get(x, ())]


def pacman_commands(missing):
    """What installs them in an MSYS2 shell, one command a line."""
    names = packages_for(host.WINDOWS, missing)
    commands = ["pacman -S --needed " + " ".join(names)] if names else []
    files = _dropped(missing)
    if files:
        commands.append("pacman -U --needed " + MSYS2_FILES % (files[0] if len(files) == 1 else "{%s}" % ",".join(files)))
    return commands


def packages_for(platform, missing):
    """The packages that provide them, in this OS's package manager's names
    (Debian's on Linux), but for those of files_for."""
    return sorted({p for x in missing for p in _pkg_for(platform, x).split()})


def _pkg_for(platform, x):
    """The package that provides a tool or pkg-config module here."""
    if platform == host.WINDOWS:
        return {"gcc": "mingw-w64-x86_64-gcc", "ninja": "mingw-w64-x86_64-ninja",
                "meson": "mingw-w64-x86_64-meson", "pkg-config": "mingw-w64-x86_64-pkgconf",
                "python": "mingw-w64-x86_64-python", "glib-2.0": "",
                "pixman-1": "", "zlib": "mingw-w64-x86_64-zlib",
                "gtk+-3.0": "", "sdl2": "mingw-w64-x86_64-SDL2",
                "distlib": "", "diff": "diffutils",
                "ld.lld": "lld", "llvm-objcopy": "llvm", "elf.h": "msys2-runtime-devel"}.get(x, x)
    if platform == host.MACOS:
        return {"pkg-config": "pkgconf", "python3": "python", "glib-2.0": "glib", "patch": "gpatch",
                "pixman-1": "pixman", "slirp": "libslirp", "clang": "llvm", "ld.lld": "lld", "gmake": "make"}.get(x, x)
    return {"gcc": "build-essential", "make": "build-essential", "ninja": "ninja-build",
            "python3": "python3 python3-venv python3-pip", "glib-2.0": "libglib2.0-dev",
            "pixman-1": "libpixman-1-dev", "zlib": "zlib1g-dev", "slirp": "libslirp-dev", "gtk+-3.0": "libgtk-3-dev libepoxy-dev",
            "libpulse": "libpulse-dev", "aarch64-linux-gnu-gcc": "gcc-aarch64-linux-gnu",
            "arm-linux-gnueabihf-gcc": "gcc-arm-linux-gnueabihf"}.get(x, x)
