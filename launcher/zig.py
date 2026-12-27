# SPDX-License-Identifier: GPL-2.0-or-later
"""Fetching zig (ziglang.org, MIT), the C compiler the Linux players' stand-in
is built with, and the packaged program's run-time JIT compiler. Installed into
this project's own tools/zig/ from ziglang.org's release for this OS and CPU,
checked against the SHA-256 in ziglang.org's download index. MSYS2 has no zig
package, and pip's ziglang has no wheel for MSYS2's Python.
"""

import json
import os
import platform
import shutil
import urllib.error

from . import baken, host
from .layout import shown_path

VERSION = "0.16.0"
INDEX = "https://ziglang.org/download/index.json"


def target():
    """ziglang.org's name for this OS and CPU, as in x86_64-windows."""
    # An MSYS2 login shell drops PROCESSOR_ARCHITECTURE, which is where
    # Windows' platform.machine() looks; there is no arm64 Windows build.
    machine = platform.machine().lower() or "amd64"
    arch = {"amd64": "x86_64", "x86_64": "x86_64", "arm64": "aarch64", "aarch64": "aarch64"}[machine]
    return "%s-%s" % (arch, {host.WINDOWS: "windows", host.MACOS: "macos", host.LINUX: "linux"}[host.kind()])


def _install_dir(lay):
    return os.path.join(lay.tools, "zig")


def find(lay):
    """A zig on PATH, else this project's own copy."""
    own = os.path.join(_install_dir(lay), "zig" + host.exe_suffix())
    return shutil.which("zig") or (own if os.path.isfile(own) else None)


def fetch(con, lay):
    """Download and verify zig VERSION into lay.tools/zig/. Returns the
    binary's path, or None (the reason is already printed with con.warn)."""
    try:
        entry = json.loads(baken.get(INDEX, 20))[VERSION][target()]
    except (urllib.error.URLError, OSError, ValueError, KeyError) as e:
        con.warn("no zig %s for %s from %s: %s" % (VERSION, target(), INDEX, e))
        return None
    install_dir = _install_dir(lay)
    shutil.rmtree(install_dir, ignore_errors=True)
    if not baken.download(con, entry["tarball"], entry["shasum"], lay.tools):
        return None
    top = os.path.basename(entry["tarball"]).replace(".zip", "").split(".tar")[0]
    os.replace(os.path.join(lay.tools, top), install_dir)
    binary = os.path.join(install_dir, "zig" + host.exe_suffix())
    con.good("zig %s -> %s" % (VERSION, shown_path(lay, binary)))
    return binary


def ensure(con, lay):
    """A usable zig, fetching it if needed; None (with the reason already
    printed) when the download failed."""
    p = find(lay)
    if p:
        return p
    if con.dry:
        con.would("download zig %s from ziglang.org into %s" % (VERSION, shown_path(lay, _install_dir(lay))))
        return None
    p = fetch(con, lay)
    if not p:
        con.warn("no zig for the stand-in: install zig %s from ziglang.org/download on PATH" % VERSION)
    return p
