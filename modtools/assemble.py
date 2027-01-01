#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Assemble the mods' routines: every .s gets its .bin next to it.

    usage: assemble.py [--check] [main] [gui] [dsp] [mixer]

The .bin files are committed, so patching needs no cross tools. --check writes
nothing and fails if one of them is not what its .s assembles to now: a .s
edited without assembling it would otherwise ship its old routine. Naming
images does only their routines:

    main    main_<name>.s, SH-4A (sh4-linux-gnu- binutils), and the helper
            that livemem.py runs on a player
    gui     gui_<name>.s, SH-2A for the display's SH7269 (the same binutils)
    mixer   mixer_<name>.s, SH-2A for a mixer MCU that is an SH7269
    dsp     dsp_<name>.s, C674x (tic6x-elf- binutils; $TIC6X is their prefix,
            by default ~/opt/tic6x/bin/tic6x-elf-), linked at the address the
            mod places it

The CDJ-850's DSP is a DSP56371, which binutils has no assembler for: its .bin
is the routine's words encoded by hand, and neither written nor checked here.
"""
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
EMU = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import dspfind
import patch_image
import routines

SH = 'sh4-linux-gnu-'
TIC6X = os.environ.get('TIC6X', os.path.expanduser('~/opt/tic6x/bin/tic6x-elf-'))
LIVEPATCH = os.path.join(HERE, 'memory', 'main_livepatch.s')


def sh(source, isa, order):
    """The routine `source` assembled for an SH CPU, as bytes."""
    with tempfile.TemporaryDirectory() as tmp:
        obj, out = os.path.join(tmp, 'o'), os.path.join(tmp, 'bin')
        subprocess.run([SH + 'as', '--isa=' + isa, '-big' if order == '>' else '-little',
                        '-I', os.path.dirname(source), '-o', obj, source], check=True)
        subprocess.run([SH + 'objcopy', '-O', 'binary', obj, out], check=True)
        with open(out, 'rb') as f:
            return f.read()


def c6x(source, at):
    """The DSP routine `source` assembled and linked at `at`, as bytes."""
    with tempfile.TemporaryDirectory() as tmp:
        obj, elf, out = (os.path.join(tmp, name) for name in ('o', 'elf', 'bin'))
        subprocess.run([TIC6X + 'as', '-mlittle-endian', '-march=c674x', '-I', os.path.dirname(os.path.dirname(source)),
                        '-o', obj, source], check=True)
        subprocess.run([TIC6X + 'ld', '-EL', '-Ttext=%#x' % at, '-e', '%#x' % at, '-o', elf, obj], check=True)
        subprocess.run([TIC6X + 'objcopy', '-O', 'binary', '-j', '.text', elf, out], check=True)
        with open(out, 'rb') as f:
            return f.read()


def main_routines():
    yield LIVEPATCH, lambda source: sh(source, 'sh4a', '<')
    yield from sh_routines('main', 'sh4a')


def sh_routines(image, isa):
    for model, patches in patch_image.PATCH_SETS[image].items():
        order = patches.profile.byteorder
        for name in patches.mods:
            yield routines.source(image, name, model), lambda source, order=order: sh(source, isa, order)


def dsp_routines():
    for model, patches in patch_image.PATCH_SETS['dsp'].items():
        if isinstance(patches.profile, dspfind.DspShiProfile):
            continue
        for mod in patches.mods.values():
            for at, name in mod.code:
                if isinstance(name, str):
                    yield routines.source('dsp', name, model), lambda source, at=at: c6x(source, at)


IMAGES = {'main': main_routines, 'gui': lambda: sh_routines('gui', 'sh2a'), 'dsp': dsp_routines,
          'mixer': lambda: sh_routines('mixer', 'sh2a')}


def main():
    args = sys.argv[1:]
    check = '--check' in args
    images = [a for a in args if a != '--check'] or list(IMAGES)
    if any(image not in IMAGES for image in images):
        raise SystemExit(__doc__)
    stale = []
    for source, build in (routine for image in images for routine in IMAGES[image]()):
        blob, name = source[:-2] + '.bin', os.path.relpath(source[:-2] + '.bin', EMU)
        try:
            code = build(source)
        except FileNotFoundError as e:
            raise SystemExit('assemble: %s is not installed' % e.filename)
        if not check:
            with open(blob, 'wb') as f:
                f.write(code)
            print('assemble: wrote %s (%d bytes)' % (name, len(code)))
            continue
        with open(blob, 'rb') as f:
            same = f.read() == code
        print('assemble: %s %s' % (name, 'matches its .s' if same else 'is STALE'))
        if not same:
            stale.append(name)
    if stale:
        raise SystemExit('assemble: rebuild with assemble.py: %s' % ' '.join(stale))


if __name__ == '__main__':
    main()
