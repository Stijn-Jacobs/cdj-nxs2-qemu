# SPDX-License-Identifier: GPL-2.0-or-later
"""The guest's initrd: the player's own initramfs, byte for byte, followed by
the overlay this module writes from the family's overlay.list. The kernel
unpacks concatenated newc archives in order, so the overlay's files win.

Nothing here needs the key: the overlay is rebuilt from the installed
initramfs whenever the family's files, the profile or the stand-in change.
"""

import glob
import io
import os
import shutil
import sys

from . import cpio

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "midi"))
import cdj_actions  # noqa: E402

FAMILIES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "families")
MODS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "mods")
STANDIN_SO = "/usr/lib/cdj/standin.so"
STANDIN_TABLE = "/etc/cdj-standin.tbl"
# The player's keyboard, as linux/standin/kinds/framelink.c plays it.
KEY_TABLE = "/etc/cdj-keys.tbl"
# The boot logo setup took out of the vendor kernel, and the frame of the
# guest's framebuffer the start script shows it in.
BOOT_LOGO_PPM = "bootlogo.ppm"
BOOT_LOGO = "/usr/lib/cdj/bootlogo.fb"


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


def mod_table(model_id):
    """The rows the mods made for this player add to its table: every row of
    each mods/<mod>/<player>/standins.tbl. A row names its mod's knob, and the
    stand-in applies it only while that knob is on, so switching a mod on or
    off needs no new guest image."""
    paths = sorted(glob.glob(os.path.join(MODS, "*", model_id, "standins.tbl")))
    return "".join(" ".join(words) + "\n" for path in paths for words in _words(path))


def boot_logo_frame(ppm, screen):
    """The boot logo, a binary PPM, as one frame of the guest's framebuffer:
    XRGB8888 at the screen's size, black, with the logo at the top left, where
    the vendor kernel draws it."""
    with open(ppm, "rb") as f:
        _, size, _, rgb = f.read().split(b"\n", 3)
    width, height = map(int, size.split())
    screen_w, screen_h = map(int, screen.split("x"))
    frame = bytearray(screen_w * screen_h * 4)
    for y in range(min(height, screen_h)):
        row = rgb[y * width * 3:(y * width + min(width, screen_w)) * 3]
        line, end = y * screen_w * 4, (y * screen_w + len(row) // 3) * 4
        frame[line:end:4] = row[2::3]
        frame[line + 1:end:4] = row[1::3]
        frame[line + 2:end:4] = row[0::3]
    return bytes(frame)


def overlay(m, standin_so, logo=None):
    """overlay.cpio for the profile m, with the stand-in built at standin_so
    and the boot logo at logo, a PPM, when there is one."""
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
    w.file(STANDIN_TABLE, (standin_table(family, m.standins) + mod_table(m.id)).encode("utf-8"), 0o644)
    keys = cdj_actions.key_table(m.id)
    if keys:
        w.file(KEY_TABLE, keys.encode("utf-8"), 0o644)
    if logo:
        w.file(BOOT_LOGO, boot_logo_frame(logo, m.screen), 0o644)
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
    logo = os.path.join(folder, BOOT_LOGO_PPM)
    data = overlay(m, standin_so, logo if os.path.isfile(logo) else None)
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
