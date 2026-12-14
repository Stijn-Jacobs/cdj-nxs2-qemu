# SPDX-License-Identifier: GPL-2.0-or-later
"""The files of a squashfs 4.0 image, compressed with zlib: the DJS-1000's
/usr/bin, /usr/lib and /usr/share, which its update carries as three images
beside the root file system's tarballs.
"""

import stat
import struct
import zlib

MAGIC = 0x73717368
ZLIB = 1
META = 8192
UNCOMPRESSED_META = 0x8000
UNCOMPRESSED_BLOCK = 1 << 24
NO_FRAGMENT = 0xFFFFFFFF
# Inode types, basic then extended, and the file type each is.
TYPES = {1: stat.S_IFDIR, 2: stat.S_IFREG, 3: stat.S_IFLNK, 4: stat.S_IFBLK, 5: stat.S_IFCHR, 6: stat.S_IFIFO,
         7: stat.S_IFSOCK}


class _Image:
    def __init__(self, data):
        (magic, _inodes, _mtime, self.block_size, _frags, compressor, _log, _flags, _ids, major, _minor,
         self.root, _used, _id_table, _xattr, self.inode_table, self.dir_table, self.frag_table,
         _export) = struct.unpack_from("<IIIIIHHHHHHQQQQQQQQ", data, 0)
        if magic != MAGIC or major != 4:
            raise ValueError("not a squashfs 4.0 image")
        if compressor != ZLIB:
            raise ValueError("squashfs compressor %d is not supported, only zlib" % compressor)
        self.data = data
        self.blocks = {}

    def _block(self, at):
        """The metadata block at `at`: its contents and where the next starts."""
        if at not in self.blocks:
            header, = struct.unpack_from("<H", self.data, at)
            size = header & ~UNCOMPRESSED_META
            raw = self.data[at + 2:at + 2 + size]
            self.blocks[at] = (raw if header & UNCOMPRESSED_META else zlib.decompress(raw), at + 2 + size)
        return self.blocks[at]

    def meta(self, table, block, offset, length):
        """`length` bytes of a metadata table from `offset` into its block at `block`."""
        out = b""
        at = table + block
        while len(out) < offset + length:
            contents, at = self._block(at)
            out += contents
        return out[offset:offset + length]

    def inode(self, ref):
        block, offset = ref >> 16, ref & 0xFFFF
        head = self.meta(self.inode_table, block, offset, 16)
        kind, perms = struct.unpack_from("<HH", head)
        basic = kind - 7 if kind > 7 else kind
        mode = TYPES[basic] | perms
        # The fields after the common header are at most 40 bytes, block lists aside.
        body = self.meta(self.inode_table, block, offset + 16, 40)
        if basic == 1:
            if kind == 1:
                start, _links, size, dir_offset = struct.unpack_from("<IIHH", body)
            else:
                _links, size, start, _parent, _index, dir_offset = struct.unpack_from("<IIIIHH", body)
            return mode, ("dir", start, dir_offset, size)
        if basic == 2:
            if kind == 2:
                start, frag, frag_offset, size = struct.unpack_from("<IIII", body)
                head_len = 16
            else:
                start, size, _sparse, _links, frag, frag_offset = struct.unpack_from("<QQQIII", body)
                head_len = 40
            nblocks = size // self.block_size if frag != NO_FRAGMENT else -(-size // self.block_size)
            sizes = struct.unpack("<%dI" % nblocks,
                                  self.meta(self.inode_table, block, offset + 16 + head_len, 4 * nblocks))
            return mode, self._file(start, sizes, frag, frag_offset, size)
        if basic == 3:
            _links, length = struct.unpack_from("<II", body)
            return mode, self.meta(self.inode_table, block, offset + 24, length)
        if basic in (4, 5):
            dev, = struct.unpack_from("<I", body, 4)
            return mode, ((dev >> 8) & 0xFFF, (dev & 0xFF) | (dev >> 12) & 0xFFF00)
        return mode, None

    def _file(self, start, sizes, frag, frag_offset, size):
        out = []
        at = start
        for n in sizes:
            length = n & ~UNCOMPRESSED_BLOCK
            if not length:
                out.append(bytes(self.block_size))
            else:
                raw = self.data[at:at + length]
                out.append(raw if n & UNCOMPRESSED_BLOCK else zlib.decompress(raw))
            at += length
        if frag != NO_FRAGMENT:
            index, = struct.unpack_from("<Q", self.data, self.frag_table + 8 * (frag * 16 // META))
            frag_start, frag_size = struct.unpack("<QI", self.meta(index, 0, frag * 16 % META, 12))
            length = frag_size & ~UNCOMPRESSED_BLOCK
            raw = self.data[frag_start:frag_start + length]
            whole = raw if frag_size & UNCOMPRESSED_BLOCK else zlib.decompress(raw)
            out.append(whole[frag_offset:frag_offset + size % self.block_size])
        return b"".join(out)[:size]

    def listing(self, start, offset, size):
        """(name, inode reference) of each entry of a directory."""
        # The size counts the "." and ".." entries a directory does not store.
        raw = self.meta(self.dir_table, start, offset, size - 3)
        pos = 0
        while pos < len(raw):
            count, inode_block, _number = struct.unpack_from("<III", raw, pos)
            pos += 12
            for _ in range(count + 1):
                inode_offset, _delta, _kind, name_len = struct.unpack_from("<HhHH", raw, pos)
                name = raw[pos + 8:pos + 9 + name_len].decode("utf-8")
                pos += 9 + name_len
                yield name, inode_block << 16 | inode_offset


def entries(data):
    """(path, mode, payload) of every file below the root, parents first, as
    cramfs.entries gives them."""
    image = _Image(data)

    def walk(ref, prefix):
        _mode, (_, start, offset, size) = image.inode(ref)
        for name, child in image.listing(start, offset, size):
            mode, payload = image.inode(child)
            path = prefix + name
            if stat.S_ISDIR(mode):
                yield path, mode, None
                yield from walk(child, path + "/")
            else:
                yield path, mode, payload

    yield from walk(image.root, "/")
