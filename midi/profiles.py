# SPDX-License-Identifier: GPL-2.0-or-later
"""Controller profiles and mappings: where they live and which one is plugged in.

A controller is two JSON files, and neither knows about the other's job:

    controllers/<name>.json   the PROFILE: what the hardware sends. Every
                              control by name, with its MIDI port, message type
                              (note / cc / pitch), channel, number and how it
                              moves (button, absolute, one of three relative
                              encodings). Captured off the device by learn.py,
                              never transcribed from a chart, unless its
                              "status" says otherwise. Also the port
                              name to look for ("match") and, if the unit has
                              lamps, the port its LEDs listen on.
    mappings/<name>.json      the MAPPING: which control drives which CDJ
                              action (cdj_actions.py) on which deck. No MIDI
                              numbers at all, so re-learning a controller
                              never breaks its mapping. One that names
                              "models" plays all of those Linux players.

Adding a controller is therefore: `learn.py new` (write the profile), then
`learn.py map` (write the mapping). bridge.py picks the profile whose "match"
appears in a connected MIDI port's name.
"""
import glob
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
CONTROLLER_DIR = os.path.join(HERE, "controllers")
MAPPING_DIR = os.path.join(HERE, "mappings")
DEFAULT = "roland-dj-202"


def slug(name):
    """'Roland DJ-202' -> 'roland-dj-202': the file name for a controller."""
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "controller"


def _resolve(name_or_path, directory):
    if os.path.sep in name_or_path or "/" in name_or_path or name_or_path.endswith(".json"):
        return name_or_path
    return os.path.join(directory, name_or_path + ".json")


def name_of(name_or_path):
    """The controller's name whether it was given as a name or a path."""
    return os.path.splitext(os.path.basename(name_or_path))[0]


def controller_path(name_or_path):
    """A profile by name (controllers/<name>.json) or by explicit path."""
    return _resolve(name_or_path, CONTROLLER_DIR)


def mapping_path(name_or_path):
    """A mapping by name (mappings/<name>.json) or by explicit path."""
    return _resolve(name_or_path, MAPPING_DIR)


def mapping_for(controller, model, directory=MAPPING_DIR):
    """The path of the controller's mapping for a Linux player: its own,
    <controller>-<model>.json, or the one whose "models" has it. None when no
    mapping plays it."""
    own = os.path.join(directory, f"{controller}-{model}.json")
    if os.path.isfile(own):
        return own
    for path in sorted(glob.glob(os.path.join(glob.escape(directory), controller + "-*.json"))):
        with open(path, encoding="utf-8") as fh:
            if model in json.load(fh).get("models", ()):
                return path
    return None


def booth_mapping(controller, directory=MAPPING_DIR):
    """The path of the mapping a booth is derived from (booth.py): the one for
    the all-in-ones, which has the mixer half too, or the one for a pair of
    CDJs. None when the controller has neither."""
    paths = (os.path.join(directory, controller + end + ".json") for end in ("-allinone", ""))
    return next((path for path in paths if os.path.isfile(path)), None)


def for_model(mapping, model, tag, actions=()):
    """A mapping for several players, as the one for `model`: "<tag>" in its
    decks is the word this player's panel and lamps go by. A control that "needs"
    an action the player has not is free for what it does with SHIFT."""
    decks = {deck: name.replace("<tag>", tag) for deck, name in mapping["decks"].items()}
    bindings = {}
    for name, spec in mapping["bindings"].items():
        if "shift" in spec and "needs" in spec and spec["needs"] not in actions:
            other = spec["shift"] if isinstance(spec["shift"], dict) else {"action": spec["shift"]}
            spec = {"deck": spec["deck"], **other}
        bindings[name] = spec
    return {**mapping, "model": model, "decks": decks, "bindings": bindings}


def checklist_path(name):
    """The learn checklist that ships with a profile, if there is one."""
    return os.path.join(CONTROLLER_DIR, name + ".checklist.txt")


def load_json(path, what):
    if not os.path.exists(path):
        sys.exit(f"no {what} at {path}\n"
                 "  make one with:  python midi/learn.py new")
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def save_json(path, data):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(data, fh, indent=2, sort_keys=True)
        fh.write("\n")


def available():
    """[(name, profile)] for every profile in controllers/, sorted by name."""
    out = []
    if os.path.isdir(CONTROLLER_DIR):
        for f in sorted(os.listdir(CONTROLLER_DIR)):
            if f.endswith(".json"):
                with open(os.path.join(CONTROLLER_DIR, f), encoding="utf-8") as fh:
                    out.append((f[:-5], json.load(fh)))
    return out


def detect(input_names):
    """The profile whose "match" appears in a connected MIDI input's name.

    None when nothing plugged in has a profile. With several matches the first
    by name wins and the caller should say so -- two controllers at once is
    something to choose explicitly with --controller.
    """
    hits = [name for name, prof in available()
            if prof.get("match") and any(prof["match"].lower() in n.lower()
                                         for n in input_names)]
    return hits[0] if hits else None, hits


def input_ports(profile, names):
    """{port: what the profile calls it} for the controller's open inputs. Windows
    numbers its ports ("DJ-202 0"), macOS does not ("DJ-202") and Linux says more,
    so a unit's only port here is the only one its profile names."""
    known = {c["port"] for c in profile["controls"].values() if "port" in c}
    if len(names) == 1 and len(known) == 1:
        return {names[0]: known.pop()}
    return {name: name for name in names}


def output_port(profile, match, output_names):
    """The port the controller's lamps listen on: the one the profile names when
    it is there, or the only output with `match` in its name; without one named
    the first with it ("" when none has)."""
    found = [n for n in output_names if match.lower() in n.lower()]
    named = profile.get("led_output_port")
    if named and (named in found or len(found) != 1):
        return named
    return found[0] if found else ""


def empty_mapping(controller, prefix="show"):
    """A mapping with no bindings yet, for the two decks the launchers start."""
    return {
        "controller": controller,
        "decks": {"cdjA": f"{prefix}1", "cdjB": f"{prefix}2"},
        "focus": "cdjA",
        "bindings": {},
        "leds": {},
    }
