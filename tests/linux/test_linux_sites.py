# SPDX-License-Identifier: GPL-2.0-or-later
"""The patch rows of the Linux players (linux/sites.py): each row's site is
found by the code around it in the player's ELF file, exactly once, and goes
into the guest's table as an address and the words the stand-in checks; the
matcher it shares with the SH-4 mods (sigpatch.masked_hits); and the rows of
the family and mod tables themselves."""
import glob
import io
import os
import struct
import sys

import pytest

EMU = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if EMU not in sys.path:
    sys.path.insert(0, EMU)

from linux import cpio, image, sites  # noqa: E402

sigpatch = sites.sigpatch

BASE = 0x400000


def elf64(code, data_size=0x40):
    """A little-endian ELF64 executable: a header, two program headers, then
    `code` in an executable LOAD at BASE + its file offset, and zeros in a
    data LOAD after it."""
    start = 0x40 + 2 * 0x38
    head = b"\x7fELF" + bytes([2, 1, 1]) + bytes(9) + struct.pack("<HHIQQQIHHHHHH", 2, 0xB7, 1, BASE, 0x40, 0, 0,
                                                                     0x40, 0x38, 2, 0x40, 0, 0)
    text = struct.pack("<IIQQQQQQ", 1, 5, 0, BASE, BASE, start + len(code), start + len(code), 0x1000)
    data = struct.pack("<IIQQQQQQ", 1, 6, start + len(code), 0x800000, 0x800000, data_size, data_size, 0x1000)
    return head + text + data + code + bytes(data_size)


def words(*ws):
    return struct.pack("<%dI" % len(ws), *ws)


CODE_START = 0x40 + 2 * 0x38


def address(word_index):
    return BASE + CODE_START + 4 * word_index


def row(args, name="test"):
    return "%s - patch %s\n" % (name, args)


def test_masked_hits_match_only_the_masked_bits_at_the_step():
    data = bytes([0, 0x12, 0x34, 0x56, 0, 0x12, 0x99, 0x56])
    want, mask = bytes([0x12, 0x30, 0x56]), bytes([0xFF, 0xF0, 0xFF])
    assert sigpatch.masked_hits(data, want, mask) == [1]
    assert sigpatch.masked_hits(data, want, bytes([0xFF, 0, 0xFF])) == [1, 5]
    assert sigpatch.masked_hits(data, want, bytes([0xFF, 0, 0xFF]), step=2) == []
    assert sigpatch.masked_hits(data, want, bytes([0xFF, 0, 0xFF]), lo=1, step=4) == [1, 5]
    assert sigpatch.masked_hits(data, want, bytes([0xFF, 0, 0xFF]), hi=7) == [1]
    with pytest.raises(SystemExit):
        sigpatch.masked_hits(data, want, bytes(3))


def test_a_signature_is_words_with_digit_wildcards_and_gaps():
    want, mask = sigpatch.word_signature("9???00?1,*2,d65f03c0")
    assert want == words(0x90000001, 0, 0, 0xd65f03c0)
    assert mask == words(0xF000FF0F, 0, 0, 0xFFFFFFFF)


def test_the_code_segments_of_a_32_and_a_64_bit_player():
    assert sites.code_segments(elf64(words(1, 2))) == [(0, CODE_START + 8, BASE)]
    head = b"\x7fELF" + bytes([1, 1, 1]) + bytes(9) + struct.pack("<HHIIIIIHHHHHH", 2, 0x28, 1, 0x8000, 0x34, 0, 0,
                                                                     0x34, 0x20, 2, 0x28, 0, 0)
    phdrs = struct.pack("<8I", 1, 0x1000, 0x9000, 0x9000, 0x400, 0x400, 5, 0x1000) + \
        struct.pack("<8I", 1, 0x2000, 0x20000, 0x20000, 0x100, 0x200, 6, 0x1000)
    assert sites.code_segments(head + phdrs) == [(0x1000, 0x400, 0x9000)]


def test_a_row_found_once_gets_its_address_and_the_words_the_stand_in_checks():
    elf = elf64(words(0xd503201f, 0xf2e81ca2, 0x52800803, 0xf9000260))
    table = row("sig=f2e81ca2,52800803 off=4 new=0x52804003 knob=CDJ_X") + "udev /proc/udev_* mailbox dir=/run/cdj\n"
    assert sites.place(table, elf) == \
        "test - patch at=%#x prev=0xf2e81ca2 old=0x52800803 new=0x52804003 knob=CDJ_X\n" % address(2) + \
        "udev /proc/udev_* mailbox dir=/run/cdj\n"


def test_a_wildcard_digit_lets_the_branch_offsets_differ():
    for target in (0x94000010, 0x97ffff00):
        elf = elf64(words(0xaa1503e0, target, 0x11000673, 0x2a1303e1))
        got = sites.place(row("sig=aa1503e0,9???????,11000673 off=8 new=0x52800213"), elf)
        assert "at=%#x prev=%#x old=0x11000673" % (address(2), target) in got


