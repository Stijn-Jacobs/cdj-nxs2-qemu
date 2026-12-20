#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Copy files into a QEMU tree in one pass, for install_machine.sh.

    sync_files.py <stale-root> < pairs

Each line of stdin is "<source>\\t<destination>". The source is copied with its
CRLF line endings turned into LF (a Windows checkout must build the same bytes),
and only when the content differs: a fresh mtime on a meson.build forces a
reconfigure, and on a source a recompile. Every file under <stale-root> that
is not a destination is then removed as stale (a file deleted from the project,
an old split output).

Doing this in one process matters on Windows, where the shell's per-file
sed/cmp/mv takes minutes for the ~350 files.
"""
import os
import re
import sys


def native(path):
    """An MSYS path (/c/dir) as the Windows path a native Python opens (c:/dir)."""
    m = re.match(r"^/([A-Za-z])/", path)
    if os.name == "nt" and m:
        return m.group(1) + ":" + path[2:]
    return path


def main():
    root = os.path.normpath(native(sys.argv[1]))
    wanted = set()
    changed = 0
    for line in sys.stdin:
        line = line.rstrip("\n")
        if not line:
            continue
        src, dst = (native(p) for p in line.split("\t"))
        dst = os.path.normpath(dst)
        wanted.add(os.path.normcase(dst))
        with open(src, "rb") as f:
            data = f.read().replace(b"\r\n", b"\n")
        try:
            with open(dst, "rb") as f:
                if f.read() == data:
                    continue
        except FileNotFoundError:
            os.makedirs(os.path.dirname(dst), exist_ok=True)
        tmp = dst + ".sync-tmp"
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, dst)
        changed += 1
        print("wrote", dst)
    removed = 0
    for here, _dirs, files in os.walk(root):
        for name in files:
            path = os.path.join(here, name)
            if os.path.normcase(os.path.normpath(path)) not in wanted:
                os.remove(path)
                removed += 1
                print("removed stale", path)
    print("%d files, %d written, %d removed" % (len(wanted), changed, removed))


main()
