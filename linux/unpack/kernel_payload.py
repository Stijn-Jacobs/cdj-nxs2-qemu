# SPDX-License-Identifier: GPL-2.0-or-later
"""The initramfs and the configuration built into a vendor kernel Image: both
are gzip streams inside it, found by what they hold (a config begins
"#\n# Auto", a newc archive "070701"), not by offset. And the boot logo built
into a 32-bit vendor kernel, which the unit shows from power-on until its
player draws."""

import mmap
import struct
import zlib

CHUNK = 1 << 20
GZIP = b"\x1f\x8b\x08"
CONFIG = b"#\n# Auto"
CPIO = b"070701"


def _gunzip_to(mm, offset, path):
    d = zlib.decompressobj(31)
    with open(path, "wb") as out:
        while not d.eof:
            data = mm[offset:offset + CHUNK]
            if not data:
                raise ValueError("the gzip stream at 0x%x is truncated" % offset)
            out.write(d.decompress(data))
            offset += len(data) - len(d.unused_data)


def extract(image, config_path, cpio_path):
    """Writes the Image's config and initramfs; returns {path: offset in the
    Image} for the ones found."""
    wanted = {CONFIG: config_path, CPIO: cpio_path}
    found = {}
    with open(image, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as mm:
        off = mm.find(GZIP)
        while off >= 0 and len(found) < len(wanted):
            try:
                head = zlib.decompressobj(31).decompress(mm[off:off + 4096], 16)
            except zlib.error:
                head = b""
            for magic, path in wanted.items():
                if path not in found and head.startswith(magic):
                    _gunzip_to(mm, off, path)
                    found[path] = off
            off = mm.find(GZIP, off + 1)
    return found


def archive(image):
    """(start, end) in the Image (bytes) of what the kernel unpacks as its
    initramfs. The kernel takes the length from the 64-bit number behind it
    (__initramfs_size), and passes over zeros behind the packed archive, so a
    shorter one with zeros up to `end` leaves every other byte as it is."""
    start = image.find(GZIP)
    while start >= 0:
        stream = zlib.decompressobj(31)
        try:
            if stream.decompress(image[start:start + 4096], 16).startswith(CPIO):
                break
        except zlib.error:
            pass
        start = image.find(GZIP, start + 1)
    else:
        raise ValueError("the kernel has no initramfs in it")
    stream, at = zlib.decompressobj(31), start
    while not stream.eof and at < len(image):
        stream.decompress(image[at:at + CHUNK])
        at += CHUNK
    at = min(at, len(image)) - len(stream.unused_data)
    while at < len(image) and not image[at]:
        at += 1
    number = at // 8 * 8
    size = int.from_bytes(image[number:number + 8], "little")
    if not stream.eof or not size or -(-(start + size) // 8) * 8 != number:
        raise ValueError("the kernel does not say the length of its initramfs the way expected")
    return start, start + size


# struct linux_logo of a 32-bit kernel: type, width, height, clutsize, then
# pointers to the colour table and the pixels. The pixels index the table
# from 32, as the kernel's pnmtologo writes them.
LOGO = struct.Struct("<IIIIII")
LOGO_CLUT224 = 3
LOGO_INDEX0 = 32
UIMAGE_HEADER = 64
# The kernel is linked to run at PAGE_OFFSET + 0x8000; PAGE_OFFSET is a
# multiple of 256 MB.
TEXT_OFFSET = 0x8000


def boot_logo(uimage):
    """The boot logo built into a 32-bit ARM vendor kernel (a uImage holding a
    gzip-compressed zImage): (width, height, RGB bytes) of the largest
    224-colour logo in it, or None."""
    zimage = uimage[UIMAGE_HEADER:]
    vmlinux = zlib.decompressobj(31).decompress(zimage[zimage.find(GZIP):])
    found = None
    for off in range(0, len(vmlinux) - LOGO.size + 1, 4):
        kind, width, height, colours, clut, pixels = LOGO.unpack_from(vmlinux, off)
        if kind != LOGO_CLUT224 or not 0 < colours <= 224 or not 0 < width <= 4096 or not 0 < height <= 4096:
            continue
        base = (clut & 0xF0000000) + TEXT_OFFSET
        clut, pixels = clut - base, pixels - base
        if not (0 <= clut and 0 <= pixels and pixels + width * height <= len(vmlinux)):
            continue
        index = vmlinux[pixels:pixels + width * height]
        if min(index) < LOGO_INDEX0 or max(index) >= LOGO_INDEX0 + colours:
            continue
        if not found or width * height > found[0] * found[1]:
            table = vmlinux[clut:clut + 3 * colours]
            rgb = b"".join(table[3 * (i - LOGO_INDEX0):3 * (i - LOGO_INDEX0) + 3] for i in index)
            found = (width, height, rgb)
    return found
