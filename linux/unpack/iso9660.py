# SPDX-License-Identifier: GPL-2.0-or-later
"""The files of an ISO 9660 image, read from a seekable file, and the image
with one of them replaced."""

import io
import struct

BLOCK = 2048


def files(iso):
    """(path, offset, size) of every file, by its Joliet name if the image has
    one, by its ISO 9660 name otherwise."""
    root, joliet = None, False
    block = 16
    while True:
        iso.seek(block * BLOCK)
        vd = iso.read(BLOCK)
        if vd[1:6] != b"CD001" or vd[0] == 255:
            break
        if vd[0] == 1 and root is None:
            root = vd[156:190]
        elif vd[0] == 2 and vd[88:90] == b"%/" and vd[90:91] in b"@CE":
            root, joliet = vd[156:190], True
        block += 1
    if root is None:
        raise ValueError("no ISO 9660 volume descriptor")

    def walk(record, prefix):
        extent, size = struct.unpack("<I", record[2:6])[0], struct.unpack("<I", record[10:14])[0]
        iso.seek(extent * BLOCK)
        data = iso.read(size)
        pos = 0
        while pos < len(data):
            n = data[pos]
            if n == 0:
                pos = (pos // BLOCK + 1) * BLOCK
                continue
            rec = data[pos:pos + n]
            pos += n
            name = rec[33:33 + rec[32]]
            if name in (b"\0", b"\1"):
                continue
            path = prefix + name.decode("utf-16-be" if joliet else "ascii").split(";")[0]
            if rec[25] & 2:
                yield from walk(rec, path + "/")
            else:
                yield path, struct.unpack("<I", rec[2:6])[0] * BLOCK, struct.unpack("<I", rec[10:14])[0]

    yield from walk(root, "")


def room(size):
    """The bytes a file of `size` has to itself in the image."""
    return -(-size // BLOCK) * BLOCK


def replace(image, path, data):
    """`image` (bytes) with the file `path` holding `data`, in the place it had.
    Its size, in both byte orders, is in every directory record of the file: an
    image with Joliet names has one record in each of its two trees."""
    extent, size = next((offset, size) for name, offset, size in files(io.BytesIO(image)) if name == path)
    if len(data) > room(size):
        raise ValueError("%s: %d bytes for a place of %d" % (path, len(data), room(size)))
    if any(image[extent + size:extent + room(size)]):
        raise ValueError("there is something behind %s: this image was changed by somebody else" % path)
    out = bytearray(image)
    out[extent:extent + room(size)] = data.ljust(room(size), b"\0")

    def both(n):
        return struct.pack("<I", n) + struct.pack(">I", n)
    record, at = both(extent // BLOCK) + both(size), -1
    while (at := image.find(record, at + 1)) >= 0:
        out[at + 8:at + 16] = both(len(data))
    return bytes(out)


class Member:
    """One file of the image as a readable file of its own, seekable so that
    an image inside the image can be read the same way."""

    def __init__(self, iso, offset, size):
        self.iso, self.offset, self.size, self.pos = iso, offset, size, 0

    def seek(self, pos):
        self.pos = pos

    def tell(self):
        return self.pos

    def read(self, n=-1):
        n = self.size - self.pos if n < 0 else min(n, self.size - self.pos)
        self.iso.seek(self.offset + self.pos)
        data = self.iso.read(n)
        self.pos += len(data)
        return data


def member(iso, path):
    for name, offset, size in files(iso):
        if name == path:
            return Member(iso, offset, size)
    raise KeyError("the image has no %s" % path)
