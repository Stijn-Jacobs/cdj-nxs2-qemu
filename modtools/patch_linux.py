# SPDX-License-Identifier: GPL-2.0-or-later
"""The Linux players' part of patch_update.py and validate.py: the target
'player', the player's program inside its own encrypted update.

The program is a file in one tar.gz of the update's ISO 9660 image. The tar is
not made again: the instructions are changed where they are in it, so names,
order, owners, modes and times stay. A mod with a library of its own adds that
behind the program, with a start script that guards it, and the player's own
start script then names that one. The tar is compressed back into the place the
tar.gz had. Outside that place only the file's size in the image's
directories changes, and the CRC-32 at the end of the update. The boot loader,
the kernel with the update mode in it, the root file system, the partition
table and the firmware of the other chips keep every byte.

A player whose profile names the image of its mixer's own chip has the target
'mixer' too: that file, patched by patch_image.py and put back in its place.

A player whose program is in the initramfs built into its kernel
(MODEL_UPDATE_CLOSED=kernel) has a cpio archive in the kernel's file in place of
that tar.gz. It is changed the same way and packed into the room it had there,
filled up with zeros, so every other byte of the kernel's file stays. The
updater of such a player passes over an update whose two revisions are the ones
it has, so the one of the player's part gets a mark behind it. These are only
made with CDJ_PATCH_KERNEL=1, for the emulator.

What it needs of a player is in its profile (players/<id>/model.conf):

  MODEL_CONTAINER, MODEL_LINUX_ROOTFS, MODEL_PLAYER
                       how the update is encrypted, and which of its files
                       holds the program
  MODEL_UPDATE_ROOM    how much of the tar.gz the player reads back from its
                       flash when it starts; an update is only written for a
                       player that has this
  MODEL_UPDATE_START   the player's start script in the archive, which has the
                       path of the program in it once, or the word behind the
                       script's name here; without it no library goes into an
                       update
  MODEL_UPDATE_REV     the file of the update with the revision of the player's
                       part, for a player inside its kernel
  MODEL_UPDATE_MIXER   the file in the image with the mixer chip's flash
  MODEL_UPDATE_SHA256  what digest() gives for the maker's update
  MODEL_UPDATE_FIXES   the fixes the emulator always applies that can go into
                       an update too, one "<name> <row> <what it does>" a line,
                       with <row> the row's name in its family's standins.tbl

and of a mod the rows of mods/<mod>/<player>/standins.tbl. A row of either
table names its site by the code there (linux/sites.py), and the emulator
patches the running player from the same row. A mod's library is
mods/<mod>/<player>/preload.so, built from the preload.c beside it by
linux/standin/build.sh, and its guard linux/families/<family>/program.start.
A mod that sets MOD_WITHHELD does not go into an update of any player;
WITHHELD_TOO is for trying one.
"""
import collections
import hashlib
import io
import os
import posixpath
import re
import stat
import struct
import sys
import tarfile
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..'))

import patch_image
import modelfw
import routines
import sigfind
import sigpatch
from firmware import containers
from launcher import model as cdj_model
from linux import cpio
from linux import image as guest
from linux import sites
from linux.unpack import KeyMismatch, iso9660, kernel_payload, open_image

# The program is checked as one block of code without free space of its own.
PROFILE = sigfind.ImageProfile(flash_base=0, loadtab_off=0, loadtab_n=0, ram_base=None, ram_end=None, byteorder='<')

# what, target, fw_versions as in sigpatch.Mod; rows: {name: args} of the
# stand-in table's rows that make it up; library: (its name in the tar, its bytes).
RowPatch = collections.namedtuple('RowPatch', 'what target fw_versions rows library', defaults=(None,))

# An update taken apart: the decrypted image, the name of the tar.gz in it, the
# tar.gz's own header, and the tar inside. Of a player inside its kernel, `tar`
# is the kernel's initramfs and `kernel` says where that was. `mixer` is the
# mixer chip's flash, or None.
Opened = collections.namedtuple('Opened', 'image archive packed gz_header tar kernel mixer', defaults=(None, None))

# The tar with the kernel's file in it, where the packed initramfs is in that
# tar, and the header of its gzip stream.
Kernel = collections.namedtuple('Kernel', 'tar start end gz_header')

