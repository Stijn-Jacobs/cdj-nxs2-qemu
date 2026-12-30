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
from recorder import library_log
from helpers import path

CC = shutil.which("gcc") or shutil.which("cc")
FOLDER = path("mods", "set_recorder", "xdjrx3")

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


def _record(player, tmp_path, *cut, program="123abc456789"):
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
    assert at["beatfx", 0]["value"]["quantize"] is False
    # The effect goes on and off at the end of the block it did so in, however late the log's thread is.
    fx = [e["t"] for e in lines if e["event"] == "beatfx"]
    assert fx[1:] == [pytest.approx(64 * block / 44100, abs=1e-5) for block in (4000, 4200)]


def test_a_log_without_the_quantize_key_says_nothing_of_it(player, tmp_path):
    log = _record(player, tmp_path) / "REC001.SET"
    log.write_bytes(log.read_bytes().replace(b"beatfx_quantize", b"beatfx_unknown_"))
    recset.convert([str(log)], str(tmp_path / "set"))
    fx = [e["value"] for e in _lines(tmp_path / "set") if e["event"] == "beatfx"]
    assert fx and not any("quantize" in value for value in fx)


def test_what_was_so_at_the_start_comes_before_the_first_position(player, tmp_path):
    stick = _record(player, tmp_path)
    first = {}
    for kind, number, frame, _data in library_log.records((stick / "REC001.SET").read_bytes()):
        if kind in "VP":
            first.setdefault((kind, number), frame)
    assert {frame for (kind, _number), frame in first.items() if kind == "V"} == {0}
    assert all(frame > 0 for (kind, _number), frame in first.items() if kind == "P")


def test_a_wav_is_synced_after_it_got_its_name(player, tmp_path):
    _record(player, tmp_path)
    assert (tmp_path / "synced").read_text() == "2\n"


def test_the_log_is_small(player, tmp_path):
    stick = _record(player, tmp_path)
    found = library_log.records((stick / "REC001.SET").read_bytes())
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
    assert library_log.records(whole[:-3]) == library_log.records(whole)[:-1]


def _said_of_wavs(capsys):
    return [line for line in capsys.readouterr().out.splitlines() if line.startswith("REC00")]


def _header(wav):
    """Where its data begins."""
    return wav.index(b"data") + 8


NO_SOUND = {"empty": lambda wav: b"", "zeros": lambda wav: bytes(len(wav)), "header": lambda wav: wav[:_header(wav)],
            "header of no length": lambda wav: wav[:4] + bytes(4) + wav[8:_header(wav) - 4] + bytes(4)}


@pytest.mark.parametrize("lost", [("REC001.WAV",), ("REC002.WAV",), ("REC001.WAV", "REC002.WAV")])
@pytest.mark.parametrize("how", NO_SOUND)
def test_a_wav_without_sound_is_silence_in_its_place(player, tmp_path, capsys, how, lost):
    stick = _record(player, tmp_path)
    recset.convert([str(stick / "REC001.SET")], str(tmp_path / "whole"))
    capsys.readouterr()
    with wave.open(str(stick / "REC001.WAV")) as w:
        first = len(w.readframes(w.getnframes()))
    for name in lost:
        (stick / name).write_bytes(NO_SOUND[how]((stick / name).read_bytes()))
    recset.convert([str(stick / "REC001.SET")], str(tmp_path / "set"))
    said = _said_of_wavs(capsys)
    assert [line.split(" has no sound")[0] for line in said] == list(lost)
    # What the log has of the decks is all there. Only where the second WAV begins is known less exactly, with both lost.
    if len(lost) == 1:
        assert _lines(tmp_path / "set") == _lines(tmp_path / "whole")
    with wave.open(str(tmp_path / "whole" / "master.wav")) as w:
        whole, form = w.readframes(w.getnframes()), w.getparams()
    with wave.open(str(tmp_path / "set" / "master.wav")) as w:
        assert w.getparams() == form
        sound = w.readframes(w.getnframes())
    want = (bytes(first) if "REC001.WAV" in lost else whole[:first]) + (
        bytes(len(whole) - first) if "REC002.WAV" in lost else whole[first:])
    assert sound == want


def test_a_wav_whose_header_has_no_length_is_taken_whole(player, tmp_path, capsys):
    stick = _record(player, tmp_path)
    recset.convert([str(stick / "REC001.SET")], str(tmp_path / "whole"))
    assert not _said_of_wavs(capsys)
    first, second = (stick / name for name in ("REC001.WAV", "REC002.WAV"))
    wav, at = first.read_bytes(), _header(first.read_bytes())
    first.write_bytes(wav[:4] + bytes(4) + wav[8:])
    wav = second.read_bytes()
    second.write_bytes(wav[:4] + bytes(4) + wav[8:at - 4] + bytes(4) + wav[at:])
    recset.convert([str(stick / "REC001.SET")], str(tmp_path / "set"))
    assert [line.split(" has no right length")[0] for line in _said_of_wavs(capsys)] == ["REC001.WAV", "REC002.WAV"]
    for name in ("master.wav", "set.jsonl"):
        assert (tmp_path / "set" / name).read_bytes() == (tmp_path / "whole" / name).read_bytes()


def test_a_file_that_is_no_wav_is_refused(player, tmp_path):
    stick = _record(player, tmp_path)
    (stick / "REC001.WAV").write_bytes(b"something else entirely")
    with pytest.raises(ValueError, match="is no WAV"):
        recset.convert([str(stick / "REC001.SET")], str(tmp_path / "set"))


