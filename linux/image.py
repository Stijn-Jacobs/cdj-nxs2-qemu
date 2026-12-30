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
import posixpath
import shutil
import sys

from . import cpio, sites

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "midi"))
import cdj_actions  # noqa: E402

FAMILIES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "families")
MODS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "mods")
PROGRAM_START = os.path.join(os.path.dirname(os.path.abspath(__file__)), "program.start")
STANDIN_SO = "/usr/lib/cdj/standin.so"
STANDIN_TABLE = "/etc/cdj-standin.tbl"
# The player's keyboard, as linux/standin/kinds/framelink.c plays it.
KEY_TABLE = "/etc/cdj-keys.tbl"
# The boot logo setup took out of the vendor kernel, and the frame of the
# guest's framebuffer the guest shows while the player starts: that logo, or
# the player's loading screen when its update has none.
BOOT_LOGO_PPM = "bootlogo.ppm"
BOOT_LOGO = "/usr/lib/cdj/bootlogo.fb"
# The update's cabinet image, unpacked (CDJ_CABINET): the unit keeps it in its
# settings, where the family's start script copies it from here.
CABINET = "/usr/lib/cdj/cabinet"
# X's mode line for the panel (after its name) of the players that name none:
# CVT timings for 1280x800 at 60 Hz.
PANEL_MODELINE = "83.50 1280 1352 1480 1680 800 803 809 831 -hsync +vsync"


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
    return "".join(" ".join(words) + "\n" for rows in mod_rows(model_id).values() for words in rows)


def mod_rows(model_id):
    """{mod: the rows, split into words, of its standins.tbl for this player}."""
    paths = sorted(glob.glob(os.path.join(MODS, "*", model_id, "standins.tbl")))
    return {os.path.basename(os.path.dirname(os.path.dirname(path))): list(_words(path)) for path in paths}


def shipped_libraries(model_id):
    """[(mod, knob, path)] of the mods' libraries for this player, ready made
    (mods/<mod>/<player>/preload.so)."""
    found = []
    for path in sorted(glob.glob(os.path.join(MODS, "*", model_id, "preload.so"))):
        folder = os.path.dirname(os.path.dirname(path))
        found += [(os.path.basename(folder), words[0][len("MOD_ENV="):].split("+")[0], path)
                  for words in _words(os.path.join(folder, "mod.conf")) if words[0].startswith("MOD_ENV=")]
    return found


def library_name(program, knob):
    """Where a mod's library is, beside the player's program."""
    return "%s.%s.so" % (program, knob)


def guard(m, program):
    """(name, content) of the script that starts the program with the mods'
    libraries: an update with one has it, and so has a guest with one on. The
    player's settings are in a folder beside the one with its program."""
    with open(PROGRAM_START, "rb") as f:
        return program + ".start", f.read().replace(
            b"=/root/settings", b"=%s/settings" % posixpath.dirname(posixpath.dirname(m.player.split()[0])).encode())


def with_libraries(m, on, initramfs):
    """[(path, content)] of what an update with the libraries of the mods in
    `on`, a set of knobs, has beside the player's program and this one has not."""
    program, found = m.player.split()[0], []
    for _mod, knob, path in shipped_libraries(m.id):
        name = library_name(program, knob)
        if knob in on and cpio.member(initramfs, name) is None:
            with open(path, "rb") as f:
                found.append((name, f.read()))
    return found and [guard(m, program)] + found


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


