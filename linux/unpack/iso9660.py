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


def _both(n):
    return struct.pack("<I", n) + struct.pack(">I", n)


def _place(image, path):
    """Where the file `path` is in `image` (bytes): its offset, its size and
    the places of its directory records. An image with Joliet names has one
    record in each of its two trees."""
    offset, size = next((offset, size) for name, offset, size in files(io.BytesIO(image)) if name == path)
    record, at, records = _both(offset // BLOCK) + _both(size), -1, []
    while (at := image.find(record, at + 1)) >= 0:
        records.append(at)
    return offset, size, records


def _volumes(image):
    """The places of the volume size in the image's volume descriptors."""
    at = 16 * BLOCK
    while image[at + 1:at + 6] == b"CD001" and image[at] != 255:
        if image[at] in (1, 2):
            yield at + 80
        at += BLOCK


def replace(image, path, data, to_end=False):
    """`image` (bytes) with the file `path` holding `data`: in the place it had
    when it fits there, else, or with `to_end`, behind everything else, and the
    place it had is zeros. Sizes and extents are written in both byte orders."""
    offset, size, records = _place(image, path)
    if any(image[offset + size:offset + room(size)]):
        raise ValueError("there is something behind %s: this image was changed by somebody else" % path)
    out = bytearray(image)
    out[offset:offset + room(size)] = bytes(room(size))
    if to_end or len(data) > room(size):
        offset = room(len(image))
        out += bytes(offset + room(len(data)) - len(image))
        for at in _volumes(image):
            out[at:at + 8] = _both(len(out) // BLOCK)
    out[offset:offset + len(data)] = data
    for at in records:
        out[at:at + 16] = _both(offset // BLOCK) + _both(len(data))
    return bytes(out)


def without(image, path):
    """What of `image` (bytes) does not depend on the file `path`: the same
    bytes whatever the file holds, and wherever replace() put it."""
    offset, size, records = _place(image, path)
    out = bytearray(image)
    out[offset:offset + size] = bytes(size)
    for at in records:
        out[at:at + 16] = bytes(16)
    for at in _volumes(image):
        out[at:at + 8] = bytes(8)
    return bytes(out).rstrip(b"\0")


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
