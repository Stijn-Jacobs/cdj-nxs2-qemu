# SPDX-License-Identifier: GPL-2.0-or-later
"""Finding things in a MAIN or display image: code by its own instructions
instead of its address, the addresses it uses, and room for new code.
sigpatch.py patches what is found here, and the launcher looks up the
addresses it hands to the machine.

Where the load table sits, how many records it has, the image's own flash
offset and the range to place new code in are all specific to one target
image, so a caller passes them in as an ImageProfile; nothing in here is
GUI- or MAIN-specific. An executed-in-place profile may leave ram_base None:
the range is then the erased tail of the image itself.
"""
import collections
import hashlib
import re
import struct

ERASED = 0xFF

# byteorder: '>' (default) for a big-endian CPU (the GUI's SH7269), '<' for a
# little-endian one (MAIN's SH7724) -- every halfword and word this module
# reads or writes in the image goes through it, so a mod's sig/args/literal
# are always given as the instruction's logical value, never raw bytes.
ImageProfile = collections.namedtuple(
    'ImageProfile', 'flash_base loadtab_off loadtab_n ram_base ram_end byteorder cave',
    defaults=('>', None))

# Code the firmware never runs, found by the strings of its entry points
# instead of by being erased: an executed-in-place image with no erased run
# worth the name can still give a mod room there. The shell table holds, after
# the word equal to the address of each handler's name string, the handler's
# own address. The cave runs from the lowest handler named in `handlers` to the
# handler named in `end`, and must still hold the bytes of the stock image
# (sha256), so another firmware version, or a second claimant, is refused.
Cave = collections.namedtuple('Cave', 'handlers end sha256')

# A firmware address a routine needs, found in the image instead of written
# into the routine.
# sig       halfwords around it, as in Mod.sig
# index     the halfword the address belongs to
# literal   True: the address is the value that halfword loads with
#           mov.l @(disp,pc); False: the address of the halfword itself
# after     another Anchor; only a match behind that one counts, which settles
#           a signature that occurs more than once
# delta     added to the address found (a field inside the record it names)
Anchor = collections.namedtuple('Anchor', 'sig index literal after delta', defaults=(None, 0))

# An address in the free range the routines are placed in: `delta` bytes from
# the end of the erased run (negative to be inside it). Words the placed
# routines hand over to each other sit there, out of reach of the routines.
FreeEnd = collections.namedtuple('FreeEnd', 'delta')


def is_pcrel_load(op):
    return op & 0xF000 == 0xD000


def literal_address(pc, op):
    """The address the mov.l @(disp,pc) `op` at `pc` loads from."""
    return (pc & ~3) + 4 + (op & 0xFF) * 4


class Image:
    def __init__(self, profile, data):
        self.p = profile
        self.d = bytearray(data)
        self.recs = [struct.unpack_from(profile.byteorder + 'III', self.d, profile.loadtab_off + 12 * i)
                     for i in range(profile.loadtab_n)]

    def copies(self):
        """(record index, dest, file offset, size) of every copy record. A
        profile with no load table (loadtab_n == 0) runs in place: the whole
        image is one identity-mapped copy, dest == flash_base + file offset."""
        p = self.p
        if not p.loadtab_n:
            return [(-1, p.flash_base, 0, len(self.d))]
        return [(i, dest, src - p.flash_base, size)
                for i, (dest, src, size) in enumerate(self.recs)
                if i % 4 != 3 and size and src >= p.flash_base
                and src - p.flash_base + size <= len(self.d)]

    def addr_of(self, off, required=True):
        for _, dest, src, size in self.copies():
            if src <= off < src + size:
                return dest + off - src
        if required:
            raise SystemExit('file offset %#x is not in any copied segment' % off)
        return None

    def off_of(self, addr, required=True):
        for _, dest, src, size in self.copies():
            if dest <= addr < dest + size:
                return src + addr - dest
        if required:
            raise SystemExit('address %#x is not in any copied segment' % addr)
        return None

    def u16(self, off):
        return struct.unpack_from(self.p.byteorder + 'H', self.d, off)[0]

    def u32(self, off):
        return struct.unpack_from(self.p.byteorder + 'I', self.d, off)[0]


class NotApplied(Exception):
    """A mod that is left out of a patch, with the reason it is reported."""


def word_matches(img, off, want):
    op = img.u16(off)
    return op == want or (is_pcrel_load(want) and op & 0xFF00 == want & 0xFF00)


def masked_hits(data, want, mask, lo=0, hi=None, step=1):
    """Offsets in data[lo:hi], `step` apart from lo, where the bytes hold
    `want` in every bit `mask` sets. The data is searched for the longest run
    of fully masked bytes and each find is checked against the whole pattern."""
    hi = len(data) if hi is None else hi
    runs, start = [], None
    for k, m in enumerate(bytes(mask) + b'\0'):
        if m == 0xFF:
            start = k if start is None else start
        elif start is not None:
            runs.append((k - start, start))
            start = None
    if not runs:
        raise SystemExit('a signature without a single whole byte cannot be searched for')
    length, first = max(runs)
    probe = bytes(want[first:first + length])
    hits = []
    at = data.find(probe, lo + first, hi)
    while at >= 0 and at - first + len(want) <= hi:
        off = at - first
        if (off - lo) % step == 0 and all((data[off + k] ^ w) & m == 0 for k, (w, m) in enumerate(zip(want, mask))):
            hits.append(off)
        at = data.find(probe, at + 1, hi)
    return hits


