# SPDX-License-Identifier: GPL-2.0-or-later
"""launcher/units.py: a mixer's own files are in mixers/, any other unit's in
players/, by the profile alone; and the table of profiles in models/README.md."""

import os
import subprocess
import sys

import pytest

EMU = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if EMU not in sys.path:
    sys.path.insert(0, EMU)

from launcher import model, units  # noqa: E402


@pytest.fixture
def emu(tmp_path):
    """An emulator/ with a made-up unit of each kind, a mixer's folder in both places."""
    for unit, line in (("mix1", "MODEL_KIND=mixer"), ("mix2", 'MODEL_KIND="mixer"\r'), ("both", "MODEL_KIND=all-in-one"),
                       ("deck", "# MODEL_KIND=mixer")):
        path = tmp_path / "models" / (unit + ".conf")
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(("MODEL_TITLE=\"X\"\n%s\nMODEL_CHANNELS=2\n" % line).encode())
    for place in ("mixers/mix1", "mixers/mix2", "players/both", "players/deck", "players/loose", "players/mix1"):
        (tmp_path / place).mkdir(parents=True)
        (tmp_path / place / "actions.py").write_text("WHERE = %r\n" % place, encoding="utf-8")
    return str(tmp_path)


@pytest.mark.parametrize("unit, place", [("mix1", "mixers"), ("mix2", "mixers"), ("both", "players"), ("deck", "players"),
                                         ("loose", "players"), ("nowhere", "players")])
def test_a_made_up_unit_is_found_by_its_kind(emu, unit, place):
    assert units.folder(unit, emu) == os.path.join(emu, place, unit)
    assert units.package(unit, emu) == "%s.%s" % (place, unit)


def test_every_unit_with_a_folder_is_named_once(emu):
    # players/mix1 is what an earlier version left there.
    assert units.every(emu) == ["both", "deck", "loose", "mix1", "mix2"]


def test_a_made_up_mixers_actions_are_the_ones_in_its_folder(emu, monkeypatch):
    import cdj_actions

    monkeypatch.syspath_prepend(emu)
    for name in [n for n in sys.modules if n.split(".")[0] in ("mixers", "players")]:
        monkeypatch.delitem(sys.modules, name)
    monkeypatch.setattr(units, "folder", lambda unit, _emu=None, real=units.folder: real(unit, emu))
    monkeypatch.setattr(units, "package", lambda unit, _emu=None, real=units.package: real(unit, emu))
    assert cdj_actions._module("mix1").WHERE == "mixers/mix1"
    for name in [n for n in sys.modules if n.split(".")[0] in ("mixers", "players")]:
        monkeypatch.delitem(sys.modules, name)


@pytest.mark.parametrize("m", [model.load(i) for i in model.list_models()], ids=lambda m: m.id)
def test_each_units_folder_is_where_its_kind_puts_it(m):
    here, other = (("mixers", "players") if m.is_mixer else ("players", "mixers"))
    assert units.folder(m.id) == os.path.join(EMU, here, m.id)
    assert not os.path.isdir(os.path.join(EMU, other, m.id))


def test_the_table_of_profiles_is_the_profiles():
    r = subprocess.run([sys.executable, os.path.join(EMU, "scripts", "dev", "model_table.py"), "--check"],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def _made_up(monkeypatch, tmp_path, lines):
    with open(os.path.join(EMU, "models", "djm450.conf"), encoding="utf-8") as f:
        text = f.read()
    for key, line in lines.items():
        text = "\n".join(x for x in text.splitlines() if not x.startswith(key + "=")) + "\n" + line + "\n"
    (tmp_path / "madeup.conf").write_text(text, encoding="utf-8")
    monkeypatch.setattr(model, "models_dir", lambda: str(tmp_path))
    return model.load("madeup")


@pytest.mark.parametrize("lines, words", [
    ({}, "first starts, no sound"),
    ({"MODEL_MAIN_MACHINE": "MODEL_MAIN_MACHINE=none", "MODEL_CHANNELS": ""}, "drawn only"),
    ({"MODEL_LISTED": ""}, "experimental, no sound"),
    ({"MODEL_LISTED": "", "MODEL_AUDIO": "", "MODEL_STATE": "MODEL_STATE=supported"}, "supported"),
])
def test_the_table_says_how_far_a_unit_is(monkeypatch, tmp_path, lines, words):
    assert _made_up(monkeypatch, tmp_path, lines).progress == words


def test_a_hidden_profile_is_in_no_table(monkeypatch, tmp_path):
    m = _made_up(monkeypatch, tmp_path, {"MODEL_LISTED": "MODEL_LISTED=hidden"})
    assert m.hidden and not m.listed
    with pytest.raises(model.ModelError, match="MODEL_LISTED is 'nope'"):
        _made_up(monkeypatch, tmp_path, {"MODEL_LISTED": "MODEL_LISTED=nope"})
