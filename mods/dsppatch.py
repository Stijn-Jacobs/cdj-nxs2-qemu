# SPDX-License-Identifier: GPL-2.0-or-later
"""The patch engine for the C6x DSP program a player's MAIN image carries as
data (patch_dsp.py), next to sigpatch.py, which patches MAIN's own code.

MAIN does not run the program; it copies the block, in chunks, through the
DSP's host port to the SDRAM at its load address. The block is found in MAIN
by its first words and patched in place, so MAIN stays the same length and the
section is re-encoded the way patch_main does it.

A mod is a list of word edits and some code. Each edit names a 32-bit word of
the program by the program's own words around it (DspEdit), or by its address
in the DSP's memory, and the stock word it holds; the code is placed at fixed
addresses inside the program's own erased run.
The image is taken as it comes:

  an edit whose word is neither the stock word nor the new one means the
  program was changed by someone else, and the mod is left out; a mod whose
  edits and code are all in is present and left alone, so patching a patched
  image changes nothing; a mod found half applied is left out.

Code goes only where the stock bytes are erased, nothing in the program points
at (references() below), and 512 bytes from either end of the run, out of reach
of the short branches of the code around it. The words are written as given,
built by a mod's patch.py or assembled from its dsp_<name>.s (patch_main.py
--assemble), and the tests decode them with the emulator's own decoder.

Some players carry the program as a TI boot table instead of one block
(DspTable): sections, each copied to its own address, so a DSP address is found
in MAIN through the section that loads it. Such a program may have no erased
run, and MAIN sends the table at a length it does not read from the table, so
no section can be added. Its room is a cave: code of the program that nothing
in it reaches, whose stock bytes are pinned by their hash, so another firmware
version, or a second claimant, is refused.
"""
import collections
import hashlib
import struct

import sigpatch

class _C6xProgram:
    """What the two C6x profile kinds share: 32-bit little-endian words,
    addressed by byte."""
    __slots__ = ()
    WORD = 4                # bytes of a program word in MAIN
    STEP = 4                # DSP address units a word takes

    def probe(self):
        return struct.pack('<%dI' % len(self.head), *self.head)

    def get(self, buf, off):
        return struct.unpack_from('<I', buf, off)[0]

    def put(self, buf, off, value):
        struct.pack_into('<I', buf, off, value)

    def code_words(self, raw):
        return words_of(raw)

    def verify(self, blob):
        """What would stop the DSP booting the program `blob`, as a list."""
        return []


# load     DSP address the block is copied to
# length   bytes of the block
# head     the block's first words, which find it in MAIN
# free     (start, end) DSP addresses of an erased run code may be placed in
class DspProfile(_C6xProgram, collections.namedtuple('DspProfile', 'load length head free')):
    __slots__ = ()
    ROOM = 'free run'
    ROOM_KIND = 'dspfree'

    def room(self):
        return self.free[0] + EDGE, self.free[1] - EDGE

    def room_free(self, blob, words):
        return set(words) == {ERASED}

    def room_problem(self, blob, stock, lo, hi):
        if set(stock) != {0xFF}:
            return 'not erased'
        if not (self.free[0] + EDGE <= lo and hi <= self.free[1] - EDGE):
            return 'not inside the erased run %#x-%#x, %d bytes from its ends' % (self.free + (EDGE,))
        return None

    def offset(self, blob, addr, size):
        if self.load <= addr and addr + size <= self.load + self.length:
            return addr - self.load
        return None

    def address(self, blob, offset):
        return self.load + offset

    def spans(self, blob):
        return [(0, len(blob), self.load)]

    def references(self, blob, lo, hi):
        return references(blob, self.load, lo, hi)


