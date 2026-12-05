# SPDX-License-Identifier: GPL-2.0-or-later
"""The Linux players' firmware steps (linux/unpack/, linux/prepare.py) on
synthetic updates: a LUKS1 volume and an AES-CBC sector image, each holding a
small ISO 9660 image with images/images.tar.gz, whose Image carries a gzip
kernel config and a gzip newc initramfs, as the XDJ-AZ's and the XDJ-XZ's do.
The keys are made up here; no Pioneer bytes are involved.
"""
import gzip
import hashlib
import io
import os
import struct
import sys
import tarfile

import pytest

EMU = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if EMU not in sys.path:
    sys.path.insert(0, EMU)

pytest.importorskip("cryptography")
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes  # noqa: E402

from linux import prepare  # noqa: E402
from linux.unpack import KeyMismatch, aescbc_sector_iso, iso9660, luks1_iso, open_image  # noqa: E402

SECTOR = 512
CONFIG = b"#\n# Automatically generated file; DO NOT EDIT.\nCONFIG_TEST=y\n"
CPIO = b"070701" + b"0" * 104 + b"TRAILER!!!\0\0"


def iso_image(files):
    """A minimal ISO 9660 image: files {"dir/name": data}, one directory deep."""
    def record(name, extent, size, is_dir):
        n = 33 + len(name)
        n += n % 2
        rec = bytearray(n)
        rec[0] = n
        rec[2:10] = struct.pack("<I", extent) + struct.pack(">I", extent)
        rec[10:18] = struct.pack("<I", size) + struct.pack(">I", size)
        rec[25] = 2 if is_dir else 0
        rec[32] = len(name)
        rec[33:33 + len(name)] = name
        return bytes(rec)

    dirs = sorted({path.split("/")[0] for path in files})
    blocks = {}
    nxt = 18 + 1 + len(dirs)
    for path, data in sorted(files.items()):
        blocks[path] = nxt
        nxt += -(-len(data) // 2048)
    root = record(b"\0", 18, 2048, True) + record(b"\1", 18, 2048, True)
    root += b"".join(record(d.encode(), 19 + i, 2048, True) for i, d in enumerate(dirs))
    image = bytearray(nxt * 2048)
    image[18 * 2048:18 * 2048 + len(root)] = root
    for i, d in enumerate(dirs):
        body = record(b"\0", 19 + i, 2048, True) + record(b"\1", 18, 2048, True)
        for path, data in sorted(files.items()):
            if path.split("/")[0] == d:
                body += record((path.split("/")[1] + ";1").encode(), blocks[path], len(data), False)
        image[(19 + i) * 2048:(19 + i) * 2048 + len(body)] = body
    for path, data in files.items():
        image[blocks[path] * 2048:blocks[path] * 2048 + len(data)] = data
    pvd = bytearray(2048)
    pvd[0:6] = b"\1CD001"
    pvd[156:190] = record(b"\0", 18, 2048, True)
    image[16 * 2048:17 * 2048] = pvd
    image[17 * 2048:17 * 2048 + 6] = b"\xffCD001"
    return bytes(image)


def kernel_image():
    """A stand-in vendor Image: code, then its gzip config and initramfs."""
    return b"\0" * 4096 + gzip.compress(CONFIG) + b"\xaa" * 100 + gzip.compress(CPIO) + b"\0" * 64


def payload():
    tgz = io.BytesIO()
    with tarfile.open(fileobj=tgz, mode="w:gz") as tar:
        data = kernel_image()
        info = tarfile.TarInfo("./Image")
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))
    image = iso_image({"images/images.tar.gz": tgz.getvalue(), "images/app.rev": b"2.00\n"})
    return image + b"\0" * (-len(image) % SECTOR)


