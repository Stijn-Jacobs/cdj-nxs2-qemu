# SPDX-License-Identifier: GPL-2.0-or-later
"""The i.MX6 players' all-in-one update (XDJ-XZ, XDJ-RR, XDJ-RX2, XDJ-RX3):
an ISO 9660 image encrypted with AES-256-CBC in 512-byte sectors, each on its
own IV, the sector number as a little-endian uint32 and twelve zero bytes. The
last 16 bytes are a plain trailer naming the model and version and are not
part of the image.

The AES key is the first 31 bytes of the key file's first line, NUL-padded to
32 bytes, which is how the player's updater reads the same file. It is
checked by decrypting sector 64, which must be the image's primary volume
descriptor.
"""

import os
import struct

from . import KeyMismatch, SectorImage

SECTOR = 512
TRAILER = 16
PVD_SECTOR = 16 * 2048 // SECTOR


def load_key(keyfile):
    with open(keyfile, "rb") as f:
        return f.read().split(b"\n", 1)[0][:31].ljust(32, b"\0")


def cbc_decrypt(key, data, first_sector):
    # Imported here so a machine without the package can still load the module.
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    aes = algorithms.AES(key)
    return b"".join(
        Cipher(aes, modes.CBC(struct.pack("<I", first_sector + off // SECTOR) + bytes(12))).decryptor().update(
            data[off:off + SECTOR])
        for off in range(0, len(data), SECTOR))


def open_image(f, keyfile):
    key = load_key(keyfile)
    f.seek(PVD_SECTOR * SECTOR)
    if cbc_decrypt(key, f.read(SECTOR), PVD_SECTOR)[1:6] != b"CD001":
        raise KeyMismatch("%s does not decrypt this update to an ISO 9660 image" % keyfile)
    f.seek(0, os.SEEK_END)
    return SectorImage(f, 0, (f.tell() - TRAILER) // SECTOR * SECTOR, SECTOR,
                       lambda data, first: cbc_decrypt(key, data, first))
