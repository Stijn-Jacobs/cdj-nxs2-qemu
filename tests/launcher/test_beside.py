# SPDX-License-Identifier: GPL-2.0-or-later
"""Mods with something to run beside the player (launcher/beside.py): their options in
start.sh, and what start does with them."""
import glob
import os
import re

import pytest

from launcher import beside, host, mods, start
from launcher.layout import Layout
from test_model_features import ASK, _start

EMU = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RECORD = ["--record", "a-set"]


@pytest.fixture
def handed(monkeypatch, tmp_path):
    """What vm.start is given to run beside the player, for a start with `flags`."""
    def run(mid, flags):
        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("CDJ_SET_RECORDER", raising=False)
        monkeypatch.setitem(ASK, "flags", (flags, "", {}))
        monkeypatch.setattr(host, "pick_tcp_port", lambda port: port)
        given = []
        real = beside.prepare
        monkeypatch.setattr(beside, "prepare", lambda *a, **k: given.append(real(*a, **k)) or given[-1])
        _start(tmp_path, monkeypatch, mid, "flags")
        return given
    return run


def test_an_option_switches_its_mod_on_for_the_start(handed, monkeypatch):
    (part,), = handed("xdjrx3", RECORD)
    assert part.folder == "a-set" and os.environ["CDJ_SET_RECORDER"] == "1"
    assert "virtserialport,chardev=record" in " ".join(part.qemu_args)


def test_without_it_nothing_runs_beside_the_player(handed):
    assert handed("xdjrx3", []) == [[]]


def test_a_player_without_the_mod_says_so_once(handed, capsys):
    assert handed("xdjxz", RECORD) == [[]]
    out = capsys.readouterr().out
    assert out.count("--record") == 1 and "not made for the XDJ-XZ" in out


def test_an_option_with_a_value_it_cannot_have_ends_the_start(tmp_path, monkeypatch, capsys):
    (tmp_path / "set.jsonl").write_text("")
    assert start.main(["--record", str(tmp_path)]) == 2
    assert start.main(["--record"]) == 2
    said = capsys.readouterr()
    assert "already holds a recording" in said.out + said.err and "--record <folder>" in said.out + said.err


def test_the_help_has_every_option(capsys):
    assert start.main(["--help"]) == 0
    out = capsys.readouterr().out
    assert all("./start.sh " + m.option in out for m in beside.options(Layout()).values())


def test_the_launcher_names_no_mod_that_runs_beside_the_player():
    rows = [m for m in mods.load(Layout()) if m.beside]
    assert rows
    for path in glob.glob(os.path.join(EMU, "launcher", "*.py")):
        with open(path, encoding="utf-8") as f:
            text = f.read()
        for m in rows:
            words = [m.key] + mods.env_names(m.env) + ([m.option.split()[0]] if m.option else [])
            assert not [w for w in words if re.search(r"(?<![\w-])%s\b" % re.escape(w), text)], path
