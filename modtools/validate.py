#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Check a patched firmware update (.UPD) against the stock one it came from.

    usage: validate.py [--model <id>] [--stock <official.UPD>] <file.UPD>
           validate.py [--model <id>] <stock.UPD> <patched.UPD>
           (a Linux player: --model <id> --key <file> as well)

patch_update.py runs the same checks on everything it writes and refuses a
file that fails; this is the command-line door for a file made elsewhere.

The player and version are read from the file's section labels. With one file the
official update of that player (players/<id>/model.conf pins it by sha256) is looked
for beside the file, in fw/ and in the player's firmware folder, or named with
--stock. The file's own sha256 only says whether it is an unmodified official
update; every checksum inside it is recomputed from its own bytes. A change
nobody declared is judged by what the stock bytes were: erased space is free
only if no task reaches it and nothing points at it, existing code may only get
a call-site-sized write outside the boot-critical set.
Exit status: 0 safe as far as checked, 1 on any FAIL, 2 when nothing failed
but it could not be shown safe (no official copy to compare with, or a write
that could not be placed).

The deck's boot loader checks one thing before it runs MAIN: a 16-bit sum of
the packed image. A patched update with a right sum and wrong code is not
caught by anything below the application, and the only way out of it is the
deck's own update mode, which is MAIN code. So the checks are:

  1. Byte identity. The update-file header and trailer, the boot loader at
     offset 0, the emergency updater at 0x10000 and every record in front of
     the packed application, and every section a mod does not target, are
     the stock bytes.
  2. Structure, re-parsed here without the encoders: the section table, each
     section's label, S-record lengths and checksums, the CRC-16 trailer, and
     for the emergency image and the packed MAIN the length word, the stored
     16-bit sum and the decoded size, field by field against the stock file.
  3. Boot-critical code (bootcrit.py): no byte a mod writes, whether a call
     site or injected code or claimed free space, lies in code the boot, the
     panel, the display link, the update task or the USB stick task can run.
     The display image has no call graph; there only the load table, the
     vector copy and bytes a mod did not declare are protected.
  4. The DSP program MAIN carries as data (dsppatch.py): the words a mod edits
     are declared, and the code it places is in the program's erased run, away
     from the run's ends, or in the cave of a program carried as a boot table,
     whose stock bytes are still there, with no word, branch or constant pair
     in the program pointing into it. The program is not MAIN code, so the
     boot-critical set does not apply to it.

A player that ships one file per section (CDJ-2000, CDJ-900) has its GUI, DRIV
and PANL files checked as well: each next to the patched MAIN file must be the
shipped file, or an S-record file whose CRC-16 verifies.