def xts(key, data, first_sector, encrypt):
    out = b""
    for off in range(0, len(data), SECTOR):
        c = Cipher(algorithms.AES(key), modes.XTS((first_sector + off // SECTOR).to_bytes(16, "little")))
        op = c.encryptor() if encrypt else c.decryptor()
        out += op.update(data[off:off + SECTOR])
    return out


def af_split(mk, stripes):
    """LUKS1's anti-forensic split, the inverse of luks1_iso.af_merge."""
    material, d = b"", bytes(len(mk))
    for i in range(stripes - 1):
        s = bytes((i * 37 + j) & 0xff for j in range(len(mk)))
        material += s
        d = bytes(x ^ y for x, y in zip(d, s))
        d = b"".join(hashlib.sha256(struct.pack(">I", n) + d[n * 32:n * 32 + 32]).digest()
                     for n in range(len(mk) // 32))
    return material + bytes(x ^ y for x, y in zip(d, mk))


def luks1_update(mk, passphrase):
    """A LUKS1 volume over payload(), with keyslot 0 opened by passphrase,
    and the 16-byte trailer the real updates carry."""
    iters, stripes, km_sector, payload_sector = 1000, 4, 8, 16
    mk_salt, slot_salt = b"m" * 32, b"s" * 32
    hdr = bytearray(payload_sector * SECTOR)
    hdr[0:8] = b"LUKS\xba\xbe\0\1"
    hdr[8:11], hdr[40:51], hdr[72:78] = b"aes", b"xts-plain64", b"sha256"
    hdr[104:112] = struct.pack(">II", payload_sector, len(mk))
    hdr[112:132] = hashlib.pbkdf2_hmac("sha256", mk, mk_salt, iters, 20)
    hdr[132:164] = mk_salt
    hdr[164:168] = struct.pack(">I", iters)
    hdr[208:256] = struct.pack(">II", 0x00AC71F3, iters) + slot_salt + struct.pack(">II", km_sector, stripes)
    for i in range(1, 8):
        hdr[208 + 48 * i:216 + 48 * i] = struct.pack(">II", 0x0000DEAD, 0)
    slot_key = hashlib.pbkdf2_hmac("sha256", passphrase, slot_salt, iters, len(mk))
    material = af_split(mk, stripes)
    material += bytes(-len(material) % SECTOR)
    hdr[km_sector * SECTOR:km_sector * SECTOR + len(material)] = xts(slot_key, material, 0, True)
    return bytes(hdr) + xts(mk, payload(), 0, True) + b"XDJ-AZ\0002.00\0\0\0\0\0\0"


def cbc_update(key):
    image = payload()
    out = b""
    for off in range(0, len(image), SECTOR):
        iv = struct.pack("<I", off // SECTOR) + bytes(12)
        out += Cipher(algorithms.AES(key), modes.CBC(iv)).encryptor().update(image[off:off + SECTOR])
    return out + b"XDJ-XZ\0001.26\0\0\0\0\0\0"


MASTER_KEY = bytes(range(64))
PASSPHRASE = b"a made-up passphrase\n"


@pytest.fixture
def luks(tmp_path):
    upd = tmp_path / "TEST.UPD"
    upd.write_bytes(luks1_update(MASTER_KEY, PASSPHRASE))
    key = tmp_path / "test.key"
    key.write_bytes(PASSPHRASE)
    return upd, key


def test_luks1_opens_with_the_slot_passphrase(luks):
    upd, key = luks
    with open(upd, "rb") as f:
        iso = open_image("luks1_iso", f, str(key))
        assert iso.read() == payload()


@pytest.mark.parametrize("form", [lambda k: k, lambda k: k.hex().encode() + b"\n"])
def test_luks1_takes_the_master_key_itself(luks, tmp_path, form):
    upd, _ = luks
    key = tmp_path / "master.key"
    key.write_bytes(form(MASTER_KEY))
    with open(upd, "rb") as f:
        iso = luks1_iso.open_image(f, str(key))
        iso.seek(16 * 2048 + 1)
        assert iso.read(5) == b"CD001"


def test_luks1_refuses_another_key(luks, tmp_path):
    upd, _ = luks
    wrong = tmp_path / "wrong.key"
    wrong.write_bytes(b"not it\n")
    with open(upd, "rb") as f, pytest.raises(KeyMismatch, match="does not unlock"):
        open_image("luks1_iso", f, str(wrong))


def test_aescbc_sector_image_opens_with_the_first_line_of_the_key_file(tmp_path):
    key = b"0123456789abcdefghijklmnopqrstu"
    upd = tmp_path / "XZ.UPD"
    upd.write_bytes(cbc_update(key.ljust(32, b"\0")))
    keyfile = tmp_path / "xz.key"
    keyfile.write_bytes(key + b"xyz\nsecond line\n")
    with open(upd, "rb") as f:
        iso = open_image("aescbc_sector_iso", f, str(keyfile))
        names = [name for name, _, _ in iso9660.files(iso)]
        assert names == ["images/app.rev", "images/images.tar.gz"]
        assert iso9660.member(iso, "images/app.rev").read() == b"2.00\n"
    keyfile.write_bytes(b"another key\n")
    with open(upd, "rb") as f, pytest.raises(KeyMismatch):
        aescbc_sector_iso.open_image(f, str(keyfile))


def test_reads_across_sector_boundaries(luks):
    upd, key = luks
    whole = payload()
    with open(upd, "rb") as f:
        iso = open_image("luks1_iso", f, str(key))
        for start, n in ((0, 1), (511, 2), (1000, 3000), (len(whole) - 10, 50)):
            iso.seek(start)
            assert iso.read(n) == whole[start:start + n]


def test_the_steps_write_the_payloads_and_nothing_of_the_key(luks, tmp_path, capsys):
    upd, key = luks
    out = tmp_path / "extract"
    out.mkdir()
    prepare.decrypt("luks1_iso", "images/images.tar.gz:Image", str(key), str(upd), str(out / "Image"))
    assert (out / "Image").read_bytes() == kernel_image()
    prepare.payload(str(out / "Image"), str(out))
    assert sorted(os.listdir(out)) == ["initramfs.cpio", "kernel.config"]
    assert (out / "kernel.config").read_bytes() == CONFIG
    assert (out / "initramfs.cpio").read_bytes() == CPIO
    printed = capsys.readouterr()
    for secret in (PASSPHRASE.strip(), MASTER_KEY, MASTER_KEY.hex().encode()):
        assert secret not in (printed.out + printed.err).encode()
        for name in os.listdir(out):
            assert secret not in (out / name).read_bytes()


def test_decrypt_names_a_missing_kernel(luks, tmp_path):
    upd, key = luks
    with pytest.raises(SystemExit, match="holds no vmlinux"):
        prepare.decrypt("luks1_iso", "images/images.tar.gz:vmlinux", str(key), str(upd), str(tmp_path / "Image"))