# 5x7 capitals, digits and the marks of the players' names, for the loading
# screen of a player whose update carries no boot logo.
GLYPHS = {ch: rows.split() for ch, rows in {
    "A": ".###. #...# #...# ##### #...# #...# #...#", "B": "####. #...# #...# ####. #...# #...# ####.",
    "C": ".###. #...# #.... #.... #.... #...# .###.", "D": "####. #...# #...# #...# #...# #...# ####.",
    "E": "##### #.... #.... ####. #.... #.... #####", "F": "##### #.... #.... ####. #.... #.... #....",
    "G": ".###. #...# #.... #.### #...# #...# .####", "H": "#...# #...# #...# ##### #...# #...# #...#",
    "I": ".###. ..#.. ..#.. ..#.. ..#.. ..#.. .###.", "J": "..### ...#. ...#. ...#. ...#. #..#. .##..",
    "K": "#...# #..#. #.#.. ##... #.#.. #..#. #...#", "L": "#.... #.... #.... #.... #.... #.... #####",
    "M": "#...# ##.## #.#.# #.#.# #...# #...# #...#", "N": "#...# #...# ##..# #.#.# #..## #...# #...#",
    "O": ".###. #...# #...# #...# #...# #...# .###.", "P": "####. #...# #...# ####. #.... #.... #....",
    "Q": ".###. #...# #...# #...# #.#.# #..#. .##.#", "R": "####. #...# #...# ####. #.#.. #..#. #...#",
    "S": ".#### #.... #.... .###. ....# ....# ####.", "T": "##### ..#.. ..#.. ..#.. ..#.. ..#.. ..#..",
    "U": "#...# #...# #...# #...# #...# #...# .###.", "V": "#...# #...# #...# #...# #...# .#.#. ..#..",
    "W": "#...# #...# #...# #.#.# #.#.# #.#.# .#.#.", "X": "#...# #...# .#.#. ..#.. .#.#. #...# #...#",
    "Y": "#...# #...# .#.#. ..#.. ..#.. ..#.. ..#..", "Z": "##### ....# ...#. ..#.. .#... #.... #####",
    "0": ".###. #...# #..## #.#.# ##..# #...# .###.", "1": "..#.. .##.. ..#.. ..#.. ..#.. ..#.. .###.",
    "2": ".###. #...# ....# ...#. ..#.. .#... #####", "3": "##### ...#. ..#.. ...#. ....# #...# .###.",
    "4": "...#. ..##. .#.#. #..#. ##### ...#. ...#.", "5": "##### #.... ####. ....# ....# #...# .###.",
    "6": "..##. .#... #.... ####. #...# #...# .###.", "7": "##### ....# ...#. ..#.. .#... .#... .#...",
    "8": ".###. #...# #...# .###. #...# #...# .###.", "9": ".###. #...# #...# .#### ....# ...#. .##..",
    "-": "..... ..... ..... ##### ..... ..... .....", ".": "..... ..... ..... ..... ..... .##.. .##..",
    " ": "..... ..... ..... ..... ..... ..... .....",
}.items()}
LOADING_BACK = (16, 16, 18)
LOADING_TITLE = (210, 212, 216)
LOADING_LINE = (120, 122, 128)


