# SPDX-License-Identifier: GPL-2.0-or-later
"""Where a unit keeps the files that are its own: its profile (model.conf), its
face, its actions, its panel layout, what the checks do to it. A DJ mixer is not
a player: it is in mixers/<id>/, and every other unit, the all-in-ones among
them, in players/<id>/. The folder is what says which of the two a unit is.

Whatever reads such a file asks here, so that a new unit needs no more than its
folder. The app and the MIDI bridge do too, hence nothing but the standard
library. A shell script asks with `python3 -m launcher.units <id>`, which prints
the profile's path.
"""
import json
import os
import sys

EMU = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLAYERS, MIXERS = "players", "mixers"
PROFILE = "model.conf"


def shelf(unit, emu=EMU):
    """The folder of emulator/ the unit's own folder is in. One that is in
    neither yet is a player."""
    return MIXERS if os.path.isdir(os.path.join(emu, MIXERS, unit)) else PLAYERS


def folder(unit, emu=EMU):
    """The unit's own folder, whether it is there or not."""
    return os.path.join(emu, shelf(unit, emu), unit)


def reads_exfat(unit, emu=EMU):
    """True for a player on rekordbox's list of those that read exFAT (its media.json)."""
    try:
        with open(os.path.join(folder(unit, emu), "media.json"), encoding="utf-8") as f:
            return bool(json.load(f).get("exfat"))
    except FileNotFoundError:
        return False


def profile(unit, emu=EMU):
    """The unit's profile, whether it is there or not."""
    return os.path.join(folder(unit, emu), PROFILE)


def name(unit, emu=EMU):
    """The profile as a message names it: players/<id>/model.conf."""
    return "%s/%s/%s" % (shelf(unit, emu), unit, PROFILE)


def package(unit, emu=EMU):
    """The same as Python imports it from emulator/: players.<id> or mixers.<id>."""
    return "%s.%s" % (shelf(unit, emu), unit)


def every(emu=EMU):
    """The ids of the units that have a folder."""
    found = set()
    for name in (PLAYERS, MIXERS):
        if os.path.isdir(os.path.join(emu, name)):
            found.update(os.listdir(os.path.join(emu, name)))
    return sorted(unit for unit in found if os.path.isdir(folder(unit, emu)))


def profiled(emu=EMU):
    """The ids of the units that have a profile."""
    return [unit for unit in every(emu) if os.path.isfile(profile(unit, emu))]


if __name__ == "__main__":
    print(profile(sys.argv[1]))
