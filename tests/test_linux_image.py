# SPDX-License-Identifier: GPL-2.0-or-later
"""The guest image of a Linux player (linux/cpio.py, linux/image.py): the newc
overlay written from the family's manifest, the stand-in table picked by the
profile, and the guest initrd made of the firmware's initramfs and the overlay.
"""
import io
import os
import stat
import sys

import pytest

EMU = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if EMU not in sys.path:
    sys.path.insert(0, EMU)

from launcher import model  # noqa: E402
from linux import cpio, image  # noqa: E402


def entries(data):
    """{name: (mode, data)} of a newc archive, checking its alignment."""
    out, pos = {}, 0
    while True:
        assert data[pos:pos + 6] == cpio.MAGIC and pos % 4 == 0
        fields = [int(data[pos + 6 + 8 * i:pos + 14 + 8 * i], 16) for i in range(13)]
        mode, uid, gid, size, namesize = fields[1], fields[2], fields[3], fields[6], fields[11]
        name = data[pos + 110:pos + 110 + namesize - 1].decode()
        pos += 110 + namesize
        pos += -pos % 4
        if name == cpio.TRAILER:
            assert pos == len(data)
            return out
        assert (uid, gid) == (0, 0)
        out[name] = (mode, data[pos:pos + size])
        pos += size + -size % 4


def test_writer_entries_read_back_aligned():
    buf = io.BytesIO()
    w = cpio.Writer(buf)
    w.dir("/etc/x", 0o755)
    w.file("/etc/x/a.conf", b"abc", 0o644)
    w.file("/etc/x/empty", b"", 0o600)
    w.symlink("/etc/x/off.service", "/dev/null")
    w.close()
    got = entries(buf.getvalue())
    assert got == {"etc/x": (stat.S_IFDIR | 0o755, b""),
                   "etc/x/a.conf": (stat.S_IFREG | 0o644, b"abc"),
                   "etc/x/empty": (stat.S_IFREG | 0o600, b""),
                   "etc/x/off.service": (stat.S_IFLNK | 0o777, b"/dev/null")}


@pytest.fixture
def xdjaz():
    return model.load("xdjaz")


@pytest.fixture
def standin_so(tmp_path):
    path = tmp_path / "standin.so"
    path.write_bytes(b"\x7fELF not really")
    return str(path)


def test_the_table_holds_the_picked_rows_with_their_frames(xdjaz):
    family = image.family_dir(xdjaz.linux_family)
    table = image.standin_table(family, xdjaz.standins)
    rows = [line.split() for line in table.splitlines()]
    assert sorted({r[0] for r in rows}) == sorted(xdjaz.standins)
    deck = next(r for r in rows if r[1] == "/dev/subucom_spi5.0")
    assert deck[2] == "framelink"
    assert "idle=0201000000000000000400" + "00ffff0000000200" + "02" in " ".join(deck)
    for r in rows:
        args = dict(a.split("=", 1) for a in r[3:])
        if r[2] == "framelink":
            # The idle bytes stop before the CRC, which must fit in the frame.
            assert len(args["idle"]) // 2 <= int(args["crc"], 0) <= int(args["size"], 0) - 2, r
        if r[2] == "patch":
            assert set(args) == {"at", "prev", "old", "new"}, r
    with pytest.raises(ValueError, match="no row named nope"):
        image.standin_table(family, ["subucom", "nope"])


def test_the_overlay_is_the_family_manifest_filled_in_for_the_model(xdjaz, standin_so):
    got = entries(image.overlay(xdjaz, standin_so))
    assert got["usr/lib/cdj/standin.so"] == (stat.S_IFREG | 0o755, b"\x7fELF not really")
    assert got["etc/systemd/system/EP147.service.d/cdj-vm.conf"][0] == stat.S_IFREG | 0o644
    assert got["etc/systemd/system/fix-clock.service"] == (stat.S_IFLNK | 0o777, b"/dev/null")
    start = got["usr/lib/cdj/start-player.sh"]
    assert start[0] == stat.S_IFREG | 0o755
    assert b"exec /home/root/pdj/EP147" in start[1]
    assert b"/run/cdj/udev_usb1" in start[1] and b"mount /media/usb/sda1 vfat" in start[1]
    for name, (_, data) in got.items():
        assert not any(p in name.encode() + data for p in (b"@PLAYER", b"@USB_")), name
    assert got["etc/cdj-standin.tbl"][1].decode() == image.standin_table(
        image.family_dir(xdjaz.linux_family), xdjaz.standins)
    # Same profile, same stand-in: the same bytes, on any host.
    assert image.overlay(xdjaz, standin_so) == image.overlay(xdjaz, standin_so)


def test_guest_initrd_is_the_initramfs_then_the_overlay(xdjaz, standin_so, tmp_path):
    initramfs = b"070701" + b"0" * 102 + b"\0\0"
    (tmp_path / "initramfs.cpio").write_bytes(initramfs)
    path = image.guest_initrd(xdjaz, str(tmp_path), standin_so)
    with open(path, "rb") as f:
        data = f.read()
    assert data == initramfs + image.overlay(xdjaz, standin_so)
    assert (tmp_path / "overlay.cpio").read_bytes() == data[len(initramfs):]

    # Unchanged inputs leave it alone; a new stand-in rebuilds it.
    os.utime(path, (1, 1))
    os.utime(str(tmp_path / "initramfs.cpio"), (0, 0))
    image.guest_initrd(xdjaz, str(tmp_path), standin_so)
    assert os.path.getmtime(path) == 1
    with open(standin_so, "ab") as f:
        f.write(b"v2")
    image.guest_initrd(xdjaz, str(tmp_path), standin_so)
    assert os.path.getmtime(path) != 1
    assert (tmp_path / "guest-initrd.cpio").read_bytes().endswith((tmp_path / "overlay.cpio").read_bytes())
