# SPDX-License-Identifier: GPL-2.0-or-later
"""The flat-image update container (CDJ-850, CDJ-350): LZSS reference encoder,
build and check, and patch_update.py's version bump.

Synthetic vectors only, except the stock-file tests, which skip when
C850MAIN.UPD or C350MAIN.UPD is not on this machine (they are Pioneer's and
never committed).
"""
import hashlib
import os
import random
import types

import pytest

from firmware import flat_update
from helpers import run_script


def _find(name, env, extract):
    if os.environ.get(env):
        return os.environ[env]
    for p in (name, "extract/%s/%s" % (extract, name), "fw/" + name):
        if os.path.exists(p):
            return p
    return name


C850 = _find("C850MAIN.UPD", "C850_UPD", "cdj850")
C350 = _find("C350MAIN.UPD", "C350_UPD", "cdj350")
STOCK_SHA = "12ed34539d844e4c3d9230eebccbc31f0b6ff2ac4d813455084987c53beac3b7"
STOCK_IMAGE_LEN = 0x38FFE0
STOCK_IMAGE_SHA256 = "a048888cec0352136d7eefc3e3d1d44bde6cea52476e28a2f7636902b5d52a75"


def _samples():
    rnd = random.Random(850)
    text = b"CDJ-850 test vector " * 40
    return [
        b"",
        b"A",
        b"ABCDEFGHIJKLMNOPQ",                 # 17 bytes, shorter than F
        b"ABCDEFGHIJKLMNOPQR",                # exactly F
        b" " * 5000,                          # matches into the fill
        b"\x00" * 9000,
        text,
        bytes(rnd.randrange(256) for _ in range(6000)),
        bytes(rnd.choice(b"\x00\x09\x0b\x20\xff") for _ in range(12000)),
    ]


@pytest.mark.parametrize("data", _samples(), ids=lambda d: "len%d" % len(d))
def test_pack_tree_round_trips(data):
    from scripts.firmware.lzss_decode import unpack
    from firmware.formats.lzss import pack_tree
    assert unpack(pack_tree(data), 0) == data


def test_pack_tree_is_not_larger_than_greedy_on_text():
    from firmware.formats.lzss import pack, pack_tree
    data = b"".join(b"line %05d of a repetitive log\n" % (i % 97)
                    for i in range(400))
    assert len(pack_tree(data)) <= len(pack(data))


def _fake_base():
    """A made-up base: recovery image at 0x20000 in the same format, label
    at 0x60000. No firmware bytes."""
    from firmware.formats.packed import pack
    base = bytearray(b"\xA5" * flat_update.PACKED_OFF)
    rec = pack(b"recovery " * 50, ">")
    base[0x20000:0x20000 + len(rec)] = rec
    base[0x60000:0x60020] = b"CDJ-850 MAIN".ljust(16, b"\0") + b"1.13".ljust(16, b"\0")
    return bytes(base)


@pytest.fixture
def fake_player(monkeypatch):
    """flat_update.player() answering with a profile whose stock boot region
    is _fake_base()'s."""
    boot = hashlib.sha256(_fake_base()[:flat_update.BOOT_LEN]).hexdigest()
    m = types.SimpleNamespace(id="cdj850", title="CDJ-850", fw_version="1.13", boot_sha256=boot)
    monkeypatch.setattr(flat_update, "player",
                        lambda upd: m if upd[0x60000:0x6000C] == b"CDJ-850 MAIN" else None)


def test_encode_and_check_synthetic(fake_player):
    base = _fake_base()
    image = bytes(range(256)) * 64 + b"\x00\x09" * 1000
    out = flat_update.encode(base, image)
    assert out[:flat_update.PACKED_OFF] == base
    assert flat_update.packed_problem(out, flat_update.PACKED_OFF) is None
    assert len(out) == flat_update.packed_end(out) + flat_update.PAD_LEN
    assert not any(out[-flat_update.PAD_LEN:])
    assert flat_update.decode(out) == image
    assert flat_update.check(out, image) == []


def test_check_catches_bad_checksum_and_missing_label(fake_player):
    out = bytearray(flat_update.encode(_fake_base(), b"hello" * 100))
    out[flat_update.PACKED_OFF + 10] ^= 0x01
    out[0x60000] = ord("X")
    problems = flat_update.check(bytes(out))
    assert any(p.startswith("MAIN: checksum") for p in problems)
    assert any("label" in p for p in problems)


def test_encode_refuses_foreign_boot_region(fake_player):
    base = bytearray(_fake_base())
    base[0x100] ^= 0xFF
    with pytest.raises(ValueError, match="boot region"):
        flat_update.encode(bytes(base), b"x" * 100)


def test_encode_refuses_oversize_main(fake_player):
    rnd = random.Random(1)
    big = bytes(rnd.randrange(256) for _ in range(0x1A0000))
    with pytest.raises(ValueError, match="past the MAIN region"):
        flat_update.encode(_fake_base(), big)


def test_set_version_rewrites_only_the_label_version(fake_player):
    base = flat_update.encode(_fake_base(), b"v" * 300)
    out = flat_update.set_version(base, "1.14")
    assert out[0x60010:0x60020] == b"1.14".ljust(16, b"\0")
    assert out[:0x60010] == base[:0x60010]
    assert out[0x60020:] == base[0x60020:]
    assert flat_update.version(out) == "1.14"
    assert flat_update.check(out) == []


@pytest.mark.parametrize("bad", ["1.2", "11.13", "v1.13", "1.13a", ""])
def test_set_version_rejects_other_shapes(bad):
    with pytest.raises(ValueError, match="D.DD"):
        flat_update.set_version(_fake_base(), bad)


stock = pytest.mark.skipif(not os.path.exists(C850), reason="C850MAIN.UPD is not on this machine")
stock350 = pytest.mark.skipif(not os.path.exists(C350), reason="C350MAIN.UPD is not on this machine")


@stock
def test_stock_checks_ok_and_decodes_to_pinned_image():
    upd = open(C850, "rb").read()
    assert flat_update.check(upd) == []
    image = flat_update.decode(upd)
    assert len(image) == STOCK_IMAGE_LEN
    assert hashlib.sha256(image).hexdigest() == STOCK_IMAGE_SHA256


@stock
def test_stock_repack_is_byte_identical():
    upd = open(C850, "rb").read()
    out = flat_update.encode(upd, flat_update.decode(upd))
    assert hashlib.sha256(out).hexdigest() == STOCK_SHA
    assert out == upd


@stock
def test_patch_update_bumps_the_version_and_changes_nothing_else(tmp_path):
    out = tmp_path / "C850MAIN.UPD"
    r = run_script("modtools/patch_update.py", "--model", "cdj850", "--version", "1.14", os.path.abspath(C850), out)
    assert r.returncode == 0, r.stdout + r.stderr
    upd, new = open(C850, "rb").read(), out.read_bytes()
    assert flat_update.version(new) == "1.14"
    assert new == flat_update.set_version(upd, "1.14")


@stock350
def test_cdj350_update_is_identified_and_checks_ok():
    upd = open(C350, "rb").read()
    assert flat_update.identify(upd, "cdj350") == ("MAIN", "1.14")
    assert flat_update.identify(upd, "cdj850") is None
    assert flat_update.check(upd) == []


@stock350
def test_cdj350_round_trip_is_unchanged():
    upd = open(C350, "rb").read()
    image = flat_update.decode(upd)
    out = flat_update.encode(upd, image)
    assert flat_update.check(out, image) == []
    assert out == upd