What this cannot show is printed after the checks as NOT CHECKED.
"""
import contextlib
import hashlib
import io
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, '..'))

import check_image
import check_update
import modelfw
import patch_image
import patch_linux
import routines
from firmware.formats import srec, upd

PATCHERS = {**patch_image.IMAGES, 'player': patch_linux}


def match_known_mods(target, stock_img, out_img, model, version, rep):
    """Say which of this project's mods the change is, when the patcher would
    write the very same bytes into the stock image: each mod row on its own,
    then all of them together (they share one placement). Whatever is left is
    reported as not from any of them."""
    module = PATCHERS[target]
    available = module.mods_for(model)
    rows = {row: [n for n in names if n in available and version in available[n].fw_versions]
            for row, names in routines.by_row().items()}
    rows = {row: names for row, names in rows.items() if names}
    in_rows = {n for names in rows.values() for n in names}
    rows.update((n, [n]) for n in available if n not in in_rows and version in available[n].fw_versions)
    candidates = list(rows.items()) + [('all the mods together', [n for names in rows.values() for n in names])]
    changed = check_image.changed_ranges(stock_img, out_img)
    covered, found = [], []
    for row, names in candidates:
        with contextlib.redirect_stdout(io.StringIO()):
            patched = module.patch(stock_img, names, model, {}, {})
            if module is patch_linux:       # its libraries were compared with the update
                patched, _ = patch_linux.without_libraries(patched, model)
        ranges = check_image.changed_ranges(stock_img, patched)
        if ranges and all(out_img[lo:hi] == patched[lo:hi] for lo, hi in ranges):
            found.append(row)
            covered += ranges
    left = [r for r in changed if not any(lo <= r[0] and r[1] <= hi for lo, hi in covered)]
    if found:
        rep.note('%s: writes the same bytes as our patcher does for: %s' % (target, ', '.join(found)))
    if left:
        rep.note('%s: %d of %d changed ranges are in none of our mods' % (target, len(left), len(changed)))


# What is said with every patched file, here, in docs/mods.md and on the patch
# page.
NOT_TRIED = 'No patched file has been tried on a real player.'
AT_RISK = ('A wrong flash can leave a player dead. If you put this file on your player, you do so at your own '
           'risk.')

# What the updaters do with a file on the stick, read in their firmware code and
# not tried on a player. The patch page, patch_update.py and docs/mods.md say
# these same sentences. Which rule a player has and which keys were read for it
# are in its profile (players/<id>/model.conf).
SKIP_RULES = {
    'not_newer': 'The update mode of the %(title)s writes a part of the file only when its version is newer than the '
                 'one the player runs, and the drive part when it differs. A player that already runs this version '
                 'skips the file: nothing is harmed, and the mod is not put in. The same goes for putting the '
                 "maker's file back over a patched one.",
    'same': 'The service-mode update of the %(title)s skips a file whose version is the one the player runs: nothing '
            'is harmed, and nothing is written. So give the patched file another version than the running one; the '
            "maker's file then has a different version again and can go back in over it.",
    'never': 'The updater of the %(title)s shows the version of a file without comparing it: a file of the version '
             "the player already runs is written too, and so is the maker's file over a patched one.",
    'whole': 'With its normal update keys the %(title)s refuses a file whose version is not newer than the one the '
             "player runs, all parts at once: nothing is harmed, and nothing is written. A patched file keeps the maker's "
             "version, so it needs the keys that install any version, and so does the maker's file over a patched one.",
}
START_KEYS = 'The %(title)s starts its update with %(keys)s held at power-on%(source)s.'
FORCE_KEYS = ('With %(keys)s held at power-on the %(title)s writes every part of the file whatever its version. %(source)s')
FORCE_READ = 'This is read in the firmware code and not tried by us.'
FORCE_USED = 'This is read in the firmware code, and an owner has reported installing a modded file of their own on a real %(title)s with it.'
FILE_NAME = 'On the stick the file must have the name the %(title)s looks for, %(file)s.'
NOT_READ = ('What the updater of the %(title)s does with a file of the version it already runs has not been read.')


RAISED = ('So a patched file made here names a newer version in the label of each part it changes, a fourth digit '
          '(%(version)s1 for %(version)s): a player on version %(version)s writes it, and takes a later patched file '
          'again. The player goes on showing %(version)s, and a later update of the maker still counts as newer. To '
          "go back, install the maker's file with its label raised the same way: patch_update.py and the patch page "
          'make it.')
RAISE_RUN = ("On the %(title)s this was run in the emulator with the player's own update code, for the main part. Writing "
             "a changed display part was not run.")
RAISE_READ = 'On the %(title)s this is read in the firmware code and has not been run.'


# How to get a patched file past the player's own look at its version, in one
# line for each rule: what the patch page says under the download.
PAST_CHECK = {
    'not_newer': 'The player only takes a newer version. This file already counts as newer (%(version)s1 for %(version)s), so '
                 'you do nothing for it; the player goes on showing %(version)s.',
    'same': 'The player only takes a version other than its own. This file already has another one, so you do nothing for '
            "it. Before a second patched file, put the maker's back first.",
    'never': 'The player takes a file of any version, so there is no check to get past.',
    'whole': "The player's normal update keys refuse this file, because its version is not newer than %(version)s. The keys "
             'above take a file of any version and write every part of it, the maker\'s own to go back too.',
}
PAST_BY_KEYS = ('To install a file of any version, the maker\'s own to go back too, hold %(keys)s at power-on instead. That writes '
                'every part of the file.')
FORCE_BOOT = ('These keys also write the program that starts the player, which is the maker\'s own, unchanged, in the file. '
              'Keep the power on until the player says it is done: a power cut during that write can leave it dead.')


def install_steps(model):
    """How this player's patched update goes in, and past its version check."""
    m = modelfw.cdj_model.load(model)
    steps = ['Put it on a USB stick as %s.' % modelfw.main_file(model)[0]]
    whole = m.update_skips == 'whole'
    keys = m.update_force_keys if whole else m.update_keys
    if keys:
        steps.append('Put the stick in and switch the player on with %s held.' % keys)
    if m.update_skips in PAST_CHECK:
        steps.append(PAST_CHECK[m.update_skips] % {'version': m.fw_version})
    if m.update_force_keys and not whole:
        steps.append(' '.join([PAST_BY_KEYS % {'keys': m.update_force_keys}] + [FORCE_BOOT] * m.update_force_boot))
    return steps


