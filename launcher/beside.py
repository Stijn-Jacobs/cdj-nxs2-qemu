# SPDX-License-Identifier: GPL-2.0-or-later
"""Mods with something to run on the host beside the player.

Such a mod names a file of its folder in mod.conf (MOD_BESIDE), and with
MOD_OPTION an option of start.sh that takes a value and switches the mod on for
that start. The file has

  prepare(start)   called before the player's settings are final when the mod is
                   on: a Beside for this start, or None. `start` is a Start
  check(value)     with an option: why it cannot have that value, or ""
"""
import importlib.util
import os
import sys
import textwrap

from . import host, mods


class Start:
    """What a start is about to run. A mod may change `conf`, cdj.conf's values, and
    `env`; `option` is what its option was given, else "". `panel` says whether
    something will press keys on the player's panel port (a virtual machine's)."""

    def __init__(self, lay, player, conf, env, option="", panel=False):
        self.lay, self.player, self.conf, self.env = lay, player, conf, env
        self.option, self.panel = option, panel

    def port(self):
        """A free TCP port for a link of the mod's own."""
        return host.pick_tcp_port(host.port_base(self.env) + host.BESIDE_OFFSET)


class Running:
    """The player once it is up: `sticks`, [(where it mounts one, the stick)] of a
    virtual machine's USB ports, and `tell`, which sends lines to the app."""

    def __init__(self, sticks=(), tell=None):
        self.sticks, self.tell = list(sticks), tell or (lambda lines: None)


class Beside:
    """One mod's part of a start. A mod overrides what it has."""

    qemu_args = ()          # more options for a virtual machine
    wants_panel = False     # whether lines() is to be called

    def start(self, running):
        """The player is up; from a saved start, once that is reached."""

    def lines(self, lines, from_player):
        """What passes the panel port."""

    def poll(self):
        """Called twice a second, for a virtual machine."""

    def close(self):
        """The player has ended."""


def options(lay):
    """{the option: its mod} of every mod that has one."""
    return {m.option.split()[0]: m for m in mods.load(lay) if m.option}


def usage(lay):
    """The options as start.sh's help lists them."""
    out = []
    for name, m in sorted(options(lay).items()):
        out += ["         ./start.sh %s" % m.option]
        out += [" " * 33 + line for line in textwrap.wrap(m.option_help, 46)]
    return "".join(line + "\n" for line in out)


def module(lay, mod):
    """The mod's own file, imported once."""
    name = "beside_" + mod.key
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, os.path.join(lay.emu, "mods", mod.key, mod.beside))
        loaded = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(loaded)
        sys.modules[name] = loaded
    return sys.modules[name]


def prepare(lay, player, conf, env, given, panel=False):
    """The Besides of the mods that are on. `given` is {mod key: its option's value}."""
    found = []
    for m in mods.load(lay, player.id):
        if m.beside and mods.switched_on(m, conf, env):
            found.append(module(lay, m).prepare(Start(lay, player, conf, env, given.get(m.key, ""), panel)))
    return [b for b in found if b]
