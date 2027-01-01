#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Write mods.json: every player that has firmware patches, the mods its
rows offer and everything the browser's patcher (web/mods.js) needs to apply
them, to the prepared images of the emulator page and to an update file on the
patch page (web/patch_update.js).

    usage: python3 -m scripts.web.export_mods [<out.json> [<index.html>]]
           (default web/mods.json; the page of the built site gets its players)

The sites build it anew each time, so it is not kept in the repository; what
it holds comes from the folders under mods/ and players/ and the profiles in
players/, and nothing of it is written here by hand.

The rows come from mods/<mod>/mod.conf, the patches and their routines from the
same registries patch_image.py applies, the facts about a
player's update from its profile and what the validator holds a display patch
to from check_image.py, so the pages cannot drift from the desktop tools. A row
is listed when it has a patch for the player and is not named in the list
$EXPORT_HELD_BACK points at (paths the publish export leaves out, one per line,
mods/<mod>/ among them). A row's mod.conf also says how the pages show it:
MOD_NAME, MOD_BLURB (the sentence it is listed with) and MOD_GUIDE (what a DJ
needs to know), each made from the folder's name and MOD_DESCRIPTION where
left out. `browser` is false for a row that sets MOD_BROWSER=no: a mod that
talks to the network or a USB host, which the emulator page has neither of;
the patch page still writes it into an update, unless MOD_WITHHELD gives the
reason it does not.
A held-back mod still takes its place in the shared segment, since every
routine's address depends on the whole registry, so only the room it takes is
exported, not its code.
"""
import base64
import html
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
EMU = os.path.join(HERE, '..', '..')
sys.path.insert(0, os.path.join(EMU, 'modtools'))

import bootcrit
import check_image
import dspfind
import dsppatch
import livemem
import modelfw
import patch_image
import patch_linux
import routines
import sigfind
import sigpatch
import validate
from firmware import containers
from launcher import layout, model, mods as mod_rows

DEFAULT_OUT = os.path.join(EMU, 'web', 'mods.json')
# The images the pages take out of an update and patch. A mixer MCU's is not
# one: a player with patches for that alone is no player of theirs.
IMAGES = {image: patch_image.IMAGES[image] for image in ('main', 'gui')}
# The picture a mod's own page shows, as it is written there: a dark one and
# a light one under docs/img, and what they show in words.
PICTURE = re.compile(r'<source media="\(prefers-color-scheme: dark\)" srcset="\.\./\.\./docs/img/([^"]+)">\s*'
                     r'<img src="\.\./\.\./docs/img/([^"]+)" alt="([^"]*)"')


def held_back_mods():
    """Names of the mod folders the publish export leaves out."""
    held_back = os.environ.get('EXPORT_HELD_BACK')
    if not held_back:
        return set()
    with open(held_back, encoding='utf-8') as f:
        return {m.group(1) for m in (re.match(r'mods/([^/*]+)/', line) for line in f) if m}


def b64(data):
    return base64.b64encode(data).decode('ascii')


def anchor_json(anchor):
    return {'sig': anchor.sig, 'index': anchor.index, 'literal': anchor.literal, 'delta': anchor.delta,
            'after': anchor_json(anchor.after) if anchor.after else None}


def import_json(stock, source):
    if isinstance(source, sigfind.FreeEnd):
        return {'stock': stock, 'freeEnd': source.delta}
    return {'stock': stock, 'anchor': anchor_json(source)}


def profile_json(profile):
    cave = profile.cave and {'handlers': [h.decode('ascii') for h in profile.cave.handlers],
                             'end': profile.cave.end.decode('ascii'), 'sha256': profile.cave.sha256}
    return {'flashBase': profile.flash_base, 'loadtabOff': profile.loadtab_off, 'loadtabN': profile.loadtab_n,
            'ramBase': profile.ram_base, 'ramEnd': profile.ram_end, 'little': profile.byteorder == '<',
            'cave': cave}


def image_json(image, player, offered):
    """One image's patches. `offered` is the set of patch names the rows give,
    the others being left out; the layout comes from the whole registry."""
    patches = patch_image.PATCH_SETS[image][player]
    order = patches.profile.byteorder
    offsets, total = sigpatch.layout(lambda name: routines.blob(image, name, player), patches.mods)
    sites = {key: {'sig': key[0], 'start': key[1], 'end': key[2], 'offset': offsets[key],
                   'size': len(sigpatch.trampoline(key[0][key[1]:key[2]],
                                                   [0] * sum(map(sigfind.is_pcrel_load, key[0][key[1]:key[2]])),
                                                   [0] * len(hooks), 0, 0, byteorder=order))}
             for key, hooks in sigpatch.hook_sites(patches.mods).items()}
    site_order = list(sites)
    found = {}
    for name, mod in patches.mods.items():
        if name not in offered:
            continue
        with open(routines.blob(image, name, player), 'rb') as f:
            blob = f.read()
        found[name] = {
            'what': mod.what, 'versions': list(mod.fw_versions), 'sig': mod.sig, 'start': mod.start,
            'end': mod.end, 'args': mod.args, 'literal': mod.literal, 'hook': mod.hook, 'after': mod.after,
            'offset': offsets[name],
            'site': site_order.index(sigpatch.site_key(mod)) if mod.hook else None,
            'imports': [import_json(stock, source) for stock, source in mod.imports],
            'routine': b64(blob),
        }
    tables = {}
    for name, table in patches.tables.items():
        if name not in offered:
            continue
        edits = table.edits({}) if callable(table.edits) else table.edits
        tables[name] = {'what': table.what, 'versions': list(table.fw_versions), 'table': b64(table.table),
                        'before': table.before, 'reach': table.reach, 'kind': table.kind,
                        'edits': [{'old': b64(e.old), 'new': b64(e.new), 'count': e.count} for e in edits]}
    return {'profile': profile_json(patches.profile), 'total': total, 'sites': list(sites.values()),
            'routines': found, 'tables': tables}


def dsp_edit_json(edit):
    """An edit as the page's patcher reads it: [address, stock word, new word],
    or the words that find its place with the branch it writes there."""
    if not isinstance(edit, dsppatch.DspEdit):
        if len(edit) != 3:
            raise SystemExit('export_mods: the page does not read an edit that names its segment')
        return list(edit)
    new = edit.new
    if isinstance(new, dsppatch.DspBranch):
        new = {'base': new.base, 'target': new.target}
    return {'sig': edit.sig, 'off': edit.off, 'old': edit.old, 'new': new}


def dsp_symbol_json(place):
    """Where the program has an address a mod's code holds."""
    if isinstance(place, dsppatch.DspSite):
        return {'site': [place.edit, place.delta]}
    if isinstance(place, dsppatch.DspCallTarget):
        return {'callTarget': list(place.edits)}
    return {'built': {'sig': place.sig, 'lo': place.lo, 'hi': place.hi, 'delta': place.delta}}


