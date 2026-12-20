# SPDX-License-Identifier: GPL-2.0-or-later
"""firmware/formats: the .UPD manifest, and the two S-record image views the
installed images depend on (the sparse one keeps each record's checksum byte
where the next record does not overwrite it)."""

import os
import sys

import pytest

EMU = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if EMU not in sys.path:
    sys.path.insert(0, EMU)

from firmware.formats import lzss, srec, upd  # noqa: E402


def s1(addr, data):
    body = bytes([len(data) + 3]) + addr.to_bytes(2, "big") + data
    return b"S1" + (body + bytes([0xFF - sum(body) & 0xFF])).hex().upper().encode()


def test_the_manifest_splits_the_sections():
    data = b"3\r\n2\r\nabcde"
    assert upd.manifest(data) == ([3, 2], 6)
    assert upd.section(data, 1) == b"abc"
    assert upd.section(data, 2) == b"de"
    assert upd.section(data, 3) is None


def test_the_sparse_view_keeps_the_checksum_in_a_gap():
    recs = list(srec.records([s1(0x100, b"\x11\x22"), s1(0x102, b"\x33"), s1(0x108, b"\x44")], keep_sum=True))
    lo, image, cover = srec.sparse(recs)
    sum2 = recs[1][1][-1]
    assert lo == 0x100
    assert bytes(image) == b"\x11\x22\x33" + bytes([sum2]) + b"\0" * 4 + b"\x44" + bytes([recs[2][1][-1]])
    assert bytes(cover) == b"\1\1\1\1\0\0\0\0\1\1"


def test_the_flat_view_is_erased_flash_without_checksums():
    recs = list(srec.records([s1(0x100, b"\x11"), s1(0x103, b"\x22")]))
    assert srec.flat(recs) == (0x100, bytearray(b"\x11\xff\xff\x22"))
    assert srec.flat(recs, base=0xFE, size=8)[1] == bytearray(b"\xff\xff\x11\xff\xff\x22\xff\xff")


def test_a_bad_record_is_skipped_unless_verified():
    bad = s1(0x100, b"\x11")[:-2] + b"00"
    assert list(srec.records([bad, b"S1zz"])) == [(0x100, b"\x11")]
    with pytest.raises(ValueError):
        list(srec.records([bad], verify=True))


def test_lzss_round_trips():
    data = b"the quick brown fox " * 50
    assert lzss.unpack(lzss.pack(data), 0) == data
