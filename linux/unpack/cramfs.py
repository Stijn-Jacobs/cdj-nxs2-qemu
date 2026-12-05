# SPDX-License-Identifier: GPL-2.0-or-later
"""The files of a cramfs image, the root file system of the i.MX6 players'
updates: little-endian, each file in 4096-byte blocks compressed with zlib, as
mkcramfs writes it for Linux 3.0.
"""

import stat
import struct
import zlib

MAGIC = 0x28CD3D45
BLOCK = 4096
ROOT_INODE = 64
# Newer images can store blocks uncompressed or out of order; these do not.
FLAG_EXT_BLOCK_POINTERS = 0x800


def _inode(data, off):
    """(mode, size, name, data offset, offset of the next inode)."""
    w0, w1, w2 = struct.unpack_from("<III", data, off)
    namelen, offset = (w2 & 0x3F) * 4, (w2 >> 6) * 4
    name = data[off + 12:off + 12 + namelen].rstrip(b"\0").decode("utf-8")
    return w0 & 0xFFFF, w1 & 0xFFFFFF, name, offset, off + 12 + namelen


def _contents(data, offset, size):
    """A file's blocks: after the table of where each one ends."""
    nblocks = -(-size // BLOCK)
    ends = struct.unpack_from("<%dI" % nblocks, data, offset)
    starts = (offset + 4 * nblocks,) + ends[:-1]
    return b"".join(zlib.decompress(data[s:e]) for s, e in zip(starts, ends))


def entries(data):
    """(path, mode, payload) of every file below the root, parents first: the
    contents of a file, the target of a symbolic link, (major, minor) of a
    device, None for a directory, fifo or socket."""
    magic, _size, flags = struct.unpack_from("<III", data, 0)
    if magic != MAGIC:
        raise ValueError("not a little-endian cramfs image")
    if flags & FLAG_EXT_BLOCK_POINTERS:
        raise ValueError("cramfs with extended block pointers is not supported")

    def walk(offset, size, prefix):
        off = offset
        while off < offset + size:
            mode, isize, name, child, off = _inode(data, off)
            path = prefix + name
            if stat.S_ISDIR(mode):
                yield path, mode, None
                yield from walk(child, isize, path + "/")
            elif stat.S_ISREG(mode) or stat.S_ISLNK(mode):
                yield path, mode, _contents(data, child, isize) if isize else b""
            elif stat.S_ISCHR(mode) or stat.S_ISBLK(mode):
                # A device keeps its old 16-bit number where the size goes.
                yield path, mode, (isize >> 8, isize & 0xFF)
            else:
                yield path, mode, None

    _mode, root_size, _name, root, _next = _inode(data, ROOT_INODE)
    yield from walk(root, root_size, "/")
