# SPDX-License-Identifier: GPL-2.0-or-later
"""The DSP program a player's MAIN image carries as data: where it is, which
address each part of it has in the DSP's memory, and what in it points where.
dsppatch.py patches what is found here.

MAIN does not run the program; it copies the block, in chunks, through the
DSP's host port to the SDRAM at its load address (DspProfile). Some players
carry it as a TI boot table instead of one block (DspTable): sections, each
copied to its own address, so a DSP address is found in MAIN through the
section that loads it. Such a program may have no erased run, and MAIN sends
the table at a length it does not read from the table, so no section can be
added. Its room is a cave: code of the program that nothing in it reaches,
whose stock bytes are pinned by their hash, so another firmware version, or a
second claimant, is refused.
"""
import collections
import hashlib
import struct

import sigfind

ERASED = 0xFFFFFFFF
FETCH_PACKET = 32
EDGE = 512
# a pair of constants (mvk, mvkh) written to one register this close together
# is read as one address
PAIR_WINDOW = 16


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
        raise sigfind.NotApplied('offset %#x of the boot table is no section byte' % offset)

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
        raise sigfind.NotApplied('offset %#x is outside any DSP SHI segment' % offset)

    def references(self, blob, lo, hi):
        _, count, _, data_off, _ = shi_segments(blob, self.seg_count)[-1]
        return shi_references(shi_words(blob, data_off, count), lo, hi)


# A loop of the DSP program MAIN carries, found by its own code: the main loop
# the machine skips while the program only polls (launcher/sites.py).
# program  the program's first words, which find it in MAIN (sigfind.word_signature)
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
    want, mask = sigfind.word_signature(program)
    starts = sigfind.masked_hits(data, want, mask, step=4)
    if len(starts) != 1:
        raise sigfind.NotApplied('the DSP program was found %d times' % len(starts))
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
    want, mask = sigfind.word_signature(sig)
    hits = [load + hit - at for at, size, load in spans
            for hit in sigfind.masked_hits(data, want, mask, at, at + size, 4)]
    if len(hits) != 1:
        raise sigfind.NotApplied('%s was found %d times' % (what, len(hits)))
    return hits[0]


def find_blob(data, profile):
    """File offset of the DSP program in MAIN."""
    hits = list(sigfind.all_finds(data, profile.probe()))
    if len(hits) != 1:
        raise sigfind.NotApplied('the DSP program was found %d times' % len(hits))
    if hits[0] + profile.length > len(data):
        raise sigfind.NotApplied('the DSP program runs past the end of MAIN')
    return hits[0]


def shi_segments(blob, seg_count=4):
    """[(seg_idx, count, load_addr, data_off, end_off)] for a DSP56371 SHI sequence."""
    segs = []
    pos = 0
    for idx in range(seg_count):
        if pos + 6 > len(blob):
            raise sigfind.NotApplied('DSP SHI segment %d header is truncated' % (idx + 1))
        count = int.from_bytes(blob[pos:pos + 3], 'big')
        load = int.from_bytes(blob[pos + 3:pos + 6], 'big')
        data_off = pos + 6
        end_off = data_off + 3 * count
        if count == 0 or end_off > len(blob):
            raise sigfind.NotApplied('DSP SHI segment %d (count %d) overflows container' % (idx + 1, count))
        segs.append((idx, count, load, data_off, end_off))
        pos = end_off
    if pos != len(blob):
        raise sigfind.NotApplied('DSP SHI sequence ended at %#x, expected %#x' % (pos, len(blob)))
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
    except sigfind.NotApplied as e:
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
        raise sigfind.NotApplied('%#x is outside the DSP program' % dsp_address(addr))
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