def test_a_call_is_written_to_where_the_signatures_own_call_goes():
    # Word 4 calls 0x100 words on; the patched word 0 must call the same place.
    elf = elf64(words(0x90002bdb, 0x910243f7, 0x9120c37b, 0x9101e3e0, 0x94000100) + bytes(0x500))
    got = sites.place(row("sig=?0?????b,910243f7,*1,9101e3e0,94?????? off=0 new=bl@16"), elf).split()
    assert dict(w.split("=", 1) for w in got[3:])["new"] == "%#x" % (0x94000000 | 0x104)


def test_a_run_of_words_is_written_with_each_call_from_its_own_place():
    # Word 1 calls 0x100 words on, to word 0x101; the run puts that call in words 0 and 2.
    elf = elf64(words(0xaa1503e0, 0x94000100, 0x11000673) + bytes(0x500))
    got = sites.place(row("sig=aa1503e0,9???????,11000673 off=0 new=bl@4,0xd503201f,bl@4"), elf).split()
    assert dict(w.split("=", 1) for w in got[3:])["new"] == "0x94000101,0xd503201f,0x940000ff"


@pytest.mark.parametrize("code,why", [
    (words(0xf2e81ca2, 0x52800803, 0xf2e81ca2, 0x52800803), "in the player 2 times"),
    (words(0xf2e81ee2, 0x52800803), "in the player 0 times"),
])
def test_a_row_not_found_exactly_once_is_left_out_and_reported(code, why, capsys):
    assert sites.place(row("sig=f2e81ca2,52800803 off=4 new=0x52804003", "xdjaz_block"), elf64(code)) == ""
    assert "stand-in xdjaz_block left out: its code is " + why in capsys.readouterr().out


def test_a_row_with_a_count_is_written_at_every_place():
    elf = elf64(words(0, 0xe3a02040, 0xe1a05000, 7, 0xe3a02040, 0xe1a05000))
    signature = "sig=e3a02040,e1a05000 off=0 new=0xe3a02c02 "
    got = sites.place(row(signature + "count=2"), elf)
    assert got == "".join("test - patch at=%#x prev=%#x old=0xe3a02040 new=0xe3a02c02\n" % at
                          for at in ((address(1), 0), (address(4), 7)))
    assert sites.place(row(signature + "count=3"), elf) == ""


def test_code_outside_the_executable_segment_is_not_a_site():
    elf = bytearray(elf64(words(0, 0)))
    elf[-8:] = words(0xf2e81ca2, 0x52800803)
    assert sites.place(row("sig=f2e81ca2,52800803 off=4 new=0x52804003"), bytes(elf)) == ""


def test_a_row_without_a_signature_or_without_a_player_is_left_out(capsys):
    elf = elf64(words(0xf2e81ca2, 0x52800803))
    assert sites.place(row("at=0x1a31bb8 prev=0xf2e81ca2 old=0x52800803 new=0x52804003"), elf) == ""
    assert sites.place(row("sig=f2e81ca2,52800803 off=4 new=0x52804003"), None) == ""
    out = capsys.readouterr().out
    assert "names no code to find its site by" in out and "the player is not in the image" in out


def test_the_player_is_read_out_of_the_initramfs(tmp_path):
    buf = io.BytesIO()
    w = cpio.Writer(buf)
    w.dir("/home/root/pdj", 0o755)
    w.file("/home/root/pdj/EP147", b"\x7fELF player", 0o755)
    w.file("/home/root/pdj/EP147.conf", b"odd", 0o644)
    w.close()
    path = tmp_path / "initramfs.cpio"
    path.write_bytes(buf.getvalue())
    assert cpio.member(str(path), "/home/root/pdj/EP147") == b"\x7fELF player"
    assert cpio.member(str(path), "/home/root/pdj/EP145") is None


def patch_rows():
    tables = [os.path.join(EMU, "linux", "families", family, "standins.tbl") for family in ("rk3399-pdj", "imx6-pdj")]
    tables += sorted(glob.glob(os.path.join(EMU, "mods", "*", "*", "standins.tbl")))
    return [(os.path.relpath(t, EMU), w[0], dict(a.split("=", 1) for a in w[3:]))
            for t in tables for w in image._words(t) if w[2] == "patch"]


@pytest.mark.parametrize("table,name,args", patch_rows())
def test_every_patch_row_names_its_site_by_code_that_holds_its_branches(table, name, args):
    want, mask = sigpatch.word_signature(args["sig"])
    at = int(args["off"], 0)
    run = args["new"].split(",")
    assert "at" not in args and at % 4 == 0 and at + 4 * len(run) <= len(want), (table, name)
    assert 0xFF in mask
    for off, new in enumerate(run):
        off = at + 4 * off
        if new.startswith("bl@"):
            call = int(new[3:], 0)
            assert struct.unpack_from("<I", mask, call)[0] & 0xFC000000 == 0xFC000000
            assert struct.unpack_from("<I", want, call)[0] & 0xFC000000 == 0x94000000
            continue
        new = int(new, 0)
        if new & 0x7C000000 == 0x14000000:
            # A branch written as a word must land inside the code the signature checked.
            to = off + 4 * (((new & 0x3FFFFFF) ^ 0x2000000) - 0x2000000)
            assert 0 <= to < len(want) and struct.unpack_from("<I", mask, to)[0], (table, name)
