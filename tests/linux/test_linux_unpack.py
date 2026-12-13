# SPDX-License-Identifier: GPL-2.0-or-later
"""The Linux players' firmware steps (linux/unpack/, linux/prepare.py) on
synthetic updates: a LUKS1 volume and an AES-CBC sector image, each holding a
small ISO 9660 image with images/images.tar.gz, whose Image carries a gzip
kernel config and a gzip newc initramfs, as the XDJ-AZ's and the XDJ-XZ's do.
The keys are made up here; no Pioneer bytes are involved.
"""
import gzip
import hashlib
import hmac
import io
import os
import stat
import struct
import sys
import tarfile
import zlib

import pytest

EMU = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if EMU not in sys.path:
    sys.path.insert(0, EMU)

pytest.importorskip("cryptography")
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes  # noqa: E402

from helpers import cpio_entries  # noqa: E402
from linux import prepare  # noqa: E402
from linux.unpack import KeyMismatch, aescbc_sector_iso, atcfw, cramfs, iso9660, luks1_iso, open_image  # noqa: E402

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
    return b"\0" * 4096 + gzip.compress(CONFIG, mtime=0) + b"\xaa" * 100 + gzip.compress(CPIO, mtime=0) + b"\0" * 64


def payload():
    tar_bytes = io.BytesIO()
    with tarfile.open(fileobj=tar_bytes, mode="w") as tar:
        data = kernel_image()
        info = tarfile.TarInfo("./Image")
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))
    # mtime=0: "w:gz" stamps the clock into the gzip header, so two calls a second apart differ.
    tgz = gzip.compress(tar_bytes.getvalue(), mtime=0)
    image = iso_image({"images/images.tar.gz": tgz, "images/app.rev": b"2.00\n"})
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


def cbc_update(key, image=None):
    image = image or payload()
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


def test_luks1_opens_the_volume_behind_a_decoy_header(tmp_path):
    decoy = luks1_update(MASTER_KEY[::-1], b"decoy")[:SECTOR]
    upd = tmp_path / "CDJ3000X.UPD"
    upd.write_bytes(decoy + luks1_update(MASTER_KEY, PASSPHRASE))
    key = tmp_path / "test.key"
    key.write_bytes(PASSPHRASE)
    with open(upd, "rb") as f:
        assert open_image("luks1_iso", f, str(key)).read() == payload()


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


def test_payload_allows_a_kernel_without_a_config(tmp_path):
    # The CDJ-3000X's vendor kernel from v1.70 carries no embedded config.
    image = tmp_path / "Image"
    image.write_bytes(b"\0" * 4096 + gzip.compress(CPIO, mtime=0) + b"\0" * 64)
    prepare.payload(str(image), str(tmp_path))
    assert sorted(os.listdir(tmp_path)) == ["initramfs.cpio"]
    assert (tmp_path / "initramfs.cpio").read_bytes() == CPIO


def test_payload_still_needs_the_initramfs(tmp_path):
    image = tmp_path / "Image"
    image.write_bytes(b"\0" * 4096 + gzip.compress(CONFIG, mtime=0) + b"\0" * 64)
    with pytest.raises(SystemExit, match="no gzip stream holding initramfs.cpio"):
        prepare.payload(str(image), str(tmp_path))


def test_decrypt_names_a_missing_kernel(luks, tmp_path):
    upd, key = luks
    with pytest.raises(SystemExit, match="holds no vmlinux"):
        prepare.decrypt("luks1_iso", "images/images.tar.gz:vmlinux", str(key), str(upd), str(tmp_path / "Image"))


def test_decrypt_takes_the_kernel_from_an_image_inside_the_image(tmp_path):
    # The CDJ-3000's update carries its RK3399 system as an ISO inside its own.
    outer = iso_image({"images/INNER.iso": payload(), "images/app.rev": b"3.22\n"})
    key = b"0123456789abcdefghijklmnopqrstu"
    upd = tmp_path / "C3K.UPD"
    upd.write_bytes(cbc_update(key.ljust(32, b"\0"), outer + bytes(-len(outer) % SECTOR)))
    keyfile = tmp_path / "c3k.key"
    keyfile.write_bytes(key + b"\n")
    prepare.decrypt("aescbc_sector_iso", "images/INNER.iso:images/images.tar.gz:Image", str(keyfile), str(upd),
                    str(tmp_path / "Image"))
    assert (tmp_path / "Image").read_bytes() == kernel_image()


