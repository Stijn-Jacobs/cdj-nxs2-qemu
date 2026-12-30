# SPDX-License-Identifier: GPL-2.0-or-later
"""An empty USB stick as an image: one FAT32 partition that takes room on the
disk only for what is written to it."""
import os
import struct

from . import chain, host

SIZE = 8 << 30
SECTOR = 512
START = 2048                # the partition's first sector, as sticks have it
RESERVED, FATS, PER_CLUSTER = 32, 2, 64
FS_INFO, BACKUP = 1, 6      # sectors of the partition
END = 0x0FFFFFFF
SIGNATURE = b"\x55\xaa"
NO_CHS = b"\xfe\xff\xff"    # past what cylinders, heads and sectors can say


def size_in(folder):
    """The size of a blank stick in `folder`: SIZE, or what a FAT32 disk can hold."""
    return min(SIZE, host.FAT_LARGEST) if host.is_fat(folder) else SIZE


def make(path, size=SIZE):
    """Everything not written here is zero, which is what an empty table and
    an empty root folder are."""
    total = size // SECTOR - START
    table = -(-(total // PER_CLUSTER + 2) * 4 // SECTOR)
    clusters = (total - RESERVED - FATS * table) // PER_CLUSTER
    boot = struct.pack("<3s8sHBHBHHBHHHII", b"\xeb\x58\x90", b"MSWIN4.1", SECTOR, PER_CLUSTER, RESERVED, FATS, 0, 0,
                       0xF8, 0, 63, 255, START, total)
    boot += struct.pack("<IHHIHH12xBBBI11s8s", table, 0, 0, 2, FS_INFO, BACKUP, 0x80, 0, 0x29,
                        int.from_bytes(os.urandom(4), "little"), b"NO NAME    ", b"FAT32   ")
    boot = boot.ljust(SECTOR - 2, b"\0") + SIGNATURE
    info = struct.pack("<I480xIII12xI", 0x41615252, 0x61417272, clusters - 1, 3, 0xAA550000)
    first = struct.pack("<III", 0x0FFFFFF8, END, END)       # the media byte, a clean stick, the root folder
    disk = bytes(446) + struct.pack("<B3sB3sII", 0, NO_CHS, 0x0C, NO_CHS, START, total) + bytes(48) + SIGNATURE
    host.create_blank(path, size, "the empty stick", chain.say)
    with open(path, "r+b") as f:
        f.write(disk)
        for sector, data in [(0, boot), (FS_INFO, info), (BACKUP, boot), (BACKUP + FS_INFO, info)] + [
                (RESERVED + n * table, first) for n in range(FATS)]:
            f.seek((START + sector) * SECTOR)
            f.write(data)
