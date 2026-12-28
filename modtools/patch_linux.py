# SPDX-License-Identifier: GPL-2.0-or-later
"""The Linux players' part of patch_update.py and validate.py: the target
'player', the player's program inside its own encrypted update.

The program is a file in one tar.gz of the update's ISO 9660 image. The tar is
not made again: the instructions are changed where they are in it, so names,
order, owners, modes and times stay, and it is compressed back into the place
the tar.gz had. Outside that place only the file's size in the image's
directories changes, and the CRC-32 at the end of the update. The boot loader,
the kernel with the update mode in it, the root file system, the partition
table and the firmware of the other chips keep every byte.

What it needs of a player is in its profile (models/<id>.conf):

  MODEL_CONTAINER, MODEL_LINUX_ROOTFS, MODEL_PLAYER
                       how the update is encrypted, and which of its files
                       holds the program
  MODEL_UPDATE_ROOM    how much of the tar.gz the player reads back from its
                       flash when it starts; an update is only written for a
                       player that has this
  MODEL_UPDATE_SHA256  what digest() gives for the maker's update
  MODEL_UPDATE_FIXES   the fixes the emulator always applies that can go into
                       an update too, one "<name> <row> <what it does>" a line,
                       with <row> the row's name in its family's standins.tbl

and of a mod the rows of mods/<mod>/<player>/standins.tbl. A row of either
table names its site by the code there (linux/sites.py), and the emulator
patches the running player from the same row.
"""
import collections
import hashlib
import io
import os
import posixpath
import struct
import sys
import tarfile
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..'))

import routines
import sigfind
import sigpatch
from firmware import containers
from launcher import model as cdj_model
from linux import image as guest
from linux import sites
from linux.unpack import KeyMismatch, iso9660, open_image

# The program is checked as one block of code without free space of its own.
PROFILE = sigfind.ImageProfile(flash_base=0, loadtab_off=0, loadtab_n=0, ram_base=None, ram_end=None, byteorder='<')

# what, target, fw_versions as in sigpatch.Mod; rows: {name: args} of the
# stand-in table's rows that make it up.
RowPatch = collections.namedtuple('RowPatch', 'what target fw_versions rows')

# An update taken apart: the decrypted image, the name of the tar.gz in it, the
# tar.gz's own header, the tar inside, and where the program is in the tar.
Opened = collections.namedtuple('Opened', 'image archive packed gz_header tar start end')


def mods_for(model):
    """{name: RowPatch} of what can go into this player's update: its fixes,
    and the mods whose rows are all changes of the program itself."""
    m = cdj_model.load(model)
    if not m.update_room:
        return {}
    table = guest.standin_table(guest.family_dir(m.linux_family), [row for row, _ in m.update_fixes.values()])
    family = {words[0]: words for words in map(str.split, table.splitlines())}
    groups = {name: (what, [family[row]]) for name, (row, what) in m.update_fixes.items()}
    for mod, rows in guest.mod_rows(model).items():
        if all(words[2] == 'patch' for words in rows):
            for words in rows:
                knob = dict(w.split('=', 1) for w in words[3:]).get('knob', mod)
                groups.setdefault(routines.name_of(knob), (mod, []))[1].append(words)
    return {name: RowPatch(what, 'player', (m.fw_version,),
                           {words[0]: dict(w.split('=', 1) for w in words[3:]) for words in rows})
            for name, (what, rows) in groups.items()}


def program_file(m):
    """(the tar.gz in the update's image, the path in it) of the program of the
    player `m`."""
    program = m.player.split()[0]
    archive, where = max((part.rsplit(':', 1) for part in m.linux_rootfs
                          if program.startswith(part.rsplit(':', 1)[1].rstrip('/') + '/')), key=lambda p: len(p[1]))
    return archive, posixpath.relpath(program, where)


def patch(data, names, model, report=None, spans=None):
    """The program `data` with the patches `names` in it, reported the way
    sigpatch.patch() does. One whose code is not found is left out whole."""
    report, spans = {} if report is None else report, {} if spans is None else spans
    for name in names:
        mod = mods_for(model)[name]
        try:
            found = [sites.edits(data, args) for args in mod.rows.values()]
        except sigfind.NotApplied as e:
            sigpatch.leave_out(report, 'patch_linux', name, mod.what, str(e))
            continue
        out = bytearray(data)
        for _, edits in found:
            for off, old, new in edits:
                out[off:off + len(new)] = new
                spans.setdefault(name, []).extend((off + at, size, 'site') for at, size in sigpatch.edit_runs(old, new))
        report[name] = ('present' if out == data else 'applied', '')
        print('patch_linux: %s %s' % (name, 'already applied' if out == data else 'applied'))
        data = bytes(out)
    return data


def without_mods(data, model):
    """The program `data` with every patch of ours that is in it taken out."""
    out = bytearray(data)
    for mod in mods_for(model).values():
        for args in mod.rows.values():
            try:
                present, edits = sites.edits(bytes(out), args)
            except sigfind.NotApplied:
                continue
            for off, old, _ in edits if present else ():
                out[off:off + len(old)] = old
    return bytes(out)


