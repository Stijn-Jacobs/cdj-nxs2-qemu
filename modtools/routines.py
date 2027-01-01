# SPDX-License-Identifier: GPL-2.0-or-later
"""The routines the mod folders declare: which there are for a player's image
(mods/<mod>/<model>/patch.py, a MODS dict), where each one's files are, and
which knobs of a mod.conf switch them on.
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
    `target` ('main', 'gui', 'dsp' or 'mixer'). A name says which image its routine is
    for, so a player has it once."""
    found = {}
    for path in sorted(glob.glob(os.path.join(MODS, '*', '*', 'patch.py'))):
        folder = os.path.dirname(path)
        mod, model = os.path.basename(os.path.dirname(folder)), os.path.basename(folder)
        own = found.setdefault(model, {})
        for name, routine in mod_patch(mod, model).MODS.items():
            if name in own:
                raise SystemExit('%s: routine %s is declared twice' % (model, name))
            own[name] = routine
    found = {model: {n: r for n, r in own.items() if r.target == target} for model, own in found.items()}
    return {model: own for model, own in found.items() if own}


def source(target, name, model):
    """The assembly of one mod's routine for `model`: mods/<mod>/<model>/<target>_<name>.s."""
    return glob.glob(os.path.join(MODS, '*', model, '%s_%s.s' % (target, name)))[0]


def blob(target, name, model=modelfw.DEFAULT_MODEL):
    """The routine assembled, next to its source (assemble.py)."""
    return source(target, name, model)[:-2] + '.bin'


def name_of(knob):
    """The name of the routine a knob switches on: CDJ_GUI_<NAME>,
    CDJ_MAIN_<NAME> and CDJ_MIXER_<NAME> are named after it."""
    return re.sub(r'^CDJ_(GUI|MAIN|MIXER)_', '', knob).lower()


def parts():
    """{mod: the mods that are options of it} (MOD_PART_OF)."""
    found = {}
    for row in mods.load(layout.Layout()):
        if row.part_of:
            found.setdefault(row.part_of, []).append(row.key)
    return found


def by_row():
    """{mod: the names of its routines}. A knob is named CDJ_GUI_<NAME> or
    CDJ_MAIN_<NAME> after its routine, so one mod (three_band) stands for
    every routine it switches on."""
    return {row.key: [name_of(knob) for knob in mods.env_names(row.env)]
            for row in mods.load(layout.Layout())}