def flashing_notes(model):
    """What to know before this player's patched update goes on a stick."""
    m = modelfw.cdj_model.load(model)
    say = {'title': m.title, 'file': modelfw.main_file(model)[0]}
    notes = [SKIP_RULES[m.update_skips] % say if m.update_skips else NOT_READ % say]
    if m.update_raise:
        notes.append(RAISED % {'version': m.fw_version})
        notes.append((RAISE_RUN if m.update_raise_run else RAISE_READ) % say)
    if m.update_other_parts:
        notes.append(m.update_other_parts)
    if m.update_keys:
        source = ' (from %s)' % m.update_keys_source if m.update_keys_source else ''
        notes.append(START_KEYS % dict(say, keys=m.update_keys, source=source))
    if m.update_force_keys:
        source = (FORCE_USED if m.update_force_used else FORCE_READ) % say
        notes.append(FORCE_KEYS % dict(say, keys=m.update_force_keys, source=source)
                     + (' ' + FORCE_BOOT if m.update_force_boot else ''))
    notes.append(FILE_NAME % say)
    return notes


def version_note(model, section, container):
    """A line when a player on the maker's version would skip the file whose
    MAIN section this is, else None."""
    m = modelfw.cdj_model.load(model)
    version = container.version(section) if container else upd.version(upd.label(section))
    if not version or not m.update_skips:
        return None
    if m.update_skips in ('not_newer', 'whole') and version <= m.fw_version:
        return ("version %s is not newer than the maker's %s: a player that runs that version skips the file, and the "
                'mod is not put in' % (version, m.fw_version))
    if m.update_skips == 'same' and version == m.fw_version:
        return ("version %s is the maker's own: a player that runs it skips the file, and the mod is not put in"
                % version)
    return None


RESIDUAL = (
    'the patched code has not been run: nothing here boots the modified image through the real boot path, and no '
    'mod has been flashed to a deck',
    'that the boot loader and emergency updater in a unit equal the ones in the file (only a flash read-out proves it)',
    'what the updater does with the file on the stick: its code was read, it has never run',
)


def verify(stock_data, out_data, model, targets=None, spans=None, profiles=None, key=None):
    """Report for a patched update. `targets` are the images a mod was asked
    for ('main', 'gui'; None means any the model has), `spans` is
    {target: {mod: [(offset, size, kind)]}} from the patch engine, `profiles`
    is {target: ImageProfile}, `key` the key file of a Linux player's update."""
    rep = check_update.Report()
    fw = modelfw.load(model, key)
    stock, out = upd.Upd(stock_data, fw.bare), upd.Upd(out_data, fw.bare)
    if not stock.complete or not out.complete:
        rep.fail('the section table is longer than the file')
        return rep
    if stock_data == out_data:
        rep.note('the output is the stock file byte for byte')
    spans, profiles = spans or {}, profiles or {}
    check_update.check_untouched(stock, out, fw, targets, rep)
    if not spans:
        for i, (a, b) in enumerate(zip(stock.sections, out.sections)):
            if a != b:
                rep.note('section %d (%s): changed, %d -> %d bytes (%+d)'
                         % (i + 1, check_update.section_label(a, fw), len(a), len(b), len(b) - len(a)))
    images = check_update.decode_pair(stock, out, fw, model, targets, rep)
    for target, (stock_img, out_img) in images.items():
        profile = profiles.get(target)
        if spans.get(target) is None:
            sec = stock.sections[fw.sections[target] - 1]
            container = modelfw.container(fw)
            version = (container.version(sec) if container
                       else upd.section_version(sec, fw.update_raise))
            match_known_mods(target, stock_img, out_img, model, version, rep)
        if target == 'main':
            profile = profile or modelfw.main_profile(model)
            check_image.check_main_image(stock_img, out_img, profile, spans.get('main'), rep, modelfw.dsp_profile(model))
        elif target == 'player':
            check_image.check_writes(target, stock_img, out_img, patch_linux.PROFILE, spans.get(target), rep)
        elif target == 'mixer':
            check_image.check_writes(target, stock_img, out_img, patch_image.PATCH_SETS['mixer'][model].profile,
                                     spans.get(target), rep)
        elif profile is None:
            rep.unproven('gui changed, and there is no image profile of the display for %s: its load table and '
                         'known renderer sites are not known, and the image has no call graph' % model)
        else:
            check_image.check_gui_image(stock_img, out_img, profile, spans.get('gui'), rep)
    if stock_data != out_data and 'main' in fw.sections and len(out.sections) >= fw.sections['main']:
        note = version_note(model, out.sections[fw.sections['main'] - 1], modelfw.container(fw))
        if note:
            rep.note(note)
    rep.not_checked += RESIDUAL
    if fw.linux and fw.linux[0].update_recovery:
        rep.not_checked.append(fw.linux[0].update_recovery)
    if 'gui' in fw.sections:
        rep.not_checked.append('recovery after a bad display image: the task that writes the display flash is part of '
                               'that image, and the loader below it is in no update, so a display that does not '
                               'start may not take the maker\'s file either')
    return rep