def title_frame(title, screen):
    """The loading screen of a player with no boot logo, as one frame of the
    guest's framebuffer (XRGB8888 at the screen's size): its name, and under
    it that it is starting, on a dark screen."""
    screen_w, screen_h = map(int, screen.split("x"))
    frame = bytearray(bytes(LOADING_BACK[::-1]) + b"\0") * (screen_w * screen_h)

    def text(line, scale, top, colour):
        pixel = bytes(colour[::-1]) + b"\0"
        left = (screen_w - (6 * len(line) - 1) * scale) // 2
        for i, ch in enumerate(line):
            for y, row in enumerate(GLYPHS[ch]):
                for x, dot in enumerate(row):
                    if dot == "#":
                        for dy in range(scale):
                            at = ((top + y * scale + dy) * screen_w + left + (6 * i + x) * scale) * 4
                            frame[at:at + 4 * scale] = pixel * scale
    title_scale = max(2, min(screen_w // (6 * len(title) * 2), screen_h // 50))
    line_scale = max(1, title_scale // 3)
    top = (screen_h - 7 * title_scale - 12 * line_scale) // 2
    text(title, title_scale, top, LOADING_TITLE)
    text("STARTING...", line_scale, top + 7 * title_scale + 5 * line_scale, LOADING_LINE)
    return bytes(frame)


def overlay(m, standin_so, logo=None, player=None, cabinet=None, beside=()):
    """overlay.cpio for the profile m, with the stand-in built at standin_so,
    the boot logo at logo, a PPM, when there is one, else its loading screen,
    the patch rows placed in player, the player's ELF file, the folder
    cabinet, when there is one, and the programs [(path, content)] of beside."""
    family = family_dir(m.linux_family)
    storage_fs, storage_mount = m.storage
    subs = {"@PLAYER@": m.player, "@PLAYER_UNIT@": m.player_unit, "@USB_SLOTS@": " ".join(sum(m.usb, ())),
            "@STORAGE_FS@": storage_fs, "@STORAGE_MOUNT@": storage_mount, "@DIRS@": " ".join(m.dirs),
            "@BOARD_REVISION@": m.board_revision, "@SCREEN@": m.screen,
            "@MODELINE@": m.modeline or PANEL_MODELINE}

    def fill(text):
        for k, v in subs.items():
            text = text.replace(k, v)
        return text

    def overlay_file(name):
        with open(os.path.join(family, "overlay", name), encoding="utf-8") as f:
            return fill(f.read()).encode("utf-8")

    out = io.BytesIO()
    w = cpio.Writer(out)
    for words in _words(os.path.join(family, "overlay.list")):
        kind, path = words[0], fill(words[1])
        if kind == "dir":
            w.dir(path, int(words[2], 8))
        elif kind == "file":
            w.file(path, overlay_file(words[2]), int(words[3], 8))
        elif kind == "slink":
            w.symlink(path, words[2])
        else:
            raise ValueError("%s/overlay.list: unknown entry '%s'" % (family, kind))
    for name, path in m.files:
        w.dir(posixpath.dirname(path), 0o755)
        w.file(path, overlay_file(name), 0o644)
    table = sites.place(standin_table(family, m.standins) + mod_table(m.id), player)
    w.file(STANDIN_TABLE, table.encode("utf-8"), 0o644)
    keys = cdj_actions.key_table(m.id)
    if keys:
        w.file(KEY_TABLE, keys.encode("utf-8"), 0o644)
    w.file(BOOT_LOGO, boot_logo_frame(logo, m.screen) if logo else title_frame(m.title, m.screen), 0o644)
    with open(standin_so, "rb") as f:
        w.file(STANDIN_SO, f.read(), 0o755)
    for path, content in beside:
        w.file(path, content, 0o755)
    if cabinet:
        for top, _, names in sorted(os.walk(cabinet)):
            rel = os.path.relpath(top, cabinet)
            at = CABINET if rel == "." else posixpath.join(CABINET, rel.replace(os.sep, "/"))
            w.dir(at, 0o755)
            for name in sorted(names):
                with open(os.path.join(top, name), "rb") as f:
                    w.file(posixpath.join(at, name), f.read(), 0o644)
    w.close()
    return out.getvalue()


def guest_initrd(m, folder, standin_so, cabinet=None, on=()):
    """<folder>/guest-initrd.cpio: <folder>/initramfs.cpio and the overlay,
    with the libraries of the mods whose knobs are in `on`.
    Rewritten only when the overlay differs from the one it was built with,
    or the initramfs is newer."""
    initramfs = os.path.join(folder, "initramfs.cpio")
    overlay_path = os.path.join(folder, "overlay.cpio")
    initrd = os.path.join(folder, "guest-initrd.cpio")
    logo = os.path.join(folder, BOOT_LOGO_PPM)
    player = cpio.member(initramfs, m.player.split()[0])  # the profile names it with its arguments
    data = overlay(m, standin_so, logo if os.path.isfile(logo) else None, player, cabinet,
                   with_libraries(m, on, initramfs))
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
