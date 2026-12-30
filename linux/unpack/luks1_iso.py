# SPDX-License-Identifier: GPL-2.0-or-later
"""The RK3399 players' updates (the XDJ-AZ's, the CDJ-3000X's): a LUKS1
volume (aes, xts-plain64, sha256, a 64-byte master key) whose payload is an
ISO 9660 image in 512-byte sectors. A trailer after it names the model
and version, ends in the CRC-32 of everything before it, and is not part of the
image. The CDJ-3000X's and the
CDJ-1500X's updates put a decoy LUKS1 header first, whose slots no key opens,
and the real volume one sector later.

The key file is the passphrase of a key slot, all of it, newlines included,
as cryptsetup --key-file reads it; a file holding the 64-byte master key
itself (raw, hex or base64) is taken too. Either is checked against the
header's master key digest before anything is decrypted.
"""

import base64
import binascii
import hashlib
import io
import struct

from . import KeyMismatch, SectorImage, version  # noqa: F401
from . import write_back as rewrite

SECTOR = 512
MAGIC = b"LUKS\xba\xbe"
KEY_ENABLED = 0x00AC71F3
SLOTS = 8
# Where the volume may begin: at the start, or behind a one-sector decoy header.
VOLUME_STARTS = (0, SECTOR)


class Header:
    def __init__(self, hdr, start=0):
        self.start = start
        if hdr[:6] != MAGIC or struct.unpack(">H", hdr[6:8])[0] != 1:
            raise ValueError("not a LUKS1 volume")
        field = lambda a, b: hdr[a:b].split(b"\0")[0].decode("ascii")
        cipher = (field(8, 40), field(40, 72), field(72, 104))
        if cipher != ("aes", "xts-plain64", "sha256"):
            raise ValueError("unsupported cipher %s-%s/%s" % cipher)
        self.payload_sector, self.key_bytes = struct.unpack(">II", hdr[104:112])
        self.mk_digest = hdr[112:132]
        self.mk_salt = hdr[132:164]
        self.mk_iterations = struct.unpack(">I", hdr[164:168])[0]
        self.slots = []
        for i in range(SLOTS):
            s = hdr[208 + 48 * i:256 + 48 * i]
            active, iterations = struct.unpack(">II", s[:8])
            km_sector, stripes = struct.unpack(">II", s[40:48])
            if active == KEY_ENABLED:
                self.slots.append((iterations, s[8:40], km_sector, stripes))

    def is_master_key(self, key):
        return len(key) == self.key_bytes and hashlib.pbkdf2_hmac(
            "sha256", key, self.mk_salt, self.mk_iterations, 20) == self.mk_digest

    def master_key_from_passphrase(self, f, passphrase):
        for iterations, salt, km_sector, stripes in self.slots:
            slot_key = hashlib.pbkdf2_hmac("sha256", passphrase, salt, iterations, self.key_bytes)
            size = self.key_bytes * stripes
            f.seek(self.start + km_sector * SECTOR)
            material = f.read(-(-size // SECTOR) * SECTOR)
            key = af_merge(xts_decrypt(slot_key, material, 0)[:size], self.key_bytes, stripes)
            if self.is_master_key(key):
                return key
        return None


def _xts(key, data, first_sector, direction):
    """aes-xts-plain64: each 512-byte sector is one XTS data unit whose tweak
    is its sector number, little-endian."""
    # Imported here so a machine without the package can still load the module.
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    aes = algorithms.AES(key)
    return b"".join(
        getattr(Cipher(aes, modes.XTS((first_sector + off // SECTOR).to_bytes(16, "little"))), direction)().update(
            data[off:off + SECTOR])
        for off in range(0, len(data), SECTOR))


def xts_decrypt(key, data, first_sector):
    return _xts(key, data, first_sector, "decryptor")


def xts_encrypt(key, data, first_sector):
    return _xts(key, data, first_sector, "encryptor")


def af_merge(material, key_bytes, stripes):
    """LUKS1 anti-forensic merge with sha256 as the diffuser hash."""
    xor = lambda a, b: bytes(x ^ y for x, y in zip(a, b))
    d = bytes(key_bytes)
    for i in range(stripes - 1):
        d = xor(d, material[i * key_bytes:(i + 1) * key_bytes])
        d = b"".join(hashlib.sha256(struct.pack(">I", n) + d[n * 32:n * 32 + 32]).digest()[:len(d[n * 32:n * 32 + 32])]
                     for n in range(-(-key_bytes // 32)))
    return xor(d, material[(stripes - 1) * key_bytes:])


def _readings(raw):
    """The file as it is, and as hex or base64 text if it is either."""
    text = b"".join(raw.split())
    readings = [raw]
    try:
        readings.append(bytes.fromhex(text.decode("ascii")))
    except ValueError:
        pass
    try:
        readings.append(base64.b64decode(text, validate=True))
    except (binascii.Error, ValueError):
        pass
    return readings


def master_key(hdr, f, keyfile):
    with open(keyfile, "rb") as k:
        raw = k.read()
    readings = _readings(raw)
    for key in readings:
        if hdr.is_master_key(key):
            return key
    for passphrase in [raw, raw.rstrip(b"\r\n")] + readings[1:]:
        key = hdr.master_key_from_passphrase(f, passphrase)
        if key:
            return key
    return None


def _volume(f, keyfile):
    """(the master key, the offset of the image) of the update file f."""
    for volume_start in VOLUME_STARTS:
        f.seek(volume_start)
        try:
            hdr = Header(f.read(1024), volume_start)
        except ValueError:
            continue
        key = master_key(hdr, f, keyfile)
        if key is not None:
            return key, hdr.start + hdr.payload_sector * SECTOR
    raise KeyMismatch("%s does not unlock this update: neither its master key nor a key slot passphrase" % keyfile)


def open_image(f, keyfile):
    key, start = _volume(f, keyfile)
    f.seek(0, 2)
    return SectorImage(f, start, (f.tell() - start) // SECTOR * SECTOR, SECTOR,
                       lambda data, first: xts_decrypt(key, data, first))


def write_back(update, image, keyfile):
    """`update` (bytes) with its image replaced by `image`, of any size. The
    LUKS header and its key slots stay."""
    key, start = _volume(io.BytesIO(update), keyfile)
    return rewrite(update, image, start, lambda data, first: xts_decrypt(key, data, first),
                   lambda data, first: xts_encrypt(key, data, first))
