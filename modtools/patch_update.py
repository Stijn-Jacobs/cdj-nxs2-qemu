#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Patch a real Pioneer firmware update (.UPD) with a mod.

    usage: patch_update.py [--model <id>] [--version D.DD] [--keep-label] <in.UPD> <out.UPD> [<mod> ...]
           patch_update.py [--model <id>] --raised-stock <maker's.UPD> <out.UPD>
           patch_update.py --model <id> --key <file> <in.UPD> <out.UPD> [<mod> ...]   (a Linux player)
           patch_update.py [--model <id>] --list

--model picks the player the update is for (default cdj2000nxs2); its profile
(players/<id>/model.conf) says which section holds MAIN and where the packed
application starts. Every player's one-file update has the container read
here and the same two checksums; a mod is offered only for a player that has
a patch for it. The CDJ-2000 and CDJ-900 ship one file per section: name their
MAIN file (C2KMAIN.UPD, C900MAIN.UPD), which is one section with no manifest
before it. The other three files are never patched: they are checked against
the shipped ones and copied next to the output.

A mod is named by its folder, mods/<mod>/ (three_band, osc, ableton_link,
...), and brings every patch its mod.conf switches on; --list shows them. A
single patch (patch_image.py --list) can still be named on
its own.
With no mod named, every section is copied through untouched -- a repack
that reproduces the input byte for byte, useful for proving the container
handling itself is not what changed.

A mod can have options that are mods of their own (MOD_PART_OF): they go in
with it, --without <option> leaves one out.

A player whose updater writes only a newer version (its profile says so)
gets the label of each section a mod is in raised by a fourth digit, "Ver1.871"
for 1.87; the program, and the version the player shows, stay as they are.
--keep-label leaves the labels alone. --raised-stock <maker's.UPD> <out.UPD>
writes the way back: the maker's own file with the labels of its MAIN and
display sections raised, and no other byte.

--version rewrites the version in the label of an update that is the flash
image itself (the CDJ-850 and CDJ-350): their updater skips a file whose
version equals the running one.

The update is taken as it comes, already modded or not. A mod already in it
is left alone (patching a patched update changes nothing more); a mod whose
site was changed by someone else, or whose version does not match, is left out
and reported while the others are applied; the section lengths and checksums
are rewritten for what is written, and a checksum that did not match on the
way in is no reason to refuse it.

A player whose MAIN carries a DSP program as data can have mods that patch it
(dsppatch.py); they are named like the others and ride in the MAIN section.

Every mod here also has a --list entry in patch_image.py,
since that is the tool that actually knows how to splice it into its image;
this is the container-level wrapper around them. Only mods that patch real
firmware code are offered -- an emulator-only knob such as high_fps or
live_clock (emulator/mods/<mod>/mod.conf) has nothing to write into a .UPD and
does not appear here.

A mod that needs another one (MOD_NEEDS in its mod.conf) is refused without it,
unless the update already holds that one.

