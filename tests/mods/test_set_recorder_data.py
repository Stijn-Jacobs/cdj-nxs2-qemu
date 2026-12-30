# SPDX-License-Identifier: GPL-2.0-or-later
"""The set_recorder mod is data for each player and each DAW, joined by code that
names neither: the files agree with the players' own, and the README with them."""
import glob
import json
import os
import re
import struct
import subprocess
import sys

import pytest

from helpers import path
from launcher import mods, model
from launcher.layout import Layout
from recorder import players, setfolder

MOD = path("mods", "set_recorder")
sys.path.insert(0, os.path.join(MOD, "daw"))
import effects  # noqa: E402
DAWS = [os.path.splitext(os.path.basename(p))[0] for p in sorted(glob.glob(os.path.join(MOD, "daw", "*.json")))]
KINDS = {"filter", "moving filter", "delay", "reverb", "flanger", "phaser", "gate", "repeat", "speed", "other"}


@pytest.mark.parametrize("mid", players.ids())
def test_every_effect_is_the_players_own(mid):
    spec = players.load(mid)
    known = players.effects(mid)
    assert {kind for kinds in known.values() for kind in kinds.values()} <= KINDS
    if "color_fx" in spec:
        assert set(spec["color_fx"].values()) - {None} == set(known["color_fx"])
        assert set(spec["beatfx"]["names"].values()) == set(known["beat_fx"])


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


@pytest.mark.parametrize("mid", players.ids())
def test_a_players_folder_is_data_and_what_goes_into_the_player(mid):
    names = {name for name in os.listdir(os.path.join(MOD, mid)) if not name.startswith("__")}
    assert not [name for name in names - {"patch.py"} if name.endswith(".py")]


def test_shared_code_names_no_player_and_no_daw():
    """But a DAW's own writer, and what belongs to it."""
    own = {"flstudio": {"set2flp.py", "flp.py", "mp3.py"}, "dawproject": {"set2dawproject.py"}, "ableton": {"set2als.py", "als.py"}}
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
        blocks = {}
        for mid in players.ids():
            for spec in effects.own(players.load(mid).get("mixer") or {}, daw).values():
                for part in effects.parts(spec):
                    assert part["block"] != effects.REPEAT or part["place"] == "clips"
                    blocks.setdefault(part["block"], set()).update(part["laws"])
        for block, plugin in daw["plugins"].items():
            # what it stores is bytes with a place for each knob, or a part of the set with the controls by name; else it
            # is a volume, that has no knobs
            values = struct.unpack(plugin["state"], struct.pack(plugin["state"], *plugin["values"])) if "state" in plugin else ()
            if not plugin["knobs"]:
                continue
            for knob in plugin["knobs"].values():
                assert all(at < len(values) for at in knob.get("at", ())) and len({"table", "scale", "curve"} & set(knob)) == 1
            also = {knob["times"] for knob in plugin["knobs"].values() if "times" in knob}
            also |= {"side" for knob in plugin["knobs"].values() if "right" in knob}
            assert set(plugin["knobs"]) | also | {"mix", "level"} >= blocks[block] >= set(plugin["knobs"]) | also