# head     the table's first words (entry point, first section header), which find it in MAIN
# length   bytes of the table, its terminator included
# cave     (start, end, sha256 of the stock bytes): DSP addresses of code nothing in the
#          program reaches, which code may be placed in
class DspTable(_C6xProgram, collections.namedtuple('DspTable', 'head length cave')):
    __slots__ = ()
    ROOM = 'cave'
    ROOM_KIND = 'dspcave'

    def room(self):
        return self.cave[:2]

    def room_free(self, blob, words):
        return cave_is_stock(self, blob)

    def room_problem(self, blob, stock, lo, hi):
        if not (self.cave[0] <= lo and hi <= self.cave[1]):
            return 'not inside the cave %#x-%#x' % self.cave[:2]
        if not cave_is_stock(self, blob):
            return 'in a cave that does not hold the code of the firmware it was found in'
        return None

    def offset(self, blob, addr, size):
        for load, at, length in sections(blob):
            if load <= addr and addr + size <= load + length:
                return at + addr - load
        return None

    def address(self, blob, offset):
        for load, at, size in sections(blob):
            if at <= offset < at + size:
                return load + offset - at
        raise sigpatch.NotApplied('offset %#x of the boot table is no section byte' % offset)

    def spans(self, blob):
        return [(at, size, load) for load, at, size in sections(blob)]

    def references(self, blob, lo, hi):
        return sorted(set(ref for load, at, size in sections(blob)
                          for ref in references(blob[at:at + (size & ~3)], load, lo, hi)))


# A DSP56300-family program MAIN sends over SHI as a boot sequence: seg_count
# contiguous segments of [3-byte BE word count, 3-byte BE load address, the
# words], each word 3 bytes big-endian and one address unit. All but the last
# segment are stage loaders that re-enter the bootstrap ROM.
# head      the first words, which find it in MAIN
# length    bytes of the sequence
# seg_count its segments
# free      (start, end) P addresses of zeroed space in the last segment code
#           may be placed in, or None
class DspShiProfile(collections.namedtuple('DspShiProfile', 'head length seg_count free',
                                           defaults=(4, None))):
    __slots__ = ()
    WORD = 3
    STEP = 1
    ROOM = 'zeroed vector space'
    ROOM_KIND = 'dspfree'

    def probe(self):
        return b''.join(w.to_bytes(3, 'big') for w in self.head)

    def get(self, buf, off):
        return int.from_bytes(buf[off:off + 3], 'big')

    def put(self, buf, off, value):
        buf[off:off + 3] = value.to_bytes(3, 'big')

    def code_words(self, raw):
        return [int.from_bytes(raw[k:k + 3], 'big') for k in range(0, len(raw), 3)]

    def verify(self, blob):
        return verify_shi_boot(blob, self)

    def room(self):
        return self.free

    def room_free(self, blob, words):
        return set(words) == {0}

    def room_problem(self, blob, stock, lo, hi):
        if self.free is None or not (self.free[0] <= lo and hi <= self.free[1]):
            return 'not inside the free range %#x-%#x' % (self.free or (0, 0))
        if set(stock) != {0}:
            return 'not zero-erased in stock'
        return None

    def offset(self, blob, addr, size):
        seg_idx = self.seg_count - 1
        if isinstance(addr, tuple):
            seg_idx, addr = addr
        _, count, load, data_off, _ = shi_segments(blob, self.seg_count)[seg_idx]
        if load <= addr and addr * 3 + size <= (load + count) * 3:
            return data_off + (addr - load) * 3
        return None

    def address(self, blob, offset):
        for _, _, load, data_off, end_off in shi_segments(blob, self.seg_count):
            if data_off <= offset < end_off:
                return load + (offset - data_off) // 3
        raise sigpatch.NotApplied('offset %#x is outside any DSP SHI segment' % offset)

    def references(self, blob, lo, hi):
        _, count, _, data_off, _ = shi_segments(blob, self.seg_count)[-1]
        return shi_references(shi_words(blob, data_off, count), lo, hi)


# A word edit at a place of the program found by its code.
# sig   the words around the word (sigpatch.word_signature), the edited words
#       of the mod left out (*1) so that a patched program still holds it;
#       found exactly once in the program
# off   bytes from the start of sig to the word
# old   the stock word
# new   the word written, or a DspBranch
DspEdit = collections.namedtuple('DspEdit', 'sig off old new')

# A b or callp into the mod's code, written where the edit's word is found:
# `base` holds the opcode, unit and p-bit, and the 21-bit displacement, in
# words from the edited word's fetch packet, goes to `target`.
DspBranch = collections.namedtuple('DspBranch', 'base target')


