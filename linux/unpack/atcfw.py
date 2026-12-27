# SPDX-License-Identifier: GPL-2.0-or-later
"""The signed, AES-256-GCM container the newer RK3399 players wrap the kernel
tarball in (CDJ-3000X from v1.70, CDJ-3000 from v3.50): a file that begins
"ATCFW001" in place of the plain gzip the older updates carry. The payload is
the same gzip once decrypted.

No key ships here. The decryption key is derived exactly as the player does it,
and the one constant that derivation needs is read out of the player's own
updater binary, which is a file in the same decrypted image, so nothing
Pioneer-owned is stored in this tree. The key stays in memory.

The header is 128 bytes:
  0x00  magic "ATCFW001"
  0x24  u32 plaintext length
  0x2c  u32 chunk size (4 MiB)
  0x30  u32 chunk count
  0x38  8-byte nonce prefix
The payload follows as `count` chunks, each [u32 length][ciphertext][16-byte
tag]. For chunk i the nonce is the prefix plus i as a little-endian u32, and
the additional data is a label + the 128-byte header + i + the chunk length,
both little-endian u32.

The key is HMAC-SHA256 over a label and twenty bytes of the header, with a
32-byte secret for the HMAC key. The secret is four 16-byte constants in the
updater's read-only data, exclusive-ored in pairs; they sit at a fixed offset
from the updater's "ATCFW001" magic string.

Two updater builds are known. The CDJ-3000X keys the derivation and the
additional data with "ATCFW001-KDF\\0" and "ATCFW001-CHUNK-AAD\\0", and folds
the constants at +0xe0 ^ +0x100 and +0x110 ^ +0xf0; the CDJ-3000 (from v3.50)
uses "RK3399-FW-DEK-V1\\0" and "RK3399-FW-CHUNK-V1\\0", and folds
+0xc0 ^ +0xe0 and +0xf0 ^ +0xd0. They are otherwise identical. The build is
recognised by the key that authenticates the first chunk, so the user's own
updater opens its own container without being told which player it came from.
"""

import hashlib
import hmac
import io
import struct

MAGIC = b"ATCFW001"
HEADER = 0x80

# (KDF label, per-chunk AAD label, the four fold offsets from the table base)
SCHEMES = (
    (b"ATCFW001-KDF\x00", b"ATCFW001-CHUNK-AAD\x00", (0xe0, 0x100, 0x110, 0xf0)),
    (b"RK3399-FW-DEK-V1\x00", b"RK3399-FW-CHUNK-V1\x00", (0xc0, 0xe0, 0xf0, 0xd0)),
)


def is_container(head):
    return head[:8] == MAGIC


def _secret(updater, fold=(0xe0, 0x100, 0x110, 0xf0)):
    """The 32-byte HMAC secret, folded out of the updater's read-only data.

    The four constants sit at the `fold` offsets from a table base that is 0x30
    below the updater's own "ATCFW001" magic string (the literal, not one of the
    "ATCFW001-..." label strings); the first pair and the second pair are each
    exclusive-ored together."""
    if updater[:4] != b"\x7fELF" or updater[4] != 2:
        raise ValueError("the updater is not an aarch64 ELF")
    shoff, = struct.unpack_from("<Q", updater, 0x28)
    shentsize, shnum = struct.unpack_from("<HH", updater, 0x3a)
    secs = [struct.unpack_from("<IIQQQQ", updater, shoff + i * shentsize)[3:6]
            for i in range(shnum)]  # (addr, off, size)

    def file_off(vaddr):
        for addr, off, size in secs:
            if addr and addr <= vaddr < addr + size:
                return off + (vaddr - addr)
        return None

    def vaddr(off):
        for addr, soff, size in secs:
            if addr and soff <= off < soff + size:
                return addr + (off - soff)
        return None

    pos = 0
    while True:
        i = updater.find(MAGIC, pos)
        if i < 0:
            raise ValueError("no ATCFW001 magic in the updater")
        pos = i + 1
        if updater[i + 8:i + 9] == b"-":
            continue
        va = vaddr(i)
        if va is None:
            continue
        base = va - 0x30
        block = lambda d: updater[file_off(base + d):file_off(base + d) + 16]
        xor = lambda a, b: bytes(x ^ y for x, y in zip(a, b))
        a, b, c, d = fold
        return xor(block(a), block(b)) + xor(block(c), block(d))


def decrypt(data, updater):
    """The gzip payload of the ATCFW001 container `data`, with the HMAC secret
    read from the player's own updater binary `updater` (both bytes)."""
    # Imported here: a player without an encrypted update installs without the package.
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    hdr = data[:HEADER]
    if not is_container(hdr):
        raise ValueError("not an ATCFW001 container")
    plaintext_len, = struct.unpack_from("<I", hdr, 0x24)
    count, = struct.unpack_from("<I", hdr, 0x30)
    nonce_prefix = hdr[0x38:0x40]
    for kdf_label, aad_label, fold in SCHEMES:
        key = hmac.new(_secret(updater, fold), kdf_label + hdr[0x10:0x14] + hdr[0x14:0x24],
                       hashlib.sha256).digest()
        gcm = AESGCM(key)
        out = bytearray()
        pos = HEADER
        try:
            for i in range(count):
                length, = struct.unpack_from("<I", data, pos)
                pos += 4
                chunk = data[pos:pos + length + 16]
                pos += length + 16
                aad = aad_label + hdr + struct.pack("<II", i, length)
                out += gcm.decrypt(nonce_prefix + struct.pack("<I", i), chunk, aad)
        except InvalidTag:
            continue
        if len(out) != plaintext_len:
            raise ValueError("decrypted %d bytes, header says %d" % (len(out), plaintext_len))
        return bytes(out)
    raise ValueError("no known key derivation opens this ATCFW001 container")


def plain_tarball(member, read_updater):
    """`member` (a seekable file of a kernel tarball) as a plain gzip stream.
    An ATCFW001 container is decrypted with the secret from the updater that
    read_updater() returns; a plain gzip is handed back untouched."""
    head = member.read(8)
    member.seek(0)
    if not is_container(head):
        return member
    return io.BytesIO(decrypt(member.read(), read_updater().read()))
