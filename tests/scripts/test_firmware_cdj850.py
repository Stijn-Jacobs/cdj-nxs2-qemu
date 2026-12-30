# SPDX-License-Identifier: GPL-2.0-or-later
"""CDJ-850: pin the C850MAIN.UPD container profile values (size, hash, label)."""
import hashlib
import os
import pathlib
import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]


def _find_c850():
    env = os.environ.get("C850_UPD")
    if env:
        return pathlib.Path(env)
    for rel in ("C850MAIN.UPD", "extract/cdj850/C850MAIN.UPD", "fw/C850MAIN.UPD"):
        cand = (ROOT / rel).resolve()
        if cand.is_file():
            return cand
    return ROOT / "C850MAIN.UPD"


C850 = _find_c850()
stock = pytest.mark.skipif(not C850.is_file(), reason="C850MAIN.UPD is not on this machine")
UNPACK_SHA256 = "26c8bfe933afc1e08a05dc65513303f1343a570d1e87f2734d60316e87c01591"


def _packed():
    # The MAIN region of the update, flash 0x60000-0x200000.
    return C850.read_bytes()[0x60000:0x200000]


@stock
def test_c850_header():
    from launcher import model
    data = C850.read_bytes()
    assert len(data) == 2156300
    assert hashlib.sha256(data).hexdigest() == model.load("cdj850").upd_sha256[0]
    assert data.find(b"CDJ-850 MAIN") == 0x60000


@stock
def test_prepare_c850(tmp_path):
    # Real entry is launcher.firmware.prepare (brief's `run_steps` does not
    # exist); call signature mirrors test_prepare_names_the_model_on_a_hash_mismatch.
    from launcher import firmware, model
    m = model.load("cdj850")
    out = firmware.prepare(str(C850), out=str(tmp_path / "out"), model=m, say=lambda s: None)
    flash = pathlib.Path(out, "extract", "flash_cdj850.bin").read_bytes()
    assert len(flash) == 0x400000
    assert flash[:0x200000] == C850.read_bytes()[:0x200000]
    assert flash[0x200000:].count(0xFF) == 0x200000


def test_c850_dsp_decode_synthetic():
    # Hand-built record sample: 3 byte-sends with known expected bytes
    # (synthetic vectors only — never firmware bytes), interleaved with
    # strobe/gate noise that the decoder must exclude.
    from scripts.dev.debug.cdj850.dsp_decode import SITES, decode_image
    PEDRL, PEIORL = 0x202, 0x206
    CD0E_STROBE = (0x0C0FCD2C, 0x5080, 0x0C0FCD54, 0x5180)

    def word(hi_nib, clock):
        return ((hi_nib << 12) | 0x080 | (0x100 if clock else 0)) & 0xFFFF

    recs = []
    recs.append((0x0C0FD7CC, 6559, PEDRL, 2, 0x01C0))  # bring-up, ignored
    expected = bytearray()
    for hi, lo in ((0x3, 0xC), (0x0, 0x7), (0xA, 0x5)):
        w = [word(hi, False), word(hi, True), word(hi, False),
             word(lo, False), word(lo, True)]
        for pc, val in zip(SITES, w):
            recs.append((pc, 6811, PEDRL, 2, val))
        expected.append((hi << 4) | lo)
        # CD0E strobe pair + unrelated PEDRL/PEIORL noise between sends.
        recs.append((CD0E_STROBE[0], 6811, PEDRL, 2, CD0E_STROBE[1]))
        recs.append((CD0E_STROBE[2], 6811, PEDRL, 2, CD0E_STROBE[3]))
        recs.append((0x0C0FCA02, 6811, PEIORL, 2, 0xF1C0))
        recs.append((0x0C0FC918, 6811, PEDRL, 2, 0x50C0))
    assert decode_image(recs) == bytes(expected) == b"\x3c\x07\xa5"


@stock
def test_c850_unpack_map():
    # Packed-MAIN -> SDRAM decoder map: unpack the update's MAIN region
    # and pin length + SHA (byte-matches live SDRAM code/rodata).
    from scripts.firmware.lzss_decode import unpack
    flat = _packed()
    assert int.from_bytes(flat[0x20:0x24], "big") == 0x19E6E6
    image = unpack(flat, 0x24)
    assert len(image) == 0x39231E
    assert hashlib.sha256(image).hexdigest() == UNPACK_SHA256
