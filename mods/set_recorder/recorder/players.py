# SPDX-License-Identifier: GPL-2.0-or-later
"""The players that can record: those with a mods/set_recorder/<id>/record.json.

That file has only what reading a player's logs needs. Its effects are in
players/<id>/effects.json.

  log      what reads the logs, in "reader", and the "folder" they are in on a stick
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
sys.path[:0] = [EMU] if EMU not in sys.path else []
from launcher import units  # noqa: E402


def ids():
    return sorted(os.path.basename(os.path.dirname(p)) for p in glob.glob(os.path.join(MOD, "*", "record.json")))


def _read(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def load(model_id):
    return _read(os.path.join(MOD, model_id, "record.json"))


def effects(model_id):
    """{"color_fx": {name: kind}, "beat_fx": the same} of a player with effects, else {}."""
    path = os.path.join(units.folder(model_id), "effects.json")
    if not os.path.isfile(path):
        return {}
    return {group: kinds for group, kinds in _read(path).items() if group != "about"}


def mixer(model_id):
    """The value of the set log's "mixer" line, None for a player without a mixer. Not own_effects:
    a project takes those from here when it is written."""
    laws = load(model_id).get("mixer")
    return dict({k: v for k, v in laws.items() if k != "own_effects"}, effects=effects(model_id)) if laws else None