def dsp_profile_json(profile):
    if isinstance(profile, dspfind.DspTable):
        return {'kind': 'table', 'head': list(profile.head), 'length': profile.length, 'cave': list(profile.cave)}
    if isinstance(profile, dspfind.DspShiProfile):
        return {'kind': 'shi', 'head': list(profile.head), 'length': profile.length, 'segCount': profile.seg_count,
                'free': profile.free and list(profile.free)}
    return {'kind': 'block', 'head': list(profile.head), 'length': profile.length, 'load': profile.load,
            'free': list(profile.free)}


def dsp_json(player, offered):
    """The player's DSP program and its mods, or None when it has none."""
    sets = patch_image.PATCH_SETS['dsp'].get(player)
    if not sets:
        return None
    profile = sets.profile
    mods = {}
    for name, mod in sets.mods.items():
        if name not in offered:
            continue
        code = []
        for addr, words in mod.code:
            if isinstance(words, str):
                with open(routines.blob('dsp', words, player), 'rb') as f:
                    assembled = list(profile.code_words(f.read()))
                if isinstance(words, dsppatch.DspCode):
                    assembled = {'words': assembled,
                                 'symbols': [[value, dsp_symbol_json(place)] for value, place in words.symbols]}
                words = assembled
            code.append([addr, words if isinstance(words, dict) else list(words)])
        mods[name] = {'what': mod.what, 'versions': list(mod.fw_versions),
                      'edits': [dsp_edit_json(e) for e in mod.edits], 'code': code}
    return {**dsp_profile_json(profile), 'mods': mods}


