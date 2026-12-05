# SPDX-License-Identifier: GPL-2.0-or-later
"""The initramfs and the configuration built into a vendor kernel Image: both
are gzip streams inside it, found by what they hold (a config begins
"#\n# Auto", a newc archive "070701"), not by offset."""

import mmap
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