def branch_word(branch, pc):
    return branch.base | ((branch.target - (pc & ~(FETCH_PACKET - 1))) >> 2 & 0x1FFFFF) << 7

# what          human name, printed by --list
# target        'dsp'
# fw_versions   the MAIN version strings the mod was made on
# edits         (DspEdit, ...) or ((address, stock word, new word), ...)
# code          ((address, (word, ...) or the name of an assembled dsp_<name>.s), ...)
#               placed in the profile's free run or cave
DspMod = collections.namedtuple('DspMod', 'what target fw_versions edits code')

ERASED = 0xFFFFFFFF
FETCH_PACKET = 32
EDGE = 512
# a pair of constants (mvk, mvkh) written to one register this close together
# is read as one address
PAIR_WINDOW = 16


# A loop of the DSP program MAIN carries, found by its own code: the main loop
# the machine skips while the program only polls (launcher/sites.py).
# program  the program's first words, which find it in MAIN (sigpatch.word_signature)
# load     the DSP address a flat program is copied to; None for a TI boot
#          table, whose sections say where each part goes
# sig      the loop's words, the same way; a ? digit for what moves between
#          builds (branch displacements, data offsets)
# off      bytes from the start of sig to the loop's head
# stack    (lo, hi): the range the stack pointer stays in during a pass
DspLoop = collections.namedtuple('DspLoop', 'program load sig off stack')

# A function of the same program the machine stands in for, found by its code:
# program, load and sig as DspLoop's, off the bytes from the start of sig to the
# function's entry.
DspFunction = collections.namedtuple('DspFunction', 'program load sig off')

# A data address of the same program, read from the mvk / mvkh pair that builds
# it in a place found by its code. program, load and sig as DspLoop's, sig with
# the pair's constants left out; at is the byte offset of the mvk in sig, the
# mvkh the word after it.
DspAddress = collections.namedtuple('DspAddress', 'program load sig at')


def program_spans(data, program, load):
    """(offset in `data`, bytes, DSP address) of each part of the DSP program
    whose first words are `program`; NotApplied unless it is found once."""
    want, mask = sigpatch.word_signature(program)
    starts = sigpatch.masked_hits(data, want, mask, step=4)
    if len(starts) != 1:
        raise sigpatch.NotApplied('the DSP program was found %d times' % len(starts))
    start = starts[0]
    if load is None:
        return [(start + at, size, load) for load, at, size in sections(data[start:])]
    return [(start, len(data) - start, load)]


def loop_head(data, loop):
    """The DSP address of `loop`'s head in the MAIN image `data`; NotApplied
    unless the program and the loop in it are each found exactly once."""
    spans = program_spans(data, loop.program, loop.load)
    return code_address(data, spans, loop.sig, 'the DSP loop') + loop.off


def function_head(data, function):
    """The DSP address of `function`'s entry (a DspFunction) in the MAIN image
    `data`; NotApplied unless the program and the code in it are each found
    exactly once."""
    spans = program_spans(data, function.program, function.load)
    return code_address(data, spans, function.sig, 'the DSP function') + function.off


def built_address(data, place):
    """The address the mvk / mvkh pair of `place` (a DspAddress) builds."""
    spans = program_spans(data, place.program, place.load)
    pc = code_address(data, spans, place.sig, 'the code that builds a DSP address') + place.at
    at = next(at + pc - load for at, size, load in spans if load <= pc < load + size)
    low, high = struct.unpack_from('<II', data, at)
    return (high >> 7 & 0xFFFF) << 16 | (low >> 7 & 0xFFFF)


def code_address(data, spans, sig, what):
    """The DSP address of the one place in `spans` ((offset in `data`, bytes,
    DSP address) of each part of a program) that holds the words `sig`;
    NotApplied when there is not exactly one."""
    want, mask = sigpatch.word_signature(sig)
    hits = [load + hit - at for at, size, load in spans
            for hit in sigpatch.masked_hits(data, want, mask, at, at + size, 4)]
    if len(hits) != 1:
        raise sigpatch.NotApplied('%s was found %d times' % (what, len(hits)))
    return hits[0]


