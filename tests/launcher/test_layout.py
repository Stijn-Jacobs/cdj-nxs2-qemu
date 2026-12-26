# SPDX-License-Identifier: GPL-2.0-or-later
"""launcher/layout.py: where the packaged program keeps its data, and what it
calls itself."""

import os

import pytest

from launcher import conf, console, host, layout


@pytest.fixture
def packaged(tmp_path, monkeypatch):
    """Makes this tree the packaged program at a path under tmp_path."""
    for knob in ("CDJ_DATA", "APPIMAGE"):
        monkeypatch.delenv(knob, raising=False)
    for home in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(home, str(tmp_path / "home"))
    monkeypatch.setattr(host, "kind", lambda: host.MACOS)

    def make(*program):
        top = tmp_path.joinpath(*program)
        (top / "runtime").mkdir(parents=True)
        (top / "runtime" / "portable.txt").write_text("")
        monkeypatch.setattr(layout, "__file__", str(top / "app" / "launcher" / "layout.py"))
        return layout.Layout()

    return make


BUNDLE = ("CDJ-Emulator.app", "Contents", "Resources")


def test_a_bundle_in_a_folder_of_its_own_keeps_its_data_beside_it(packaged, tmp_path):
    lay = packaged("Downloads", *BUNDLE)
    assert lay.packaged and lay.root == str(tmp_path / "Downloads")
    assert lay.data == str(tmp_path / "Downloads" / "data")


@pytest.mark.parametrize("earlier", [False, True])
def test_a_bundle_in_applications_leaves_that_folder_alone(packaged, tmp_path, earlier):
    beside = tmp_path / "Applications" / "data"
    if earlier:
        beside.mkdir(parents=True)
    lay = packaged("Applications", *BUNDLE)
    library = tmp_path / "home" / "Library" / "Application Support" / "CDJ-Emulator"
    assert os.path.normpath(lay.data) == str(beside if earlier else library)
    assert lay.extract == os.path.join(lay.data, "firmware")
    assert beside.exists() == earlier


def test_messages_name_the_packaged_programs_own_commands(packaged, tmp_path, capsys):
    lay = packaged("My Apps", *BUNDLE)
    program = "'%s'" % (tmp_path / "My Apps" / "CDJ-Emulator.app" / "Contents" / "MacOS" / "CDJ-Emulator")
    con = console.Console(dry=False, interactive=False)
    con.warn("run ./setup.sh --model xdjaz, then ./start.sh")
    with pytest.raises(SystemExit):
        con.die("run ./setup.sh again")
    said = capsys.readouterr()
    assert "run %s setup --model xdjaz, then %s start" % (program, program) in said.out
    assert "run %s setup again" % program in said.err
    conf.save(str(tmp_path / "cdj.conf"), {"CDJ_MODEL": "xdjaz"})
    text = (tmp_path / "cdj.conf").read_text()
    assert "Written by %s setup on" % program in text and ".sh" not in text
    assert conf.load(str(tmp_path / "cdj.conf"))["CDJ_MODEL"] == "xdjaz"
    assert lay.packaged


def test_a_checkouts_messages_stay_as_they_are():
    assert layout.commands("./setup.sh, ./start.sh") == "./setup.sh, ./start.sh"
    assert layout.program_command() == "CDJ-Emulator"