def row_patches(player, names):
    """{'main': [...], 'gui': [...]}: the patches `names`, by image."""
    patches = {target: [n for n in names if n in tool.mods_for(player)] for target, tool in IMAGES.items()}
    return {target: found for target, found in patches.items() if found}


def mod_patches(key, player=modelfw.DEFAULT_MODEL):
    """Every patch of the mod folder `key`, flat."""
    return [n for found in row_patches(player, routines.by_row()[key]).values() for n in found]


def read(lay, *parts):
    with open(os.path.join(lay.emu, *parts), encoding='utf-8') as f:
        return f.read()


def texts(lay, row, conf, player):
    """How the pages show a row: its mod.conf's words, or ones made from the
    folder's name and the description."""
    return {'name': conf.get('MOD_NAME') or row.key.replace('_', ' ').capitalize(),
            'blurb': conf.get('MOD_BLURB') or row.description,
            'guide': mod_rows.for_player(lay, row.key, conf, conf.get('MOD_GUIDE') or row.description + '.', player)}


def names_title(text, title):
    """Whether `text` names the player `title`, and not one whose name only
    starts with it."""
    return re.search(r'(?<![\w-])%s(?![\w-])' % re.escape(title), text) is not None


def webp_size(path):
    """(width, height) of a WebP file, or None where there is none."""
    if not os.path.exists(path):
        return None
    with open(path, 'rb') as f:
        head = f.read(30)
    little = lambda at, size: int.from_bytes(head[at:at + size], 'little')
    if head[12:16] == b'VP8X':
        return little(24, 3) + 1, little(27, 3) + 1
    if head[12:16] == b'VP8L':
        return (little(21, 4) & 0x3FFF) + 1, (little(21, 4) >> 14 & 0x3FFF) + 1
    return little(26, 2) & 0x3FFF, little(28, 2) & 0x3FFF


def picture(lay, key, player):
    """{'light', 'dark', 'alt'} of the first picture on the mod's own page that
    shows this player or none by name, as paths under docs/img, with its
    'width' and 'height' so that the page keeps room for it, or None."""
    for found in PICTURE.finditer(read(lay, 'mods', key, 'README.md')):
        named = [m for m in model.list_models() if names_title(found.group(3), model.load(m).title)]
        if not named or player in named:
            break
    else:
        return None
    size = webp_size(os.path.join(EMU, 'docs', 'img', found.group(2)))
    return {**dict(zip(('dark', 'light', 'alt'), found.groups())), **dict(zip(('width', 'height'), size or ()))}


def rows(player, held_back):
    """The rows with a patch for the player, or that say why they have none
    yet (MOD_WITHHELD), and are not held back."""
    lay, names = layout.Layout(), routines.by_row()
    found = []
    for row in mod_rows.load(lay, player):
        conf = model.parse(read(lay, 'mods', row.key, 'mod.conf'))
        patches = {} if conf.get('MOD_WITHHELD') else row_patches(player, names[row.key])
        if (patches or conf.get('MOD_WITHHELD') and mod_rows.supports(row, player)) and row.key not in held_back:
            flat = [n for ns in patches.values() for n in ns]
            found.append({'id': row.key, **texts(lay, row, conf, player), 'description': row.description,
                          'default': row.default == 'on', 'browser': conf.get('MOD_BROWSER') != 'no',
                          'patches': patches, 'picture': picture(lay, row.key, player),
                          'memory': mod_rows.in_memory(row, player),
                          'open': [n for n in flat if n in check_image.OPEN_GUI_SITES],
                          'needs': row.needs or None,
                          'withheld': conf.get('MOD_WITHHELD'), 'listed': conf.get('MOD_PAGE') != 'no'})
    return sorted(found, key=lambda row: row['id'])


