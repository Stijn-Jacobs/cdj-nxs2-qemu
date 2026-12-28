# SPDX-License-Identifier: GPL-2.0-or-later
"""The set_recorder library for the XDJ-RX3 (mods/set_recorder/xdjrx3/preload.c),
built on the host into the small player of tests/mods/setlog_player.c, and what
recset.py makes of its log: one clock with the WAVs, a track mark, a cut off
recording, a program it does not know, and a stick it cannot write to."""
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import wave

import pytest

import recset
from helpers import path

CC = shutil.which("gcc") or shutil.which("cc")
FOLDER = path("mods", "set_recorder", "xdjrx3")
setfile = next(r for r in recset.readers() if r.__file__.startswith(FOLDER))

BLOCKS, MARK = 5000, 2500
with open(os.path.join(FOLDER, "record.json"), encoding="utf-8") as _file:
    UNIT = json.load(_file)["sound_unit"]


@pytest.fixture(scope="module")
def player(tmp_path_factory):
    if not CC or not sys.platform.startswith("linux"):
        pytest.skip("no C compiler for Linux")
    out = str(tmp_path_factory.mktemp("setlog") / "player")
    subprocess.run([CC, "-O1", "-Wall", "-no-pie", "-fno-pie", "-Wno-int-to-pointer-cast", "-o", out,
                    path("tests", "mods", "setlog_player.c"), "-ldl", "-lpthread"], check=True)
    return out


def _record(player, tmp_path, *cut, program="123456789"):
    stick = tmp_path / "stick" / "PIONEER REC"
    stick.mkdir(parents=True, exist_ok=True)
    (tmp_path / "program").write_text(program)
    run = subprocess.run([player, str(stick), str(BLOCKS), str(MARK), *cut], cwd=tmp_path, check=True, timeout=60,
                         capture_output=True, text=True)
    (tmp_path / "synced").write_text(run.stdout)
    return stick


def _lines(folder):
    return [json.loads(line) for line in open(os.path.join(folder, "set.jsonl"), encoding="utf-8")]


def test_a_set_and_its_wavs_have_one_clock(player, tmp_path):
    stick = _record(player, tmp_path)
    assert sorted(os.listdir(stick)) == ["REC001.SET", "REC001.WAV", "REC002.WAV"]
    recset.convert([str(stick / "REC001.SET")], str(tmp_path / "set"))
    with wave.open(str(tmp_path / "set" / "master.wav")) as w:
        frames = struct.unpack("<%dI" % w.getnframes(), w.readframes(w.getnframes()))
    assert frames == tuple(range(64 * BLOCKS))
    lines = _lines(tmp_path / "set")
    at = {(e["event"], e["deck"]): e for e in lines}
    assert at["mark", 0]["t"] == pytest.approx(64 * MARK / 44100, abs=1e-5)
    assert at["load", 1]["value"]["file"] == "/media/usb2/sdb1/Contents/a.wav"
    assert ("load", 2) not in at
    # The deck's first move is seen a block after it began, and the line there is right to 8 samples.
    assert at["play", 1]["t"] == pytest.approx(64 * 1000 / 44100, abs=0.002)
    assert at["stop", 1]["t"] == pytest.approx(64 * 4000 / 44100, abs=0.002)
    jump = at["jump", 1]
    assert jump["t"] == pytest.approx(64 * 3000 / 44100, abs=1e-5)
    assert jump["value"]["from"] - jump["value"]["to"] == pytest.approx(2, abs=0.0005)
    playing = [e for e in lines if e["event"] == "pos" and 64 * 1000 / 44100 < e["t"] < 64 * 2999 / 44100]
    assert len(playing) > 40
    assert all(abs(e["value"] - (441 / 44100 + e["t"] - 64 * 1000 / 44100)) < 0.0003 for e in playing)
    knobs = [(e["t"], e["value"]) for e in lines if e["event"] == "xfader"]
    assert [value for _t, value in knobs] == [-1]
    assert at["beatfx", 0]["value"]["depth"] == 0.25


def test_a_wav_is_synced_after_it_got_its_name(player, tmp_path):
    _record(player, tmp_path)
    assert (tmp_path / "synced").read_text() == "2\n"


def test_the_log_is_small(player, tmp_path):
    stick = _record(player, tmp_path)
    found = setfile.records((stick / "REC001.SET").read_bytes())
    assert len([r for r in found if r[0] == "P"]) < 2 * 2 * (64 * BLOCKS / 44100) + 30
    fader = [r for r in found if r[0] == "V" and struct.unpack("<f", r[3][:4].ljust(4, b"\0"))[0] == 0.5]
    assert len(fader) == 1 and 64 * 2000 <= fader[0][2] < 64 * 2000 + 44100
    assert found[-1][0] == "E" and found[-1][2] == 64 * BLOCKS