# Where a file is in an archive: its header, its content, and the next header.
Member = collections.namedtuple('Member', 'header start end next')

WITHHELD_TOO = 'CDJ_PATCH_WITHHELD'
BLOCK = tarfile.BLOCKSIZE


def mods_for(model):
    """{name: RowPatch} of what can go into this player's update: its fixes,
    the mods whose rows are all changes of the program itself, and those with
    a library."""
    m = cdj_model.load(model)
    if not m.is_linux or modelfw.no_update(model):
        return {}
    table = guest.standin_table(guest.family_dir(m.linux_family), [row for row, _ in m.update_fixes.values()])
    family = {words[0]: words for words in map(str.split, table.splitlines())}
    groups = {name: (what, [family[row]]) for name, (row, what) in m.update_fixes.items()}
    for mod, rows in guest.mod_rows(model).items():
        if not withheld(mod) and all(words[2] == 'patch' for words in rows):
            for words in rows:
                knob = dict(w.split('=', 1) for w in words[3:]).get('knob', mod)
                groups.setdefault(routines.name_of(knob), (mod, []))[1].append(words)
    found = {name: RowPatch(what, 'player', (m.fw_version,),
                            {words[0]: dict(w.split('=', 1) for w in words[3:]) for words in rows})
             for name, (what, rows) in groups.items()}
    if m.update_start:
        for mod, knob, path in guest.shipped_libraries(model):
            if not withheld(mod):
                found[routines.name_of(knob)] = RowPatch(mod, 'player', (m.fw_version,), {},
                                                         (guest.library_name(program_file(m)[1], knob), read(path)))
    return found


def read(path):
    with open(path, 'rb') as f:
        return f.read()


def withheld(mod):
    """Why the mod does not go into an update, or None."""
    return None if os.environ.get(WITHHELD_TOO) == '1' else cdj_model.parse(
        read(os.path.join(guest.MODS, mod, 'mod.conf')).decode()).get('MOD_WITHHELD')


def program_file(m):
    """(the tar.gz in the update's image, the path in it) of the program of the
    player `m`; for one inside its kernel, the path in the initramfs."""
    program = m.player.split()[0]
    if m.update_closed == 'kernel':
        return m.linux_kernel.split(':')[0], program.lstrip('/')
    archive, where = max((part.rsplit(':', 1) for part in m.linux_rootfs
                          if program.startswith(part.rsplit(':', 1)[1].rstrip('/') + '/')), key=lambda p: len(p[1]))
    return archive, posixpath.relpath(program, where)


def start_file(m):
    """(the name in the tar, the content) of the script that guards the mods'
    libraries, and the path of the program it stands before."""
    return *guest.guard(m, program_file(m)[1]), m.player.split()[0].encode()


def is_cpio(archive):
    return archive[:6] == cpio.MAGIC


