# SPDX-License-Identifier: GPL-2.0-or-later
"""scripts/dev/debug/usb_trace.py: the blocks of a CDJ_USB_TRACE log named as
the files of a FAT16 stick made here."""
import os
import struct
import sys

import pytest

EMU = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(EMU, "scripts", "dev", "debug"))
import usb_trace  # noqa: E402

START, FAT_SECTORS, ROOT_ENTRIES, CLUSTER = 63, 4, 32, 2     # a partition at 63, two sectors a cluster
ROOT = START + 1 + 2 * FAT_SECTORS
FIRST = ROOT + ROOT_ENTRIES * 32 // 512


def entry(short, attr, cluster, size=0, long_name=""):
    """A directory entry, after the long-name entries of `long_name`."""
    text = (long_name + "\0").encode("utf-16-le")
    parts = [text[i:i + 26].ljust(26, b"\xff") for i in range(0, len(text), 26)] if long_name else []
    out = b"".join(bytes([n + 1 | (0x40 if n + 1 == len(parts) else 0)]) + p[:10] + bytes([0x0F, 0, 0]) + p[10:22]
                   + bytes(2) + p[22:] for n, p in reversed(list(enumerate(parts))))
    return out + short.ljust(11).encode() + bytes([attr]) + bytes(14) + struct.pack("<HI", cluster, size)


@pytest.fixture
def stick(tmp_path):
    """PIONEER/exportExt.pdb in clusters 3 and 5, SONG.MP3 in cluster 4."""
    data = bytearray((FIRST + 8 * CLUSTER) * 512)
    data[446:462] = bytes([0x80, 0, 0, 0, 0x06, 0, 0, 0]) + struct.pack("<II", START, 100)
    boot = START * 512
    struct.pack_into("<HBHBH", data, boot + 11, 512, CLUSTER, 1, 2, ROOT_ENTRIES)
    struct.pack_into("<H", data, boot + 22, FAT_SECTORS)
    struct.pack_into("<6H", data, boot + 512, 0xFFF8, 0xFFFF, 0xFFFF, 5, 0xFFFF, 0xFFFF)

    def put(sector, content):
        data[sector * 512:sector * 512 + len(content)] = content
    put(ROOT, entry("TESTSTICK", 0x08, 0) + entry("PIONEER", 0x10, 2) + entry("SONG    MP3", 0x20, 4, 900))
    put(FIRST, entry(".", 0x10, 2) + entry("..", 0x10, 0) + entry("EXPORT~1PDB", 0x20, 3, 1500, "exportExt.pdb"))
    path = tmp_path / "stick.img"
    path.write_bytes(data)
    return str(path)


def test_a_log_names_the_files_in_the_order_they_were_read(stick, tmp_path, capsys):
    log = tmp_path / "usb.log"
    log.write_text("noise\ncdj-usb read lba=%d bytes=512\ncdj-usb read lba=%d bytes=1024\n"
                   "cdj-usb read lba=%d bytes=512\ncdj-usb write lba=%d bytes=512\n"
                   % (ROOT, FIRST + 3 * CLUSTER, FIRST + 2 * CLUSTER, FIRST + 2 * CLUSTER))
    assert usb_trace.main([str(log), stick]) == 0
    assert [line.split(None, 1) for line in capsys.readouterr().out.splitlines()] == [
        ["512", "(the stick's own tables)"], ["1024", "PIONEER/exportExt.pdb"], ["512", "SONG.MP3"]]


def test_a_transfer_over_two_files_counts_for_both(stick):
    with open(stick, "rb") as f:
        fat = usb_trace.Fat(f.read())
    read, lines = usb_trace.files_read(fat, [("read", FIRST + CLUSTER, 2 * CLUSTER * 512)])
    assert read == {"PIONEER/exportExt.pdb": 1024, "SONG.MP3": 1024}
    assert lines[0][1] == "PIONEER/exportExt.pdb"


def test_an_empty_log_and_another_image_are_said(stick, tmp_path, capsys):
    log = tmp_path / "usb.log"
    log.write_text("")
    assert usb_trace.main([str(log), stick]) == 1
    log.write_text("cdj-usb read lba=0 bytes=512\n")
    other = tmp_path / "other.img"
    other.write_bytes(bytes(4096))
    assert usb_trace.main([str(log), str(other)]) == 2
    assert "not a FAT16" in capsys.readouterr().err
