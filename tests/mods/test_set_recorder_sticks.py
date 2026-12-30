# SPDX-License-Identifier: GPL-2.0-or-later
"""mods/set_recorder/recset.py from the command line: the logs taken off a stick, its folder or its image."""
import json
import os
import subprocess
import sys

import pytest

import recset
from recorder import deck_log, setfolder
from test_set_recorder_nxs2 import end, head, load, state


def log(player, number=7):
    return head(player) + load(0, number, "C:/gone.mp3") + state(10, 0) + end(100)


def folder(path, logs):
    os.makedirs(str(path / "CDJ-SET"))
    for name, data in logs.items():
        (path / "CDJ-SET" / name).write_bytes(data)
    return str(path)


def image(path, logs):
    pytest.importorskip("pyfatfs")
    from pyfatfs.PyFat import PyFat
    from pyfatfs.PyFatFS import PyFatFS
    path.write_bytes(bytes(16 << 20))
    fat = PyFat()
    fat.mkfs(str(path), fat_type=PyFat.FAT_TYPE_FAT16, size=16 << 20)
    fat.close()
    with PyFatFS(str(path)) as fs:
        fs.makedir("CDJ-SET")
        for name, data in logs.items():
            fs.writebytes("CDJ-SET/" + name, data)
    return str(path)


@pytest.fixture
def run(tmp_path, monkeypatch):
    made = []
    monkeypatch.setattr(setfolder, "export", lambda folder, effects: made.append((folder, effects)))
    monkeypatch.chdir(tmp_path)

    def go(*argv):
        monkeypatch.setattr(sys, "argv", ["recset.py", *argv])
        recset.main()
        where, effects = made.pop()
        with open(os.path.join(where, setfolder.LOG), encoding="utf-8") as f:
            return where, effects, [json.loads(line) for line in f]
    return go


def tracks(lines):
    return [(e["deck"], e["value"]["file"]) for e in lines if e["event"] == "load"]


@pytest.mark.parametrize("make", [folder, image])
def test_the_last_log_of_a_stick_is_taken_or_the_one_that_is_named(run, tmp_path, make):
    stick = make(tmp_path / "stick", {"0001.SET": log(1), "0002.SET": log(2)})
    where, effects, lines = run(stick)
    assert (where, effects) == ("0002", "recorded") and {e["deck"] for e in lines} == {0, 2}
    where, effects, lines = run(stick, "mine", "--log", "0001.SET", "--effects", "none")
    assert (where, effects) == ("mine", "none") and {e["deck"] for e in lines} == {0, 1}


def test_the_sticks_of_two_decks_make_one_set(run, tmp_path):
    a, b = (folder(tmp_path / name, {"0001.SET": log(n)}) for n, name in enumerate("ab", 1))
    _where, _effects, lines = run(a, b, "both")
    assert {e["deck"] for e in lines} == {0, 1, 2}


def test_a_log_may_be_given_as_a_file(run, tmp_path):
    stick = folder(tmp_path / "stick", {"0001.SET": log(1), "0002.SET": log(2)})
    where, _effects, lines = run(os.path.join(stick, "CDJ-SET", "0001.SET"))
    assert where == "0001" and tracks(lines)


@pytest.mark.parametrize("argv, said", [
    (["empty"], "has no set log"), (["stick", "--log", "0009.SET"], "has no 0009.SET, but 0001.SET"),
    (["missing"], "missing"), (["stick", "--stick", "usb"], "--stick is given as")])
def test_what_cannot_be_done_is_said_and_makes_no_folder(run, tmp_path, argv, said):
    folder(tmp_path / "stick", {"0001.SET": log(1)})
    (tmp_path / "empty").mkdir()
    with pytest.raises(SystemExit) as stopped:
        run(*argv)
    assert said in str(stopped.value) and not (tmp_path / "0001").exists()


@pytest.mark.parametrize("last", [b"", b"\0CDJSET1", head(2)[:20]])
def test_a_last_log_that_holds_nothing_does_not_hide_the_one_before(run, tmp_path, capsys, last):
    stick = folder(tmp_path / "stick", {"0001.SET": log(1), "0002.SET": last})
    where, _effects, _lines = run(stick)
    assert where == "0001" and "0002.SET is passed over" in capsys.readouterr().out
    os.remove(os.path.join(stick, "CDJ-SET", "0001.SET"))
    with pytest.raises(SystemExit, match="recset: "):
        run(stick, "other")


def test_a_set_that_failed_can_be_made_again_in_the_same_folder(run, tmp_path, monkeypatch):
    stick = folder(tmp_path / "stick", {"0001.SET": log(1)})
    read = deck_log.read

    def full(player, spec, paths, folder, tracks):
        open(os.path.join(folder, setfolder.MASTER), "wb").close()
        raise OSError("no space left")
    monkeypatch.setattr(deck_log, "read", full)
    with pytest.raises(SystemExit, match="no space left"):
        run(stick, "mine")
    monkeypatch.setattr(deck_log, "read", read)
    assert run(stick, "mine")[0] == "mine"


def test_a_folder_with_other_letters_is_named_in_any_code_page(tmp_path):
    stick = folder(tmp_path / "stick", {"0001.SET": log(1)})
    done = subprocess.run([sys.executable, recset.__file__, stick, str(tmp_path / "日本")], capture_output=True,
                          env=dict(os.environ, PYTHONIOENCODING="cp1252"))
    assert not done.returncode and b"could be written" not in done.stdout and (tmp_path / "日本" / "日本.flp").exists()
