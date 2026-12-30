#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Put a mod on a player, in one of two ways.

    usage: install_mod.py [options] <mod> [<mod>...]
           install_mod.py --list

    --install memory   into the memory of the running player over USB: gone when you switch it off
    --install update   into a firmware update you flash: stays until you flash another
    (neither: it asks)

    --model <id>       the player (default cdj2000nxs2)
    --firmware <file>  the .UPD the player runs, or for an update the one to patch;
                       default: the official one, where setup keeps it (with --emulator:
                       the MAIN image the emulated player starts from)
    --out <file>       the patched .UPD to write (--install update)

For memory:
    --check            only look: the version, the code to change, the room; writes nothing
    --self-test        put the helper routine in, run it with nothing to change, take it out again
    --remove           take the mod out of the memory without switching the player off
    --emulator <port>  an emulated player started with CDJ_USBF_HOST=<port>, instead of USB

A mod whose mod.conf does not name the player in MOD_MEMORY goes in by update
only; docs/mods.md says why. The memory way never writes the player's flash
(deckshell.py has no way to), and checks the firmware version and every byte
it is about to change first.

NEITHER WAY HAS BEEN TRIED ON A REAL PLAYER BY THIS PROJECT.
"""
import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, '..'))

import deckshell
import livemem
import modelfw
import patch_update
import routines
import validate
from firmware.formats import upd
from launcher import layout, mods as mod_rows

WAYS = {
    'memory': 'into the running player over USB; switching the player off takes it out again',
    'update': 'into a firmware update file that you flash; it stays until you flash another',
}


def choose(ways, ask=input, say=print):
    """The way in, asked. The first of `ways` is the default."""
    for n, way in enumerate(ways, 1):
        say('  %d. %s: %s%s' % (n, way, WAYS[way], ' (default)' if n == 1 else ''))
    while True:
        try:
            answer = ask('Install how? [1] ').strip().lower() or '1'
        except EOFError:
            raise SystemExit('install_mod: say --install %s' % ' or '.join(ways))
        if answer in ways:
            return answer
        if answer.isdigit() and 1 <= int(answer) <= len(ways):
            return ways[int(answer) - 1]


def ways_for(rows, model):
    """The ways every mod in `rows` can go into `model`, the default first."""
    live = livemem.supported(model) is not None and all(mod_rows.in_memory(r, model) for r in rows)
    return ['memory', 'update'] if live else ['update']


def firmware(path, model):
    if path is None:
        path = validate.find_stock(model, os.getcwd())
        if path is None:
            raise SystemExit('install_mod: name the update the player runs with --firmware')
    return path


def main_image(path, model):
    """(MAIN image, its version) from an update file."""
    fw = modelfw.load(model)
    with open(path, 'rb') as f:
        data = f.read()
    section = upd.section(data, fw.sections['main'])
    if section is None:
        raise SystemExit('install_mod: %s is not an update of the %s' % (path, model))
    _, _, _, image = patch_update.TARGETS['main'][0](section, fw)
    return bytes(image), patch_update.section_version(section, fw)


def installed_image(model):
    """(MAIN image, its version) the emulated player starts from."""
    profile = modelfw.cdj_model.load(model)
    path = os.path.join(modelfw.cdj_model.extract_dir(layout.Layout(), profile), 'main_unpacked.bin')
    if not os.path.isfile(path):
        raise SystemExit('install_mod: the %s is not set up here (./setup.sh)' % profile.title)
    with open(path, 'rb') as f:
        return f.read(), profile.fw_version


def in_memory(a, rows, say=print):
    names = [n for row in rows for n in routines.by_row()[row.key]]
    if a.emulator and not a.firmware:
        image, version = installed_image(a.model)
    else:
        image, version = main_image(firmware(a.firmware, a.model), a.model)
    plan = livemem.Plan(image, names, a.model, version)
    port = deckshell.Relay(a.emulator) if a.emulator else deckshell.Hid(*plan.live.usb)
    try:
        player = livemem.Player(port, plan, say)
        if a.check:
            state = player.check()
            say('MAIN %s, as the firmware file' % state['version'])
            say('the code to change: %s' % {'stock': 'as in the firmware file', 'installed': 'has the mod in it',
                                            'other': 'NEITHER the firmware file\'s nor this mod\'s'}[state['sites']])
            say('the room: %s' % ('empty' if state['room'] else 'in use'))
            say('%d tasks started, all laid out as expected' % state['tasks'])
        elif a.self_test:
            player.check()
            try:
                player.self_test()
            finally:
                player.finish()
            say('the helper routine ran and is gone again')
        elif a.remove:
            player.remove()
        else:
            player.install()
    finally:
        port.close()


def as_update(a, rows):
    if not a.out:
        raise SystemExit('install_mod: --install update needs --out <file> for the patched update')
    sys.argv = ['patch_update.py', '--model', a.model, firmware(a.firmware, a.model), a.out] + [r.key for r in rows]
    patch_update.main()


def way_checks_needs(a):
    """A mod goes into the memory together with the one it needs. An update
    may hold that one already, which patch_update.py looks at."""
    return a.install != 'update' and not (a.check or a.self_test or a.remove)


def main(argv=None):
    ap = argparse.ArgumentParser(usage=__doc__.split('usage: ')[1], add_help=True)
    ap.add_argument('mods', nargs='*')
    ap.add_argument('--install', choices=sorted(WAYS))
    ap.add_argument('--model', default=modelfw.DEFAULT_MODEL)
    ap.add_argument('--firmware')
    ap.add_argument('--out')
    ap.add_argument('--emulator', type=int, metavar='PORT')
    ap.add_argument('--list', action='store_true')
    only = ap.add_mutually_exclusive_group()
    for name in ('--check', '--self-test', '--remove'):
        only.add_argument(name, action='store_true')
    a = ap.parse_args(argv)

    known = patch_update.registry(a.model)
    names = routines.by_row()
    offered = {r.key: r for r in mod_rows.load(layout.Layout(), a.model) if any(n in known for n in names[r.key])}
    if a.list:
        for key, row in offered.items():
            print('%-15s %-18s %s' % (key, ' or '.join(ways_for([row], a.model)), row.description))
        return
    if not a.mods:
        ap.error('name a mod (--list shows them)')
    unknown = [m for m in a.mods if m not in offered]
    if unknown:
        raise SystemExit('install_mod: no mod %s for the %s -- see --list' % (', '.join(unknown), a.model))
    rows = [offered[m] for m in dict.fromkeys(a.mods)]
    if way_checks_needs(a):
        alone = mod_rows.missing_need(rows, set(a.mods))
        if alone:
            raise SystemExit('install_mod: %s' % alone)
    ways = ways_for(rows, a.model)
    way = a.install or ('memory' if a.check or a.self_test or a.remove or a.emulator else None)
    if way is None and not sys.stdin.isatty():
        ap.error('say --install %s' % ' or '.join(ways))
    way = way or choose(ways)
    if way not in ways:
        only_update = [r.key for r in rows if not mod_rows.in_memory(r, a.model)]
        raise SystemExit('install_mod: %s can only go in by update on the %s (docs/mods.md says why)'
                         % (', '.join(only_update), a.model))
    if way == 'update':
        if not a.out and sys.stdin.isatty():
            a.out = input('Write the patched update to: ').strip()
        return as_update(a, rows)
    try:
        in_memory(a, rows)
    except (livemem.LiveError, deckshell.ShellError) as e:
        raise SystemExit('install_mod: %s' % e)


if __name__ == '__main__':
    main()
