#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Apply code mods to the unpacked display (GUI) firmware image.

    usage: patch_gui.py [--model <id>] <gui_unpacked.bin> <patched.bin> <mod> [<mod>...]
           patch_gui.py --list

Each mod is a routine written in SH-2A assembly (gui_<mod>.s, which assemble.py
turns into the gui_<mod>.bin next to it) and
a stretch of firmware code it replaces with a call to that routine, declared
beside them in mods/<mod>/<model>/patch.py; the display image's profile is in
players/<model>/firmware.py. The patch is made to the image, the way a firmware
update would carry it:

  1. The routines go into the erased flash right after the on-chip RAM
     segments' source, and one new load-table record copies them to on-chip
     RAM past the end of the zero-filled area, where nothing in the image
     points.
  2. Each mod's call site is found by its instructions, not its address, and
     the image is left alone unless every site occurs exactly once.

A mod whose site is not found, or whose space is taken, is left out and
reported; the rest still go in, and an image that already carries a mod gets
it left as it is. --model picks the player (default cdj2000nxs2); a model
with no patch of a mod reports it as not applied.

Naming several mods patches all of them in one pass, sharing one load-table
record between them: pass every mod you want in a single call. Patching them
one at a time and combining the results is not supported.

The load table at 0x10 is twenty 12-byte records in groups of four (that
shape, and everything else about how a call site is found and spliced in, is
generic -- see sigpatch.py). That reading fits every record of v1.80 and
v1.81, but the boot loader that walks the table is not in the image, so it is
inferred, not read.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import modelfw
import routines
import sigpatch

# The display firmware patches of each model: the routines and byte rewrites
# its mod folders declare. Only the CDJ-2000NXS2's display processor is
# covered; the older decks' displays are not.
PATCH_SETS = {model: sigpatch.patch_set(modelfw.player(model).GUI_PROFILE, mods)
              for model, mods in routines.declared('gui').items()}
MODS = PATCH_SETS[modelfw.DEFAULT_MODEL].mods
TABLES = PATCH_SETS[modelfw.DEFAULT_MODEL].tables


def mods_for(model):
    """Every patch of `model`: its routines, and the rewrites of bytes the firmware already has."""
    return PATCH_SETS[model].patches() if model in PATCH_SETS else {}


def blob_path(name, model=modelfw.DEFAULT_MODEL):
    return routines.blob('gui', name, model)


def patch(data, names, model=modelfw.DEFAULT_MODEL, report=None, spans=None):
    return sigpatch.patch_model(PATCH_SETS, blob_path, data, names, model, 'patch_gui', report, spans)


def main():
    routines.command(sys.argv[1:], __doc__, PATCH_SETS, mods_for, patch)


if __name__ == '__main__':
    main()