def cpio_members(archive):
    found, at = {}, 0
    while True:
        if archive[at:at + 6] != cpio.MAGIC:
            raise ValueError('the initramfs with the player in it is damaged')
        mode, size, length = (int(archive[at + k:at + k + 8], 16) for k in (14, 54, 94))
        name = archive[at + 110:at + 110 + length - 1].decode('utf-8', 'replace')
        start = at + -(-(110 + length) // 4) * 4
        if name == cpio.TRAILER:
            return found
        end = start + size
        if stat.S_ISREG(mode):
            found[posixpath.normpath(name)] = Member(at, start, end, -(-end // 4) * 4)
        at = -(-end // 4) * 4


def cpio_entry(header, content, name=None):
    """A file of a cpio archive with the owner, the mode and the time of `header`."""
    digits = b'%08x' if header[:110] != header[:110].upper() else b'%08X'

    def filled(size, name):
        head = bytearray(header[:110])
        head[54:62], head[94:102] = digits % size, digits % (len(name) + 1)
        return bytes(head) + name + bytes(4 - (110 + len(name)) % 4)
    own = header[110:].rstrip(b'\0')
    if filled(int(header[54:62], 16), own) != header or int(header[38:46], 16) != 1:
        raise ValueError('the initramfs with the player in it is not the kind of archive expected')
    return filled(len(content), name.encode() if name else own) + content + bytes(-len(content) % 4)


def members(tar):
    """{name: Member} of the files in a tar, or in a cpio archive."""
    if is_cpio(tar):
        return cpio_members(tar)
    with tarfile.open(fileobj=io.BytesIO(tar)) as t:
        return {posixpath.normpath(e.name): Member(e.offset_data - BLOCK, e.offset_data, e.offset_data + e.size,
                                                   e.offset_data + -(-e.size // BLOCK) * BLOCK)
                for e in t if e.isfile()}


def tar_entry(header, content, name=None):
    """A file of a tar with the owner, the mode and the time of `header`, or
    one of a cpio archive."""
    if is_cpio(header):
        return cpio_entry(header, content, name)

    def filled(size, name=None):
        head = bytearray(header)
        if name:
            head[:100] = name.encode().ljust(100, b'\0')
        head[124:136] = b'%011o\0' % size
        head[148:156] = b' ' * 8
        head[148:156] = b'%06o\0 ' % sum(head)
        return bytes(head)
    if filled(int(header[124:135], 8)) != header or name and len(name) > 99:
        raise ValueError('the archive with the player in it is not the kind of tar expected')
    return filled(len(content), name) + content + bytes(-len(content) % BLOCK)


def replaced(tar, at, content):
    return tar[:at.header] + tar_entry(tar[at.header:at.start], content) + tar[at.next:]


def with_libraries(tar, libraries, m):
    """`tar` with [(name, bytes)] behind the program, and the script that
    guards them started in its place."""
    if not libraries:
        return tar
    (start, script, program), files = start_file(m), members(tar)
    at = files[program_file(m)[1]]
    head, line = tar[at.header:at.start], tar[files[m.update_start].start:files[m.update_start].end]
    # As a word of its own: ./player and not ./playerTestMode.
    named = re.compile(rb'(?<![\w./-])%s(?![\w.-])' % re.escape(m.update_start_as.encode() or program))
    if len(named.findall(line)) != 1:
        raise ValueError('%s does not start %s the way expected' % (m.update_start, program.decode()))
    # A path like pdj/x or ./pdj/x, as the program has it.
    folder = (head[110:] if is_cpio(head) else head[:100]).rstrip(b'\0').decode()[:-len(program_file(m)[1])]
    added = b''.join(tar_entry(head, content, folder + name) for name, content in [(start, script), *sorted(libraries)])
    tar = tar[:at.next] + added + tar[at.next:]
    return replaced(tar, members(tar)[m.update_start], named.sub(lambda _: program + b'.start', line))


def without_libraries(tar, model):
    """(`tar` without the libraries of ours that are in it, those libraries).
    What is not byte for byte ours stays."""
    m = cdj_model.load(model)
    ours = [mod.library for mod in mods_for(model).values() if mod.library]
    files = members(tar) if ours else {}
    found = [(name, content) for name, content in ours
             if name in files and tar[files[name].start:files[name].end] == content]
    if not found:
        return tar, []
    start, script, program = start_file(m)
    if start not in files or tar[files[start].start:files[start].end] != script:
        return tar, []
    for at in sorted((files[name] for name, _ in [(start, script), *found]), reverse=True):
        tar = tar[:at.header] + tar[at.next:]
    at = members(tar)[m.update_start]
    return replaced(tar, at, tar[at.start:at.end].replace(
        program + b'.start', m.update_start_as.encode() or program)), found


def patch(data, names, model, report=None, spans=None):
    """The tar `data` with the patches `names` in it, reported the way
    sigpatch.patch() does. One whose code is not found is left out whole. The
    spans are places in the tar without libraries."""
    report, spans = {} if report is None else report, {} if spans is None else spans
    if not names:
        return data
    m, mods = cdj_model.load(model), mods_for(model)
    tar, libraries = without_libraries(data, model)
    start, end = members(tar)[program_file(m)[1]][1:3]
    program = tar[start:end]
    for name in names:
        mod = mods[name]
        try:
            found = [sites.edits(program, args) for args in mod.rows.values()]
        except sigfind.NotApplied as e:
            sigpatch.leave_out(report, 'patch_linux', name, mod.what, str(e))
            continue
        out = bytearray(program)
        for _, edits in found:
            for off, old, new in edits:
                out[off:off + len(new)] = new
                spans.setdefault(name, []).extend((start + off + at, size, 'site')
                                                  for at, size in sigpatch.edit_runs(old, new))
        present = out == program and (not mod.library or mod.library in libraries)
        if mod.library and not present:
            libraries.append(mod.library)
        report[name] = ('present' if present else 'applied', '')
        print('patch_linux: %s %s' % (mod.what if mod.library else name, 'already applied' if present else 'applied'))
        program = bytes(out)
    return with_libraries(tar[:start] + program + tar[end:], libraries, m)


def without_mods(tar, model):
    """`tar` with every patch and library of ours that is in it taken out."""
    tar, _ = without_libraries(tar, model)
    start, end = members(tar)[program_file(cdj_model.load(model))[1]][1:3]
    out = bytearray(tar[start:end])
    for mod in mods_for(model).values():
        for args in mod.rows.values():
            try:
                present, edits = sites.edits(bytes(out), args)
            except sigfind.NotApplied:
                continue
            for off, old, _ in edits if present else ():
                out[off:off + len(old)] = old
    return tar[:start] + bytes(out) + tar[end:]


def gunzip(data, zeros=False):
    """(header, content) of a file that is one gzip stream and nothing else, or
    with `zeros` nothing but zeros behind it."""
    if data[:3] != b'\x1f\x8b\x08' or data[3] & ~0x08:
        raise ValueError('the archive with the player in it is not the kind of gzip file expected')
    start = data.index(b'\0', 10) + 1 if data[3] & 0x08 else 10
    stream = zlib.decompressobj(31)
    content = stream.decompress(data)
    if not stream.eof or stream.unused_data.strip(b'\0' if zeros else b''):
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
    that is decoded is the player's program, or the flash of its mixer's chip
    with `target` 'mixer'."""

    LABEL = slice(-9, -4)     # the version in the trailer
    to_end = False            # set by the tests: the archive leaves its place though it fits there

    def __init__(self, m, keyfile, target='player'):
        self.m, self.keyfile, self.target, self.format = m, keyfile, target, containers.module(m.container)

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
        archive, _ = program_file(m)
        try:
            packed = iso9660.member(io.BytesIO(image), archive).read()
        except KeyError:
            raise ValueError('it is not an update of the %s: it has no %s' % (m.title, archive)) from None
        header, tar = gunzip(packed)
        mixer = iso9660.member(io.BytesIO(image), m.update_mixer).read() if m.update_mixer else None
        kernel = None
        if m.update_closed == 'kernel':
            outer, at = tar, members(tar)[m.linux_kernel.split(':')[1]]
            start, end = (at.start + n for n in kernel_payload.archive(tar[at.start:at.end]))
            header_in, tar = gunzip(outer[start:end], zeros=True)
            kernel = Kernel(outer, start, end, header_in)
        opened = Opened(image, archive, packed, header, tar, kernel, mixer)
        if self.digest(opened) != m.update_sha256:
            raise ValueError('it is not the maker\'s update, nor one made here from it: somebody else changed it')
        return opened

    def digest(self, u):
        """The SHA-256 of an update without what a mod changes in one: the
        image without the archive, then the tar with our mods taken out. The
        maker's file and every file made here from it give the same, and no
        other does."""
        rest, image = b'', u.image
        if u.mixer is not None:
            image = iso9660.replace(image, self.m.update_mixer, patch_image.IMAGES['mixer'].unpatched(u.mixer, self.m.id))
        image = iso9660.without(image, u.archive)
        if u.kernel:
            rest = self.rev(u)[0] + u.kernel.tar[:u.kernel.start] + u.kernel.tar[u.kernel.end:]
            image = iso9660.without(image, self.m.update_rev)
        return hashlib.sha256(image + rest + without_mods(u.tar, self.m.id)).hexdigest()

    def rev(self, u, tar=None):
        """(the maker's revision of the player's part, the one for `tar`)."""
        file = iso9660.member(io.BytesIO(u.image), self.m.update_rev).read()
        text = file.rstrip(b'\n')
        own, line_end = re.sub(rb'-[0-9a-f]{8}\Z', b'', text), file[len(text):]
        mark = b'' if tar is None or tar == without_mods(tar, self.m.id) else b'-%08x' % zlib.crc32(tar)
        return own + line_end, own + mark + line_end

    def decode(self, section):
        u = self.open(section)
        return u.mixer if self.target == 'mixer' else u.tar

    def encode(self, section, image):
        u = self.open(section)
        if self.target == 'mixer':
            if len(image) != len(u.mixer):
                raise ValueError('the image of the mixer has another size')
            return self.format.write_back(section, iso9660.replace(u.image, self.m.update_mixer, image), self.keyfile)
        tar = image
        limit = self.m.update_room
        if u.kernel:
            return self.encode_kernel(section, u, tar)
        packed = (gzip_into(u.gz_header, tar, min(iso9660.room(len(u.packed)), limit))
                  or gzip_into(u.gz_header, tar, limit))
        if packed is None:
            raise ValueError('the changed player is larger than the %d bytes the %s reads' % (limit, self.m.title))
        return self.format.write_back(section, iso9660.replace(u.image, u.archive, packed, self.to_end), self.keyfile)

    def encode_kernel(self, section, u, archive):
        k = u.kernel
        packed = gzip_into(k.gz_header, archive, k.end - k.start)
        if packed is None:
            raise ValueError('the changed player does not fit in the %d bytes it has in the kernel of the %s'
                             % (k.end - k.start, self.m.title))
        tar = k.tar[:k.start] + packed.ljust(k.end - k.start, b'\0') + k.tar[k.end:]
        image = iso9660.replace(u.image, u.archive, gzip_into(u.gz_header, tar, 2 * len(tar)), self.to_end)
        return self.format.write_back(section, iso9660.replace(image, self.m.update_rev, self.rev(u, archive)[1]),
                                      self.keyfile)

    def check_section(self, i, stock_sec, out_sec, window_end, rep):
        """modtools/validate.py's checks of an output update: (output tar, stock
        tar), both without the libraries, or None when it does not open."""
        name = 'section %d (%s)' % (i + 1, self.m.title)
        try:
            out = self.open(out_sec)
            stock = self.open(stock_sec) if stock_sec else None
        except ValueError as e:
            rep.fail('%s: %s' % (name, e))
            return None
        if self.target == 'mixer':
            return out.mixer, stock.mixer if stock else None
        rep.ok('%s: opens with the key, its CRC-32 verifies, and without our mods it is the maker\'s update: every other '
               'file has its bytes%s' % (name, out.mixer and ', %s but for our routines' % self.m.update_mixer or ''))
        if out.kernel:
            rep.ok('%s: the archive with the player has the %d bytes it had in the kernel\'s file, and every byte of that '
                   'file around it is the maker\'s; only %s changed beside it'
                   % (name, out.kernel.end - out.kernel.start, self.m.update_rev))
            if iso9660.member(io.BytesIO(out.image), self.m.update_rev).read() != self.rev(out, out.tar)[1]:
                rep.fail('%s: %s does not say that the player is a changed one, so the updater passes over it'
                         % (name, self.m.update_rev))
        elif len(out.packed) > self.m.update_room:
            rep.fail('%s: %s is %d bytes, and the player reads %d' % (name, out.archive, len(out.packed),
                                                                      self.m.update_room))
        else:
            rep.ok('%s: %s is %d bytes, inside the %d the player reads' % (name, out.archive, len(out.packed),
                                                                           self.m.update_room))
        if stock:
            if stock_sec[len(stock_sec) // 512 * 512:-4] != out_sec[len(out_sec) // 512 * 512:-4]:
                rep.fail('%s: the name or the version at the end changed' % name)
            if len(out_sec) != len(stock_sec):
                rep.ok('%s: the file is %d bytes larger than the maker\'s: %s did not fit where it was and is at the end'
                       % (name, len(out_sec) - len(stock_sec), out.archive))
        tar, added = without_libraries(out.tar, self.m.id)
        if added:
            rep.ok('%s: %s is started by %s, which guards %s; all are the files of this project, and %s changed in nothing else'
                   % (name, program_file(self.m)[1], start_file(self.m)[0], ', '.join(lib for lib, _ in added),
                      self.m.update_start))
        return tar, without_libraries(stock.tar, self.m.id)[0] if stock else None