def cramfs_image(tree):
    """A little-endian cramfs as mkcramfs writes it, from {name: node}: a dict
    is a directory, bytes a file (0644), ("link", target), ("chr", major,
    minor)."""
    img = bytearray(76)

    def inode(mode, size, namelen, offset):
        return struct.pack("<III", mode, size, namelen // 4 | offset // 4 << 6)

    def put_data(data):
        img.extend(bytes(-len(img) % 4))
        start = len(img)
        blocks = [zlib.compress(data[i:i + cramfs.BLOCK]) for i in range(0, len(data), cramfs.BLOCK)]
        end, ends = start + 4 * len(blocks), []
        for b in blocks:
            end += len(b)
            ends.append(end)
        img.extend(struct.pack("<%dI" % len(ends), *ends) + b"".join(blocks))
        return start

    def put_dir(entries):
        img.extend(bytes(-len(img) % 4))
        start, slots = len(img), []
        for name, node in sorted(entries.items()):
            enc = name.encode() + bytes(-len(name) % 4)
            slots.append((len(img), node, len(enc)))
            img.extend(bytes(12) + enc)
        size = len(img) - start
        for at, node, namelen in slots:
            if isinstance(node, dict):
                offset, isize = put_dir(node)
                mode = stat.S_IFDIR | 0o755
            elif isinstance(node, bytes):
                offset, isize, mode = put_data(node), len(node), stat.S_IFREG | 0o644
            elif node[0] == "link":
                offset, isize, mode = put_data(node[1].encode()), len(node[1]), stat.S_IFLNK | 0o777
            else:
                offset, isize, mode = 0, node[1] << 8 | node[2], stat.S_IFCHR | 0o600
            img[at:at + 12] = inode(mode, isize, namelen, offset)
        return start if size else 0, size

    root, size = put_dir(tree)
    img[0:16] = struct.pack("<IIII", cramfs.MAGIC, len(img), 0, 0)
    img[16:32] = b"Compressed ROMFS"
    img[64:76] = inode(stat.S_IFDIR | 0o755, size, 0, root)
    return bytes(img)


BUSYBOX = bytes(range(256)) * 40
ROOTFS = {"bin": {"busybox": BUSYBOX, "sh": ("link", "busybox")},
          "dev": {"console": ("chr", 5, 1)},
          "etc": {"inittab": b"::sysinit:/etc/rc.d/rcS\n"},
          "root": {}}


def test_cramfs_entries_parents_first_with_their_payloads():
    got = list(cramfs.entries(cramfs_image(ROOTFS)))
    assert [(path, stat.S_IFMT(mode)) for path, mode, _ in got] == [
        ("/bin", stat.S_IFDIR), ("/bin/busybox", stat.S_IFREG), ("/bin/sh", stat.S_IFLNK),
        ("/dev", stat.S_IFDIR), ("/dev/console", stat.S_IFCHR),
        ("/etc", stat.S_IFDIR), ("/etc/inittab", stat.S_IFREG), ("/root", stat.S_IFDIR)]
    payloads = {path: payload for path, _, payload in got}
    # Over two blocks, each compressed on its own.
    assert payloads["/bin/busybox"] == BUSYBOX
    assert payloads["/bin/sh"] == b"busybox"
    assert payloads["/dev/console"] == (5, 1)


def test_cramfs_refuses_another_image():
    with pytest.raises(ValueError, match="not a little-endian cramfs"):
        list(cramfs.entries(bytes(128)))


def targz(members):
    """A tar.gz of {name: bytes, or None for a directory}, in that order."""
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as tar:
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            if data is None:
                info.type, info.mode = tarfile.DIRTYPE, 0o775
                tar.addfile(info)
            else:
                info.size, info.mode = len(data), 0o755
                tar.addfile(info, io.BytesIO(data))
    return out.getvalue()


def test_rootfs_is_the_cramfs_then_each_tarball_at_its_mount_point(tmp_path, capsys):
    key = b"0123456789abcdefghijklmnopqrstu"
    image = iso_image({"images/rootfs.cramfs": cramfs_image(ROOTFS),
                       "images/pdj.tar.gz": targz({"pdj/": None, "pdj/rbp": b"\x7fELF player"}),
                       "images/settings.tar.gz": targz({"./": None})})
    upd = tmp_path / "XDJXZ.UPD"
    upd.write_bytes(cbc_update(key.ljust(32, b"\0"), image))
    keyfile = tmp_path / "xz.key"
    keyfile.write_bytes(key + b"\n")
    out = tmp_path / "initramfs.cpio"
    prepare.rootfs("aescbc_sector_iso", str(keyfile), str(upd), str(out),
                   ["images/rootfs.cramfs:/", "images/pdj.tar.gz:/root", "images/settings.tar.gz:/root/settings"])
    got = cpio_entries(out.read_bytes())
    assert list(got) == ["bin", "bin/busybox", "bin/sh", "dev", "dev/console", "etc", "etc/inittab", "root",
                         "root/pdj", "root/pdj/rbp", "root/settings"]
    assert got["bin/busybox"] == (stat.S_IFREG | 0o644, BUSYBOX)
    assert got["bin/sh"] == (stat.S_IFLNK | 0o777, b"busybox")
    assert got["dev/console"] == (stat.S_IFCHR | 0o600, (5, 1))
    assert got["root/pdj/rbp"] == (stat.S_IFREG | 0o755, b"\x7fELF player")
    assert got["root/settings"] == (stat.S_IFDIR | 0o775, b"")
    assert key not in out.read_bytes() and key not in capsys.readouterr().out.encode()


def uimage_with_logos(logos):
    """A stand-in 32-bit vendor uImage: a header, then a gzip-compressed
    kernel linked at 0x80008000 holding a struct linux_logo for each
    (width, height, clut, pixels)."""
    base = 0x80008000
    vmlinux = bytearray(0x100)
    for width, height, clut, pixels in logos:
        at_clut = len(vmlinux)
        vmlinux += clut + bytes(-len(clut) % 4)
        at_pixels = len(vmlinux)
        vmlinux += pixels + bytes(-len(pixels) % 4)
        vmlinux += struct.pack("<IIIIII", 3, width, height, len(clut) // 3, base + at_clut, base + at_pixels)
    return b"\x27\x05\x19\x56" + bytes(60) + b"zImage decompressor" + gzip.compress(bytes(vmlinux))


def test_bootlogo_is_the_largest_logo_in_the_vendor_kernel_as_a_ppm(tmp_path, capsys):
    key = b"0123456789abcdefghijklmnopqrstu"
    clut = bytes([0, 0, 0, 255, 255, 255, 200, 0, 30])
    penguin = (2, 2, clut, bytes([33, 33, 33, 33]))
    panel = (3, 2, clut, bytes([32, 33, 34, 34, 33, 32]))
    image = iso_image({"images/uImage": uimage_with_logos([penguin, panel])})
    upd = tmp_path / "XDJXZ.UPD"
    upd.write_bytes(cbc_update(key.ljust(32, b"\0"), image))
    keyfile = tmp_path / "xz.key"
    keyfile.write_bytes(key + b"\n")
    out = tmp_path / "bootlogo.ppm"
    assert prepare.main(["bootlogo", "aescbc_sector_iso", "images/uImage", "--key", str(keyfile), str(upd),
                         str(out)]) == 0
    assert out.read_bytes() == (b"P6\n3 2\n255\n" + bytes([0, 0, 0, 255, 255, 255, 200, 0, 30,
                                                          200, 0, 30, 255, 255, 255, 0, 0, 0]))
    assert "bootlogo.ppm: 3x2" in capsys.readouterr().out


def test_bootlogo_names_a_kernel_without_one(tmp_path):
    key = b"0123456789abcdefghijklmnopqrstu"
    upd = tmp_path / "XDJXZ.UPD"
    upd.write_bytes(cbc_update(key.ljust(32, b"\0"), iso_image({"images/uImage": uimage_with_logos([])})))
    keyfile = tmp_path / "xz.key"
    keyfile.write_bytes(key + b"\n")
    with pytest.raises(SystemExit, match="images/uImage holds no boot logo"):
        prepare.main(["bootlogo", "aescbc_sector_iso", "images/uImage", "--key", str(keyfile), str(upd),
                      str(tmp_path / "bootlogo.ppm")])


# -- ATCFW001 container (the newer RK3399 updates' GCM-wrapped kernel tarball) --

def _fake_updater(secret, fold=(0xe0, 0x100, 0x110, 0xf0)):
    """A minimal aarch64 ELF whose read-only data carries the ATCFW001 magic
    and four constants that fold to `secret`, laid out as the real updater has
    them (magic at base+0x30, constants at the `fold` offsets)."""
    a, b, c, d = fold
    block_a, block_c = os.urandom(16), os.urandom(16)
    block_b = bytes(x ^ y for x, y in zip(block_a, secret[:16]))
    block_d = bytes(x ^ y for x, y in zip(block_c, secret[16:]))
    ro = bytearray(0x200)
    ro[0x30:0x38] = b"ATCFW001"
    for off, val in ((a, block_a), (b, block_b), (c, block_c), (d, block_d)):
        ro[off:off + 16] = val
    eh, sh = 0x40, 0x40
    shoff = eh + len(ro)
    out = bytearray(shoff + 2 * sh)
    out[:4], out[4], out[5] = b"\x7fELF", 2, 1
    struct.pack_into("<Q", out, 0x28, shoff)
    struct.pack_into("<HHH", out, 0x3a, sh, 2, 0)
    out[eh:eh + len(ro)] = ro
    struct.pack_into("<IIQQQQ", out, shoff + sh, 0, 1, 0, 0x10000, eh, len(ro))
    return bytes(out)


def _atcfw_container(plaintext, secret, chunk=4096,
                     kdf_label=b"ATCFW001-KDF\x00", aad_label=b"ATCFW001-CHUNK-AAD\x00"):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    hdr = bytearray(0x80)
    hdr[:8] = b"ATCFW001"
    hdr[0x10:0x24] = os.urandom(0x14)
    count = -(-len(plaintext) // chunk)
    struct.pack_into("<I", hdr, 0x24, len(plaintext))
    struct.pack_into("<I", hdr, 0x2c, chunk)
    struct.pack_into("<I", hdr, 0x30, count)
    nonce = os.urandom(8)
    hdr[0x38:0x40] = nonce
    key = hmac.new(secret, kdf_label + bytes(hdr[0x10:0x14]) + bytes(hdr[0x14:0x24]),
                   hashlib.sha256).digest()
    g = AESGCM(key)
    body = bytearray()
    for i in range(count):
        piece = plaintext[i * chunk:(i + 1) * chunk]
        aad = aad_label + bytes(hdr) + struct.pack("<II", i, len(piece))
        ctt = g.encrypt(nonce + struct.pack("<I", i), piece, aad)
        body += struct.pack("<I", len(ctt) - 16) + ctt
    return bytes(hdr) + bytes(body)


def test_atcfw_folds_the_secret_from_the_updater():
    secret = hashlib.sha256(b"seed").digest()
    assert atcfw._secret(_fake_updater(secret)) == secret


def test_atcfw_decrypts_a_multi_chunk_container():
    secret = hashlib.sha256(b"seed").digest()
    up = _fake_updater(secret)
    pt = bytes(i & 0xFF for i in range(9000))
    assert atcfw.decrypt(_atcfw_container(pt, secret), up) == pt


def test_atcfw_decrypts_the_rk3399_fw_build():
    secret = hashlib.sha256(b"seed").digest()
    kdf_label, aad_label, fold = atcfw.SCHEMES[1]
    up = _fake_updater(secret, fold)
    pt = bytes(i & 0xFF for i in range(9000))
    container = _atcfw_container(pt, secret, kdf_label=kdf_label, aad_label=aad_label)
    assert atcfw.decrypt(container, up) == pt


def test_atcfw_plain_tarball_passes_a_plain_gzip_through():
    up = _fake_updater(hashlib.sha256(b"seed").digest())
    plain = io.BytesIO(b"\x1f\x8b\x08 a plain gzip stream")
    assert atcfw.plain_tarball(plain, lambda: io.BytesIO(up)).read() == b"\x1f\x8b\x08 a plain gzip stream"


def test_atcfw_plain_tarball_decrypts_a_container():
    secret = hashlib.sha256(b"seed").digest()
    up = _fake_updater(secret)
    pt = bytes(i & 0xFF for i in range(5000))
    out = atcfw.plain_tarball(io.BytesIO(_atcfw_container(pt, secret)), lambda: io.BytesIO(up))
    assert out.read() == pt