LABEL = re.compile(r'(.+?)\s*(MAIN|GUI|DRIV|PANL)\s*Ver\d')

# The product part of a section label, as the updater of each player writes it:
# the title of its profile.
PLAYERS = {modelfw.cdj_model.load(m).title: m for m in modelfw.cdj_model.list_models()}


def identify(data):
    """(player id, section role, version) from the section labels of a file, or
    None. The MAIN label names the player; the CDJ-2000 and CDJ-900 files hold
    one section each, so whichever of the four it is names it. A player whose
    update has a container of its own (MODEL_CONTAINER) is asked first."""
    for model in modelfw.cdj_model.list_models():
        # The mods patch SH firmware; a Linux player's update, or a board that
        # takes its sections as machine properties, is not theirs to read.
        profile = modelfw.cdj_model.load(model)
        if profile.is_linux or profile.boots_images:
            continue
        container = modelfw.container(modelfw.load(model))
        found = container.identify(data, model) if container else None
        if found:
            return (model,) + found
    sections = upd.Upd(data).sections or [data]
    found = [m for m in map(LABEL.match, map(upd.label, sections)) if m]
    found.sort(key=lambda m: m.group(2) != 'MAIN')
    if not found or found[0].group(1) not in PLAYERS:
        return None
    model, section = PLAYERS[found[0].group(1)], next(s for s in sections if upd.label(s) == found[0].string)
    return model, found[0].group(2), upd.section_version(section, modelfw.cdj_model.load(model).update_raise)


def find_stock(model, directory):
    """Path of the official MAIN file of `model` (the one players/<id>/model.conf
    pins by sha256) in the folder of the file under test, the checkout's fw/
    tree or the model's firmware folder; None when there is none."""
    from launcher import layout
    from launcher import model as cdj_model
    name, digest = modelfw.main_file(model)
    lay = layout.Layout()
    folders = [directory, cdj_model.extract_dir(lay, cdj_model.load(model))]
    for root, _, _ in os.walk(os.path.join(lay.root, 'fw')):
        folders.append(root)
    for folder in folders:
        for candidate in (name, cdj_model.DISPLAY_UPD_IMAGE):
            found = os.path.join(folder, candidate)
            if os.path.isfile(found):
                with open(found, 'rb') as f:
                    if hashlib.sha256(f.read()).hexdigest() == digest:
                        return found
    return None


def check_alone(data, model, rep, key=None):
    """The checks that need no official copy: every section, its checksums and
    the packed MAIN against the window of the player's updater."""
    fw = modelfw.load(model, key)
    container = modelfw.container(fw)
    update = upd.Upd(data, fw.bare)
    if not update.complete or not update.sections:
        rep.fail('the section table is longer than the file, or there is none')
        return
    rep.ok('section table: %d sections, %d bytes of header, %d after the last section'
           % (len(update.sections), update.header, len(update.trailer)))
    for i, section in enumerate(update.sections):
        if container:
            container.check_section(i, None, section, modelfw.update_window_end(model), rep)
            continue
        name = 'section %d (%s)' % (i + 1, upd.label(section))
        kind = upd.kind(section)
        if i == fw.sections['main'] - 1:
            if kind == 'srec':
                check_update.check_srec_section(i, None, section, fw, model, rep)
            else:
                rep.fail('%s: the MAIN section is not S-records' % name)
        elif kind == 'srec':
            parsed = srec.Section(section)
            if parsed.errors:
                rep.fail('%s: %s' % (name, parsed.errors[0]))
            elif parsed.crc_ok:
                rep.ok('%s: CRC-16 trailer and %d S-record checksums verify' % (name, len(parsed.lines)))
            else:
                rep.fail('%s: CRC-16 trailer does not verify' % name)
        elif kind == 'blob':
            check_update.check_blob_section(i, None, section, rep)
        else:
            rep.note('%s: a format with no checksum to verify' % name)
    rep.not_checked += [
        'the boot loader and emergency updater against the official ones (no official copy to compare with)',
        'what the change to MAIN or the display image is, and whether it touches boot-critical code',
    ] + list(RESIDUAL)


