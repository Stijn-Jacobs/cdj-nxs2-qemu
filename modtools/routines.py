# SPDX-License-Identifier: GPL-2.0-or-later
"""The routines the mod folders declare: which there are for a player's image
(mods/<mod>/<model>/patch.py, a MODS dict), where each one's files are, and
which knobs of a mod.conf switch them on. patch_main.py and patch_gui.py share
their command line here as well.
"""
import functools
import glob
import importlib.util
import os
import re
import sys

EMU = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODS = os.path.join(EMU, 'mods')
sys.path.insert(0, EMU)
import modelfw
from launcher import layout, mods


@functools.lru_cache(maxsize=None)
def mod_patch(mod, model):
    """The routines `mod` patches into `model`: mods/<mod>/<model>/patch.py."""
    path = os.path.join(MODS, mod, model, 'patch.py')
    spec = importlib.util.spec_from_file_location('%s_%s_patch' % (mod, model), path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def declared(target):
    """{model: {routine name: Mod}} of every routine a mod folder declares for
    `target` ('main', 'gui' or 'dsp')."""
    found = {}
    for path in sorted(glob.glob(os.path.join(MODS, '*', '*', 'patch.py'))):
        folder = os.path.dirname(path)
        mod, model = os.path.basename(os.path.dirname(folder)), os.path.basename(folder)
        own = found.setdefault(model, {})
        for name, routine in mod_patch(mod, model).MODS.items():
            if routine.target != target:
                continue
            if name in own:
                raise SystemExit('%s: routine %s is declared by two mods' % (model, name))
            own[name] = routine
    return {model: own for model, own in found.items() if own}


def source(target, name, model):
    """The assembly of one mod's routine for `model`: mods/<mod>/<model>/<target>_<name>.s."""
    return glob.glob(os.path.join(MODS, '*', model, '%s_%s.s' % (target, name)))[0]


def blob(target, name, model):
    """The routine assembled, next to its source (assemble.py)."""
    return source(target, name, model)[:-2] + '.bin'


def name_of(knob):
    """The name of the routine a knob switches on: CDJ_GUI_<NAME> and
    CDJ_MAIN_<NAME> are named after it."""
    return re.sub(r'^CDJ_(GUI|MAIN)_', '', knob).lower()


def by_row():
    """{mod: the names of its routines}. A knob is named CDJ_GUI_<NAME> or
    CDJ_MAIN_<NAME> after its routine, so one mod (three_band) stands for
    every routine it switches on."""
    return {row.key: [name_of(knob) for knob in mods.env_names(row.env)]
            for row in mods.load(layout.Layout())}


def command(argv, usage, models, mods_for, patch):
    """What patch_main.py and patch_gui.py do from the command line: list the
    patches `mods_for` gives a model, or write the image argv[0] with the
    patches named after the output's path."""
    model, args = modelfw.model_id(argv)
    if args == ['--list']:
        for name, mod in mods_for(model).items():
            print('%-8s %s' % (name, mod.what))
        return
    known = {name for m in models for name in mods_for(m)}
    if len(args) < 3 or not known.issuperset(args[2:]):
        raise SystemExit(usage)
    with open(args[0], 'rb') as f:
        data = f.read()
    out = patch(data, args[2:], model)
    with open(args[1], 'wb') as f:
        f.write(out)