def gunzip(data):
    """(header, content) of a file that is one gzip stream and nothing else."""
    if data[:3] != b'\x1f\x8b\x08' or data[3] & ~0x08:
        raise ValueError('the archive with the player in it is not the kind of gzip file expected')
    start = data.index(b'\0', 10) + 1 if data[3] & 0x08 else 10
    stream = zlib.decompressobj(31)
    content = stream.decompress(data)
    if not stream.eof or stream.unused_data:
        raise ValueError('the archive with the player in it is damaged')
    return data[:start], content


def gzip_into(header, content, room):
    """`content` compressed behind `header`, or None when that takes more than
    `room` bytes."""
    end = struct.pack('<II', zlib.crc32(content), len(content) & 0xFFFFFFFF)
    for level, memory in ((6, 8), (9, 8), (9, 9)):
        stream = zlib.compressobj(level, zlib.DEFLATED, -15, memory)
        out = header + stream.compress(content) + stream.flush() + end
        if len(out) <= room:
            return out
    return None


class LinuxUpdate:
    """The container interface of modelfw.container() for the player `m`, whose
    update opens with `keyfile`. The file is one section, and the image in it
    is the player's program."""

    LABEL = slice(-9, -4)     # the version in the trailer
    to_end = False            # set by the tests: the archive leaves its place though it fits there

    def __init__(self, m, keyfile):
        self.m, self.keyfile, self.format = m, keyfile, containers.module(m.container)

    def label(self, section):
        return '%s Ver%s' % (self.m.title, self.version(section))

    def version(self, section):
        return self.format.version(section)

    def open(self, section):
        """The update taken apart; ValueError when it is damaged, of a version
        the mods were not made for, not opened by the key, or not the maker's."""
        m = self.m
        version = self.version(section)
        if version != m.fw_version:
            raise ValueError('it is version %s; the mods for the %s were made for %s only'
                             % (version, m.title, m.fw_version))
        if not self.keyfile or not os.path.isfile(self.keyfile):
            raise ValueError('the update of the %s is encrypted: give the key of your own player with --key <file>'
                             % m.title)
        try:
            image = open_image(m.container, io.BytesIO(section), self.keyfile).read()
        except KeyMismatch as e:
            raise ValueError(str(e))
        archive, program = program_file(m)
        packed = iso9660.member(io.BytesIO(image), archive).read()
        header, tar = gunzip(packed)
        with tarfile.open(fileobj=io.BytesIO(tar)) as t:
            entry, = [e for e in t if e.isfile() and posixpath.normpath(e.name) == program]
        opened = Opened(image, archive, packed, header, tar, entry.offset_data, entry.offset_data + entry.size)
        if self.digest(opened) != m.update_sha256:
            raise ValueError('it is not the maker\'s update, nor one made here from it: somebody else changed it')
        return opened

    def digest(self, u):
        """The SHA-256 of an update without what a mod changes in one: the
        image without the archive, then the tar with our mods taken out of
        the program. The maker's file and every file made here from it give
        the same, and no other does."""
        program = without_mods(u.tar[u.start:u.end], self.m.id)
        return hashlib.sha256(iso9660.without(u.image, u.archive) + u.tar[:u.start] + program
                              + u.tar[u.end:]).hexdigest()

    def decode(self, section):
        u = self.open(section)
        return u.tar[u.start:u.end]

    def encode(self, section, program):
        u = self.open(section)
        tar = u.tar[:u.start] + program + u.tar[u.end:]
        limit = self.m.update_room
        packed = (gzip_into(u.gz_header, tar, min(iso9660.room(len(u.packed)), limit))
                  or gzip_into(u.gz_header, tar, limit))
        if packed is None:
            raise ValueError('the changed player is larger than the %d bytes the %s reads' % (limit, self.m.title))
        return self.format.write_back(section, iso9660.replace(u.image, u.archive, packed, self.to_end), self.keyfile)

    def check_section(self, i, stock_sec, out_sec, window_end, rep):
        """modtools/validate.py's checks of an output update: (output program,
        stock program), or None when it does not open."""
        name = 'section %d (%s)' % (i + 1, self.m.title)
        try:
            out = self.open(out_sec)
            stock = self.open(stock_sec) if stock_sec else None
        except ValueError as e:
            rep.fail('%s: %s' % (name, e))
            return None
        rep.ok('%s: opens with the key, its CRC-32 verifies, and without our mods it is the maker\'s update: every other '
               'file has its bytes' % name)
        if len(out.packed) > self.m.update_room:
            rep.fail('%s: %s is %d bytes, and the player reads %d' % (name, out.archive, len(out.packed),
                                                                      self.m.update_room))
        else:
            rep.ok('%s: %s is %d bytes, inside the %d the player reads' % (name, out.archive, len(out.packed),
                                                                           self.m.update_room))
        if stock:
            if stock_sec[len(stock.image):-4] != out_sec[len(out.image):-4]:
                rep.fail('%s: the name or the version at the end changed' % name)
            if len(out_sec) != len(stock_sec):
                rep.ok('%s: the file is %d bytes larger than the maker\'s: %s did not fit where it was and is at the end'
                       % (name, len(out_sec) - len(stock_sec), out.archive))
        return out.tar[out.start:out.end], stock.tar[stock.start:stock.end] if stock else None
