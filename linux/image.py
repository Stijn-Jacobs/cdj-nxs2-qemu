# SPDX-License-Identifier: GPL-2.0-or-later
"""The guest's initrd: the player's own initramfs, byte for byte, followed by
the overlay this module writes from the family's overlay.list. The kernel
unpacks concatenated newc archives in order, so the overlay's files win.

Nothing here needs the key: the overlay is rebuilt from the installed
initramfs whenever the family's files, the profile or the stand-in change.
"""

import io
import os
import shutil

from . import cpio

FAMILIES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "families")
STANDIN_SO = "/usr/lib/cdj/standin.so"
STANDIN_TABLE = "/etc/cdj-standin.tbl"


def family_dir(name):
    return os.path.join(FAMILIES, name)


def _words(path):
    """The lines of a family file, split into words, without comments."""
    with open(path, encoding="utf-8") as f:
        for line in f:
            words = line.split("#", 1)[0].split()
            if words:
                yield words


def frame_hex(path):
    """A frames/*.hex file as one string of hex digits."""
    return "".join("".join(words) for words in _words(path))


def standin_table(family, names):
    """The rows of the family's standins.tbl that `names` pick, as the
    stand-in reads them: every idle= frame file replaced by its bytes."""
    rows, picked = [], set()
    for words in _words(os.path.join(family, "standins.tbl")):
        if words[0] not in names:
            continue
        picked.add(words[0])
        rows.append(" ".join("idle=" + frame_hex(os.path.join(family, w[len("idle="):]))
                             if w.startswith("idle=") else w for w in words))
    unknown = [n for n in names if n not in picked]
    if unknown:
        raise ValueError("%s/standins.tbl has no row named %s" % (family, ", ".join(unknown)))
    return "".join(row + "\n" for row in rows)


def overlay(m, standin_so):
    """overlay.cpio for the profile m, with the stand-in built at standin_so."""
    family = family_dir(m.linux_family)
    usb_name, usb_mount = m.usb
    subs = {"@PLAYER@": m.player, "@PLAYER_UNIT@": m.player_unit, "@USB_NAME@": usb_name, "@USB_MOUNT@": usb_mount,
            "@BOARD_REVISION@": m.board_revision}

    def fill(text):
        for k, v in subs.items():
            text = text.replace(k, v)
        return text

    out = io.BytesIO()
    w = cpio.Writer(out)
    for words in _words(os.path.join(family, "overlay.list")):
        kind, path = words[0], fill(words[1])
        if kind == "dir":
            w.dir(path, int(words[2], 8))
        elif kind == "file":
            with open(os.path.join(family, "overlay", words[2]), encoding="utf-8") as f:
                w.file(path, fill(f.read()).encode("utf-8"), int(words[3], 8))
        elif kind == "slink":
            w.symlink(path, words[2])
        else:
            raise ValueError("%s/overlay.list: unknown entry '%s'" % (family, kind))
    w.file(STANDIN_TABLE, standin_table(family, m.standins).encode("utf-8"), 0o644)
    with open(standin_so, "rb") as f:
        w.file(STANDIN_SO, f.read(), 0o755)
    w.close()
    return out.getvalue()


def guest_initrd(m, folder, standin_so):
    """<folder>/guest-initrd.cpio: <folder>/initramfs.cpio and the overlay.
    Rewritten only when the overlay differs from the one it was built with,
    or the initramfs is newer."""
    initramfs = os.path.join(folder, "initramfs.cpio")
    overlay_path = os.path.join(folder, "overlay.cpio")
    initrd = os.path.join(folder, "guest-initrd.cpio")
    data = overlay(m, standin_so)
    try:
        with open(overlay_path, "rb") as f:
            same = f.read() == data
        same = same and os.path.getmtime(initrd) >= os.path.getmtime(initramfs)
    except OSError:
        same = False
    if same:
        return initrd
    with open(overlay_path, "wb") as f:
        f.write(data)
    with open(initrd, "wb") as out, open(initramfs, "rb") as src:
        shutil.copyfileobj(src, out, 1 << 22)
        out.write(data)
    return initrd