A Linux player's update is encrypted: --key names the file with the key of
your own player, as setup takes it. It is one section, whose image is the
player's program (patch_linux.py).

    1. Split the update into its sections (the same manifest split_update.py
       reads: CRLF-decimal lengths, then the sections concatenated).
    2. Decode the target section to the raw image patch_image.py works
       on: an LZSS stream for the GUI section, Motorola S-records
       wrapping the same LZSS codec for the MAIN section.
    3. Apply every requested mod for that image in one patch() call, so they
       share one placement and cannot collide.
    4. Re-encode (formats.lzss pack) and recompute the section's own length
       field and checksum(s) -- firmware/formats/sections.py.
    5. Rewrite the manifest (only the patched sections' sizes change) and
       concatenate the sections back into a new .UPD.

Every mod declares the firmware version(s) of its target image it was
verified against (MODS[name].fw_versions). patch_update.py reads the
update's own version string for that image and leaves out a mod it was not
verified for -- pass --force-version to patch anyway, at your own risk.

THIS IS UNTESTED ON REAL HARDWARE, and what that means is printed with every
file written (validate.NOT_TRIED, validate.AT_RISK). The container repacks
correctly and the patched image has been proven identical to
patch_image.py's own output (see emulator/tests/). Keep the original .UPD to
restore from, and expect that a mistake here can require a service-mode
recovery or worse.
"""
import hashlib
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, '..'))

import check_update
import modelfw
import patch_image
import patch_linux
import routines
import check_image
import validate
from firmware.formats import upd
from firmware.formats.sections import decode_gui, decode_main, encode_gui, encode_main
from launcher import layout, mods as mod_rows

# target -> (decode(section, fw) -> (header, declared, avail, image),
#            encode(section, image, fw) -> section, what has its mods_for() and patch())
#
# gui's section is a flat LZSS blob with nothing to keep but its 32-byte
# header; main's carries the bootloader and emergency-updater S-records before
# the image, which its encode() copies forward from the whole original section.
TARGETS = {
    'gui': (lambda section, fw: decode_gui(section),
            lambda section, image, fw: encode_gui(section[:upd.LABEL_SIZE], image), patch_image.IMAGES['gui']),
    'main': (lambda section, fw: decode_main(section, fw.main_off, verify=False),
             lambda section, image, fw: encode_main(section, image, fw.main_off), patch_image.IMAGES['main']),
    'player': (None, None, patch_linux),    # read and written by its container
    'mixer': (None, None, patch_image.IMAGES['mixer']),
}


def registry(model):
    """{mod name: (target, module)} across every target module, without the
    mods that are for the emulated player only or withheld (MOD_WITHHELD)."""
    rows = routines.by_row()
    given = {n for key, names in rows.items() if not patch_linux.withheld(key) for n in names}
    kept_back = {n for names in rows.values() for n in names} - given
    reg = {}
    for target, (_, _, mod) in TARGETS.items():
        for name, spec in mod.mods_for(model).items():
            if name not in kept_back and not getattr(spec, 'emulated_only', False):
                reg[name] = (target, mod)
    return reg


def section_version(section, fw):
    version = upd.section_version(section, fw.update_raise)
    if version is None:
        raise SystemExit('patch_update: no version string in section header %r' % upd.label(section))
    return version


def held(sections, fw, model, reg, names):
    """Whether the update already has every patch of `names` in it."""
    report = {}
    for name in names:
        target, mod = reg[name]
        section = sections[fw.sections[target] - 1]
        container = modelfw.container(fw, target)
        image = container.decode(section) if container else TARGETS[target][0](section, fw)[3]
        mod.patch(image, [name], model, report, {})
    return bool(names) and all(report[name][0] == 'present' for name in names)


def check_needs(sections, fw, model, reg, rows, names):
    """Refuse a mod that needs another one, unless that one is named too or in
    the update already."""
    listed = mod_rows.load(layout.Layout(), model)
    chosen = {key for key, patches in rows.items() if set(patches) & set(names)}
    for row in listed:
        if row.key in chosen and row.needs not in chosen and held(sections, fw, model, reg, rows.get(row.needs, [])):
            chosen.add(row.needs)
    alone = mod_rows.missing_need(listed, chosen)
    if alone:
        die(alone)


def die(msg):
    raise SystemExit('patch_update: %s' % msg)


def main():
    for out in (sys.stdout, sys.stderr):    # a key's name has signs that a piped Windows output cannot take
        if hasattr(out, 'reconfigure'):
            out.reconfigure(errors='replace')
    model, args = modelfw.model_id(sys.argv[1:])
    closed = modelfw.no_update(model)
    if closed:
        die(closed % modelfw.cdj_model.load(model).title)
    force_version = '--force-version' in args
    keep_label = '--keep-label' in args
    raised_stock = '--raised-stock' in args
    args = [a for a in args if a not in ('--force-version', '--keep-label', '--raised-stock')]
    bump = None
    if '--version' in args:
        i = args.index('--version')
        if i + 1 == len(args):
            die('--version needs a version, like 1.14')
        bump = args[i + 1]
        del args[i:i + 2]

    without = []
    while '--without' in args:
        i = args.index('--without')
        if i + 1 == len(args):
            die('--without needs the name of an option of a mod')
        without.append(args[i + 1])
        del args[i:i + 2]

    key = None
    if '--key' in args:
        i = args.index('--key')
        if i + 1 == len(args):
            die('--key needs the key file of your own player')
        key = args[i + 1]
        del args[i:i + 2]

    if raised_stock:
        if len(args) != 2 or keep_label or bump or key:
            die("--raised-stock takes the maker's file and the output's name, nothing else")
        way_back(model, modelfw.load(model), *args)
        return

    reg = registry(model)
    rows = {key: [n for n in knobs if n in reg] for key, knobs in routines.by_row().items()}

    if args == ['--list']:
        for key, patches in rows.items():
            if patches:
                versions = sorted({'%s Ver%s' % (reg[n][0], '/'.join(reg[n][1].mods_for(model)[n].fw_versions))
                                   for n in patches})
                print('%-12s [%s] %s' % (key, ', '.join(versions), ' '.join(patches)))
        in_rows = {n for patches in rows.values() for n in patches}
        for name, (target, mod) in reg.items():
            if name not in in_rows:
                m = mod.mods_for(model)[name]
                print('%-12s [%s Ver%s] %s' % (name, target, '/'.join(m.fw_versions), m.what))
        return

    if len(args) < 2:
        raise SystemExit(__doc__)
    in_path, out_path = args[0], args[1]

    # A row's name wins over a patch of the same name: `osc` is the whole osc
    # row (osc + oscbeat), not its first patch alone.
    asked, options = args[2:], routines.parts()
    offered = [option for arg in asked for option in options.get(arg, ())]
    for option in without:
        if option not in offered or option in asked:
            die('--without %s: that is no option of a mod asked for' % option)
    asked += [option for option in offered if rows.get(option) and option not in [*asked, *without]]
    names = []
    for arg in asked:
        if rows.get(arg):
            expanded = rows[arg]
        elif arg in rows:
            why = patch_linux.withheld(arg)
            die('%s has nothing to write into a %s .UPD%s' % (arg, model, why and '. ' + why or ''))
        elif arg in reg:
            expanded = [arg]
        else:
            die('unknown mod %s -- see --list' % arg)
        names += [n for n in expanded if n not in names]

    by_target = {}
    for name in names:
        target, mod = reg[name]
        by_target.setdefault(target, []).append(name)

    with open(in_path, 'rb') as f:
        data = f.read()
    fw = modelfw.load(model, key)
    if key and not fw.linux:
        die('the update of the %s is not encrypted: leave --key out' % model)
    container = modelfw.container(fw)
    if bump and not hasattr(container, 'set_version'):
        die('--version is for an update that is the flash image itself; %s has sections' % model)
    if fw.bare and upd.manifest(data)[0]:
        die('%s keeps each section in a file of its own: give the MAIN one, not a container' % model)
    update = upd.Upd(data, fw.bare)
    sections = update.sections
    check_needs(sections, fw, model, reg, rows, names)

    report, spans, profiles = {}, {}, {}
    applied = []    # the sections a mod is in
    for target, target_names in by_target.items():
        decode, encode, mod = TARGETS[target]
        if target not in fw.sections:
            die('%s has no %s section' % (model, target))
        idx = fw.sections[target] - 1
        if idx >= len(sections):
            die('%s targets section %d, but this update only has %d'
                % (target, idx + 1, len(sections)))
        section = sections[idx]
        if fw.update_raise and upd.foreign_mark(section, fw.update_raise):
            die("this update was already changed by another tool (its version is %s); start from the maker's own file"
                % upd.section_version(section))
        if container:
            container = modelfw.container(fw, target)
            try:
                image, version = container.decode(section), container.version(section)
            except ValueError as e:
                die('%s: %s' % (os.path.basename(in_path), e))
        else:
            header, declared, avail, image = decode(section, fw)
            version = section_version(section, fw)
        mods = mod.mods_for(model)
        usable = []
        for name in target_names:
            wanted = mods[name].fw_versions
            if version in wanted or force_version:
                usable.append(name)
            else:
                report[name] = ('skipped', 'verified only for %s Ver%s; this update carries Ver%s '
                                '-- pass --force-version to patch anyway (untested)'
                                % (target, '/'.join(wanted), version))
                print('patch_update: %s not applied: %s' % (name, report[name][1]))
        patched = mod.patch(image, usable, model, report, spans.setdefault(target, {})) if usable else image
        if any(report.get(name, ('',))[0] != 'skipped' for name in usable):
            applied.append(idx)
        if patched == image:
            continue
        if model in getattr(mod, 'sets', ()):
            profiles[target] = mod.sets[model].profile
        elif target == 'main':
            profiles[target] = modelfw.main_profile(model)
        try:
            sections[idx] = container.encode(section, patched) if container else encode(section, patched, fw)
        except ValueError as e:
            die(str(e))
        print('patch_update: section %d (%s, Ver%s) %d -> %d bytes'
              % (idx + 1, target, version, len(section), len(sections[idx])))

    if names and not any(state != 'skipped' for state, _ in report.values()):
        die('nothing to patch: %s' % '; '.join('%s: %s' % (n, why) for n, (_, why) in report.items()))

    written = [n for n in names if report[n][0] != 'skipped']
    if written != names:
        check_needs(update.sections, fw, model, reg, rows, written)     # the one it needs did not fit

    if fw.update_raise and not keep_label:
        for idx in applied:
            sections[idx] = raised(sections[idx], fw)

    targets = set(by_target)
    if bump:
        idx = fw.sections['main'] - 1
        try:
            sections[idx] = container.set_version(sections[idx], bump)
        except ValueError as e:
            die(str(e))
        targets.add('main')

    write(in_path, out_path, model, fw, data, update.build(), targets, spans, profiles, key)


def raised(section, fw):
    try:
        out = upd.raise_label(section, fw.update_raise)
    except ValueError as e:
        die(str(e))
    if out != section:
        print('patch_update: label raised: %s' % upd.label(out))
    return out


def way_back(model, fw, in_path, out_path):
    """The maker's file with the labels of every section a mod can change
    raised, and no other byte: the player takes it over a patched one."""
    title = modelfw.cdj_model.load(model).title
    if not fw.update_raise:
        die('the %s needs no raised file: see --list and the notes printed with a patched one' % title)
    with open(in_path, 'rb') as f:
        data = f.read()
    if hashlib.sha256(data).hexdigest() != modelfw.main_file(model)[1]:
        die("%s is not the maker's %s v%s update, so it cannot be the way back to it"
            % (os.path.basename(in_path), title, modelfw.cdj_model.load(model).fw_version))
    update = upd.Upd(data, fw.bare)
    targets = {target for target in ('main', 'gui') if target in fw.sections}
    for target in sorted(targets):
        idx = fw.sections[target] - 1
        update.sections[idx] = raised(update.sections[idx], fw)
    write(in_path, out_path, model, fw, data, update.build(), targets, {}, {}, None)


def put(path, data):
    """Writes a file that has its name only once it is whole: half an update, from a full disk or
    a stopped run, must never lie there under the name the player looks for."""
    part = path + '.part'
    try:
        with open(part, 'wb') as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(part, path)
    finally:
        if os.path.exists(part):
            os.remove(part)


def write(in_path, out_path, model, fw, data, output, targets, spans, profiles, key):
    """Check the new file and write it, with what to know before using it."""
    checked = validate.verify(data, output, model, targets, spans, profiles, key)
    others = check_update.check_other_files(os.path.dirname(os.path.abspath(in_path)), model, checked) if fw.bare else []
    print(checked.text())
    if checked.failed:
        die('%s fails validation; nothing written' % out_path)
    # Not shown safe because of a mod of ours is no pass either.
    opened = sorted({name for mods in spans.values() for name in mods} & set(check_image.OPEN_GUI_SITES))
    if opened:
        die('%s is not shown safe with %s in it; nothing written' % (out_path, ', '.join(opened)))
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    try:
        for name, path in others:
            copy = os.path.join(os.path.dirname(os.path.abspath(out_path)), name)
            if os.path.abspath(path) != copy:
                with open(path, 'rb') as f:
                    put(copy, f.read())
        put(out_path, output)
    except OSError as e:
        die('%s could not be written: %s' % (out_path, e))
    print('patch_update: wrote %s (%d bytes)' % (out_path, len(output)))
    print('patch_update: UNTESTED ON REAL HARDWARE. %s %s' % (validate.NOT_TRIED, validate.AT_RISK))
    for note in validate.flashing_notes(model):
        print('patch_update: %s' % note)


if __name__ == '__main__':
    try:
        main()
    except OSError as e:        # a name that is not there, a folder that cannot be made
        die(e)