def knobs(held_back):
    """The rows that patch no firmware of a player they are offered for: a
    knob of the emulator, or rows the stand-in of a Linux player applies as
    the player starts. Nothing of them can go into an update."""
    lay, names = layout.Layout(), routines.by_row()
    found = []
    for row in mod_rows.load(lay):
        for player in model.list_models():
            if (mod_rows.supports(row, player) and row.models != '*' and row.key not in held_back
                    and not row_patches(player, names[row.key])):
                m = model.load(player)
                found.append({'id': row.key, 'description': row.description, 'model': player, 'title': m.title})
    return sorted(found, key=lambda knob: (knob['id'], knob['title']))


def elsewhere():
    """[{why, titles}] of the Linux players no patched update can be made for:
    the sentence patch_update.py refuses them with, once for all it is for."""
    found = {}
    for m in map(model.load, model.list_models()):
        why = modelfw.no_update(m.id)
        if why:
            found.setdefault(why, []).append(m.title)
    return [{'why': why, 'titles': sorted(titles)} for why, titles in sorted(found.items())]


def live_json(player):
    """What the memory way needs of a player whose shell can take a mod while
    it runs (modtools/livemem.py), or None."""
    live = livemem.supported(player)
    if live is None:
        return None
    with open(os.path.join(EMU, 'modtools', 'memory', 'main_livepatch.bin'), 'rb') as f:
        helper = f.read()
    return {'usb': list(live.usb), 'ram': list(live.ram), 'readable': list(live.readable),
            'tasks': anchor_json(live.tasks), 'ntasks': live.ntasks, 'helper': base64.b64encode(helper).decode()}


def update_json(player):
    """What the patch page needs to take the player's update apart and to
    check what it puts back together."""
    m, fw = model.load(player), modelfw.load(player)
    main = modelfw.main_file(player)
    return {'bare': fw.bare, 'container': fw.container, 'sections': fw.sections, 'mainOff': fw.main_off,
            'windowEnd': modelfw.update_window_end(player), 'bootSha256': m.boot_sha256 or None,
            'file': main[0], 'sha256': main[1], 'otherFiles': [name for name, _ in modelfw.other_files(player)],
            **updater_json(m), 'page': m.fw_page or None, 'flat': container_json(fw.container)}


def updater_json(m):
    """What the page says of the player's own updater."""
    return {'skips': m.update_skips or None,
            'raise': [m.update_raise[0], m.update_raise[1].decode()] if m.update_raise else None,
            'install': validate.install_steps(m.id), 'notes': validate.flashing_notes(m.id)}


def container_json(kind):
    """The layout the page's patcher needs of an update in the container `kind`
    (MODEL_CONTAINER), or None for one of S-record and LZSS sections."""
    if not kind:
        return None
    if kind not in CONTAINERS:
        raise SystemExit('export_mods: the pages cannot read an update in the container %s' % kind)
    return CONTAINERS[kind](containers.module(kind))


def flat_json(flat_update):
    """The layout of an update that is the flash image itself."""
    return {'labelOff': flat_update.LABEL_OFF, 'versionOff': flat_update.VERSION_OFF,
            'packedOff': flat_update.PACKED_OFF, 'bootLen': flat_update.BOOT_LEN,
            'recoveryOff': flat_update.RECOVERY_OFF, 'padLen': flat_update.PAD_LEN, 'mainEnd': flat_update.MAIN_END}


# The containers web/update.js implements, and the one web/patch_linux.js does.
CONTAINERS = {'flat_update': flat_json}
LINUX_CONTAINER = 'aescbc_sector_iso'