@pytest.mark.parametrize("program", ["123abc456780", "123abc45678", "023abc456789"])
def test_another_program_is_left_alone(player, tmp_path, program):
    stick = _record(player, tmp_path, program=program)
    assert sorted(os.listdir(stick)) == ["REC001.WAV", "REC002.WAV"]


def test_a_program_with_a_patch_in_its_code_is_the_same_program(player, tmp_path):
    assert (_record(player, tmp_path, program="123xyz456789") / "REC001.SET").exists()


def test_a_log_that_cannot_be_written_costs_the_recording_nothing(player, tmp_path):
    (tmp_path / "stick" / "PIONEER REC" / "RECTMP.SET").mkdir(parents=True)
    stick = _record(player, tmp_path)
    assert sorted(os.listdir(stick)) == ["REC001.WAV", "REC002.WAV", "RECTMP.SET"]
    assert (stick / "REC002.WAV").stat().st_size == 44 + 4 * 64 * (BLOCKS - MARK)


@pytest.mark.parametrize("stick", [[], ["slow"]])
def test_a_knob_is_in_the_log_all_the_way_it_was_turned(player, tmp_path, stick):
    """Also while the log waits for the stick."""
    found = library_log.records((_record(player, tmp_path, *stick) / "REC001.SET").read_bytes())
    names = {int(w[1]): (w[2], w[3]) for w in map(str.split, found[0][3].decode().splitlines()) if w[0] == "value"}
    rows = [(frame // 64, struct.unpack("<f", data)[0]) for kind, number, frame, data in found
            if kind == "V" and names[number] == ("1", "trim_knob")]
    assert rows[0] == (0, 0.25) and rows[-1][1] == 0.25 + 1000 / 8192
    turned = [(at, value) for at, value in rows if 1000 < at < 2000]
    assert all(value == 0.25 + (at - 1000) / 8192 for at, value in turned)
    assert len(turned) > 60 and all(b - a == 16 for (a, _), (b, _) in zip(turned, turned[1:]))


def test_a_band_that_the_isolator_has_shut_is_not_at_0_db(player, tmp_path):
    """The player's own number for it is 0."""
    recset.convert([str(_record(player, tmp_path) / "REC001.SET")], str(tmp_path / "set"))
    said = [(e["event"], e["value"]) for e in _lines(tmp_path / "set") if e["deck"] == 1 and e["event"].startswith("eq_")]
    assert [value for event, value in said if event == "eq_low"] == [0, -26.38, -96, -26.38]
    assert [value for event, value in said if event == "eq_mode"] == ["EQ", "ISOLATOR", "EQ"]


def test_every_knob_has_its_place():
    with open(os.path.join(FOLDER, "preload.c"), encoding="utf-8") as f:
        source = f.read()
    deck, mixer = re.search(r"deck_reads\[\] = \{(.*?)\n\};.*?mixer_reads\[\] = \{(.*?)\n\};", source, re.S).groups()
    assert 2 * deck.count(" KNOB,") + mixer.count(" KNOB,") == int(re.search(r"#define KNOBS (\d+)", source)[1])


def test_the_log_has_every_value_the_set_log_is_made_of():
    with open(os.path.join(FOLDER, "record.json"), encoding="utf-8") as f:
        spec = json.load(f)
    with open(os.path.join(FOLDER, "preload.c"), encoding="utf-8") as f:
        source = f.read()
    deck, mixer = re.search(r"deck_reads\[\] = \{(.*?)\n\};.*?mixer_reads\[\] = \{(.*?)\n\};", source, re.S).groups()
    deck, mixer = (set(re.findall(r'\{ "(\w+)", \w+', part)) for part in (deck, mixer))
    tables = {name: int(size) for name, size in re.findall(r'\{ "(\w+)", "\w+", 0x\w+, (\d+) \}', source)}
    assert {"file", "loaded", "length_ms", "tempo", "keylock", "looping", "loop_in_ms", "loop_out_ms", "cue_ms",
            "color_knob", "color_type", "eq_low", "eq_mid", "eq_high", "eq_mode", *spec["by_hand"]} <= deck
    assert {"beatfx_type", "beatfx_channel", "beatfx_ms", "beatfx_quantize", "beatfx_percent", *spec["log"]["knobs"]} <= mixer
    for law in spec["gains"].values():
        assert {law[key] for key in ("knob", "bank", "side") if key in law} <= deck | mixer
        assert all(tables[name] >= 2 * law["points"] for name in law["tables"])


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
    kept = [r for r in library_log.records((stick / "REC001.SET").read_bytes()) if r[0] == "D"]
    assert {number for _k, number, _f, _d in kept} == {0, 1, 2}


def test_a_slow_stick_gets_no_sound_of_the_effects(player, tmp_path):
    stick = _record(player, tmp_path, "slow")
    assert sorted(os.listdir(stick)) == ["REC001.SET", "REC001.WAV", "REC002.WAV"]
    records = library_log.records((stick / "REC001.SET").read_bytes())
    assert {"A", "T", "V", "P", "N", "E"} == {kind for kind, _n, _f, _d in records}
    assert [r for r in records if r[0] == "N"][-1][3] == b"REC002.WAV" and records[-1][0] == "E"
