#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unpack, repack and check the CDJ-850's C850MAIN.UPD, and the CDJ-350's
C350MAIN.UPD, which has the same container. The player is the one whose
profile title is the file's label; its stock boot region is the boot.bin
its profile pins.

    repack.py unpack <in.UPD> <image.bin>
    repack.py pack   [--version D.DD] <base.UPD> <image.bin> <out.UPD>
    repack.py check  <file.UPD>

What the firmware itself does with the file (hw/cdj/boards/cdj850/board.c
has the flash layout and the bootloader's addresses):

* The updater in MAIN (0x0C08EC44) reads C:/C850MAIN.UPD into a 0xFF-filled
  4 MB buffer and programs flash from it, 64 KB sector by sector, with a
  read-back compare. The service-mode USB update (USB SELECT + RELOOP at
  power-on) writes 0x060000-0x3EFFFF and skips a file whose version at
  0x60010 equals the running one; a second mode the firmware also has
  writes from 0x000000, boot region included. No checksum, label or model
  check -- so `pack` takes everything below the packed MAIN from a base
  file and refuses a base whose boot region is not the shipped one. Bump
  the version (`--version`) or the deck will skip the update.
* The bootloader's second stage (boot.bin 0x10000, run at 0x0DDEFA20) reads
  a BE32 length at flash 0x60020, adds up the bytes 0x60020..0x60024+len and
  compares the low 16 bits with the BE16 that follows the stream. On a match
  it LZSS-decodes exactly len stream bytes to 0x0C000000 and jumps there; on
  a mismatch it boots the recovery image at flash 0x20000 (same format),
  and hangs only if that is bad too.

The image is the decoded MAIN as the bootloader leaves it in SDRAM (the
`unpack` output, 0x38FFE0 bytes for the CDJ-850 v1.13). Setup's longer
main_unpacked.bin (0x39231E) also decodes the trailer and pad after the
stream; those extra bytes are zeros the bootloader never writes and are
dropped here.

`pack` reproduces the shipped file byte for byte when given the shipped
image (lzss_encode.pack_tree is the reference encoder's own search).
Standard library only; nothing here writes outside the named output file.
"""
import hashlib
import os
import re
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(HERE))))
from lzss_decode import unpack as lzss_unpack   # noqa: E402
from lzss_encode import pack_tree               # noqa: E402

LABEL_OFF = 0x60000          # 32-byte label: b"CDJ-850 MAIN" ... b"1.13"
CONTAINER = "cdj850.repack"  # MODEL_CONTAINER of the players that use this file
LABEL_SIZE = 0x20
PACKED_OFF = 0x60020         # BE32 stream length, then the stream
STREAM_OFF = PACKED_OFF + 4
BOOT_END = 0x60000           # boot + recovery + erased: never changed
PAD_LEN = 0x10000            # zeros after the checksum in the shipped file
MAIN_END = 0x200000          # end of the MAIN region in the bootloader's table
                             # and of what make_flash programs
FLASH_WRITE_END = 0x3F0000   # the updater programs 63 x 64 KB from 0
RECOVERY_OFF = 0x20000       # bootloader's fallback image (same format)


def player(upd):
    """The profile of the player whose "<title> MAIN" label `upd` carries,
    or None."""
    from launcher import model
    label = upd[LABEL_OFF:LABEL_OFF + LABEL_SIZE].split(b"\0")[0].decode("latin1")
    for model_id in model.list_models():
        m = model.load(model_id)
        if m.container == CONTAINER and label == m.title + " MAIN":
            return m
    return None


def stock_boot_sha256(m):
    return next(sha for rel, sha in m.expected if rel.endswith("boot.bin"))


def sum16(data):
    """The bootloader's checksum: low 16 bits of the plain byte sum."""
    return sum(data) & 0xFFFF


def read_packed(upd, off=PACKED_OFF):
    """(stream, stored checksum, computed checksum) of the packed image at
    `off` (0x60020 for MAIN, 0x20000 for the recovery image)."""
    if len(upd) < off + 4:
        raise ValueError("file too short for a length field at 0x%x" % off)
    (n,) = struct.unpack_from(">I", upd, off)
    end = off + 4 + n
    if end + 2 > len(upd):
        raise ValueError("stream length 0x%x at 0x%x runs past the file"
                         % (n, off))
    (stored,) = struct.unpack_from(">H", upd, end)
    return upd[off + 4:end], stored, sum16(upd[off:end])


def unpack_main(upd):
    """The SDRAM image the bootloader decodes from this file."""
    stream, _, _ = read_packed(upd)
    return lzss_unpack(stream, 0)


def normalise_image(image, stock_len):
    """Drop the decoder-overrun zeros of setup's longer main_unpacked.bin,
    which runs past the `stock_len` bytes the bootloader decodes."""
    if len(image) > stock_len and not any(image[stock_len:]):
        return image[:stock_len]
    return image


def stock_image_len(base):
    """Length of the image `base` decodes to, None when it holds no stream."""
    try:
        return len(unpack_main(base))
    except ValueError:
        return None


VERSION_OFF = LABEL_OFF + 16   # b"1.13" in a NUL-padded 16-byte field


def set_version(base, version):
    """base with the label's version replaced. The deck skips an update
    whose version matches the running one on the first character and the
    two after the dot (0x0C08EC44), so keep the shipped D.DD shape."""
    if not re.fullmatch(r"[0-9]\.[0-9]{2}", version):
        raise ValueError("version %r is not D.DD (like 1.13)" % version)
    field = version.encode("ascii").ljust(16, b"\0")
    return base[:VERSION_OFF] + field + base[VERSION_OFF + 16:]


def build_upd(base, image, check_boot=True, version=None):
    """A new update file: base's bytes below 0x60020 (boot, recovery,
    label), then length, LZSS stream, checksum and the 64 KB zero pad."""
    if len(base) < PACKED_OFF:
        raise ValueError("base file too short")
    if check_boot:
        m = player(base)
        if m is None:
            raise ValueError("base has no known player label at 0x60000")
        got = hashlib.sha256(base[:0x40000]).hexdigest()
        if got != stock_boot_sha256(m):
            raise ValueError(
                "base boot region is not the shipped %s v%s one (sha256 %s);"
                " the updater reflashes it, refusing" % (m.title, m.fw_version, got))
    if version is not None:
        base = set_version(base, version)
    image = bytes(image)
    stock_len = stock_image_len(base)
    if stock_len is not None:
        image = normalise_image(image, stock_len)
    stream = pack_tree(image)
    packed = struct.pack(">I", len(stream)) + stream
    end = PACKED_OFF + len(packed) + 2
    if end > MAIN_END:
        raise ValueError(
            "packed MAIN ends at 0x%x, past the MAIN region end 0x%x "
            "(%d bytes over)" % (end, MAIN_END, end - MAIN_END))
    out = (base[:PACKED_OFF] + packed + struct.pack(">H", sum16(packed))
           + bytes(PAD_LEN))
    problems = check_upd(out, image=image, check_boot=check_boot)
    if problems:
        raise ValueError("self-check failed: " + "; ".join(problems))
    return out


def check_upd(upd, image=None, check_boot=True):
    """Everything the bootloader and updater would object to, as a list of
    strings (empty = fine)."""
    problems = []
    if len(upd) > 0x400000:
        problems.append("file is %d bytes, over the updater's 4 MB buffer"
                        % len(upd))
    m = player(upd)
    if m is None:
        problems.append("no known player label at 0x60000")
    elif check_boot:
        got = hashlib.sha256(upd[:0x40000]).hexdigest()
        if got != stock_boot_sha256(m):
            problems.append("boot region differs from the shipped one")
    for name, off in (("MAIN", PACKED_OFF), ("recovery", RECOVERY_OFF)):
        try:
            stream, stored, calc = read_packed(upd, off)
        except ValueError as e:
            problems.append("%s: %s" % (name, e))
            continue
        if stored != calc:
            problems.append("%s checksum 0x%04x stored, 0x%04x computed"
                            % (name, stored, calc))
        if name == "MAIN":
            end = off + 4 + len(stream) + 2
            if end > MAIN_END:
                problems.append("packed MAIN ends at 0x%x, past 0x%x"
                                % (end, MAIN_END))
            if image is not None and lzss_unpack(stream, 0) != image:
                problems.append("MAIN does not decode back to the image")
    return problems


# The update container interface the mod tools call (mods/modelfw.container())
# for a player whose profile names this module in MODEL_CONTAINER. The file is
# one section, the whole flash image the updater programs.

LABEL = slice(LABEL_OFF, PACKED_OFF)


def label(section):
    return " ".join(f.decode("latin1") for f in section[LABEL].split(b"\0") if f)


def version(section):
    return section[VERSION_OFF:VERSION_OFF + 16].rstrip(b"\0").decode("latin1")


def identify(data, model_id):
    """(section role, version) when `data` is the update of player `model_id`."""
    if len(data) < PACKED_OFF:
        return None
    m = player(data)
    if m is None or m.id != model_id:
        return None
    return "MAIN", version(data)


def decode(section):
    return unpack_main(section)


def encode(section, image):
    return build_upd(section, image)


def write_flash(flash, image, window_end):
    """flash with `image` packed in place of its MAIN, the way the updater
    would program it: erased from the label to window_end, then written."""
    upd = build_upd(flash, image)
    out = bytearray(flash)
    out[LABEL_OFF:window_end] = b"\xff" * (window_end - LABEL_OFF)
    out[LABEL_OFF:len(upd)] = upd[LABEL_OFF:]
    return bytes(out)


def check_section(i, stock_sec, out_sec, window_end, rep):
    """mods/validate.py's checks of an output section: (output image, stock
    image), or None when the section does not decode."""
    name = "section %d (%s)" % (i + 1, label(out_sec))
    problems = check_upd(out_sec)
    if problems:
        for p in problems:
            rep.fail("%s: %s" % (name, p))
        return None
    rep.ok("%s: boot SHA-256, packed length and sum16 verify" % name)
    if stock_sec is not None:
        if stock_sec[:PACKED_OFF] == out_sec[:PACKED_OFF]:
            rep.ok("%s: bytes 0-%#x (boot, recovery, label) identical" % (name, PACKED_OFF))
        else:
            rep.fail("%s: bytes below %#x differ" % (name, PACKED_OFF))
    stream, _, _ = read_packed(out_sec)
    end = STREAM_OFF + len(stream) + 2
    window_end = window_end or MAIN_END
    if end > window_end:
        rep.fail("%s: packed MAIN ends at %#x, past %#x" % (name, end, window_end))
    else:
        rep.ok("%s: packed MAIN ends at %#x, inside %#x" % (name, end, window_end))
    return unpack_main(out_sec), unpack_main(stock_sec) if stock_sec else None


def _read(path):
    with open(path, "rb") as f:
        return f.read()


def _write(path, data):
    with open(path, "wb") as f:
        f.write(data)


def main(argv):
    if len(argv) < 2 or argv[1] in ("-h", "--help"):
        print(__doc__)
        return 2
    cmd, args = argv[1], argv[2:]
    if cmd == "unpack" and len(args) == 2:
        upd = _read(args[0])
        image = unpack_main(upd)
        _write(args[1], image)
        print("unpacked 0x%x bytes, sha256 %s"
              % (len(image), hashlib.sha256(image).hexdigest()))
        return 0
    version = None
    if cmd == "pack" and len(args) >= 2 and args[0] == "--version":
        version, args = args[1], args[2:]
    if cmd == "pack" and len(args) == 3:
        base, image = _read(args[0]), _read(args[1])
        try:
            out = build_upd(base, image, version=version)
        except ValueError as e:
            print("repack: %s" % e, file=sys.stderr)
            return 1
        _write(args[2], out)
        stream, stored, _ = read_packed(out)
        print("wrote %s: %d bytes, stream 0x%x, checksum 0x%04x, sha256 %s"
              % (args[2], len(out), len(stream), stored,
                 hashlib.sha256(out).hexdigest()))
        return 0
    if cmd == "check" and len(args) == 1:
        upd = _read(args[0])
        problems = check_upd(upd)
        stream, stored, calc = read_packed(upd)
        print("%s: %d bytes, version %r, stream 0x%x, checksum 0x%04x/0x%04x"
              % (args[0], len(upd),
                 upd[LABEL_OFF + 16:LABEL_OFF + 24].rstrip(b"\0").decode(
                     "ascii", "replace"),
                 len(stream), stored, calc))
        for p in problems:
            print("  PROBLEM: %s" % p)
        print("  OK" if not problems else "  NOT OK")
        return 0 if not problems else 1
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
