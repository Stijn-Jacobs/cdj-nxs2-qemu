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

    def _entry(self, name, mode, data=b"", nlink=1):
        self.ino += 1
        encoded = name.encode("utf-8") + b"\0"
        fields = (self.ino, mode, 0, 0, nlink, 0, len(data), 0, 0, 0, 0, len(encoded), 0)
        head = MAGIC + b"".join(b"%08X" % v for v in fields) + encoded
        self.f.write(head + _pad(len(head)) + data + _pad(len(data)))

    def dir(self, name, mode):
        self._entry(name.lstrip("/"), stat.S_IFDIR | mode, nlink=2)

    def file(self, name, data, mode):
        self._entry(name.lstrip("/"), stat.S_IFREG | mode, data)

    def symlink(self, name, target):
        self._entry(name.lstrip("/"), stat.S_IFLNK | 0o777, target.encode("utf-8"))

    def close(self):
        self._entry(TRAILER, 0)