def test_a_recording_that_was_cut_off(player, tmp_path):
    stick = _record(player, tmp_path, "cut")
    assert sorted(os.listdir(stick)) == ["REC001.SET", "REC001.WAV", "RECTMP.WAV"]
    recset.convert([str(stick / "REC001.SET")], str(tmp_path / "set"))
    assert any(e["event"] == "play" for e in _lines(tmp_path / "set"))
    with wave.open(str(tmp_path / "set" / "master.wav")) as w:
        assert w.getnframes() == 64 * BLOCKS
    whole = (stick / "REC001.SET").read_bytes()
    assert setfile.records(whole[:-3]) == setfile.records(whole)[:-1]


@pytest.mark.parametrize("program", ["123456780", "12345678"])
def test_another_program_is_left_alone(player, tmp_path, program):
    stick = _record(player, tmp_path, program=program)
    assert sorted(os.listdir(stick)) == ["REC001.WAV", "REC002.WAV"]


def test_a_log_that_cannot_be_written_costs_the_recording_nothing(player, tmp_path):
    (tmp_path / "stick" / "PIONEER REC" / "RECTMP.SET").mkdir(parents=True)
    stick = _record(player, tmp_path)
    assert sorted(os.listdir(stick)) == ["REC001.WAV", "REC002.WAV", "RECTMP.SET"]
    assert (stick / "REC002.WAV").stat().st_size == 44 + 4 * 64 * (BLOCKS - MARK)


def test_the_log_has_every_value_the_set_log_is_made_of():
    with open(os.path.join(FOLDER, "record.json"), encoding="utf-8") as f:
        spec = json.load(f)
    with open(os.path.join(FOLDER, "preload.c"), encoding="utf-8") as f:
        source = f.read()
    deck, mixer = re.search(r"deck_reads\[\] = \{(.*?)\n\};.*?mixer_reads\[\] = \{(.*?)\n\};", source, re.S).groups()
    names = [re.findall(r'\{ "(\w+)", (\w+)', part) for part in (deck, mixer)]
    asked = [[(name, "I32" if kind.startswith("out:") else kind.upper()) for name, kind in
              ((name, read.split()[1]) for name, read in spec[part].items() if not name.startswith(("position", "beatfx_depth", "color_parameter")))]
             for part in ("deck_reads", "mixer_reads")]
    assert sorted(names[0]) == sorted(asked[0])
    assert sorted(names[1]) == sorted(asked[1] + [("beatfx_level", "F32"), ("color_parameter", "F32")])
    tables = re.findall(r'\{ "(\w+)", "(\w+)", 0x\w+, (\d+) \}', source)
    size = {"u16": 2, "f32": 4}
    assert {name: (kind, int(n) // size[kind]) for name, kind, n in tables} == \
        {name: (kind, n) for name, (_symbol, kind, n) in spec["tables"].items()}


def test_the_sound_of_an_effect_and_its_tail_are_kept(player, tmp_path):
    """An effect on deck 1 from block 1500 to 1800, with a tail after the fader to 2000; one on the
    master from 4000 to 4200. Deck 2 is scratched from 2600 to 2700."""
    stick = _record(player, tmp_path)
    recset.convert([str(stick / "REC001.SET")], str(tmp_path / "set"))
    lines = _lines(tmp_path / "set")
    pieces = [(e["deck"], e["value"]) for e in lines if e["event"] == "audio" and e["value"]["role"] == "effects"]
    pieces.sort(key=lambda piece: piece[1]["begin"])
    assert [deck for deck, _ in pieces] == [1, 2, 0]
    deck, scratch, master = (piece for _, piece in pieces)
    second = 64 / 44100
    assert 0 < 1500 * second - deck["begin"] < 0.26 and deck["start"] == deck["begin"]
    # One block in 8 of a tail is looked at.
    assert 1991 * second + 0.05 <= deck["end"] <= 2001 * second + 0.05 and deck["names"] == ["FILTER"]
    assert 4200 * second <= master["end"] < 4200 * second + 0.2 and master["names"] == ["ECHO"]
    assert scratch["names"] == ["scratch"] and scratch["begin"] < 2600 * second < 2700 * second <= scratch["end"]
    assert scratch["end"] < 2700 * second + 0.2
    assert (master["file"], master["start"]) == ("master.wav", 0)
    data = (tmp_path / "set" / deck["file"]).read_bytes()
    assert struct.unpack_from("<HH", data, 20) == (3, 2) and len(data) == 44 + struct.unpack_from("<I", data, 40)[0]
    # Until the effect every frame of the deck is its number at half, in steps of 2^-23, brought to the tracks' level.
    first, unit = round(deck["begin"] * 44100), UNIT
    for i in range(0, 1499 * 64 - first):         # the blocks count from 1
        assert struct.unpack_from("<f", data, 44 + 8 * i)[0] == pytest.approx((first + i) / 2 ** 24 / unit)
    assert master["before_master"]
    kept = [r for r in setfile.records((stick / "REC001.SET").read_bytes()) if r[0] == "D"]
    assert {number for _k, number, _f, _d in kept} == {0, 1, 2}
