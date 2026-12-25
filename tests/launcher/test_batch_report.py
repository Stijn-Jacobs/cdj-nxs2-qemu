# SPDX-License-Identifier: GPL-2.0-or-later
"""launcher/batch_report.py: the tables printed after a batch of runs."""

import os
import struct
import sys

import pytest

EMU = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if EMU not in sys.path:
    sys.path.insert(0, EMU)

from launcher import batch_report  # noqa: E402

SJIS = "波形".encode("shift_jis")


@pytest.fixture
def batch(tmp_path, monkeypatch):
    """Run a1 has a log with Shift-JIS lines, a2's files are empty and a3 has
    none."""
    monkeypatch.setattr(batch_report, "rig_tmp", lambda: str(tmp_path))
    (tmp_path / "run-a1.txt").write_bytes(
        b"NOTE: VERDICT is a title test\nVERDICT LOADED\n"
        b"POSITION yes (title-right bright px = 12, REMAIN px = 34)\n  key 0x10:0x01\r\n")
    (tmp_path / "bridge-main-a1.log").write_bytes(
        SJIS + b" size=10,*P=0\nErrEnd\n[CDJ] FWTRACE 08443252\nE-8302 " + SJIS + b"\n"
        b"qemu-system-sh4: info: c6x[exit]: 1.5 s run " + SJIS * 100 + b"\n")
    (tmp_path / "run-a2.txt").write_bytes(b"")
    (tmp_path / "bridge-main-a2.log").write_bytes(b"")
    (tmp_path / "a1").mkdir()
    (tmp_path / "a1" / "ram-a1-after-01.bin").write_bytes(struct.pack("<I", 0x12345678))


def printed(capsysbinary, report, *args):
    report("a", 3, *args)
    return capsysbinary.readouterr().out.splitlines()


def test_load_skips_a_run_without_a_film(batch, capsysbinary):
    assert printed(capsysbinary, batch_report.load) == [
        b"a1       VERDICT LOADED       POSITION yes/t12/r34 -                      "
        b"  key 0x10:0x01",
        b"a2       -                    -                -                      -"]


def test_errors_and_taps(batch, capsysbinary):
    assert printed(capsysbinary, batch_report.errors) == [
        b"  a1       ErrEnd=1    detailWaveOK=1", b"  a2       ErrEnd=0    detailWaveOK=0",
        b"  a3  (log missing)"]
    assert printed(capsysbinary, batch_report.taps, "0x08443252,0x10") == [
        b"run       verdict       08443252   00000010",
        b"a1        LOADED               1          0",
        b"a2        -                    0          0",
        b"a3        -                    ?          ?   (log missing)"]


def test_snapshots_dash_a_word_outside_the_region(batch, capsysbinary):
    env = {"WORDS": "0x1000 0x2000", "RAMSNAP": "0x1000:0x100"}
    batch_report.snapshots("a", 1, env)
    out, err = capsysbinary.readouterr()
    assert out.splitlines()[-1] == b"a1        LOADED      after   12345678  --------"
    assert b"0x2000 IS OUTSIDE" in err


def test_dsp_cuts_an_exit_line_at_300_bytes(batch, capsysbinary):
    out = printed(capsysbinary, batch_report.dsp)
    assert out[0] == b"  a1  E-8302=1 E-7010=0 arm-busy=0 arm-ok=0"
    assert out[1].startswith(b"      c6x[exit]: 1.5 s run ") and len(out[1]) == 300