def word_signature(text):
    """A signature over 32-bit little-endian words as the bytes to find and the
    mask of the bits that must match: words in hex, comma-separated; a ? is a
    digit the code may have otherwise (the offset of a branch moves between
    builds), *<n> is n words that may hold anything."""
    want, mask = bytearray(), bytearray()
    for word in text.split(','):
        if word.startswith('*'):
            want += bytes(4 * int(word[1:]))
            mask += bytes(4 * int(word[1:]))
            continue
        want += struct.pack('<I', int(word.replace('?', '0'), 16))
        mask += struct.pack('<I', int(''.join('0' if c == '?' else 'f' for c in word), 16))
    return bytes(want), bytes(mask)


def sig_hits(img, sig, after=0):
    """File offsets of every place `sig` occurs behind file offset `after`.
    A mov.l @(disp,pc) matches on opcode and register only."""
    order = img.p.byteorder
    want = struct.pack('%s%dH' % (order, len(sig)), *sig)
    mask = struct.pack('%s%dH' % (order, len(sig)), *(0xFF00 if is_pcrel_load(w) else 0xFFFF for w in sig))
    hits = []
    for _, dest, src, size in img.copies():
        if dest >= 0xFFF80000:      # the on-chip data copy, not code
            continue
        hits += masked_hits(img.d, want, mask, max(src, after), src + size, 2)
    return hits


def find_sig(img, mod):
    """The one place a mod's signature occurs."""
    hits = sig_hits(img, mod.sig)
    if len(hits) != 1:
        raise NotApplied('call site found %d times -- not patched' % len(hits))
    return hits[0]


def anchor_offset(img, anchor):
    """File offset of the halfword an Anchor names."""
    after = anchor_offset(img, anchor.after) if anchor.after else 0
    hits = sig_hits(img, anchor.sig, after=after)
    if anchor.after:
        hits = hits[:1]
    if len(hits) != 1:
        raise NotApplied('import site found %d times' % len(hits))
    return hits[0] + 2 * anchor.index


def anchor_value(img, anchor):
    off = anchor_offset(img, anchor)
    if not anchor.literal:
        return img.addr_of(off) + anchor.delta
    return img.u32(literal_offset(img, off)) + anchor.delta


def literal_offset(img, off):
    """File offset of the literal the mov.l @(disp,pc) at `off` loads."""
    op = img.u16(off)
    if not is_pcrel_load(op):
        raise NotApplied('import site does not load a literal')
    return img.off_of(literal_address(img.addr_of(off), op))


def largest_erased_run(img):
    return max(re.finditer(rb'\xff+', bytes(img.d)), key=lambda m: m.end() - m.start())


def all_finds(data, probe):
    at = data.find(probe)
    while at >= 0:
        yield at
        at = data.find(probe, at + 1)


def handler_offset(img, name):
    """File offset of the shell handler whose name string is `name`. The table
    names the string, on a word boundary, by its cached or its uncached address."""
    text = img.d.find(name + b'\0')
    if text < 0 or img.d.find(name + b'\0', text + 1) >= 0:
        raise NotApplied('the shell string %r is not in the image exactly once' % name)
    here = img.p.flash_base + text
    words = [struct.pack(img.p.byteorder + 'I', here), struct.pack(img.p.byteorder + 'I', here | 0xA0000000)]
    hits = [at for word in words for at in all_finds(img.d, word) if at % 4 == 0]
    if len(hits) != 1 or hits[0] + 8 > len(img.d):
        raise NotApplied('the shell table does not name %r exactly once' % name)
    return img.off_of(img.u32(hits[0] + 4))


def find_cave(img):
    """(start, end) file offsets of the profile's cave."""
    cave = img.p.cave
    start = min(handler_offset(img, name) for name in cave.handlers)
    end = handler_offset(img, cave.end)
    if end <= start:
        raise NotApplied('the shell handlers are not in the order the cave expects')
    if hashlib.sha256(img.d[start:end]).hexdigest() != cave.sha256:
        raise NotApplied('the cave holds other bytes than the stock firmware')
    return start, end


