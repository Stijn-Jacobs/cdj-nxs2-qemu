# SPDX-License-Identifier: GPL-2.0-or-later
"""What the stand-in sends while a set is recorded (linux/standin/kinds/record.c,
built on the host into the small player of tests/linux/standin_record.c): the
values it is asked for by symbol name, when they change and with the frame they
belong to, the whole master, and the name of a symbol that is not there."""
import os
import shutil
import socket
import struct
import subprocess
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
CC = shutil.which("gcc") or shutil.which("cc")
ASK = """object dj engine_get
table 0 curve 8
read 0 block i32 engine_position @dj 1
read 1 tick f32 engine_knob @dj 0
read 2 tick str engine_file @dj 0
read 3 tick out:0x8 engine_loop @out @dj 7
read 4 tick frame 0 0 1
read 5 tick i32 engine_gone @dj
object mixer mixer_get
sound 1 @mixer 8 16 - @mixer 8 8
tail 0 @mixer 8 16 - @mixer 8 8
go
keep 1 2
keep 0 2
"""


@pytest.fixture(scope="module")
def player(tmp_path_factory):
    if not CC or not sys.platform.startswith("linux"):
        pytest.skip("no C compiler for Linux")
    out = str(tmp_path_factory.mktemp("record") / "player")
    subprocess.run([CC, "-O1", "-Wall", "-o", out, os.path.join(HERE, "standin_record.c"), "-ldl", "-lpthread"],
                   check=True)
    return out


def _records(player, tmp_path, blocks=700):
    path = str(tmp_path / "port")
    with socket.socket(socket.AF_UNIX) as listener:
        listener.bind(path)
        listener.listen()
        run = subprocess.Popen([player, path, str(blocks)])
        conn = listener.accept()[0]
        conn.sendall(ASK.encode())
        got = b"".join(iter(lambda: conn.recv(65536), b""))
    assert run.wait() == 0
    out, at = [], 0
    while at < len(got):
        kind, number, size, frame = struct.unpack_from("<BBHI", got, at)
        out.append((chr(kind), number, frame, got[at + 8:at + 8 + size]))
        at += 8 + size
    assert at == len(got)
    return out


def test_the_values_and_the_master_share_one_clock(player, tmp_path):
    records = _records(player, tmp_path)
    assert [r[3] for r in records if r[0] == "F"] == [struct.pack("<4I", 44100, 4, 24, 0)]
    assert [r[3] for r in records if r[0] == "T"] == [struct.pack("<4H", 1, 2, 3, 4)]
    assert [r[3] for r in records if r[0] == "E"] == [b"engine_gone"]
    sound = [r for r in records if r[0] == "S"]
    assert [frame for _k, _n, frame, _d in sound] == list(range(0, 700 * 64, 64))
    assert all(struct.unpack_from("<i", data)[0] == frame for _k, _n, frame, data in sound)

    values = {n: [(frame, data) for kind, number, frame, data in records if kind == "V" and number == n]
              for n in range(6)}
    assert values[0] == [(64 * i + 64, struct.pack("<i", 64 * i + 1)) for i in range(700)]
    # The others are read by the port's own thread up to 50 times a second, and sent when they changed.
    knob, path = values[1], values[2]
    assert [data for _f, data in knob] == [struct.pack("<f", 0.25), struct.pack("<f", 0.5)]
    assert [data for _f, data in path] == [b"", b"/media/a.wav"]
    assert knob[0][0] == path[0][0] == 0
    assert 99 * 64 <= knob[1][0] < path[1][0] < 700 * 64 and path[1][0] >= 199 * 64
    # What was so at the start comes before the first block's sound.
    order = [r[0] for r in records]
    assert order.index("S") > max(i for i, r in enumerate(records) if r[0] == "V" and r[2] == 0 and r[1])
    assert values[3] == [(0, struct.pack("<i", 1007))]
    assert values[4] == [(0, struct.pack("<i", 0x201))]
    assert values[5] == []


@pytest.mark.skipif(struct.calcsize("P") != 8, reason="the player's structures as laid out with 64-bit pointers")
def test_a_decks_sound_and_what_an_effect_adds_to_it(player, tmp_path):
    records = [r for r in _records(player, tmp_path) if r[0] == "D"]
    deck, tail = ([r for r in records if r[1] == number] for number in (1, 0))
    # What came before the last RECORD_LAG frames, and one block in WET_LOOK looked at.
    frames = [frame for _k, _n, frame, _d in deck]
    assert frames == [64 * i for i in range(len(frames))] and 400 < len(frames) < 560
    assert {len(data) for _k, _n, _f, data in tail} == {4}
    left = [struct.unpack_from("<f", data)[0] for _k, _n, _f, data in deck]
    assert [i for i, v in enumerate(left) if v != -1] == list(range(0, len(left), 8))
    assert max(left[:100:8]) < 1e-9 and all(v == pytest.approx(0.01, rel=0.01) for v in left[104::8])
    for _k, _n, frame, data in deck[:100:9]:
        assert struct.unpack_from("<2f", data, 4) == pytest.approx([frame / 65536 / 2] * 2)


def test_a_sound_that_is_not_wanted_does_not_come(player, tmp_path, monkeypatch):
    monkeypatch.setattr(sys.modules[__name__], "ASK", ASK.replace("keep 1 2", "keep 1 1").replace("keep 0 2", "keep 0 0"))
    records = [r for r in _records(player, tmp_path) if r[0] == "D"]
    assert {number for _k, number, _f, _d in records} == {1}
    assert {struct.unpack_from("<f", data)[0] for _k, _n, _f, data in records} == {-1}
