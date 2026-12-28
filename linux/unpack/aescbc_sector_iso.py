# SPDX-License-Identifier: GPL-2.0-or-later
"""The i.MX6 players' all-in-one update (XDJ-XZ, XDJ-RR, XDJ-RX2, XDJ-RX3):
an ISO 9660 image encrypted with AES-256-CBC in 512-byte sectors, each on its
own IV, the sector number as a little-endian uint32 and twelve zero bytes. What
follows the last whole sector is a plain trailer, not part of the image: the
name of the player, its version, and the CRC-32 of everything before the
trailer, little-endian. The player refuses an update whose trailer names
another player or whose CRC-32 is not right.

The AES key is the first 31 bytes of the key file's first line, NUL-padded to
32 bytes, which is how the player's updater reads the same file. It is
checked by decrypting sector 64, which must be the image's primary volume
descriptor.
"""

import os
import struct
import zlib

from . import KeyMismatch, SectorImage

SECTOR = 512
PVD_SECTOR = 16 * 2048 // SECTOR


def load_key(keyfile):
    with open(keyfile, "rb") as f:
        return f.read().split(b"\n", 1)[0][:31].ljust(32, b"\0")


def _cbc(key, data, first_sector, direction):
    # Imported here so a machine without the package can still load the module.
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    aes = algorithms.AES(key)
    return b"".join(
        getattr(Cipher(aes, modes.CBC(struct.pack("<I", first_sector + off // SECTOR) + bytes(12))), direction)().update(
            data[off:off + SECTOR])
        for off in range(0, len(data), SECTOR))


def cbc_decrypt(key, data, first_sector):
    return _cbc(key, data, first_sector, "decryptor")


def cbc_encrypt(key, data, first_sector):
    return _cbc(key, data, first_sector, "encryptor")


def open_image(f, keyfile):
    key = load_key(keyfile)
    f.seek(PVD_SECTOR * SECTOR)
    if cbc_decrypt(key, f.read(SECTOR), PVD_SECTOR)[1:6] != b"CD001":
        raise KeyMismatch("%s does not decrypt this update to an ISO 9660 image" % keyfile)
    f.seek(0, os.SEEK_END)
    return SectorImage(f, 0, f.tell() // SECTOR * SECTOR, SECTOR,
                       lambda data, first: cbc_decrypt(key, data, first))


def version(update):
    """The version in the trailer of `update` (bytes); ValueError when it has
    no trailer or its CRC-32 does not fit."""
    body = len(update) // SECTOR * SECTOR
    trailer = update[body:]
    if len(trailer) < 6 or trailer[-5]:
        raise ValueError("it has no trailer with a version")
    if struct.unpack("<I", trailer[-4:])[0] != zlib.crc32(update[:body]):
        raise ValueError("its CRC-32 does not fit: the file is damaged or was changed")
    return trailer[:-5].decode("ascii", "replace")[-4:]


def write_back(update, image, keyfile):
    """`update` (bytes) with its image replaced by `image`, of any size.
    Only the sectors that changed are encrypted again; the others keep their
    bytes, and the trailer its text."""
    body = len(update) // SECTOR * SECTOR
    if len(image) % SECTOR:
        raise ValueError("the image is %d bytes, not whole sectors" % len(image))
    key = load_key(keyfile)
    out = bytearray(update[:body].ljust(len(image), b"\0")[:len(image)] + update[body:])
    before = cbc_decrypt(key, update[:body], 0)
    for off in range(0, len(image), SECTOR):
        sector = image[off:off + SECTOR]
        if sector != before[off:off + SECTOR]:
            out[off:off + SECTOR] = cbc_encrypt(key, sector, off // SECTOR)
    out[-4:] = struct.pack("<I", zlib.crc32(out[:len(image)]))
    return bytes(out)