def find_blob(data, profile):
    """File offset of the DSP program in MAIN."""
    hits = list(sigpatch.all_finds(data, profile.probe()))
    if len(hits) != 1:
        raise sigpatch.NotApplied('the DSP program was found %d times' % len(hits))
    if hits[0] + profile.length > len(data):
        raise sigpatch.NotApplied('the DSP program runs past the end of MAIN')
    return hits[0]


def shi_segments(blob, seg_count=4):
    """[(seg_idx, count, load_addr, data_off, end_off)] for a DSP56371 SHI sequence."""
    segs = []
    pos = 0
    for idx in range(seg_count):
        if pos + 6 > len(blob):
            raise sigpatch.NotApplied('DSP SHI segment %d header is truncated' % (idx + 1))
        count = int.from_bytes(blob[pos:pos + 3], 'big')
        load = int.from_bytes(blob[pos + 3:pos + 6], 'big')
        data_off = pos + 6
        end_off = data_off + 3 * count
        if count == 0 or end_off > len(blob):
            raise sigpatch.NotApplied('DSP SHI segment %d (count %d) overflows container' % (idx + 1, count))
        segs.append((idx, count, load, data_off, end_off))
        pos = end_off
    if pos != len(blob):
        raise sigpatch.NotApplied('DSP SHI sequence ended at %#x, expected %#x' % (pos, len(blob)))
    return segs


def shi_words(blob, data_off, count):
    return [int.from_bytes(blob[data_off + 3 * i:data_off + 3 * (i + 1)], 'big')
            for i in range(count)]


def shi_references(words, lo, hi):
    """Addresses in `words` (DSP56371 24-bit P words) that jump/call into [lo, hi)."""
    hits = []
    for i, w in enumerate(words):
        if (w & 0xFFF000) in (0x0C0000, 0x0D0000) and lo <= (w & 0xFFF) < hi:
            hits.append(i)
        if i > 0 and words[i - 1] in (0x0AF080, 0x0BF080) and lo <= w < hi:
            hits.append(i - 1)
    return sorted(set(hits))


def verify_shi_boot(blob, profile):
    """Verify the 4 DSP56371 SHI segments still pass bootloader re-entry and reset checks."""
    try:
        segs = shi_segments(blob, profile.seg_count)
    except sigpatch.NotApplied as e:
        return [str(e)]
    errors = []
    for idx, count, load, data_off, _ in segs:
        words = shi_words(blob, data_off, count)
        if idx < profile.seg_count - 1:
            if count < 2 or words[-2:] != [0x0AF080, 0xFF0000]:
                errors.append('segment %d does not end with JMP $FF0000 to re-enter bootstrap ROM' % (idx + 1))
        else:
            if count < 0x102:
                errors.append('segment %d app is unexpectedly short (%d words)' % (idx + 1, count))
            elif words[0] == 0:
                errors.append('segment %d reset vector P:0000 is zeroed' % (idx + 1))
    return errors


def sections(blob):
    """(load address, offset in the table, bytes) of each section of a boot table."""
    at = 4
    while True:
        size, = struct.unpack_from('<I', blob, at)
        if not size:
            return
        yield struct.unpack_from('<I', blob, at + 4)[0], at + 8, size
        at += 8 + (size + 3 & ~3)


def dsp_address(addr):
    """The address of an edit, which on a segmented program may name its
    segment as (segment, address)."""
    return addr[1] if isinstance(addr, tuple) else addr


def program_offset(profile, blob, addr, size=4):
    """Offset in the program found in MAIN of the `size` bytes at DSP address `addr`."""
    off = profile.offset(blob, addr, size)
    if off is None:
        raise sigpatch.NotApplied('%#x is outside the DSP program' % dsp_address(addr))
    return off


def program_address(profile, blob, offset):
    """The DSP address of the byte at `offset` of the program found in MAIN."""
    return profile.address(blob, offset)


def program_references(profile, blob, lo, hi):
    """Addresses in the program that point into [lo, hi)."""
    return profile.references(blob, lo, hi)


