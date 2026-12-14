# SPDX-License-Identifier: GPL-2.0-or-later
"""newc cpio archives, as the kernel unpacks an initramfs.

The overlay is written here rather than by the host's cpio so that owners,
modes, symlinks and names never touch the host's file system: the same
manifest gives the same bytes on Windows, macOS and Linux. Every entry is
owned by root, with mtime 0.
"""

import stat

MAGIC = b"070701"
TRAILER = "TRAILER!!!"


def _pad(n):
    return b"\0" * (-n % 4)


class Writer:
    def __init__(self, f):
        self.f = f
        self.ino = 0

    def _entry(self, name, mode, data=b"", nlink=1, rdev=(0, 0)):
        self.ino += 1
        encoded = name.encode("utf-8") + b"\0"
        fields = (self.ino, mode, 0, 0, nlink, 0, len(data), 0, 0, rdev[0], rdev[1], len(encoded), 0)
        head = MAGIC + b"".join(b"%08X" % v for v in fields) + encoded
        self.f.write(head + _pad(len(head)) + data + _pad(len(data)))

    def dir(self, name, mode):
        self._entry(name.lstrip("/"), stat.S_IFDIR | mode, nlink=2)

    def file(self, name, data, mode):
        self._entry(name.lstrip("/"), stat.S_IFREG | mode, data)

    def symlink(self, name, target):
        self._entry(name.lstrip("/"), stat.S_IFLNK | 0o777, target.encode("utf-8"))

    def node(self, name, mode, rdev=(0, 0)):
        """A device (mode with S_IFCHR or S_IFBLK, rdev its (major, minor)), fifo or socket."""
        self._entry(name.lstrip("/"), mode, rdev=rdev)

    def close(self):
        self._entry(TRAILER, 0)


def member(path, name):
    """The bytes of the file `name` in the newc archive at path, or None."""
    with open(path, "rb") as f:
        while True:
            head = f.read(110)
            if len(head) < 110 or head[:6] != MAGIC:
                return None
            size, namesize = int(head[54:62], 16), int(head[94:102], 16)
            entry = f.read(namesize)[:-1].decode("utf-8", "replace")
            f.seek(-(110 + namesize) % 4, 1)
            if entry == TRAILER:
                return None
            if entry.lstrip("./") == name.lstrip("/"):
                return f.read(size)
            f.seek(size + (-size % 4), 1)