def profiles_for(model):
    return {target: image.sets[model].profile for target, image in patch_image.IMAGES.items() if model in image.sets}


def check_file(path, stock_path, model, key=None):
    """Report for one update file of unknown origin; `model` None means read
    it from the file. Every checksum is recomputed from the file's own bytes
    and compared with what the file stores; the official file is only used to
    see what differs from it."""
    rep = check_update.Report()
    with open(path, 'rb') as f:
        data = f.read()
    who = identify(data)
    if model is None:
        if who is None:
            rep.fail('no section label of a known player: this is not a firmware update, or one for a player '
                     'this project has no profile for (--model names one)')
            return rep
        model = who[0]
    version = who[2] if who else None
    info = modelfw.cdj_model.load(model)
    rep.note('%s update%s' % (info.title, ' v' + version if version else ''))
    fw = modelfw.load(model)
    name, digest = modelfw.main_file(model)
    here = os.path.dirname(os.path.abspath(path))
    if fw.bare and who and who[1] != 'MAIN':
        main_path = os.path.join(here, name)
        if not os.path.isfile(main_path):
            rep.fail('%s needs its MAIN file %s beside it' % (os.path.basename(path), name))
            return rep
        return check_file(main_path, stock_path, model, key)

    sha = hashlib.sha256(data).hexdigest()
    if sha == digest:
        rep.ok('%s is the official %s update: its sha256 is the one players/%s/model.conf pins' % (name, info.title, model))
        rep.not_checked.append(RESIDUAL[1])
        if fw.bare:
            check_update.check_other_files(here, model, rep)
        return rep
    rep.note('modified, or another version: sha256 %s... is not the official file of any version this project '
             'pins (an edited file never matches; its own checksums are checked below)' % sha[:12])

    if stock_path is None:
        stock_path = find_stock(model, here)
        if version and version != info.fw_version:
            stock_path = None
    elif not os.path.isfile(stock_path):
        rep.fail('--stock %s does not exist' % stock_path)
        return rep
    if stock_path is None:
        check_alone(data, model, rep, key)
        rep.unproven('no official %s update of version %s to compare with (this project pins v%s): what the file '
                     'changes, and whether that is safe, could not be checked'
                     % (info.title, version or '?', info.fw_version))
        return rep
    with open(stock_path, 'rb') as f:
        stock_data = f.read()
    checked = check_update.Report()
    if hashlib.sha256(stock_data).hexdigest() == digest:
        checked.ok('compared with the official update %s' % stock_path)
    else:
        checked.unproven('%s is not an official file this project knows, so a change it shares with the file '
                         'under test goes unseen' % stock_path)
    verified = verify(stock_data, data, model, profiles=profiles_for(model), key=key)
    verified.lines = rep.lines + checked.lines + verified.lines
    if fw.bare:
        check_update.check_other_files(here, model, verified)
    return verified


def main():
    explicit = '--model' in sys.argv[1:]
    model, args = modelfw.model_id(sys.argv[1:])
    stock = None
    if '--stock' in args:
        i = args.index('--stock')
        if i + 1 >= len(args):
            raise SystemExit('--stock needs a file')
        stock, args = args[i + 1], args[:i] + args[i + 2:]
    key = None
    if '--key' in args:
        i = args.index('--key')
        if i + 1 >= len(args):
            raise SystemExit('--key needs a file')
        key, args = args[i + 1], args[:i] + args[i + 2:]
    if len(args) == 1:
        rep = check_file(args[0], stock, model if explicit else None, key)
    elif len(args) == 2 and stock is None:
        with open(args[0], 'rb') as f:
            stock_data = f.read()
        with open(args[1], 'rb') as f:
            out = f.read()
        if not explicit:
            who = [identify(data) for data in (stock_data, out)]
            for path, found in zip(args, who):
                if found is None:
                    raise SystemExit('%s: no section label of a known player (--model names one)' % path)
            if who[0][0] != who[1][0]:
                raise SystemExit('%s is an update of the %s and %s one of the %s'
                                 % (args[0], modelfw.cdj_model.load(who[0][0]).title,
                                    args[1], modelfw.cdj_model.load(who[1][0]).title))
            model = who[1][0]
        rep = verify(stock_data, out, model, profiles=profiles_for(model), key=key)
        if modelfw.load(model).bare:
            check_update.check_other_files(os.path.dirname(os.path.abspath(args[1])), model, rep)
    else:
        raise SystemExit(__doc__)
    print(rep.text())
    sys.exit(rep.exit_code)


if __name__ == '__main__':
    main()