def cave_is_stock(profile, blob):
    start, end, sha256 = profile.cave
    at = program_offset(profile, blob, start, end - start)
    return hashlib.sha256(blob[at:at + end - start]).hexdigest() == sha256


def words_of(blob):
    return struct.unpack('<%dI' % (len(blob) // 4), blob)


def sign_extend(value, bits):
    return value - (1 << bits) if value >> (bits - 1) else value


def instructions(words, load):
    """(address, word) of every 32-bit instruction of a program. A fetch
    packet whose last word has 0xE in its top nibble is headed: bit 21 + i of
    the header marks word i as two 16-bit instructions, and the header itself
    is no instruction."""
    for packet in range(0, len(words) - 7, 8):
        header = words[packet + 7]
        headed = header >> 28 == 0xE
        for i in range(8):
            if headed and (i == 7 or header >> (21 + i) & 1):
                continue
            yield load + 4 * (packet + i), words[packet + i]


def references(blob, load, lo, hi):
    """Addresses of the words in the program that point into [lo, hi): a word
    holding such an address, a branch or call whose target is in it, and an
    mvk / mvkh pair that builds such an address. The pair is any two within
    PAIR_WINDOW instructions that write one register. Addresses are
    conservative: a word that only looks like one is a hit too."""
    words = words_of(blob)
    hits = [load + 4 * i for i, w in enumerate(words) if lo <= w < hi]
    recent = {}
    for n, (pc, w) in enumerate(instructions(words, load)):
        base = pc & ~(FETCH_PACKET - 1)
        if w & 0x7C == 0x10:                    # b / callp, 21-bit displacement
            target = base + 4 * sign_extend(w >> 7 & 0x1FFFFF, 21)
        elif w & 0x1FFC == 0x120:               # bnop, 12-bit displacement
            target = base + 4 * sign_extend(w >> 16 & 0xFFF, 12)
        elif w & 0x1FFC == 0x160:               # addkpc, 7-bit displacement
            target = base + 4 * (w >> 16 & 0x7F)
        elif w & 0x7C in (0x28, 0x68):          # mvk, mvkh
            kind, reg, const = w & 0x7C, (w >> 1 & 1, w >> 23 & 0x1F), w >> 7 & 0xFFFF
            recent[kind, reg] = (n, const)
            other = recent.get((0x28 if kind == 0x68 else 0x68, reg))
            if other and n - other[0] <= PAIR_WINDOW:
                low, high = (const, other[1]) if kind == 0x28 else (other[1], const)
                target = high << 16 | low
            else:
                continue
        else:
            continue
        if lo <= target < hi:
            hits.append(pc)
    return sorted(set(hits))


def edit_words(profile, blob, mod):
    """(address, stock word, new word) of each edit of `mod` in the program
    `blob`; NotApplied when the place of one is not found exactly once."""
    words = []
    for edit in mod.edits:
        if isinstance(edit, DspEdit):
            addr = code_address(blob, profile.spans(blob), edit.sig, 'the place of an edit') + edit.off
            new = branch_word(edit.new, addr) if isinstance(edit.new, DspBranch) else edit.new
            words.append((addr, edit.old, new))
        elif len(edit) == 3:
            words.append(tuple(edit))
        else:
            words.append(((edit[0], edit[1]),) + tuple(edit[2:]))
    return words


def patch(profile, data, mods, names, tag='dsppatch', report=None, spans=None, blob_path=None):
    """Apply mods[name] for each name in names to data (a MAIN image). A mod
    that cannot go in is left out and the others still go in; `report`, when
    given, is filled with {name: ('applied' | 'present' | 'skipped', reason)}.
    Code given by name is read from blob_path(name).

    `spans`, when given, is filled with {name: [(offset, size, kind)]} for
    every byte range written: 'dsp' for a word edit, 'dspfree' for code placed
    in the erased run, 'dspcave' for code placed in a boot table's cave."""
    unknown = [n for n in names if n not in mods]
    if unknown:
        raise SystemExit('%s: unknown mod(s) %s' % (tag, ', '.join(unknown)))
    report = {} if report is None else report
    spans = {} if spans is None else spans
    out = bytearray(data)

    def skip(name, reason):
        report[name] = ('skipped', reason)
        print('%s: %s not applied: %s' % (tag, mods[name].what, reason))

    try:
        start = find_blob(data, profile)
    except sigpatch.NotApplied as e:
        for name in names:
            skip(name, str(e))
        return bytes(out)
    blob = bytes(data[start:start + profile.length])
    taken = []

    def offset(addr):
        return start + program_offset(profile, blob, addr, profile.WORD)

    def word(addr):
        return profile.get(out, offset(addr))

    def plan(mod):
        """(edits to write, pieces of code to write, whether it is all there
        already); NotApplied when the mod cannot go in."""
        room = profile.room()
        writes, pieces, here = [], [], 0
        for addr, old, new in edit_words(profile, blob, mod):
            if word(addr) == new:
                here += 1
            elif word(addr) == old:
                writes.append((addr, new))
            else:
                raise sigpatch.NotApplied('the word at %#x is %#x, neither the stock %#x nor %#x'
                                          % (dsp_address(addr), word(addr), old, new))
        for addr, code in mod.code:
            if isinstance(code, str):
                with open(blob_path(code), 'rb') as f:
                    words = profile.code_words(f.read())
                code = code.relocate(profile, blob, edit_words(profile, blob, mod), words) \
                    if isinstance(code, DspCode) else words
            end = addr + profile.STEP * len(code)
            if room is None or not (room[0] <= addr and end <= room[1]):
                raise sigpatch.NotApplied('code at %#x is not inside the %s %#x-%#x'
                                          % ((addr, profile.ROOM) + tuple(room or (0, 0))))
            now = [word(addr + profile.STEP * k) for k in range(len(code))]
            if tuple(now) == tuple(code):
                here += 1
            elif profile.room_free(blob, now):
                if program_references(profile, blob, addr, end):
                    raise sigpatch.NotApplied('the DSP program points into %#x-%#x' % (addr, end))
                pieces.append((addr, code))
            else:
                raise sigpatch.NotApplied('the space at %#x is taken' % addr)
        if here and (writes or pieces):
            raise sigpatch.NotApplied('it is half applied')
        return writes, pieces, here > 0

    for name in sorted(names):
        mod = mods[name]
        try:
            writes, pieces, present = plan(mod)
            ranges = ([(dsp_address(a), dsp_address(a) + profile.STEP) for a, _ in writes]
                      + [(a, a + profile.STEP * len(c)) for a, c in pieces])
            clash = [r for r in ranges for t in taken if r[0] < t[1] and t[0] < r[1]]
            if clash:
                raise sigpatch.NotApplied('it overlaps an earlier mod at %#x' % clash[0][0])
        except sigpatch.NotApplied as e:
            skip(name, str(e))
            continue
        if present:
            report[name] = ('present', '')
            print('%s: %s already applied' % (tag, mod.what))
            continue
        for addr, new in writes:
            profile.put(out, offset(addr), new)
            spans.setdefault(name, []).append((offset(addr), profile.WORD, 'dsp'))
        for addr, code in pieces:
            for k, value in enumerate(code):
                profile.put(out, offset(addr + profile.STEP * k), value)
            spans.setdefault(name, []).append((offset(addr), profile.WORD * len(code), profile.ROOM_KIND))
        taken += ranges
        report[name] = ('applied', '')
        print('%s: %s, %d words changed and %d placed' % (tag, mod.what, len(writes),
                                                         sum(len(c) for _, c in pieces)))
    errors = profile.verify(bytes(out[start:start + profile.length]))
    if errors:
        raise SystemExit('%s: the edited DSP program would not boot: %s' % (tag, '; '.join(errors)))
    return bytes(out)


# A routine of a mod's own code (dsp_<name>.s) that holds addresses of the
# program it goes into: the constants of the pairs of mvkl / mvkh, which the
# assembled words carry as the values `symbols` names and which are found in
# the program being patched. It is the routine's name, so it is read and
# assembled as one.
# symbols  ((value in the assembled words, where the program has it), ...), each
#          place a DspBuilt, DspCallTarget or DspSite
class DspCode(str):
    def __new__(cls, name, symbols):
        self = str.__new__(cls, name)
        self.symbols = tuple(symbols)
        return self

    def relocate(self, profile, blob, found, words):
        """`words` with each pair that builds a value of the symbols built for
        the program `blob` instead; `found` is the mod's edit_words."""
        return relocated(words, [(value, symbol_address(profile, blob, found, place))
                                 for value, place in self.symbols], self)


# An address built by an mvkl / mvkh pair somewhere in the program: sig is the
# words around it with the pair's own as *1, lo and hi the byte offsets of the
# two words in it, delta added to what they build.
DspBuilt = collections.namedtuple('DspBuilt', 'sig lo hi delta', defaults=(0,))

# What the stock word of an edit (the n-th of the mod's edits) branches or
# calls to; every edit of the mod's that names the same n must agree, so a
# list of them is given.
DspCallTarget = collections.namedtuple('DspCallTarget', 'edits')

# The address of the n-th edit's word, delta bytes on.
DspSite = collections.namedtuple('DspSite', 'edit delta')


def symbol_address(profile, blob, found, place):
    """The address in the program `blob` that `place` names; NotApplied when it
    is not found exactly once or the edits that name it differ."""
    if isinstance(place, DspSite):
        return found[place.edit][0] + place.delta
    if isinstance(place, DspCallTarget):
        targets = set()
        for n in place.edits:
            pc, old, _ = found[n]
            if old & 0x7C != 0x10:
                raise sigpatch.NotApplied('the stock word at %#x is no branch or call' % pc)
            targets.add((pc & ~(FETCH_PACKET - 1)) + 4 * sign_extend(old >> 7 & 0x1FFFFF, 21))
        if len(targets) != 1:
            raise sigpatch.NotApplied('the edits at %s do not aim at one address' % ', '.join(hex(found[n][0]) for n in place.edits))
        return targets.pop()
    at = code_address(blob, profile.spans(blob), place.sig, 'the code that builds a DSP address')
    low, high = (program_word(profile, blob, at + place.lo), program_word(profile, blob, at + place.hi))
    if low & 0x7C != 0x28 or high & 0x7C != 0x68 or (low >> 23 & 0x1F, low >> 1 & 1) != (high >> 23 & 0x1F, high >> 1 & 1):
        raise sigpatch.NotApplied('%#x holds no mvkl / mvkh pair' % at)
    return ((high >> 7 & 0xFFFF) << 16 | (low >> 7 & 0xFFFF)) + place.delta


def program_word(profile, blob, addr):
    return struct.unpack_from('<I', blob, program_offset(profile, blob, addr))[0]


def relocated(words, values, name='the routine'):
    """`words` with the pair of mvkl / mvkh (within PAIR_WINDOW instructions, one
    register) that builds each old value of `values` ((old, new), ...) changed
    to build the new; NotApplied when a value is built by no pair."""
    words = list(words)
    wanted = {}
    for old, new in values:
        wanted[old] = new
    uses = dict.fromkeys(wanted, 0)
    recent = {}
    for n, w in enumerate(words):
        if w & 0x7C not in (0x28, 0x68):
            continue
        kind, reg, const = w & 0x7C, (w >> 1 & 1, w >> 23 & 0x1F), w >> 7 & 0xFFFF
        other = recent.pop((0x28 if kind == 0x68 else 0x68, reg), None)
        if other is None or n - other[0] > PAIR_WINDOW:
            recent[kind, reg] = (n, const)
            continue
        low, high = (const, other[1]) if kind == 0x28 else (other[1], const)
        value = high << 16 | low
        if value in wanted:
            new = wanted[value]
            for at, half in ((n, new & 0xFFFF if kind == 0x28 else new >> 16),
                             (other[0], new >> 16 if kind == 0x28 else new & 0xFFFF)):
                words[at] = words[at] & ~(0xFFFF << 7) | half << 7
            uses[value] += 1
    for value, count in uses.items():
        if not count:
            raise sigpatch.NotApplied('%s builds no %#x' % (name, value))
    return tuple(words)
