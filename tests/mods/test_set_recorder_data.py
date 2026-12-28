# SPDX-License-Identifier: GPL-2.0-or-later
"""The set_recorder mod is data for each player and each DAW, joined by code that
names neither: the files agree with the players' own, and the README with them."""
import glob
import json
import os
import re
import subprocess
import sys

import pytest

from helpers import path
from launcher import mods, model
from launcher.layout import Layout
from recorder import players, setfolder

MOD = path("mods", "set_recorder")
DAWS = [os.path.splitext(os.path.basename(p))[0] for p in sorted(glob.glob(os.path.join(MOD, "daw", "*.json")))]
KINDS = {"filter", "moving filter", "delay", "reverb", "flanger", "phaser", "gate", "repeat", "speed", "other"}


@pytest.mark.parametrize("mid", players.ids())
def test_every_key_lamp_and_effect_is_the_players_own(mid):
    spec = players.load(mid)
    for names in spec["keys"].values():
        for name in [names] if isinstance(names, str) else names:
            assert players.key(mid, name).hold_datagram()
    for name in {spec[k] for k in ("lamp", "keylock_lamp") if k in spec}:
        assert len(players.lamp(mid, name)) == 2
    known = players.effects(mid)
    assert {kind for kinds in known.values() for kind in kinds.values()} <= KINDS
    if "color_fx" in spec:
        assert set(spec["color_fx"].values()) - {None} == set(known["color_fx"])
        assert set(spec["beatfx"]["names"].values()) == set(known["beat_fx"])
    offered = {knob for m in mods.load(Layout(), mid) for knob in mods.env_names(m.env)}
    assert set(spec.get("knobs", ())) <= offered


@pytest.mark.parametrize("mid", [m for m in players.ids() if players.mixer(m)])
def test_a_fitted_eq_has_its_three_bands_and_two_points_in_each_daw(mid):
    eq = players.mixer(mid)["eq"]
    fitted = set(eq) - {"about", "knob_db"}
    assert fitted <= set(DAWS)
    for daw in fitted:
        assert len(eq[daw]["bands"]) == len(eq[daw]["set_db"]) == 3
        assert all(len(points) == len(eq["knob_db"]) == 2 for points in eq[daw]["set_db"])


def test_a_player_with_a_record_file_has_the_mod_and_no_other():
    row = next(m for m in mods.load(Layout()) if m.key == "set_recorder")
    assert row.models.split(",") == players.ids()
    for mid in players.ids():
        (own,) = [m for m in mods.load(Layout(), mid) if m.key == "set_recorder"]
        assert own.description.endswith(players.load(mid)["how"])
        assert players.load(mid)["how"] in row.description


def test_the_readmes_tables_are_up_to_date():
    r = subprocess.run([sys.executable, os.path.join(MOD, "tables.py"), "--check"], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_shared_code_names_no_player_and_no_daw():
    """But a DAW's own writer, and what belongs to it."""
    own = {"flstudio": {"set2flp.py", "flp.py", "mp3.py"}, "dawproject": {"set2dawproject.py"}}
    assert set(own) == set(DAWS)
    units = [model.load(mid) for mid in model.list_models()]
    names = {m.title for m in units} | {m.id for m in units}
    titles = {daw: {daw, *(json.load(open(os.path.join(MOD, "daw", daw + ".json"), encoding="utf-8"))["title"],)}
              for daw in DAWS}
    shared = [p for folder in ("", "recorder", "daw") for p in glob.glob(os.path.join(MOD, folder, "*.py"))]
    assert len(shared) > 10
    for p in shared:
        with open(p, encoding="utf-8") as f:
            text = f.read()
        bad = names | {word for daw in DAWS if os.path.basename(p) not in own[daw] for word in titles[daw]}
        found = [word for word in bad if re.search(r"(?<![\w-])%s(?![\w-])" % re.escape(word), text, re.I)]
        assert not found, "%s names %s" % (p, found)


def test_every_daw_has_a_writer_and_the_effects_it_can_make():
    for daw in setfolder.daws():
        assert os.path.isfile(os.path.join(MOD, "daw", daw["writer"]))
        assert set(daw["effects"]) <= KINDS
