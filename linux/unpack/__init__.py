# SPDX-License-Identifier: GPL-2.0-or-later
"""Container plug-ins: one module per update format, named by a profile's
MODEL_CONTAINER. Each has open_image(f, keyfile), which checks the key against
the update and returns the decrypted image as a seekable file. Sectors are
decrypted as they are read, so no decrypted copy of the whole update is ever
written.

No key ships with any of them: the player holds it, and the user passes the
file. The key stays in memory and is never printed or written.
"""

import importlib
import io
import os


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


def open_image(container, f, keyfile):
    """The decrypted image of update file f (opened binary) in the format
    `container` names. Raises KeyMismatch when keyfile does not open it."""
    module = importlib.import_module("." + container, __name__)
    return io.BufferedReader(module.open_image(f, keyfile), 1 << 20)