def check_json(order):
    """What the validator holds an image to (check_image.py, bootcrit.py)."""
    return {'knownGuiSites': list(check_image.KNOWN_GUI_SITES), 'openGuiSites': check_image.OPEN_GUI_SITES,
            'knownGuiTables': list(check_image.KNOWN_GUI_TABLES), 'maxSiteBytes': check_image.MAX_SITE_BYTES,
            'taskRoots': list(bootcrit.task_roots(order)), 'updateTasks': list(bootcrit.UPDATE_TASKS)}


def player_json(player, held_back):
    offered = rows(player, held_back)
    names = {n for row in offered for ns in row['patches'].values() for n in ns}
    m = model.load(player)
    entry = {'model': player, 'title': m.title, 'version': m.fw_version, 'update': update_json(player),
             'face': os.path.exists(os.path.join(EMU, 'web', 'patch', 'faces', player + '.webp')), 'mods': offered}
    for image, tool in IMAGES.items():
        entry[image] = image_json(image, player, names) if player in tool.sets else None
    entry['dsp'] = dsp_json(player, names)
    entry['live'] = live_json(player)
    entry['check'] = check_json('<' if entry['main']['profile']['little'] else '>')
    return entry


def linux_rows(player, held_back):
    """The rows of a Linux player: the mods that go into its update or say why
    not, and the fixes its profile names, which are no mod folders."""
    lay, m, patches = layout.Layout(), model.load(player), patch_linux.mods_for(player)
    by_row, mixers = routines.by_row(), patch_image.IMAGES['mixer'].mods_for(player) if m.update_mixer else {}
    found = [{'id': name, 'name': name.replace('_', ' ').capitalize(), 'blurb': patches[name].what + '.',
              'guide': patches[name].what + '.', 'description': patches[name].what, 'default': True, 'picture': None,
              'patches': {'player': [name]}, 'withheld': None} for name in m.update_fixes]
    for row in mod_rows.load(lay, player):
        why = patch_linux.withheld(row.key)
        names = [name for name, patch in patches.items() if patch.what == row.key]
        mixer = [] if why else [name for name in by_row[row.key] if name in mixers]
        conf = model.parse(read(lay, 'mods', row.key, 'mod.conf'))
        if (names or mixer or why and mod_rows.supports(row, player)) and row.key not in held_back:
            found.append({'id': row.key, **texts(lay, row, conf, player), 'description': row.description,
                          'default': row.default == 'on', 'picture': picture(lay, row.key, player),
                          'patches': {**({'player': names} if names or not mixer else {}), **({'mixer': mixer} if mixer else {})},
                          'withheld': why, 'partOf': row.part_of or None,
                          'listed': conf.get('MOD_PAGE') != 'no'})
    return [{'listed': True, **row, 'browser': False, 'memory': False, 'open': []} for row in found]


def linux_start(m):
    """How a library gets into the player `m`: its start script, the path of the
    program in that, and the script that guards the libraries."""
    if not m.update_start:
        return None
    name, guard, program = patch_linux.start_file(m)
    return {'script': m.update_start, 'path': program.decode(), 'name': name, 'guard': b64(guard)}


def linux_json(player, held_back):
    """A Linux player whose update can be patched, as the page's patcher
    (web/patch_linux.js) reads it: `linux` has what LinuxUpdate goes by."""
    m, (archive, program), main = model.load(player), patch_linux.program_file(model.load(player)), modelfw.main_file(player)
    if m.container != LINUX_CONTAINER:
        raise SystemExit('export_mods: the page cannot read an update in the container %s' % m.container)
    offered = linux_rows(player, held_back)
    mixers = {name for row in offered for name in row['patches'].get('mixer', ())}
    return {'model': player, 'title': m.title, 'version': m.fw_version,
            'update': {'bare': True, 'container': None, 'sections': {'player': 1}, 'file': main[0], 'sha256': main[1],
                       'otherFiles': [], **updater_json(m), 'page': m.fw_page or None},
            'face': os.path.exists(os.path.join(EMU, 'web', 'patch', 'faces', player + '.webp')),
            'mods': offered, 'main': None, 'gui': None, 'dsp': None, 'live': None,
            **({'mixer': image_json('mixer', player, mixers)} if mixers else {}),
            'check': {'openGuiSites': {}},
            'linux': {'archive': archive, 'program': program, 'room': m.update_room, 'sha256': m.update_sha256,
                      **({'mixer': m.update_mixer} if m.update_mixer else {}),
                      'start': linux_start(m), 'recovery': m.update_recovery, 'notChecked': [*validate.RESIDUAL, m.update_recovery],
                      'patches': {name: {'what': patch.what, 'versions': list(patch.fw_versions),
                                         'rows': list(patch.rows.values()),
                                         'library': patch.library and [patch.library[0], b64(patch.library[1])]}
                                  for name, patch in patch_linux.mods_for(player).items()}}}


