# SPDX-License-Identifier: GPL-2.0-or-later
"""The update container of the players whose update is the flash image itself:
the CDJ-850's C850MAIN.UPD and the CDJ-350's C350MAIN.UPD. The mod tools read
and write it through mods/modelfw.container() (MODEL_CONTAINER=flat_update).
The player is the one whose profile title is the file's label; its stock boot
region is the one MODEL_BOOT_SHA256 pins.

What the firmware itself does with the file (hw/cdj/boards/cdj850/board.c
has the flash layout and the bootloader's addresses):

* The updater in MAIN (0x0C08EC44) reads C:/C850MAIN.UPD into a 0xFF-filled
  4 MB buffer and programs flash from it, 64 KB sector by sector, with a
  read-back compare. The service-mode USB update (USB SELECT + RELOOP at
  power-on) writes 0x060000-0x3EFFFF and skips a file whose version at
  0x60010 equals the running one; a second mode the firmware also has
  writes from 0x000000, boot region included. No checksum, label or model
  check -- so a new file takes everything below the packed MAIN from its
  base and a base whose boot region is not the shipped one is refused. Bump
  the version (patch_update.py --version) or the deck will skip the update.
* The bootloader's second stage (flash 0x10000, run at 0x0DDEFA20) reads a
  BE32 length at flash 0x60020, adds up the bytes 0x60020..0x60024+len and
  compares the low 16 bits with the BE16 that follows the stream: the packed
  MAIN of main_encode.py in big-endian. On a match it LZSS-decodes exactly
  len stream bytes to 0x0C000000 and jumps there; on a mismatch it boots the
  recovery image at flash 0x20000 (same format), and hangs only if that is
  bad too.

The image is the decoded MAIN as the bootloader leaves it in SDRAM, 0x38FFE0
bytes for the CDJ-850 v1.13. Encoding it with lzss_encode.pack_tree, the
reference encoder's own search, reproduces the shipped file byte for byte.
"""
import hashlib
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
from lzss_encode import pack_tree               # noqa: E402
from main_decode import decode_image            # noqa: E402
from main_encode import encode_image            # noqa: E402

CONTAINER = "flat_update"    # MODEL_CONTAINER of the players that use this file
LABEL_OFF = 0x60000          # b"CDJ-850 MAIN", NUL-padded to 16 bytes
VERSION_OFF = 0x60010        # b"1.13", NUL-padded to 16 bytes
PACKED_OFF = 0x60020         # BE32 stream length, then the stream
BOOT_LEN = 0x40000           # bootloader, the region MODEL_BOOT_SHA256 pins
RECOVERY_OFF = 0x20000       # the bootloader's fallback image (same format)
PAD_LEN = 0x10000            # zeros after the checksum in the shipped file
MAIN_END = 0x200000          # end of the MAIN region in the bootloader's table
                             # and of what make_flash programs
LABEL = slice(LABEL_OFF, VERSION_OFF)


def player(upd):
    """The profile of the player whose "<title> MAIN" label `upd` carries,
    or None."""
    from launcher import model
    name = upd[LABEL].split(b"\0")[0].decode("latin1")
    for model_id in model.list_models():
        m = model.load(model_id)
        if m.container == CONTAINER and name == m.title + " MAIN":
            return m
    return None


def boot_is_stock(upd, m):
    return hashlib.sha256(upd[:BOOT_LEN]).hexdigest() == m.boot_sha256


def packed_problem(upd, off):
    """Why the packed image at `off` would not boot, or None."""
    n = int.from_bytes(upd[off:off + 4], "big")
    end = off + 4 + n
    if end + 2 > len(upd):
        return "stream length 0x%x at 0x%x runs past the file" % (n, off)
    stored = int.from_bytes(upd[end:end + 2], "big")
    calc = sum(upd[off:end]) & 0xFFFF
    if stored != calc:
        return "checksum 0x%04x stored, 0x%04x computed" % (stored, calc)
    return None


def packed_end(upd):
    return PACKED_OFF + 4 + int.from_bytes(upd[PACKED_OFF:PACKED_OFF + 4], "big") + 2


def set_version(base, version):
    """base with the label's version replaced. The deck skips an update
    whose version matches the running one on the first character and the
    two after the dot (0x0C08EC44), so keep the shipped D.DD shape."""
    if not re.fullmatch(r"[0-9]\.[0-9]{2}", version):
        raise ValueError("version %r is not D.DD (like 1.13)" % version)
    return base[:VERSION_OFF] + version.encode("ascii").ljust(16, b"\0") + base[PACKED_OFF:]


