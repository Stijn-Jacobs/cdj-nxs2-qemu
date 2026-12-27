# SPDX-License-Identifier: GPL-2.0-or-later
"""assemble.py: it knows every routine of every mod, and --check fails on a
.bin that is not its .s. That the committed ones are is a CI job of its own,
with the cross assemblers."""
import glob
import os
import sys

import pytest

import assemble
from helpers import path

# the CDJ-850's DSP56371, encoded by hand
BY_HAND = {path("mods", "dsp_probe", "cdj850", "dsp_dspprobe.s")}


def test_every_routine_in_the_mod_folders_is_assembled():
    known = [os.path.normpath(source) for routines in assemble.IMAGES.values() for source, _ in routines()]
    found = {os.path.normpath(s) for folder in (("mods", "*", "*"), ("modtools", "memory"))
             for s in glob.glob(path(*folder, "*.s"))}
    assert len(known) == len(set(known))
    assert set(known) == found - {os.path.normpath(s) for s in BY_HAND}


@pytest.fixture
def routine(tmp_path, monkeypatch):
    source = tmp_path / "main_x.s"
    source.write_text("nop\n")
    (tmp_path / "main_x.bin").write_bytes(b"\x09\x00")
    monkeypatch.setattr(assemble, "EMU", str(tmp_path))
    monkeypatch.setattr(assemble, "IMAGES", {"main": lambda: [(str(source), lambda s: b"\x0b\x00")]})
    return tmp_path / "main_x.bin"


def test_check_names_a_stale_routine_and_leaves_it(routine, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["assemble.py", "--check"])
    with pytest.raises(SystemExit, match="main_x.bin"):
        assemble.main()
    assert routine.read_bytes() == b"\x09\x00"


def test_assembling_writes_the_routine_and_check_then_passes(routine, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["assemble.py", "main"])
    assemble.main()
    assert routine.read_bytes() == b"\x0b\x00"
    monkeypatch.setattr(sys, "argv", ["assemble.py", "--check"])
    assemble.main()


def test_an_unknown_image_prints_usage(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["assemble.py", "display"])
    with pytest.raises(SystemExit, match="usage"):
        assemble.main()