def manifest():
    held_back = held_back_mods()
    patched = sorted(set().union(*(tool.sets for tool in IMAGES.values())), key=model.list_models().index)
    players = {player: player_json(player, held_back) for player in patched}
    players.update((m.id, linux_json(m.id, held_back)) for m in map(model.load, model.list_models()) if m.update_room)
    return {'players': players, 'knobs': knobs(held_back), 'elsewhere': elsewhere()}


def page_with_players(page, data):
    """The patch page with the players to choose from in it, and the line under
    them, as page.js makes them, so that they are there before any script has
    run."""
    cards = []
    for p in data['players'].values():
        if not any(not row['open'] and not row['withheld'] for row in p['mods']):
            continue
        size = webp_size(os.path.join(EMU, 'web', 'patch', 'faces', p['model'] + '.webp')) if p['face'] else None
        face = '<img src="faces/%s.webp" alt="" draggable="false" width="%d" height="%d">' % (p['model'], *size) if size else ''
        cards.append('<label class="player"><input type="radio" name="player" value="%s" autocomplete="off">%s'
                     '<span class="player-name">%s</span><span class="player-fw">firmware %s</span></label>'
                     % (p['model'], face, html.escape(p['title']), html.escape(p['version'])))
    listed = lambda words: ' and '.join(filter(None, (', '.join(words[:-1]), words[-1])))
    others = ' '.join(['No other player has mods yet.', *(e['why'].replace('%s', listed(e['titles'])) for e in data['elsewhere'])])
    for empty, full in (('<div class="player-list"></div>', '<div class="player-list">\n        %s\n      </div>' % '\n        '.join(cards)),
                        ('<p class="quiet" id="elsewhere"></p>', '<p class="quiet" id="elsewhere">%s</p>' % html.escape(others, quote=False))):
        if page.count(empty) != 1:
            raise SystemExit('export_mods: the page has no empty %s' % empty)
        page = page.replace(empty, full)
    return page


def holds(path, text):
    if not os.path.exists(path):
        return False
    with open(path, encoding='utf-8') as f:
        return f.read() == text


def main():
    """export_mods.py [mods.json [the site's index.html, to put the players in]]"""
    out = (sys.argv[1:] or [DEFAULT_OUT])[0]
    if len(sys.argv) > 2:
        with open(sys.argv[2], encoding='utf-8') as f:
            page = f.read()
        with open(sys.argv[2], 'w', encoding='utf-8', newline='\n') as f:
            f.write(page_with_players(page, manifest()))
    text = json.dumps(manifest(), separators=(',', ':')) + '\n'
    if holds(out, text):
        return
    # written aside first: tests that run side by side read it
    part = '%s.%d' % (out, os.getpid())
    with open(part, 'w', encoding='utf-8', newline='\n') as f:
        f.write(text)
    try:
        os.replace(part, out)
    except PermissionError:
        # Windows: another writer of the same text has it open
        os.remove(part)
        if not holds(out, text):
            raise
    print('export_mods: wrote %s (%d bytes)' % (os.path.normpath(out), len(text)))

if __name__ == '__main__':
    main()
