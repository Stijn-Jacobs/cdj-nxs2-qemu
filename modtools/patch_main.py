#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Apply code mods to the unpacked MAIN firmware image.

    usage: patch_main.py [--model <id>] <main_unpacked.bin> <patched.bin> <mod> [<mod>...]
           patch_main.py --flash <flash.bin> <patched-flash.bin> <mod> [<mod>...]
           patch_main.py --list

Same shape as patch_gui.py (see that file for the general mechanism), on the
MAIN image instead of the display one. Two differences follow from MAIN being
executed in place rather than scattered to RAM by a load table:

  1. There is no scatter-load record to add: a mod's routine is written
     directly into a run of erased flash within MAIN's own address space
     (see sigpatch.place_inplace()), which is both its storage and its
     execution address.
  2. --flash patches the MAIN application's packed image directly inside a
     flat NOR/flash buffer (extract/flash.bin, or a deck's own copy), at the
     flash offset make_flash.py places it -- for booting a patched MAIN
     through Pioneer's own bootloader (MAIN_BOOT=flash) rather than via
     -kernel. The window each update is allowed to write is erased first, the
     same way the real updater erases before it writes, so a shorter or
     longer re-encoded stream never leaves stale bytes past its own end.

MAIN is a little-endian SH-4 (the GUI's SH7269 is big-endian), so every mod's
sig/args/literal is still given as the instruction's logical value -- see
sigfind.ImageProfile's byteorder field, which does the translation.

A player whose MAIN carries a DSP program as data can have mods for that too
(mods/<mod>/<model>/patch.py declares them with target 'dsp', see dsppatch.py).
They are named like any other mod and go into the same image after MAIN's own,
so the update is re-encoded once.

Each mod declares its routines in its own folder, mods/<mod>/<model>/patch.py
(a MODS dict of sigpatch.Mod), next to their assembly; what several mods of a
player share (the image profile, the hook sites and imports more than one of
them use) is in players/<model>/firmware.py. Most MAIN mods are hooks (Mod.hook):
several of them can sit on one firmware site, which is defined once in the
player's file and shared by every mod on it. The patch engine moves the
site's span into one trampoline that runs it once and then calls each selected
mod's routine in registry order -- see sigpatch.trampoline() for the code and
the contract a hook routine follows.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, '..'))
import dsppatch
import modelfw
import routines
import sigpatch
from firmware.formats import packed

# The MAIN patches of each model: the routines its mod folders declare, placed
# the way its player's profile says.
PATCH_SETS = {model: sigpatch.patch_set(modelfw.player(model).MAIN_PROFILE, mods)
              for model, mods in routines.declared('main').items()}
MODS = PATCH_SETS[modelfw.DEFAULT_MODEL].mods
TABLES = PATCH_SETS[modelfw.DEFAULT_MODEL].tables

# The mods of the DSP program MAIN carries as data (dsppatch.py), also given
# by name here: they go into the same image, after MAIN's own.
DSP_SETS = {model: sigpatch.PatchSet(modelfw.dsp_profile(model), mods)
            for model, mods in routines.declared('dsp').items()}


def dsp_mods_for(model):
    return DSP_SETS[model].mods if model in DSP_SETS else {}


def mods_for(model):
    """Every patch of `model`: its routines, the rewrites of bytes the firmware already has, and the
    mods of its DSP program."""
    return {**(PATCH_SETS[model].patches() if model in PATCH_SETS else {}), **dsp_mods_for(model)}


def blob_path(name, model=modelfw.DEFAULT_MODEL):
    return routines.blob('main', name, model)


def dsp_blob_path(name, model=modelfw.DEFAULT_MODEL):
    return routines.blob('dsp', name, model)


def patch(data, names, model=modelfw.DEFAULT_MODEL, report=None, spans=None):
    dsp = [n for n in names if n in dsp_mods_for(model)]
    image = sigpatch.patch_model(PATCH_SETS, blob_path, data, [n for n in names if n not in dsp],
                                 model, 'patch_main', report, spans)
    if not dsp:
        return image
    return dsppatch.patch(DSP_SETS[model].profile, image, DSP_SETS[model].mods, dsp, 'patch_main', report, spans,
                          lambda name: dsp_blob_path(name, model))


def patch_flash(flash, names, model=modelfw.DEFAULT_MODEL, report=None):
    """Patch the packed MAIN application directly inside a flat flash image
    (flash.bin's own bytes, not the unpacked one -kernel loads)."""
    fw = modelfw.load(model)
    off = fw.main_off
    window_end = modelfw.update_window_end(model)
    if window_end is None:
        raise SystemExit('patch_main: the update window of %s is not known' % model)
    container = modelfw.container(fw)
    if container:
        return container.write_flash(flash, patch(container.decode(flash), names, model, report), window_end)
    _, image = packed.unpack(flash, off)
    patched = patch(image, names, model, report)
    main = packed.pack(patched)
    if len(main) > window_end - off:
        raise SystemExit('patch_main: patched image (%d bytes) does not fit '
                         'the flash window' % len(main))
    out = bytearray(flash)
    lo, hi = off, window_end
    out[lo:hi] = b'\xff' * (hi - lo)      # erase the window, as the real updater does
    out[lo:lo + len(main)] = main
    return bytes(out)


def main():
    args = sys.argv[1:]
    flash = '--flash' in args
    routines.command([a for a in args if a != '--flash'], __doc__, set(PATCH_SETS) | set(DSP_SETS), mods_for,
                     patch_flash if flash else patch)


if __name__ == '__main__':
    main()
