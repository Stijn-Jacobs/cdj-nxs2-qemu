# SPDX-License-Identifier: GPL-2.0-or-later
"""The list the browser pages show comes from the registries alone: a mod
folder or a player added to a copy of the tree is on it, with no file of web/
touched."""
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from helpers import path
import validate

# What scripts/web/export_mods.py reads.
TREE = ("app", "midi", "scripts", "modtools", "firmware", "launcher", "linux", "mods", "players", "web")
MADE_UP = "made_up_mod"


@pytest.fixture
def copy(tmp_path):
    for name in TREE:
        shutil.copytree(path(name), tmp_path / name, ignore=shutil.ignore_patterns("__pycache__", "mods.json*", "fonts"))
    shutil.copy(path("__main__.py"), tmp_path)
    # a new mod is started the way the template says
    shutil.copytree(path("docs", "mod-template"), tmp_path / "mods" / MADE_UP)
    return tmp_path


def export(tree, out=None):
    out = out or tree / "mods.json"
    subprocess.run([sys.executable, "-I", str(tree), "scripts.web.export_mods", str(out)],
                   check=True, capture_output=True, text=True, timeout=120)
    return json.loads(out.read_text(encoding="utf-8"))["players"]


def row(players, model, mod):
    return {r["id"]: r for r in players[model]["mods"]}.get(mod)


def rewrite(file, old, new):
    text = file.read_text(encoding="utf-8")
    assert re.search(old, text, re.M), (file, old)
    file.write_text(re.sub(old, new, text, flags=re.M), encoding="utf-8")


def test_a_new_mod_folder_is_listed_under_its_folders_name(copy):
    found = row(export(copy), "cdj2000nxs2", MADE_UP)
    assert found["name"] == "Made up mod"
    assert found["blurb"] == found["description"] and found["guide"] == found["description"] + "."
    assert not found["withheld"] and not found["open"] and found["patches"] == {"main": ["example"]}


def test_its_mod_conf_says_how_it_is_shown(copy):
    with open(copy / "mods" / MADE_UP / "mod.conf", "a", encoding="utf-8") as fh:
        fh.write('MOD_NAME="A name"\nMOD_BLURB="A sentence."\nMOD_GUIDE="How."\nMOD_WITHHELD="Not yet."\n')
    found = row(export(copy), "cdj2000nxs2", MADE_UP)
    assert [found[k] for k in ("name", "blurb", "guide", "withheld")] == ["A name", "A sentence.", "How.", "Not yet."]


def test_a_row_names_the_mod_it_needs(copy):
    rewrite(copy / "mods" / MADE_UP / "mod.conf", "^MOD_DESCRIPTION=", "MOD_NEEDS=osc\nMOD_DESCRIPTION=")
    players = export(copy)
    assert row(players, "cdj2000nxs2", MADE_UP)["needs"] == "osc"
    assert row(players, "cdj2000nxs2", "osc")["needs"] is None


def test_every_player_has_the_lines_about_its_updater(tmp_path):
    players = export(Path(path()), tmp_path / "mods.json")
    for name, player in players.items():
        assert player["update"]["notes"] == validate.flashing_notes(name), name


def test_a_player_with_patches_for_its_mixer_mcu_alone_is_none_of_the_pages(tmp_path):
    import patch_image
    players = export(Path(path()), tmp_path / "mods.json")
    mixer_only = set(patch_image.IMAGES["mixer"].sets) - set(patch_image.IMAGES["main"].sets)
    assert mixer_only and not mixer_only & {name for name, player in players.items() if not player.get("linux")}
    assert not any("mixer" in player for player in players.values())


def test_a_new_player_is_listed_from_its_registries(copy):
    shutil.copytree(copy / "players" / "cdj2000nxs2", copy / "players" / "madeup9")
    rewrite(copy / "players" / "madeup9" / "model.conf", "^MODEL_TITLE=.*$", "MODEL_TITLE=MADE-UP-9")
    shutil.copytree(copy / "mods" / MADE_UP / "cdj2000nxs2", copy / "mods" / MADE_UP / "madeup9")
    rewrite(copy / "mods" / MADE_UP / "mod.conf", "^MOD_MODELS=.*$", "MOD_MODELS=cdj2000nxs2,madeup9")
    players = export(copy)
    new = players["madeup9"]
    assert new["title"] == "MADE-UP-9" and new["face"] is False and new["live"]
    assert [r["id"] for r in new["mods"]] == [MADE_UP]
    assert new["update"]["page"] == players["cdj2000nxs2"]["update"]["page"]


def test_a_mod_shows_each_player_its_own_picture_and_keys(tmp_path):
    players = export(Path(path()), tmp_path / "mods.json")
    rx3, nxs2 = (row(players, model, "set_recorder") for model in ("xdjrx3", "cdj2000nxs2"))
    assert rx3["picture"]["light"] == "mods/set_recorder-light.webp"
    assert nxs2["picture"]["light"] == "mods/set_recorder-keys-light.webp"
    assert rx3["guide"].startswith("MASTER REC") and "TAG LIST" not in rx3["guide"]
    assert nxs2["guide"].startswith("TAG LIST and INFO") and "MASTER REC" not in nxs2["guide"]
