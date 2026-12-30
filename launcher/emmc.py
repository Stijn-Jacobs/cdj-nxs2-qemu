# SPDX-License-Identifier: GPL-2.0-or-later
"""A Linux player's own memory, the unit's eMMC: <extract>/emmc.img, which the
guest formats at its first boot and which keeps what the player writes.

It is a raw sparse image where the disk keeps sparse files. Where it does not
(exFAT and FAT32, so most USB drives) that would take the whole 16 GB, and
FAT32 holds no such file, so there the same file is a qcow2 image, which grows
with what is written. An image that exists is used as what it is, also after it
was copied to another disk: ask form(), never assume raw."""
import os
import struct

from . import host, model
from .chain import say

QCOW2 = b"QFI\xfb"
CLUSTER_BITS = 16


def path(lay, m):
    return os.path.join(model.extract_dir(lay, m), "emmc.img")


def form(image):
    """The image's format as QEMU names it; of one not made yet, the format it will get."""
    if os.path.isfile(image):
        with open(image, "rb") as f:
            return "qcow2" if f.read(4) == QCOW2 else "raw"
    folder = os.path.dirname(image)
    return "raw" if not os.path.isdir(folder) or host.keeps_sparse(folder) else "qcow2"


def cache(image):
    """QEMU's cache option for the image. A raw image loses nothing when QEMU
    is killed, as closing the player does on Windows: every write is with the
    host by then. QEMU holds a qcow2 image's tables back, and with 'unsafe' it
    would not write them even when the guest asks for its data to be safe."""
    return "unsafe" if form(image) == "raw" else "writeback"


def make(lay, m):
    """A blank image when the player has none yet."""
    image = path(lay, m)
    if os.path.isfile(image):
        return
    if not m.emmc_size:
        raise SystemExit("%s sets no MODEL_EMMC_SIZE, the size of the unit's eMMC" % m.id)
    if form(image) == "raw":
        host.create_blank(image, m.emmc_size, "the player's own memory", say)
    else:
        with open(image + ".part", "wb") as f:
            f.write(blank_qcow2(m.emmc_size))
        os.replace(image + ".part", image)


def blank_qcow2(size):
    """An empty qcow2 image (version 3) of `size` bytes: the header, the table
    of reference counts, its one block and the first-level table, a cluster each."""
    cluster = 1 << CLUSTER_BITS
    tables = -(-size // (cluster // 8 * cluster))       # each second-level table maps 512 MB
    if tables > cluster // 8:
        raise ValueError("%d bytes need more than one cluster of first-level table" % size)
    header = struct.pack(">4sIQIIQIIQQIIQQQQII", QCOW2, 3, 0, 0, CLUSTER_BITS, size, 0, tables, 3 * cluster,
                         cluster, 1, 0, 0, 0, 0, 0, 4, 104)
    counts = struct.pack(">4H", 1, 1, 1, 1)
    return b"".join(part.ljust(cluster, b"\0") for part in (header, struct.pack(">Q", 2 * cluster), counts, b""))
