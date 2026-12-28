# SPDX-License-Identifier: GPL-2.0-or-later
"""Where a unit keeps the files that are its own: its face, its actions, its
panel layout, what the checks do to it. A DJ mixer is not a player, so the
units whose profile says MODEL_KIND=mixer are in mixers/<id>/ and all others,
the all-in-ones among them, in players/<id>/.

Whatever reads such a file asks here, so that a new unit needs no more than its
profile and its folder. The app and the MIDI bridge do too, hence nothing but
the standard library.
"""
import os
import re

EMU = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLAYERS, MIXERS = "players", "mixers"
_MIXER = re.compile(r"""^MODEL_KIND=(["']?)mixer\1\s*$""", re.MULTILINE)


def shelf(unit, emu=EMU):
    """The folder of emulator/ the unit's own folder is in. One without a
    profile is a player."""
    try:
        with open(os.path.join(emu, "models", unit + ".conf"), encoding="utf-8") as f:
            return MIXERS if _MIXER.search(f.read()) else PLAYERS
    except FileNotFoundError:
        return PLAYERS


def folder(unit, emu=EMU):
    """The unit's own folder, whether it is there or not."""
    return os.path.join(emu, shelf(unit, emu), unit)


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