def check(upd, image=None):
    """Everything the bootloader and updater would object to, as a list of
    strings (empty = fine)."""
    problems = []
    if len(upd) > 0x400000:
        problems.append("file is %d bytes, over the updater's 4 MB buffer" % len(upd))
    m = player(upd)
    if m is None:
        problems.append("no known player label at 0x%x" % LABEL_OFF)
    elif not boot_is_stock(upd, m):
        problems.append("boot region differs from the shipped one")
    main_problem = packed_problem(upd, PACKED_OFF)
    for name, problem in (("MAIN", main_problem), ("recovery", packed_problem(upd, RECOVERY_OFF))):
        if problem:
            problems.append("%s: %s" % (name, problem))
    if main_problem is None:
        if packed_end(upd) > MAIN_END:
            problems.append("packed MAIN ends at 0x%x, past 0x%x" % (packed_end(upd), MAIN_END))
        if image is not None and decode(upd) != image:
            problems.append("MAIN does not decode back to the image")
    return problems


# The container interface of mods/modelfw.container(). The file is one
# section, the whole flash image the updater programs.

def label(section):
    return " ".join(f.decode("latin1") for f in section[LABEL_OFF:PACKED_OFF].split(b"\0") if f)


def version(section):
    return section[VERSION_OFF:PACKED_OFF].rstrip(b"\0").decode("latin1")


def identify(data, model_id):
    """(section role, version) when `data` is the update of player `model_id`."""
    if len(data) < PACKED_OFF:
        return None
    m = player(data)
    if m is None or m.id != model_id:
        return None
    return "MAIN", version(data)


def decode(section):
    return decode_image(section, PACKED_OFF, ">")[1]


def encode(section, image):
    """A new file from `section`: its bytes below 0x60020 (boot, recovery,
    label), then the packed `image` and the 64 KB zero pad."""
    m = player(section)
    if m is None:
        raise ValueError("base has no known player label at 0x%x" % LABEL_OFF)
    if not boot_is_stock(section, m):
        raise ValueError("base boot region is not the shipped %s v%s one; the updater "
                         "reflashes it, refusing" % (m.title, m.fw_version))
    packed = encode_image(bytes(image), ">", pack_tree)
    if PACKED_OFF + len(packed) > MAIN_END:
        raise ValueError("packed MAIN ends at 0x%x, past the MAIN region end 0x%x"
                         % (PACKED_OFF + len(packed), MAIN_END))
    out = section[:PACKED_OFF] + packed + bytes(PAD_LEN)
    problems = check(out, image)
    if problems:
        raise ValueError("self-check failed: " + "; ".join(problems))
    return out


def write_flash(flash, image, window_end):
    """flash with `image` packed in place of its MAIN, the way the updater
    would program it: erased from the label to window_end, then written."""
    upd = encode(flash, image)
    out = bytearray(flash)
    out[LABEL_OFF:window_end] = b"\xff" * (window_end - LABEL_OFF)
    out[LABEL_OFF:len(upd)] = upd[LABEL_OFF:]
    return bytes(out)


def check_section(i, stock_sec, out_sec, window_end, rep):
    """mods/validate.py's checks of an output section: (output image, stock
    image), or None when the section does not decode."""
    name = "section %d (%s)" % (i + 1, label(out_sec))
    problems = check(out_sec)
    if problems:
        for p in problems:
            rep.fail("%s: %s" % (name, p))
        return None
    rep.ok("%s: boot SHA-256, packed length and sum16 verify" % name)
    if stock_sec is not None:
        if stock_sec[:VERSION_OFF] == out_sec[:VERSION_OFF]:
            rep.ok("%s: bytes 0-%#x (boot, recovery, label) identical" % (name, VERSION_OFF))
        else:
            rep.fail("%s: bytes below %#x differ" % (name, VERSION_OFF))
        if version(stock_sec) != version(out_sec):
            rep.note("%s: version %s -> %s" % (name, version(stock_sec), version(out_sec)))
    end = packed_end(out_sec)
    window_end = window_end or MAIN_END
    if end > window_end:
        rep.fail("%s: packed MAIN ends at %#x, past %#x" % (name, end, window_end))
    else:
        rep.ok("%s: packed MAIN ends at %#x, inside %#x" % (name, end, window_end))
    return decode(out_sec), decode(stock_sec) if stock_sec else None
