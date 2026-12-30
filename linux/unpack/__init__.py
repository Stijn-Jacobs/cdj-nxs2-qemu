# SPDX-License-Identifier: GPL-2.0-or-later
"""Container plug-ins: one module per update format, named by a profile's
MODEL_CONTAINER. Each has open_image(f, keyfile), which checks the key against
the update and returns the decrypted image as a seekable file. Sectors are
decrypted as they are read, so no decrypted copy of the whole update is ever
written.

No key ships with any of them: the player holds it, and the user passes the
file. The key stays in memory and is never printed or written.
"""

import io
import os
import struct
import zlib

from firmware import containers


class KeyMismatch(Exception):
    pass


class SectorImage(io.RawIOBase):
    """The decrypted image: `size` bytes from offset `start` of the update
    file f, in units of `sector` bytes, each decrypted by decrypt(data,
    first_sector_number)."""

    def __init__(self, f, start, size, sector, decrypt):
        self.f, self.start, self.size, self.sector, self.decrypt = f, start, size, sector, decrypt
        self.pos = 0

    def readable(self):
        return True

    def seekable(self):
        return True

    def tell(self):
        return self.pos

    def seek(self, offset, whence=os.SEEK_SET):
        self.pos = {os.SEEK_SET: 0, os.SEEK_CUR: self.pos, os.SEEK_END: self.size}[whence] + offset
        return self.pos

    def readinto(self, buf):
        n = min(len(buf), self.size - self.pos)
        if n <= 0:
            return 0
        first = self.pos // self.sector
        last = -(-(self.pos + n) // self.sector)
        self.f.seek(self.start + first * self.sector)
        data = self.decrypt(self.f.read((last - first) * self.sector), first)
        skip = self.pos - first * self.sector
        buf[:n] = data[skip:skip + n]
        self.pos += n
        return n


def version(update, sector=512):
    """The version in the trailer behind the last whole sector of `update`
    (bytes); ValueError when it has none or its CRC-32 does not fit."""
    body = len(update) // sector * sector
    trailer = update[body:]
    if len(trailer) < 6 or trailer[-5]:
        raise ValueError("it has no trailer with a version")
    if struct.unpack("<I", trailer[-4:])[0] != zlib.crc32(update[:body]):
        raise ValueError("its CRC-32 does not fit: the file is damaged or was changed")
    return trailer[:-5].decode("ascii", "replace")[-4:]


def write_back(update, image, start, decrypt, encrypt, sector=512):
    """`update` (bytes) with the image from `start` on replaced by `image`, of
    any size. Only the sectors that changed are encrypted again, by
    encrypt(data, first_sector_number); the others keep their bytes, and the
    trailer its text."""
    body = len(update) // sector * sector
    if len(image) % sector:
        raise ValueError("the image is %d bytes, not whole sectors" % len(image))
    before = decrypt(update[start:body], 0)
    out = bytearray(update[:start] + update[start:body].ljust(len(image), b"\0")[:len(image)] + update[body:])
    for off in range(0, len(image), sector):
        data = image[off:off + sector]
        if data != before[off:off + sector]:
            out[start + off:start + off + sector] = encrypt(data, off // sector)
    out[-4:] = struct.pack("<I", zlib.crc32(out[:start + len(image)]))
    return bytes(out)


def open_image(container, f, keyfile):
    """The decrypted image of update file f (opened binary) in the format
    `container` names. Raises KeyMismatch when keyfile does not open it."""
    module = containers.module(container)
    return io.BufferedReader(module.open_image(f, keyfile), 1 << 20)