def referenced(img, lo, hi):
    """File offsets of the words that point into [lo, hi) in either cache alias
    and sit where a pointer would: in a literal pool some load reads, or in a
    table of three or more image addresses in a row. Isolated words that look
    like an address are mostly instruction pairs and data, so they are not
    counted. A literal-pool read that lands in the range counts too."""
    mask = 0x1FFFFFFF
    base = img.p.flash_base & mask
    cached = img.p.flash_base >> 24
    n = len(img.d) // 4
    words = struct.unpack_from(img.p.byteorder + '%dI' % n, img.d, 0)
    # a word whose two halves start with the same byte is a pair of 16-bit
    # table entries, not an address
    points = [(w >> 24 in (cached, cached | 0xA0) and w >> 24 != (w >> 8) & 0xFF
               and 0 <= (w & mask) - base < len(img.d)) for w in words]
    reads = literal_pool_reads(img)
    pooled = {lit // 4 for _, lit, width in reads if width == 4}
    hits, i = [], 0
    while i < n:
        if not points[i]:
            i += 1
            continue
        j = i
        while j < n and points[j]:
            j += 1
        table = j - i >= 3
        hits += [4 * k for k in range(i, j) if (table or k in pooled) and lo <= (words[k] & mask) - base < hi]
        i = j
    return hits + [lit for _, lit, _ in reads if lo <= lit < hi]


def words_of(img):
    """The image as aligned 32-bit words."""
    return struct.unpack_from(img.p.byteorder + '%dI' % (len(img.d) // 4), img.d, 0)


def named_addresses(img, lo, hi):
    """The addresses in [lo, hi), in any cache alias, that the segments the
    load table copies name: a literal their code loads, or a word of a table of
    three or more addresses of that RAM in a row. As in referenced(), a word on
    its own may be two instructions or data that look like an address."""
    words, base, end = words_of(img), img.p.ram_base & 0x1FFFFFFF, img.p.ram_end & 0x1FFFFFFF
    points = lambda k: words[k] >> 29 in (0, 1, 4, 5) and base <= words[k] & 0x1FFFFFFF < end
    found = {lit // 4 for _, lit, width in literal_pool_reads(img) if width == 4 and lit % 4 == 0}
    for _, _, src, size in img.copies():
        run = []
        for k in range((src + 3) // 4, (src + size) // 4 + 1):
            if k < (src + size) // 4 and points(k):
                run.append(k)
                continue
            if len(run) >= 3:
                found.update(run)
            run = []
    return [words[k] for k in sorted(found)
            if words[k] >> 29 in (0, 1, 4, 5) and lo & 0x1FFFFFFF <= words[k] & 0x1FFFFFFF < hi & 0x1FFFFFFF]


def unproven(img, lo, hi):
    """Why [lo, hi) cannot be taken as free space, or None when it can. A run
    of 0xFF proves nothing (bitmap art holds such runs): nothing may point
    into it, no literal pool may be read from it, and it must lie outside
    every segment the load table copies."""
    if set(img.d[lo:hi]) != {ERASED}:
        return 'not erased'
    if img.p.loadtab_n:
        for _, _, src, size in img.copies():
            if src < hi and lo < src + size:
                return 'inside the segment the load table copies from %#x' % src
    hits = referenced(img, lo, hi)
    if hits:
        return 'the word at %#x points into it' % min(hits)
    return None


def free_end(img):
    """Address where the erased range the routines are placed in ends."""
    p = img.p
    if p.cave:
        return p.flash_base + find_cave(img)[1]
    if p.ram_base is not None:
        return p.ram_end
    return p.flash_base + largest_erased_run(img).end()


def import_value(img, source):
    if isinstance(source, FreeEnd):
        if img.p.loadtab_n:
            raise NotApplied('a scatter-loaded image has no free range to hand words over in')
        return free_end(img) + source.delta
    return anchor_value(img, source)


def loaded_literals(img, lo, hi):
    """What each mov.l @(disp,pc) between the file offsets lo and hi loads, in order."""
    return [img.u32(literal_offset(img, off)) for off in range(lo, hi, 2) if is_pcrel_load(img.u16(off))]


def literal_pool_reads(img):
    """(instruction file offset, literal file offset, width) for every
    mov.l/mov.w @(disp,PC) load anywhere in the image's copied segments --
    every instruction that depends on a literal pool, and where it reads it
    from. A patch must never overwrite a literal a *surviving* instruction
    still reads: the phrase-colours mod's first version replaced a span that
    happened to include its own function's literal pool, silently corrupting
    whatever else read it. An instruction inside the replaced span reading a
    literal that is also inside it is not a conflict -- both vanish together."""
    reads = []
    for _, dest, src, size in img.copies():
        if dest >= 0xFFF80000:      # the on-chip data copy, not code -- see find_sig
            continue
        n = size // 2
        words = struct.unpack_from(img.p.byteorder + '%dH' % n, img.d, src)
        for k, op in enumerate(words):
            pc = dest + 2 * k
            if is_pcrel_load(op):                   # mov.l @(disp,PC),Rn
                lit, width = literal_address(pc, op), 4
            elif op & 0xF000 == 0x9000:             # mov.w @(disp,PC),Rn
                lit, width = pc + 4 + (op & 0xFF) * 2, 2
            else:
                continue
            off = img.off_of(lit, required=False)
            if off is not None:
                reads.append((src + 2 * k, off, width))
    return reads
