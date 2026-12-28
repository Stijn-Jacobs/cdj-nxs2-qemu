# SPDX-License-Identifier: GPL-2.0-or-later
"""The players that can be recorded: those with a mods/set_recorder/<id>/record.json.

That file has only what recording needs. The keys and lamps in it are names of
the player's own actions.py, and its effects are in players/<id>/effects.json.

  from     how the emulator listens: "program" (program.py asks the player's
           program) or "network" (network.py hears the decks' packets)
  how      what a person does to record, for setup and the README
  mixer    what a DAW's writer must know of the player's mixer, which goes
           into the set log as its "mixer" line (SETLOG.md); left out for a
           player without one

The rest is described in the module that reads it.
"""
import glob
import json
import os
import sys

MOD = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EMU = os.path.dirname(os.path.dirname(MOD))
sys.path[:0] = [folder for folder in (EMU, os.path.join(EMU, "midi")) if folder not in sys.path]
import cdj_actions  # noqa: E402
from launcher import units  # noqa: E402


def ids():
    return sorted(os.path.basename(os.path.dirname(p)) for p in glob.glob(os.path.join(MOD, "*", "record.json")))


def _read(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def load(model_id):
    return _read(os.path.join(MOD, model_id, "record.json"))


def key(model_id, name):
    """The player's own key of that name: a cdj_actions.Action."""
    return cdj_actions.actions_of(model_id)[name]


def lamp(model_id, name):
    """(byte, mask) of a lamp in the player's panel frame."""
    return cdj_actions.lamps_of(model_id)[name]


def effects(model_id):
    """{"color_fx": {name: kind}, "beat_fx": the same} of a player with effects, else {}."""
    path = os.path.join(units.folder(model_id), "effects.json")
    if not os.path.isfile(path):
        return {}
    return {group: kinds for group, kinds in _read(path).items() if group != "about"}


def mixer(model_id):
    """The value of the set log's "mixer" line, None for a player without a mixer."""
    laws = load(model_id).get("mixer")
    return dict(laws, effects=effects(model_id)) if laws else None
