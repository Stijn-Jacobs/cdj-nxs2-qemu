#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Apply code mods to an unpacked firmware image: MAIN's, the display's or the mixer MCU's.

    usage: patch_image.py [--model <id>] <unpacked.bin> <patched.bin> <mod> [<mod>...]
           patch_image.py [--model <id>] --flash <flash.bin> <patched-flash.bin> <mod> [<mod>...]
           patch_image.py [--model <id>] --list

Each mod is a routine in assembly and a stretch of firmware code it replaces
with a call to that routine, or a rewrite of bytes the firmware already has,
declared in mods/<mod>/<model>/patch.py; what several mods of a player share
(the image profiles, the hook sites and imports more than one of them use) is
in players/<model>/firmware.py. The mods named say which image it is, so all of
them are for the same one; --list shows each with its image. patch_main.py and
patch_gui.py are the same command for one of the two. --model picks the
player (default cdj2000nxs2).

The image is patched the way a firmware update would carry it. A mod's site is
found by its instructions, not its address; how, and where the routines go, is
in sigpatch.py. MAIN runs from flash, so its routines are written into erased
flash and stay there. The display's go into the erased flash right after the
on-chip RAM segments' source, and one new load-table record copies them to
on-chip RAM past the end of the zero-filled area and of the memory pools in it,
where nothing in the image points. That table, at 0x10, reads as twenty 12-byte records in groups of four;
the reading fits every record of v1.80 and v1.81, but the boot loader that
walks the table is not in the image, so it is inferred, not read. A mixer MCU
of the same kind has the same table, and its loader is in its image.

A MAIN that carries a DSP program as data can have mods for that too
(dsppatch.py). They are named like any other and go in after MAIN's own.

A mod whose site is not found, or whose space is taken, is left out and
reported; the rest still go in, and an image that already carries a mod gets it
left as it is. Name every mod you want in a single call: they share one
placement, and patching them one at a time and combining the results is not
supported.

--flash patches the packed MAIN application inside a flash image
(extract/flash.bin, or a deck's own copy), at the offset make_flash.py places
it, for booting a patched MAIN through Pioneer's own bootloader
(MAIN_BOOT=flash). The window an update is allowed to write is erased first, as
the real updater does, so no stale bytes stay behind a shorter stream.
"""
import contextlib
import functools
import io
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

# What a mod can be for (its target): the image that part of the firmware is
# in, and what patches it there. An image's parts are patched in this order.
PARTS = {
    'main': ('main', sigpatch.patch),
    'dsp': ('main', dsppatch.patch),
    'gui': ('gui', sigpatch.patch),
    'mixer': ('mixer', sigpatch.patch),
}
# {part: {model: the patches its mod folders declare, with the part's profile}}
PATCH_SETS = {part: {model: sigpatch.patch_set(getattr(modelfw.player(model), part.upper() + '_PROFILE'), mods)
                     for model, mods in routines.declared(part).items()}
              for part in PARTS}


class Image:
    """The patches of one image, of every player that has any."""

    def __init__(self, name):
        self.parts = [part for part, (image, _) in PARTS.items() if image == name]
        self.sets = PATCH_SETS[name]

    def mods_for(self, model):
        """Every patch of `model`: its routines, and the rewrites of bytes the firmware already has."""
        return {name: mod for part in self.parts if model in PATCH_SETS[part]
                for name, mod in PATCH_SETS[part][model].patches().items()}

    def names(self):
        """The names of every player's patches."""
        return {name for part in self.parts for found in PATCH_SETS[part].values() for name in found.patches()}

    def patch(self, data, names, model=modelfw.DEFAULT_MODEL, report=None, spans=None):
        """`data` with the patches `names`. One the model does not have is
        reported as not applied, like one that cannot go in."""
        report = {} if report is None else report
        known = self.mods_for(model)
        for name in names:
            if name not in known:
                sigpatch.leave_out(report, 'patch_image', name, name, 'no patch for %s' % model)
        out = bytes(data)
        for part in self.parts:
            found = PATCH_SETS[part].get(model)
            if not found:
                continue
            mods, tables = ([n for n in names if n in patches] for patches in (found.mods, found.tables))
            if mods:
                out = PARTS[part][1](profile=found.profile, data=out, mods=found.mods, names=mods,
                                     blob_path=functools.partial(routines.blob, part, model=model),
                                     tag='patch_image', report=report, spans=spans)
            if tables:
                out = sigpatch.patch_tables(out, found.tables, tables, 'patch_image', report, spans)
        return out

    def unpatched(self, data, model):
        """`data` without the routines of ours that are in it, for an image
        with a load table. Proven by patching the result again: `data` comes
        back as it is when that does not give the very same bytes."""
        found, report = PATCH_SETS[self.parts[0]].get(model), {}
        if not found or not found.profile.loadtab_n:
            return data
        with contextlib.redirect_stdout(io.StringIO()):
            self.patch(data, list(found.mods), model, report)
            names = [name for name, (state, _) in report.items() if state == 'present']
            for candidate in sigpatch.without_segment(found.profile, data, [found.mods[name] for name in names]):
                if self.patch(candidate, names, model, {}) == data:
                    return candidate
        return data


IMAGES = {image: Image(image) for image, _ in PARTS.values()}


def patch_flash(flash, names, model=modelfw.DEFAULT_MODEL, report=None):
    """Patch the packed MAIN application directly inside a flat flash image
    (flash.bin's own bytes, not the unpacked one -kernel loads)."""
    fw = modelfw.load(model)
    off = fw.main_off
    window_end = modelfw.update_window_end(model)
    if window_end is None:
        raise SystemExit('patch_image: the update window of %s is not known' % model)
    patch = IMAGES['main'].patch
    container = modelfw.container(fw)
    if container:
        return container.write_flash(flash, patch(container.decode(flash), names, model, report), window_end)
    _, image = packed.unpack(flash, off)
    main = packed.pack(patch(image, names, model, report))
    if len(main) > window_end - off:
        raise SystemExit('patch_image: patched image (%d bytes) does not fit the flash window' % len(main))
    return bytes(flash[:off]) + main.ljust(window_end - off, b'\xff') + bytes(flash[window_end:])


def main(only=None):
    """`only`: the one image patch_main.py and patch_gui.py are for."""
    images = {only: IMAGES[only]} if only else IMAGES
    model, args = modelfw.model_id(sys.argv[1:])
    if args == ['--list']:
        for image, tool in images.items():
            for name, mod in tool.mods_for(model).items():
                print('%-8s %s%s' % (name, '' if only else '[%s] ' % image, mod.what))
        return
    flash = '--flash' in args
    args = [a for a in args if a != '--flash']
    tools = [IMAGES['main']] if flash and 'main' in images else [] if flash else images.values()
    # a mod of another player is reported as not applied, not refused
    tool = next((tool for tool in tools if tool.names().issuperset(args[2:])), None)
    if len(args) < 3 or tool is None:
        raise SystemExit(__doc__)
    with open(args[0], 'rb') as f:
        data = f.read()
    out = (patch_flash if flash else tool.patch)(data, args[2:], model)
    with open(args[1], 'wb') as f:
        f.write(out)


if __name__ == '__main__':
    main()
