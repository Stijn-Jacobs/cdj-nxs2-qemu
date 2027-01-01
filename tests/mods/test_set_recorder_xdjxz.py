# SPDX-License-Identifier: GPL-2.0-or-later
"""The set_recorder library for the XDJ-XZ (mods/set_recorder/xdjxz/preload.c), built
on the host into the small player of tests/mods/setlog_player_xdjxz.c: it finds the
player's functions by their names in the program, and takes the knobs out of the
frames of the mixer's chip."""
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import zlib

import pytest

import recset
from recorder import library_log
from helpers import path

CC = shutil.which("gcc") or shutil.which("cc")
FOLDER = path("mods", "set_recorder", "xdjxz")
BLOCKS = 3000
SYMTAB, STRTAB = 2, 3


def _source():
    with open(os.path.join(FOLDER, "facts.h"), encoding="utf-8") as f:
        return f.read()


def _names():
    """The names the library looks for, in its order."""
    source = _source()
    short = dict(re.findall(r'#define (DJ_IF|ONE_DECK) "(\w+)"', source))
    listed = re.search(r"place_names\[\] = \{(.*?)\n\};", source, re.S).group(1)
    return ["".join(part.strip('"') if part[0] == '"' else short[part] for part in line.strip(" ,").split())
            for line in listed.strip().splitlines()]


def _program(names):
    """A program of nothing but symbols: each name at its place in the list, from 1."""
    text, symbols = b"\0", bytes(16)
    for at, name in enumerate(["other"] + names):
        symbols += struct.pack("<IIIBBH", len(text), at or 0x1234, 4, 0x11, 0, 1)
        text += name.encode() + b"\0"
    head = 52 + 3 * 40
    section = lambda kind, at, size, link, each: struct.pack("<10I", 0, kind, 0, 0, at, size, link, 0, 4, each)
    return (b"\x7fELF\1\1\1".ljust(16, b"\0") + struct.pack("<HHIIIIIHHHHHH", 2, 40, 1, 0, 0, 52, 0, 52, 0, 0, 40, 3, 0)
            + bytes(40) + section(SYMTAB, head, len(symbols), 2, 16) + section(STRTAB, head + len(symbols), len(text), 0, 0)
            + symbols + text)


@pytest.fixture(scope="module")
def record(tmp_path_factory):
    if not CC or not sys.platform.startswith("linux"):
        pytest.skip("no C compiler for Linux")

    def run(program):
        folder = tmp_path_factory.mktemp("xdjxz")
        stick = folder / "stick" / "PIONEER REC"
        stick.mkdir(parents=True)
        (folder / "program").write_bytes(program)
        subprocess.run([CC, "-O1", "-Wall", "-no-pie", "-fno-pie", "-Wno-int-to-pointer-cast", "-o", str(folder / "player"),
                        "-DPROGRAM_SIZE=%d" % len(program), "-DPROGRAM_CRC=%du" % zlib.crc32(program),
                        path("tests", "mods", "setlog_player_xdjxz.c"), "-ldl", "-lpthread"], check=True)
        subprocess.run([str(folder / "player"), str(stick), str(BLOCKS)], cwd=folder, check=True, timeout=60)
        return stick
    return run


def test_the_deck_and_the_knobs_are_in_the_log(record, tmp_path):
    log = record(_program(_names())) / "REC001.SET"
    recset.convert([str(log)], str(tmp_path / "set"))
    lines = [json.loads(line) for line in open(tmp_path / "set" / "set.jsonl", encoding="utf-8")]
    at = {(e["event"], e["deck"]): e for e in lines}
    assert at["set", 0]["value"]["player"] == "XDJ-XZ"
    assert at["load", 1]["value"]["file"] == "/media/usb1/sda1/Contents/a.wav" and ("load", 2) not in at
    assert at["play", 1]["t"] == pytest.approx(64 * 1000 / 44100, abs=0.002)

    found = library_log.records(log.read_bytes())
    with open(os.path.join(FOLDER, "record.json"), encoding="utf-8") as f:
        asked = library_log.Asked(found[0][3].decode(), json.load(f))
    values = {}
    for kind, number, frame, data in found:
        if kind == "V":
            deck, name, value = asked.value(number, data)
            values.setdefault((deck, name), []).append((frame, value))
    fader = values[1, "fader_knob"]
    assert [value for _f, value in fader] == pytest.approx([1, 511 / 1023])
    assert 64 * 2000 <= fader[1][0] < 64 * 2032      # with the sound, not when the log has time
    # A knob is in the log from when it came, and one that never came is not.
    assert [value for _f, value in values[2, "fader_knob"]] == [0] and values[2, "fader_knob"][0][0] >= 64 * 1500
    assert (1, "trim_knob") not in values and (0, "master_knob") not in values
    assert values[1, "xfader_side"] == [(0, 2)] and values[2, "xfader_side"] == [(0, 1)]
    assert [value for _f, value in values[0, "beatfx_type"]] == [0, 2]
    assert [value for _f, value in values[2, "color_type"]] == [0, 6]

    assert at["color", 1]["value"] == 1 and at["color_fx", 1]["value"] == "FILTER" and ("color", 2) not in at
    assert at["xfader", 0]["value"] == pytest.approx(0, abs=0.001)
    fx = [(e["t"], e["value"]) for e in lines if e["event"] == "beatfx"]
    assert [value for _t, value in fx] == [
        {"name": name, "on": on, "deck": 2, "time_ms": 375, "depth": None, "quantize": False}
        for name, on in ((None, False), ("ECHO", True))]
    assert fx[1][0] == pytest.approx(64 * 1500 / 44100, abs=0.25)
    assert (found[-1][0], found[-1][2]) == ("E", 64 * BLOCKS)


def test_a_program_without_one_of_the_names_is_left_alone(record):
    assert os.listdir(record(_program(_names()[:-1]))) == ["REC001.WAV"]


def test_the_list_of_names_is_as_long_as_that_of_their_numbers():
    numbers = re.search(r"enum \{\s*DJ = NAME\(0\),(.*?)NAMES_END", _source(), re.S).group(1)
    assert len(re.findall(r"\w+", numbers)) + 1 == len(_names()) == len(set(_names()))


def test_the_audio_thread_has_room_for_every_knob():
    deck, mixer = (re.search(r"%s_reads\[\] = \{(.*?)\n\};" % name, _source(), re.S)[1] for name in ("deck", "mixer"))
    assert 2 * deck.count(" KNOB,") + mixer.count(" KNOB,") == int(re.search(r"#define KNOBS (\d+)", _source())[1])
